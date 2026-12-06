"""Rolling 24-month DuckDB clinical domain rollups (event-timestamp & anti-fan-out)."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from pydantic import model_validator

from clinic_atlas.clinical.config import (
    ROUTINE_SCREENING_COUNSELING_KEYWORDS,
    TOP_LABS_LIMIT,
    TOP_PROCEDURES_LIMIT,
    WINDOW_END_DATE,
    WINDOW_START_DATE,
    CohortMode,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.contracts import (
    AgeBand,
    ClinicRegistry,
    ImagingModalityCount,
    LoincLabCount,
    MonthlyUtilizationPoint,
    NonEmptyStr,
    NonNegativeInt,
    PanelDemographics,
    SexDistribution,
    Sha256Hex,
    SnomedProcedureCount,
    StrictContractModel,
    WindowBounds,
    canonical_sha256,
)
from clinic_atlas.contracts.constants import CLINICAL_WINDOW_MONTHS

_TWENTY_FOUR_MONTHS: tuple[str, ...] = tuple(
    f"{2024 + (offset // 12):04d}-{(offset % 12) + 1:02d}" for offset in range(24)
)


def classify_procedure_category(
    description: str,
) -> Literal["routine_screening_or_counseling", "clinical_intervention"]:
    """Classify a procedure deterministically as screening/counseling or clinical intervention."""
    normalized = description.strip().lower()
    for keyword in ROUTINE_SCREENING_COUNSELING_KEYWORDS:
        if keyword in normalized:
            return "routine_screening_or_counseling"
    return "clinical_intervention"


class ClinicClinicalKPIs(StrictContractModel):
    """Per-clinic 24-month Direct vs. Downstream Referral KPI summary."""

    panel_size: NonNegativeInt
    direct_clinic_encounters_24m: NonNegativeInt
    direct_clinic_procedures_24m: NonNegativeInt
    direct_clinic_labs_24m: NonNegativeInt
    direct_clinic_imaging_24m: NonNegativeInt
    downstream_hospital_referrals_24m: NonNegativeInt
    downstream_hospital_procedures_24m: NonNegativeInt
    downstream_hospital_imaging_24m: NonNegativeInt


class ClinicClinicalRollupPayload(StrictContractModel):
    """Canonical hashable body of a per-clinic 24-month M2 clinical rollup."""

    clinic_id: NonEmptyStr
    synthea_city: NonEmptyStr
    window_bounds: WindowBounds
    kpis: ClinicClinicalKPIs
    top_procedures_by_snomed: tuple[SnomedProcedureCount, ...]
    top_labs_by_loinc: tuple[LoincLabCount, ...]
    imaging_by_modality: tuple[ImagingModalityCount, ...]
    monthly_utilization_24m: tuple[MonthlyUtilizationPoint, ...]
    panel_demographics: PanelDemographics
    procedure_raw_direct_24m: NonNegativeInt
    procedure_collapsed_direct_24m: NonNegativeInt
    procedure_routine_screening_or_counseling_direct_24m: NonNegativeInt
    procedure_clinical_intervention_direct_24m: NonNegativeInt

    @model_validator(mode="after")
    def _validate_invariants(self) -> ClinicClinicalRollupPayload:
        demo_total = sum(self.panel_demographics.age_bands.values())
        if demo_total != self.kpis.panel_size:
            raise ValueError(
                f"panel_demographics total ({demo_total}) must equal "
                f"kpis.panel_size ({self.kpis.panel_size})."
            )

        expected_procs = tuple(
            sorted(
                self.top_procedures_by_snomed,
                key=lambda item: (-item.count_24m, item.snomed_code),
            )
        )
        if self.top_procedures_by_snomed != expected_procs:
            raise ValueError(
                "top_procedures_by_snomed must be sorted by (-count_24m, snomed_code)."
            )

        expected_labs = tuple(
            sorted(
                self.top_labs_by_loinc,
                key=lambda item: (-item.count_24m, item.loinc_code),
            )
        )
        if self.top_labs_by_loinc != expected_labs:
            raise ValueError("top_labs_by_loinc must be sorted by (-count_24m, loinc_code).")

        expected_img = tuple(
            sorted(
                self.imaging_by_modality,
                key=lambda item: (-item.total_count_24m, item.modality, item.body_site),
            )
        )
        if self.imaging_by_modality != expected_img:
            raise ValueError(
                "imaging_by_modality must be sorted by (-total_count_24m, modality, body_site)."
            )

        if len(self.monthly_utilization_24m) != CLINICAL_WINDOW_MONTHS:
            raise ValueError(f"monthly_utilization_24m must have length {CLINICAL_WINDOW_MONTHS}.")
        months = tuple(pt.year_month for pt in self.monthly_utilization_24m)
        if months != _TWENTY_FOUR_MONTHS:
            raise ValueError(
                f"monthly_utilization_24m must cover exact 2024-01..2025-12 months, got {months}."
            )

        sum_enc = sum(pt.direct_encounters for pt in self.monthly_utilization_24m)
        sum_proc = sum(pt.direct_procedures for pt in self.monthly_utilization_24m)
        sum_lab = sum(pt.direct_labs for pt in self.monthly_utilization_24m)
        sum_img = sum(pt.direct_imaging for pt in self.monthly_utilization_24m)
        sum_ref = sum(pt.downstream_hospital_referrals for pt in self.monthly_utilization_24m)

        if sum_enc != self.kpis.direct_clinic_encounters_24m:
            raise ValueError("Monthly direct_encounters sum disagrees with headline KPI.")
        if sum_proc != self.kpis.direct_clinic_procedures_24m:
            raise ValueError("Monthly direct_procedures sum disagrees with headline KPI.")
        if sum_lab != self.kpis.direct_clinic_labs_24m:
            raise ValueError("Monthly direct_labs sum disagrees with headline KPI.")
        if sum_img != self.kpis.direct_clinic_imaging_24m:
            raise ValueError("Monthly direct_imaging sum disagrees with headline KPI.")
        if sum_ref != self.kpis.downstream_hospital_referrals_24m:
            raise ValueError("Monthly downstream_hospital_referrals sum disagrees with KPI.")

        if (
            self.kpis.direct_clinic_procedures_24m + self.procedure_collapsed_direct_24m
            != self.procedure_raw_direct_24m
        ):
            raise ValueError(
                "Direct procedure reconciliation failed: reconciled + collapsed != raw."
            )
        if (
            self.procedure_routine_screening_or_counseling_direct_24m
            + self.procedure_clinical_intervention_direct_24m
            != self.kpis.direct_clinic_procedures_24m
        ):
            raise ValueError(
                "Direct procedure classification failed: routine + intervention != reconciled."
            )
        return self


class ClinicClinicalRollup(StrictContractModel):
    """Per-clinic 24-month M2 clinical rollup with canonical digest."""

    payload: ClinicClinicalRollupPayload
    rollup_sha256: Sha256Hex

    @model_validator(mode="after")
    def _validate_digest(self) -> ClinicClinicalRollup:
        expected = canonical_sha256(self.payload)
        if self.rollup_sha256 != expected:
            raise ValueError(
                f"rollup_sha256 mismatch for {self.payload.clinic_id}: "
                f"expected {expected}, got {self.rollup_sha256}."
            )
        return self


class ClinicalRollupBundle(StrictContractModel):
    """Full cohort bundle of deterministic M2 per-clinic clinical rollups."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: CohortMode
    window_bounds: WindowBounds
    input_clinic_registry_sha256: Sha256Hex
    clinics: tuple[ClinicClinicalRollup, ...]

    @model_validator(mode="after")
    def _validate_sorted(self) -> ClinicalRollupBundle:
        ids = [item.payload.clinic_id for item in self.clinics]
        if len(set(ids)) != len(ids) or ids != sorted(ids):
            raise ValueError("ClinicalRollupBundle.clinics must be unique and sorted by clinic_id.")
        return self


