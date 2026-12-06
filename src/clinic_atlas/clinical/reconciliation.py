"""Two-Tier clinical reconciliation baseline, conservation invariants, and hygiene checks."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Literal, cast

from pydantic import model_validator

from clinic_atlas.clinical.config import (
    DISALLOWED_STAGED_COLUMN_TOKENS,
    WINDOW_END_DATE,
    WINDOW_START_DATE,
    CohortMode,
    ReconciliationError,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.rollups import ClinicalRollupBundle, classify_procedure_category
from clinic_atlas.clinical.staging import StagingAudit
from clinic_atlas.contracts import (
    ClinicRegistry,
    NonEmptyStr,
    NonNegativeInt,
    Sha256Hex,
    SimulationManifest,
    StrictContractModel,
    WindowBounds,
    canonical_json_bytes,
    canonical_sha256,
)

_HOME_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+")
_LOCAL_URI_RE = re.compile(r"file:/{2,}", re.IGNORECASE)
_EXT_URL_RE = re.compile(r"https?://", re.IGNORECASE)


class EncounterClassBreakdown(StrictContractModel):
    """Per-ENCOUNTERCLASS 24-month breakdown proving zero WELLNESS/URGENTCARE leakage."""

    encounterclass: NonEmptyStr
    direct_c1_24m: NonNegativeInt
    downstream_empaneled_24m: NonNegativeInt
    unempaneled_non_c1_24m: NonNegativeInt
    total_24m: NonNegativeInt

    @model_validator(mode="after")
    def _validate_breakdown(self) -> EncounterClassBreakdown:
        expected = self.direct_c1_24m + self.downstream_empaneled_24m + self.unempaneled_non_c1_24m
        if self.total_24m != expected:
            raise ValueError(
                f"EncounterClassBreakdown '{self.encounterclass}' total_24m ({self.total_24m}) "
                f"must equal sum of partitions ({expected})."
            )
        if self.encounterclass in {"wellness", "urgentcare"} and (
            self.downstream_empaneled_24m != 0 or self.unempaneled_non_c1_24m != 0
        ):
            raise ValueError(
                f"Outpatient class '{self.encounterclass}' leaked outside C1: "
                f"downstream={self.downstream_empaneled_24m}, "
                f"unempaneled={self.unempaneled_non_c1_24m}."
            )
        return self


class ProcedureReconciliationAudit(StrictContractModel):
    """Exact procedure deduplication and screening vs. clinical intervention audit."""

    raw_24m_rows: NonNegativeInt
    collapsed_duplicate_rows: NonNegativeInt
    reconciled_24m_rows: NonNegativeInt
    routine_screening_or_counseling_24m: NonNegativeInt
    clinical_intervention_24m: NonNegativeInt

    @model_validator(mode="after")
    def _validate_audit(self) -> ProcedureReconciliationAudit:
        if self.reconciled_24m_rows + self.collapsed_duplicate_rows != self.raw_24m_rows:
            raise ValueError(
                f"Procedure audit mismatch: reconciled ({self.reconciled_24m_rows}) + "
                f"collapsed ({self.collapsed_duplicate_rows}) != raw ({self.raw_24m_rows})."
            )
        if (
            self.routine_screening_or_counseling_24m + self.clinical_intervention_24m
            != self.reconciled_24m_rows
        ):
            raise ValueError(
                f"Procedure split mismatch: routine ({self.routine_screening_or_counseling_24m}) "
                f"+ intervention ({self.clinical_intervention_24m}) != "
                f"reconciled ({self.reconciled_24m_rows})."
            )
        return self


class Tier1ClinicReconciliation(StrictContractModel):
    """Tier 1 per-clinic staging totals reconciled against M2 clinic rollups."""

    clinic_id: NonEmptyStr
    synthea_city: NonEmptyStr
    panel_size: NonNegativeInt
    direct_encounters_24m: NonNegativeInt
    direct_procedures_24m: NonNegativeInt
    direct_labs_24m: NonNegativeInt
    direct_imaging_24m: NonNegativeInt
    downstream_referrals_24m: NonNegativeInt
    downstream_procedures_24m: NonNegativeInt
    downstream_imaging_24m: NonNegativeInt
    rollup_sha256: Sha256Hex


class DomainConservationRow(StrictContractModel):
    """Countywide conservation equation across Direct C1, Downstream, and Unempaneled."""

    direct_c1_24m: NonNegativeInt
    downstream_empaneled_24m: NonNegativeInt
    unempaneled_non_c1_24m: NonNegativeInt
    staged_24m_grand_total: NonNegativeInt

    @model_validator(mode="after")
    def _validate_conservation(self) -> DomainConservationRow:
        expected = self.direct_c1_24m + self.downstream_empaneled_24m + self.unempaneled_non_c1_24m
        if self.staged_24m_grand_total != expected:
            raise ValueError(
                f"Conservation mismatch: direct + downstream + unempaneled ({expected}) "
                f"!= staged_24m_grand_total ({self.staged_24m_grand_total})."
            )
        return self


class Tier2CountywideConservation(StrictContractModel):
    """Tier 2 countywide 24-month conservation totals and staging audit."""

    total_staged_patients: NonNegativeInt
    empaneled_patients: NonNegativeInt
    unempaneled_patients: NonNegativeInt
    encounters_24m: DomainConservationRow
    procedures_24m_raw: DomainConservationRow
    procedures_24m_reconciled: DomainConservationRow
    procedure_audit_direct: ProcedureReconciliationAudit
    procedure_audit_total: ProcedureReconciliationAudit
    labs_24m: DomainConservationRow
    imaging_24m: DomainConservationRow
    null_encounter_audit_counts: dict[NonEmptyStr, NonNegativeInt]
    stripped_non_clinical_column_count: NonNegativeInt
    unexpected_csv_count: Literal[0] = 0

    @model_validator(mode="after")
    def _validate_patient_conservation(self) -> Tier2CountywideConservation:
        if self.empaneled_patients + self.unempaneled_patients != self.total_staged_patients:
            raise ValueError(
                f"Patient conservation mismatch: empaneled ({self.empaneled_patients}) + "
                f"unempaneled ({self.unempaneled_patients}) != "
                f"total ({self.total_staged_patients})."
            )
        if (
            self.procedure_audit_direct.raw_24m_rows != self.procedures_24m_raw.direct_c1_24m
            or self.procedure_audit_direct.reconciled_24m_rows
            != self.procedures_24m_reconciled.direct_c1_24m
        ):
            raise ValueError("procedure_audit_direct disagrees with direct_c1_24m totals.")
        if (
            self.procedure_audit_total.raw_24m_rows
            != self.procedures_24m_raw.staged_24m_grand_total
            or self.procedure_audit_total.reconciled_24m_rows
            != self.procedures_24m_reconciled.staged_24m_grand_total
        ):
            raise ValueError("procedure_audit_total disagrees with staged_24m_grand_total.")
        return self


class ReconciliationBaseline(StrictContractModel):
    """Authoritative M2 Two-Tier Reconciliation Baseline JSON artifact."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: CohortMode
    window_bounds: WindowBounds
    input_clinic_registry_sha256: Sha256Hex
    c2_manifest_sha256: Sha256Hex
    encounter_class_breakdown: tuple[EncounterClassBreakdown, ...]
    tier1_clinics: tuple[Tier1ClinicReconciliation, ...]
    tier2_countywide: Tier2CountywideConservation

    @model_validator(mode="after")
    def _validate_cross_tier(self) -> ReconciliationBaseline:
        classes = [item.encounterclass for item in self.encounter_class_breakdown]
        if len(set(classes)) != len(classes) or classes != sorted(classes):
            raise ValueError("encounter_class_breakdown must be unique and canonically sorted.")

        clinic_ids = [item.clinic_id for item in self.tier1_clinics]
        if len(set(clinic_ids)) != len(clinic_ids) or clinic_ids != sorted(clinic_ids):
            raise ValueError("tier1_clinics must be unique and sorted by clinic_id.")

        if sum(item.panel_size for item in self.tier1_clinics) != (
            self.tier2_countywide.empaneled_patients
        ):
            raise ValueError("Sum of Tier 1 panel_size must equal Tier 2 empaneled_patients.")

        if sum(item.direct_encounters_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.encounters_24m.direct_c1_24m
        ):
            raise ValueError("Tier 1 direct encounters sum disagrees with Tier 2 direct_c1_24m.")
        if sum(item.downstream_referrals_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.encounters_24m.downstream_empaneled_24m
        ):
            raise ValueError("Tier 1 downstream referrals sum disagrees with Tier 2.")
        if sum(item.direct_procedures_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.procedures_24m_reconciled.direct_c1_24m
        ):
            raise ValueError("Tier 1 direct procedures sum disagrees with Tier 2.")
        if sum(item.downstream_procedures_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.procedures_24m_reconciled.downstream_empaneled_24m
        ):
            raise ValueError("Tier 1 downstream procedures sum disagrees with Tier 2.")
        if sum(item.direct_labs_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.labs_24m.direct_c1_24m
        ):
            raise ValueError("Tier 1 direct labs sum disagrees with Tier 2.")
        if sum(item.direct_imaging_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.imaging_24m.direct_c1_24m
        ):
            raise ValueError("Tier 1 direct imaging sum disagrees with Tier 2.")
        if sum(item.downstream_imaging_24m for item in self.tier1_clinics) != (
            self.tier2_countywide.imaging_24m.downstream_empaneled_24m
        ):
            raise ValueError("Tier 1 downstream imaging sum disagrees with Tier 2.")
        return self


def _iter_dict_keys(obj: object) -> list[str]:
    keys: list[str] = []
    if isinstance(obj, Mapping):
        mapping = cast(Mapping[object, object], obj)
        for key, val in mapping.items():
            if isinstance(key, str):
                keys.append(key)
            keys.extend(_iter_dict_keys(val))
    elif isinstance(obj, list):
        items = cast(list[object], obj)
        for item in items:
            keys.extend(_iter_dict_keys(item))
    return keys


def assert_hygiene_clean_json(
    model: StrictContractModel,
    label: str,
    *,
    check_full_text_tokens: bool = True,
) -> None:
    """Fail closed if serialized JSON contains billing tokens, home paths, or URLs."""
    payload = model.model_dump(mode="json")
    for key in _iter_dict_keys(payload):
        lower_key = key.lower()
        for token in sorted(DISALLOWED_STAGED_COLUMN_TOKENS):
            if token in lower_key:
                raise ReconciliationError(
                    f"Serialized {label} field key '{key}' contains disallowed token '{token}'."
                )

    text = canonical_json_bytes(model).decode("utf-8")
    if check_full_text_tokens:
        lower = text.lower()
        for token in sorted(DISALLOWED_STAGED_COLUMN_TOKENS):
            if re.search(rf"\b{re.escape(token)}\b", lower):
                raise ReconciliationError(
                    f"Serialized {label} contains disallowed billing/financial token '{token}'."
                )
    if _HOME_PATH_RE.search(text):
        raise ReconciliationError(f"Serialized {label} contains a local user home path.")
    if _LOCAL_URI_RE.search(text):
        raise ReconciliationError(f"Serialized {label} contains a local file URI.")
    if _EXT_URL_RE.search(text):
        raise ReconciliationError(f"Serialized {label} contains an external URL.")


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeError(f"Expected integer scalar, got {value!r}.")
    return value