def create_rollup_views(session: DuckDbSession) -> None:
    """Create event-timestamp-windowed, anti-fan-out SQL rollup views in DuckDB."""
    view_statements = (
        """
        CREATE OR REPLACE VIEW v_encounters_all AS
        SELECT
            e.id AS encounter_id,
            e.start_ts,
            e.patient,
            e.organization,
            LOWER(TRIM(e.encounterclass)) AS encounterclass,
            c.clinic_id AS direct_clinic_id,
            (c.clinic_id IS NOT NULL) AS is_direct_c1
        FROM encounters e
        LEFT JOIN c1_clinics c ON e.organization = c.synthea_org_uuid
        """,
        """
        CREATE OR REPLACE VIEW v_encounters_24m AS
        SELECT
            encounter_id,
            start_ts,
            strftime(timezone('UTC', start_ts), '%Y-%m') AS year_month,
            patient,
            organization,
            encounterclass,
            direct_clinic_id,
            is_direct_c1
        FROM v_encounters_all
        WHERE start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
        """
        CREATE OR REPLACE VIEW v_patient_home_clinic_m2 AS
        WITH c1_visits_24m AS (
            SELECT
                patient,
                direct_clinic_id AS clinic_id,
                SUM(CASE WHEN encounterclass = 'wellness' THEN 1 ELSE 0 END) AS wellness_cnt,
                SUM(CASE WHEN encounterclass = 'urgentcare' THEN 1 ELSE 0 END) AS urgent_cnt,
                MAX(start_ts) AS last_visit_ts
            FROM v_encounters_24m
            WHERE is_direct_c1 = TRUE
            GROUP BY patient, direct_clinic_id
        ),
        ranked AS (
            SELECT
                patient,
                clinic_id,
                ROW_NUMBER() OVER (
                    PARTITION BY patient
                    ORDER BY wellness_cnt DESC, urgent_cnt DESC, last_visit_ts DESC, clinic_id ASC
                ) AS rn
            FROM c1_visits_24m
        )
        SELECT patient, clinic_id AS home_clinic_id
        FROM ranked
        WHERE rn = 1
        """,
        """
        CREATE OR REPLACE VIEW v_procedures_24m_raw AS
        SELECT
            e.encounter_id,
            p.start_ts,
            COALESCE(p.stop_ts, p.start_ts) AS stop_ts_norm,
            strftime(timezone('UTC', p.start_ts), '%Y-%m') AS year_month,
            p.patient,
            p.code,
            p.description,
            e.direct_clinic_id,
            e.is_direct_c1
        FROM procedures p
        INNER JOIN v_encounters_all e ON p.encounter = e.encounter_id
        WHERE p.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND p.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
        """
        CREATE OR REPLACE VIEW v_procedures_24m_reconciled AS
        WITH ranked AS (
            SELECT
                encounter_id,
                start_ts,
                stop_ts_norm,
                year_month,
                patient,
                code,
                description,
                direct_clinic_id,
                is_direct_c1,
                ROW_NUMBER() OVER (
                    PARTITION BY encounter_id, start_ts, stop_ts_norm, code, description
                    ORDER BY start_ts ASC
                ) AS rn
            FROM v_procedures_24m_raw
        )
        SELECT
            encounter_id,
            start_ts,
            year_month,
            patient,
            code,
            description,
            direct_clinic_id,
            is_direct_c1
        FROM ranked
        WHERE rn = 1
        """,
        """
        CREATE OR REPLACE VIEW v_labs_24m AS
        SELECT
            e.encounter_id,
            o.obs_ts,
            strftime(timezone('UTC', o.obs_ts), '%Y-%m') AS year_month,
            o.patient,
            o.code,
            o.description,
            e.direct_clinic_id,
            e.is_direct_c1
        FROM observations o
        INNER JOIN v_encounters_all e ON o.encounter = e.encounter_id
        WHERE LOWER(TRIM(COALESCE(o.category, ''))) = 'laboratory'
          AND o.obs_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND o.obs_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
        """
        CREATE OR REPLACE VIEW v_imaging_24m AS
        SELECT
            i.id AS imaging_id,
            e.encounter_id,
            i.study_ts,
            strftime(timezone('UTC', i.study_ts), '%Y-%m') AS year_month,
            i.patient,
            COALESCE(
                NULLIF(TRIM(i.modality_description), ''),
                NULLIF(TRIM(i.modality_code), ''),
                'UNKNOWN'
            ) AS modality,
            COALESCE(
                NULLIF(TRIM(i.bodysite_description), ''),
                NULLIF(TRIM(i.bodysite_code), ''),
                'UNSPECIFIED'
            ) AS body_site,
            e.direct_clinic_id,
            e.is_direct_c1
        FROM imaging_studies i
        INNER JOIN v_encounters_all e ON i.encounter = e.encounter_id
        WHERE i.study_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND i.study_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
    )
    for stmt in view_statements:
        session.execute(stmt)


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeError(f"Expected integer query value, got {value!r}.")
    return value