def _query_conservation_row(
    session: DuckDbSession,
    view_name: str,
) -> DomainConservationRow:
    row = session.fetchone(
        f"""
        SELECT
            CAST(COALESCE(SUM(CASE WHEN t.is_direct_c1 THEN 1 ELSE 0 END), 0) AS BIGINT),
            CAST(
                COALESCE(
                    SUM(CASE WHEN NOT t.is_direct_c1 AND h.patient IS NOT NULL THEN 1 ELSE 0 END),
                    0
                ) AS BIGINT
            ),
            CAST(
                COALESCE(
                    SUM(CASE WHEN NOT t.is_direct_c1 AND h.patient IS NULL THEN 1 ELSE 0 END),
                    0
                ) AS BIGINT
            ),
            CAST(COUNT(*) AS BIGINT)
        FROM {view_name} t
        LEFT JOIN v_patient_home_clinic_m2 h ON t.patient = h.patient
        """
    )
    if row is None:
        return DomainConservationRow(
            direct_c1_24m=0,
            downstream_empaneled_24m=0,
            unempaneled_non_c1_24m=0,
            staged_24m_grand_total=0,
        )
    return DomainConservationRow(
        direct_c1_24m=_as_int(row[0]),
        downstream_empaneled_24m=_as_int(row[1]),
        unempaneled_non_c1_24m=_as_int(row[2]),
        staged_24m_grand_total=_as_int(row[3]),
    )