def compute_clinical_rollups(
    session: DuckDbSession,
    registry: ClinicRegistry,
    *,
    registry_sha256: str,
) -> ClinicalRollupBundle:
    """Compute rolling 24-month clinical rollups across all clinics in `registry`."""
    create_rollup_views(session)

    # 1. Panel demographics (birthday arithmetic strictly against 2026-01-01)
    panel_sizes: dict[str, int] = defaultdict(int)
    age_counts: dict[str, dict[AgeBand, int]] = {
        clinic.clinic_id: {band: 0 for band in AgeBand} for clinic in registry.clinics
    }
    sex_counts: dict[str, dict[str, int]] = {
        clinic.clinic_id: {"F": 0, "M": 0, "O": 0} for clinic in registry.clinics
    }

    demo_rows = session.fetchall(
        """
        WITH patient_ages AS (
            SELECT
                h.home_clinic_id AS clinic_id,
                p.gender,
                (
                    2026 - CAST(EXTRACT(YEAR FROM p.birthdate) AS INTEGER)
                    - CASE
                        WHEN (CAST(EXTRACT(MONTH FROM p.birthdate) AS INTEGER) > 1)
                          OR (
                              CAST(EXTRACT(MONTH FROM p.birthdate) AS INTEGER) = 1
                              AND CAST(EXTRACT(DAY FROM p.birthdate) AS INTEGER) > 1
                          )
                        THEN 1 ELSE 0
                      END
                ) AS age_years
            FROM v_patient_home_clinic_m2 h
            INNER JOIN patients p ON h.patient = p.id
        )
        SELECT
            clinic_id,
            CASE
                WHEN age_years <= 17 THEN '0-17'
                WHEN age_years <= 34 THEN '18-34'
                WHEN age_years <= 49 THEN '35-49'
                WHEN age_years <= 64 THEN '50-64'
                ELSE '65+'
            END AS age_band,
            CASE
                WHEN UPPER(TRIM(COALESCE(gender, ''))) = 'F' THEN 'F'
                WHEN UPPER(TRIM(COALESCE(gender, ''))) = 'M' THEN 'M'
                ELSE 'O'
            END AS sex_bucket,
            CAST(COUNT(*) AS BIGINT) AS cnt
        FROM patient_ages
        GROUP BY clinic_id, age_band, sex_bucket
        ORDER BY clinic_id, age_band, sex_bucket
        """
    )
    for row in demo_rows:
        clinic_id = str(row[0])
        band = AgeBand(str(row[1]))
        sex_bucket = str(row[2])
        cnt = _as_int(row[3])
        panel_sizes[clinic_id] += cnt
        age_counts[clinic_id][band] += cnt
        sex_counts[clinic_id][sex_bucket] += cnt

    # 2. Direct & Downstream scalar + monthly counts (independent per-domain CTEs)
    direct_enc_monthly: dict[tuple[str, str], int] = defaultdict(int)
    direct_proc_monthly: dict[tuple[str, str], int] = defaultdict(int)
    direct_lab_monthly: dict[tuple[str, str], int] = defaultdict(int)
    direct_img_monthly: dict[tuple[str, str], int] = defaultdict(int)
    downstream_ref_monthly: dict[tuple[str, str], int] = defaultdict(int)

    for row in session.fetchall(
        """
        SELECT direct_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
        FROM v_encounters_24m
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, year_month
        """
    ):
        direct_enc_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

    for row in session.fetchall(
        """
        SELECT direct_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
        FROM v_procedures_24m_reconciled
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, year_month
        """
    ):
        direct_proc_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

    for row in session.fetchall(
        """
        SELECT direct_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
        FROM v_labs_24m
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, year_month
        """
    ):
        direct_lab_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

    for row in session.fetchall(
        """
        SELECT direct_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
        FROM v_imaging_24m
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, year_month
        """
    ):
        direct_img_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

    for row in session.fetchall(
        """
        SELECT h.home_clinic_id, e.year_month, CAST(COUNT(*) AS BIGINT)
        FROM v_encounters_24m e
        INNER JOIN v_patient_home_clinic_m2 h ON e.patient = h.patient
        WHERE e.is_direct_c1 = FALSE
        GROUP BY h.home_clinic_id, e.year_month
        """
    ):
        downstream_ref_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

    downstream_proc_totals: dict[str, int] = defaultdict(int)
    for row in session.fetchall(
        """
        SELECT h.home_clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM v_procedures_24m_reconciled p
        INNER JOIN v_patient_home_clinic_m2 h ON p.patient = h.patient
        WHERE p.is_direct_c1 = FALSE
        GROUP BY h.home_clinic_id
        """
    ):
        downstream_proc_totals[str(row[0])] = _as_int(row[1])

    downstream_img_totals: dict[str, int] = defaultdict(int)
    for row in session.fetchall(
        """
        SELECT h.home_clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM v_imaging_24m i
        INNER JOIN v_patient_home_clinic_m2 h ON i.patient = h.patient
        WHERE i.is_direct_c1 = FALSE
        GROUP BY h.home_clinic_id
        """
    ):
        downstream_img_totals[str(row[0])] = _as_int(row[1])

    # 3. Direct procedure raw totals & screening vs. clinical intervention split
    raw_direct_proc_totals: dict[str, int] = defaultdict(int)
    for row in session.fetchall(
        """
        SELECT direct_clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM v_procedures_24m_raw
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id
        """
    ):
        raw_direct_proc_totals[str(row[0])] = _as_int(row[1])

    all_direct_proc_by_clinic: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    for row in session.fetchall(
        """
        SELECT
            direct_clinic_id,
            code,
            MIN(description) AS description,
            CAST(COUNT(*) AS BIGINT) AS cnt
        FROM v_procedures_24m_reconciled
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, code
        ORDER BY direct_clinic_id ASC, cnt DESC, code ASC
        """
    ):
        all_direct_proc_by_clinic[str(row[0])].append((str(row[1]), str(row[2]), _as_int(row[3])))

    routine_direct_counts: dict[str, int] = defaultdict(int)
    intervention_direct_counts: dict[str, int] = defaultdict(int)
    for row in session.fetchall(
        """
        SELECT direct_clinic_id, description, CAST(COUNT(*) AS BIGINT)
        FROM v_procedures_24m_reconciled
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, description
        """
    ):
        cid = str(row[0])
        desc = str(row[1])
        cnt = _as_int(row[2])
        if classify_procedure_category(desc) == "routine_screening_or_counseling":
            routine_direct_counts[cid] += cnt
        else:
            intervention_direct_counts[cid] += cnt

    # 4. Direct top-25 LOINC laboratory observations
    all_direct_labs_by_clinic: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    for row in session.fetchall(
        """
        SELECT
            direct_clinic_id,
            code,
            MIN(description) AS description,
            CAST(COUNT(*) AS BIGINT) AS cnt
        FROM v_labs_24m
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, code
        ORDER BY direct_clinic_id ASC, cnt DESC, code ASC
        """
    ):
        all_direct_labs_by_clinic[str(row[0])].append((str(row[1]), str(row[2]), _as_int(row[3])))

    # 5. Direct + Referral imaging breakdown by (modality, body_site)
    imaging_by_clinic: dict[str, dict[tuple[str, str], list[int]]] = defaultdict(
        lambda: defaultdict(lambda: [0, 0])
    )
    for row in session.fetchall(
        """
        SELECT direct_clinic_id, modality, body_site, CAST(COUNT(*) AS BIGINT)
        FROM v_imaging_24m
        WHERE is_direct_c1 = TRUE
        GROUP BY direct_clinic_id, modality, body_site
        """
    ):
        imaging_by_clinic[str(row[0])][(str(row[1]), str(row[2]))][0] += _as_int(row[3])

    for row in session.fetchall(
        """
        SELECT h.home_clinic_id, i.modality, i.body_site, CAST(COUNT(*) AS BIGINT)
        FROM v_imaging_24m i
        INNER JOIN v_patient_home_clinic_m2 h ON i.patient = h.patient
        WHERE i.is_direct_c1 = FALSE
        GROUP BY h.home_clinic_id, i.modality, i.body_site
        """
    ):
        imaging_by_clinic[str(row[0])][(str(row[1]), str(row[2]))][1] += _as_int(row[3])

    window_bounds = WindowBounds(
        window_start_date=WINDOW_START_DATE, window_end_date=WINDOW_END_DATE
    )
    clinic_rollups: list[ClinicClinicalRollup] = []

    for clinic in registry.clinics:
        cid = clinic.clinic_id
        monthly_points = tuple(
            MonthlyUtilizationPoint(
                year_month=ym,
                direct_encounters=direct_enc_monthly[(cid, ym)],
                direct_procedures=direct_proc_monthly[(cid, ym)],
                direct_labs=direct_lab_monthly[(cid, ym)],
                direct_imaging=direct_img_monthly[(cid, ym)],
                downstream_hospital_referrals=downstream_ref_monthly[(cid, ym)],
            )
            for ym in _TWENTY_FOUR_MONTHS
        )

        direct_enc_24m = sum(pt.direct_encounters for pt in monthly_points)
        direct_proc_24m = sum(pt.direct_procedures for pt in monthly_points)
        direct_lab_24m = sum(pt.direct_labs for pt in monthly_points)
        direct_img_24m = sum(pt.direct_imaging for pt in monthly_points)
        downstream_ref_24m = sum(pt.downstream_hospital_referrals for pt in monthly_points)

        top_procs = tuple(
            SnomedProcedureCount(snomed_code=code, description=desc, count_24m=cnt)
            for code, desc, cnt in all_direct_proc_by_clinic[cid][:TOP_PROCEDURES_LIMIT]
        )
        top_labs = tuple(
            LoincLabCount(loinc_code=code, description=desc, count_24m=cnt)
            for code, desc, cnt in all_direct_labs_by_clinic[cid][:TOP_LABS_LIMIT]
        )

        img_items = [
            ImagingModalityCount(
                modality=modality,
                body_site=body_site,
                direct_count_24m=pair[0],
                referral_count_24m=pair[1],
                total_count_24m=pair[0] + pair[1],
            )
            for (modality, body_site), pair in imaging_by_clinic[cid].items()
        ]
        img_items.sort(key=lambda item: (-item.total_count_24m, item.modality, item.body_site))

        raw_proc_direct = raw_direct_proc_totals[cid]
        collapsed_proc_direct = raw_proc_direct - direct_proc_24m
        if collapsed_proc_direct < 0:
            raise RuntimeError(
                f"Negative collapsed_proc_direct for {cid}: raw={raw_proc_direct}, "
                f"reconciled={direct_proc_24m}"
            )

        payload = ClinicClinicalRollupPayload(
            clinic_id=cid,
            synthea_city=clinic.synthea_city,
            window_bounds=window_bounds,
            kpis=ClinicClinicalKPIs(
                panel_size=panel_sizes[cid],
                direct_clinic_encounters_24m=direct_enc_24m,
                direct_clinic_procedures_24m=direct_proc_24m,
                direct_clinic_labs_24m=direct_lab_24m,
                direct_clinic_imaging_24m=direct_img_24m,
                downstream_hospital_referrals_24m=downstream_ref_24m,
                downstream_hospital_procedures_24m=downstream_proc_totals[cid],
                downstream_hospital_imaging_24m=downstream_img_totals[cid],
            ),
            top_procedures_by_snomed=top_procs,
            top_labs_by_loinc=top_labs,
            imaging_by_modality=tuple(img_items),
            monthly_utilization_24m=monthly_points,
            panel_demographics=PanelDemographics(
                age_bands=age_counts[cid],
                sex_distribution=SexDistribution(
                    female=sex_counts[cid]["F"],
                    male=sex_counts[cid]["M"],
                    other_or_unknown=sex_counts[cid]["O"],
                ),
            ),
            procedure_raw_direct_24m=raw_proc_direct,
            procedure_collapsed_direct_24m=collapsed_proc_direct,
            procedure_routine_screening_or_counseling_direct_24m=routine_direct_counts[cid],
            procedure_clinical_intervention_direct_24m=intervention_direct_counts[cid],
        )
        clinic_rollups.append(
            ClinicClinicalRollup(payload=payload, rollup_sha256=canonical_sha256(payload))
        )

    return ClinicalRollupBundle(
        cohort_mode=registry.cohort_mode,
        window_bounds=window_bounds,
        input_clinic_registry_sha256=registry_sha256,
        clinics=tuple(clinic_rollups),
    )