def _assert_direct_clinic_staging_parity(
    session: DuckDbSession,
    rollup_bundle: ClinicalRollupBundle,
) -> None:
    """Independently cross-check direct clinic totals directly via encounters.organization."""
    direct_enc: dict[str, int] = {}
    for row in session.fetchall(
        """
        SELECT c.clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM encounters e
        INNER JOIN c1_clinics c ON e.organization = c.synthea_org_uuid
        WHERE e.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND e.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        GROUP BY c.clinic_id
        """
    ):
        direct_enc[str(row[0])] = _as_int(row[1])

    direct_procs: dict[str, int] = {}
    for row in session.fetchall(
        """
        WITH dedup AS (
            SELECT DISTINCT
                c.clinic_id,
                e.id AS encounter_id,
                p.start_ts,
                COALESCE(p.stop_ts, p.start_ts) AS stop_ts_norm,
                p.code,
                p.description
            FROM procedures p
            INNER JOIN encounters e ON p.encounter = e.id
            INNER JOIN c1_clinics c ON e.organization = c.synthea_org_uuid
            WHERE p.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND p.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        )
        SELECT clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM dedup
        GROUP BY clinic_id
        """
    ):
        direct_procs[str(row[0])] = _as_int(row[1])

    direct_labs: dict[str, int] = {}
    for row in session.fetchall(
        """
        SELECT c.clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM observations o
        INNER JOIN encounters e ON o.encounter = e.id
        INNER JOIN c1_clinics c ON e.organization = c.synthea_org_uuid
        WHERE LOWER(TRIM(COALESCE(o.category, ''))) = 'laboratory'
          AND o.obs_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND o.obs_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        GROUP BY c.clinic_id
        """
    ):
        direct_labs[str(row[0])] = _as_int(row[1])

    direct_img: dict[str, int] = {}
    for row in session.fetchall(
        """
        SELECT c.clinic_id, CAST(COUNT(*) AS BIGINT)
        FROM imaging_studies i
        INNER JOIN encounters e ON i.encounter = e.id
        INNER JOIN c1_clinics c ON e.organization = c.synthea_org_uuid
        WHERE i.study_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND i.study_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        GROUP BY c.clinic_id
        """
    ):
        direct_img[str(row[0])] = _as_int(row[1])

    for clinic_rollup in rollup_bundle.clinics:
        cid = clinic_rollup.payload.clinic_id
        kpis = clinic_rollup.payload.kpis
        if direct_enc.get(cid, 0) != kpis.direct_clinic_encounters_24m:
            raise ReconciliationError(
                f"Tier 1 encounter parity drift for {cid}: "
                f"staged={direct_enc.get(cid, 0)}, rollup={kpis.direct_clinic_encounters_24m}."
            )
        if direct_procs.get(cid, 0) != kpis.direct_clinic_procedures_24m:
            raise ReconciliationError(
                f"Tier 1 procedure parity drift for {cid}: "
                f"staged={direct_procs.get(cid, 0)}, rollup={kpis.direct_clinic_procedures_24m}."
            )
        if direct_labs.get(cid, 0) != kpis.direct_clinic_labs_24m:
            raise ReconciliationError(
                f"Tier 1 lab parity drift for {cid}: "
                f"staged={direct_labs.get(cid, 0)}, rollup={kpis.direct_clinic_labs_24m}."
            )
        if direct_img.get(cid, 0) != kpis.direct_clinic_imaging_24m:
            raise ReconciliationError(
                f"Tier 1 imaging parity drift for {cid}: "
                f"staged={direct_img.get(cid, 0)}, rollup={kpis.direct_clinic_imaging_24m}."
            )


def build_and_verify_reconciliation_baseline(
    session: DuckDbSession,
    registry: ClinicRegistry,
    c2_manifest: SimulationManifest,
    staging_audit: StagingAudit,
    rollup_bundle: ClinicalRollupBundle,
    *,
    require_non_empty_mini_panels: bool = True,
) -> ReconciliationBaseline:
    """Build and verify the Two-Tier Reconciliation Baseline and hygiene invariants."""
    _assert_direct_clinic_staging_parity(session, rollup_bundle)

    if registry.cohort_mode == "mini" and require_non_empty_mini_panels:
        zero_panel = [
            item.payload.clinic_id
            for item in rollup_bundle.clinics
            if item.payload.kpis.panel_size <= 0
        ]
        if zero_panel:
            raise ReconciliationError(
                f"Mini-cohort requires panel_size > 0 for all 15 clinics; empty: {zero_panel}"
            )

    enc_class_rows = session.fetchall(
        """
        SELECT
            e.encounterclass,
            CAST(COALESCE(SUM(CASE WHEN e.is_direct_c1 THEN 1 ELSE 0 END), 0) AS BIGINT),
            CAST(
                COALESCE(
                    SUM(CASE WHEN NOT e.is_direct_c1 AND h.patient IS NOT NULL THEN 1 ELSE 0 END),
                    0
                ) AS BIGINT
            ),
            CAST(
                COALESCE(
                    SUM(CASE WHEN NOT e.is_direct_c1 AND h.patient IS NULL THEN 1 ELSE 0 END),
                    0
                ) AS BIGINT
            ),
            CAST(COUNT(*) AS BIGINT)
        FROM v_encounters_24m e
        LEFT JOIN v_patient_home_clinic_m2 h ON e.patient = h.patient
        GROUP BY e.encounterclass
        ORDER BY e.encounterclass ASC
        """
    )
    encounter_class_breakdown = tuple(
        EncounterClassBreakdown(
            encounterclass=str(row[0]),
            direct_c1_24m=_as_int(row[1]),
            downstream_empaneled_24m=_as_int(row[2]),
            unempaneled_non_c1_24m=_as_int(row[3]),
            total_24m=_as_int(row[4]),
        )
        for row in enc_class_rows
    )

    total_staged_patients = session.fetch_int("SELECT COUNT(*) FROM patients")
    empaneled_patients = session.fetch_int("SELECT COUNT(*) FROM v_patient_home_clinic_m2")
    unempaneled_patients = total_staged_patients - empaneled_patients

    enc_conservation = _query_conservation_row(session, "v_encounters_24m")
    proc_raw_conservation = _query_conservation_row(session, "v_procedures_24m_raw")
    proc_rec_conservation = _query_conservation_row(session, "v_procedures_24m_reconciled")
    labs_conservation = _query_conservation_row(session, "v_labs_24m")
    img_conservation = _query_conservation_row(session, "v_imaging_24m")

    direct_routine = 0
    direct_intervention = 0
    total_routine = 0
    total_intervention = 0
    for row in session.fetchall(
        """
        SELECT is_direct_c1, description, CAST(COUNT(*) AS BIGINT)
        FROM v_procedures_24m_reconciled
        GROUP BY is_direct_c1, description
        """
    ):
        is_direct = bool(row[0])
        desc = str(row[1])
        cnt = _as_int(row[2])
        category = classify_procedure_category(desc)
        if category == "routine_screening_or_counseling":
            total_routine += cnt
            if is_direct:
                direct_routine += cnt
        else:
            total_intervention += cnt
            if is_direct:
                direct_intervention += cnt

    proc_audit_direct = ProcedureReconciliationAudit(
        raw_24m_rows=proc_raw_conservation.direct_c1_24m,
        collapsed_duplicate_rows=(
            proc_raw_conservation.direct_c1_24m - proc_rec_conservation.direct_c1_24m
        ),
        reconciled_24m_rows=proc_rec_conservation.direct_c1_24m,
        routine_screening_or_counseling_24m=direct_routine,
        clinical_intervention_24m=direct_intervention,
    )
    proc_audit_total = ProcedureReconciliationAudit(
        raw_24m_rows=proc_raw_conservation.staged_24m_grand_total,
        collapsed_duplicate_rows=(
            proc_raw_conservation.staged_24m_grand_total
            - proc_rec_conservation.staged_24m_grand_total
        ),
        reconciled_24m_rows=proc_rec_conservation.staged_24m_grand_total,
        routine_screening_or_counseling_24m=total_routine,
        clinical_intervention_24m=total_intervention,
    )

    tier1_clinics = tuple(
        Tier1ClinicReconciliation(
            clinic_id=item.payload.clinic_id,
            synthea_city=item.payload.synthea_city,
            panel_size=item.payload.kpis.panel_size,
            direct_encounters_24m=item.payload.kpis.direct_clinic_encounters_24m,
            direct_procedures_24m=item.payload.kpis.direct_clinic_procedures_24m,
            direct_labs_24m=item.payload.kpis.direct_clinic_labs_24m,
            direct_imaging_24m=item.payload.kpis.direct_clinic_imaging_24m,
            downstream_referrals_24m=item.payload.kpis.downstream_hospital_referrals_24m,
            downstream_procedures_24m=item.payload.kpis.downstream_hospital_procedures_24m,
            downstream_imaging_24m=item.payload.kpis.downstream_hospital_imaging_24m,
            rollup_sha256=item.rollup_sha256,
        )
        for item in rollup_bundle.clinics
    )

    baseline = ReconciliationBaseline(
        cohort_mode=registry.cohort_mode,
        window_bounds=WindowBounds(
            window_start_date=WINDOW_START_DATE,
            window_end_date=WINDOW_END_DATE,
        ),
        input_clinic_registry_sha256=canonical_sha256(registry),
        c2_manifest_sha256=canonical_sha256(c2_manifest),
        encounter_class_breakdown=encounter_class_breakdown,
        tier1_clinics=tier1_clinics,
        tier2_countywide=Tier2CountywideConservation(
            total_staged_patients=total_staged_patients,
            empaneled_patients=empaneled_patients,
            unempaneled_patients=unempaneled_patients,
            encounters_24m=enc_conservation,
            procedures_24m_raw=proc_raw_conservation,
            procedures_24m_reconciled=proc_rec_conservation,
            procedure_audit_direct=proc_audit_direct,
            procedure_audit_total=proc_audit_total,
            labs_24m=labs_conservation,
            imaging_24m=img_conservation,
            null_encounter_audit_counts=dict(
                sorted(staging_audit.null_encounter_audit_counts.items())
            ),
            stripped_non_clinical_column_count=staging_audit.stripped_non_clinical_column_count,
            unexpected_csv_count=0,
        ),
    )

    assert_hygiene_clean_json(c2_manifest, "SimulationManifest", check_full_text_tokens=True)
    assert_hygiene_clean_json(rollup_bundle, "ClinicalRollupBundle", check_full_text_tokens=False)
    assert_hygiene_clean_json(baseline, "ReconciliationBaseline", check_full_text_tokens=True)
    return baseline
