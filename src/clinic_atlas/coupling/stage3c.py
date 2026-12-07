"""Stage 3C: Post-coupling DuckDB re-aggregation, C4/C5 assembly & zero-delta manifest."""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from shapely.geometry import Point

from clinic_atlas.clinical.config import (
    TOP_LABS_LIMIT,
    TOP_PROCEDURES_LIMIT,
    WINDOW_END_DATE,
    WINDOW_START_DATE,
    CohortMode,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.reconciliation import ReconciliationBaseline, assert_hygiene_clean_json
from clinic_atlas.contracts import (
    MAX_C4_BYTES,
    MAX_C5_SHARD_BYTES,
    MAX_C6A_BYTES,
    MAX_C6B_SHARD_BYTES,
    MAX_PMTILES_BYTES,
    MAX_STATIC_RELEASE_BYTES,
    REFERENCE_CUTOFF_DATE,
    RUN_SEED_MASTER,
    AgeBand,
    ClinicDashboardShard,
    ClinicMetadata,
    ClinicRegistry,
    ClinicRouteShard,
    ClinicSummaryFeature,
    ClinicSummaryGeoJSON,
    ClinicSummaryProperties,
    GeoJSONPoint,
    HeadlineKPIs,
    ImagingModalityCount,
    LoincLabCount,
    MonthlyUtilizationPoint,
    NearestPeerSummary,
    NonEmptyStr,
    NonNegativeInt,
    PanelDemographics,
    PeerMatrixPack,
    PercentageFloat,
    PositiveInt,
    ScratchRelPath,
    SexDistribution,
    Sha256Hex,
    SnomedProcedureCount,
    SpatialCouplingTable,
    StrictContractModel,
    StrictIsoDate,
    ThreadPoolOne,
    WindowBounds,
    assert_c4_byte_ceiling,
    assert_c5_byte_ceiling,
    canonical_json_bytes,
    canonical_sha256,
    canonical_sort_c4_features,
    validate_route_shard_against_dashboard,
)
from clinic_atlas.coupling.config import (
    ISOCHRONE_SIMPLIFY_TOLERANCES,
    CouplingIsochroneError,
    CouplingPaths,
    CouplingReconciliationError,
)
from clinic_atlas.coupling.stage3a import Stage3AResult, Stage3ATelemetry
from clinic_atlas.coupling.stage3b import (
    C6aTelemetry,
    C6bTelemetry,
    RawClinicIsochrones,
    build_patient_points_array,
    build_quantized_isochrone_collection,
)

_TWENTY_FOUR_MONTHS: tuple[str, ...] = tuple(
    f"{2024 + (offset // 12):04d}-{(offset % 12) + 1:02d}" for offset in range(24)
)


def assert_coupling_hygiene_clean(
    model: StrictContractModel,
    label: str,
    *,
    check_full_text_tokens: bool = True,
) -> None:
    """Enforce zero billing tokens, home paths, file:// URIs, and external URLs."""
    try:
        assert_hygiene_clean_json(model, label, check_full_text_tokens=check_full_text_tokens)
    except ValueError as exc:
        raise CouplingReconciliationError(str(exc)) from exc


class Tier1PostCouplingClinicRow(StrictContractModel):
    """Per-clinic post-coupling reconciliation row across DuckDB, C4, and C5."""

    clinic_id: NonEmptyStr
    panel_size: PositiveInt
    direct_encounters_24m: NonNegativeInt
    direct_procedures_24m: NonNegativeInt
    direct_labs_24m: NonNegativeInt
    direct_imaging_24m: NonNegativeInt
    downstream_referrals_24m: NonNegativeInt
    downstream_procedures_24m: NonNegativeInt
    downstream_labs_24m: NonNegativeInt
    downstream_imaging_24m: NonNegativeInt
    median_drive_seconds: PositiveInt
    catchment_20m_patients: NonNegativeInt
    reassigned_from_straight_line_pct: PercentageFloat


class DomainZeroDeltaCheck(StrictContractModel):
    """Countywide conservation invariant proving 0 delta vs M2 staged grand totals."""

    m2_staged_grand_total: NonNegativeInt
    post_coupling_direct_24m: NonNegativeInt
    post_coupling_downstream_24m: NonNegativeInt
    post_coupling_total_24m: NonNegativeInt
    c4_sum_24m: NonNegativeInt
    c5_direct_sum_24m: NonNegativeInt
    c5_downstream_sum_24m: NonNegativeInt
    delta: Literal[0] = 0

    @model_validator(mode="after")
    def _validate_zero_delta(self) -> DomainZeroDeltaCheck:
        if self.post_coupling_direct_24m + self.post_coupling_downstream_24m != (
            self.post_coupling_total_24m
        ):
            raise ValueError("post_coupling_direct + downstream != post_coupling_total.")
        if self.post_coupling_total_24m != self.m2_staged_grand_total:
            raise ValueError(
                f"Post-coupling total ({self.post_coupling_total_24m}) != "
                f"M2 staged grand total ({self.m2_staged_grand_total})."
            )
        return self


class CouplingReconciliationReport(StrictContractModel):
    """Authoritative M3 Two-Tier Zero-Delta Reconciliation Report."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: CohortMode
    window_bounds: WindowBounds
    input_c1_sha256: Sha256Hex
    input_c2_sha256: Sha256Hex
    c3_sha256: Sha256Hex
    stage3a_telemetry: Stage3ATelemetry
    c6a_telemetry: C6aTelemetry
    c6b_border_rerouted_pair_count: NonNegativeInt
    panel_min: PositiveInt
    panel_median: PositiveInt
    panel_max: PositiveInt
    empty_panel_count: Literal[0] = 0
    tier1_clinics: tuple[Tier1PostCouplingClinicRow, ...]
    tier2_patients_coupled: PositiveInt
    tier2_encounters: DomainZeroDeltaCheck
    tier2_procedures: DomainZeroDeltaCheck
    tier2_labs: DomainZeroDeltaCheck
    tier2_imaging: DomainZeroDeltaCheck

    @model_validator(mode="after")
    def _validate_report(self) -> CouplingReconciliationReport:
        ids = [row.clinic_id for row in self.tier1_clinics]
        if len(set(ids)) != len(ids) or ids != sorted(ids):
            raise ValueError("tier1_clinics must be unique and sorted by clinic_id.")
        if sum(row.panel_size for row in self.tier1_clinics) != self.tier2_patients_coupled:
            raise ValueError("Sum of tier1 panel_size != tier2_patients_coupled.")
        return self


class ArtifactDigestEntry(StrictContractModel):
    """Relative path, SI byte size, and SHA-256 digest of a built M3 artifact."""

    relpath: ScratchRelPath
    bytes: PositiveInt
    sha256: Sha256Hex


class CouplingBuildManifest(StrictContractModel):
    """Cryptographic M3 build manifest sealing C3, C4, all C5, C6a, all C6b, & .pmtiles."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: CohortMode
    reference_cutoff_date: StrictIsoDate
    run_seed_master: NonNegativeInt
    thread_pool_size: ThreadPoolOne
    valhalla_version: NonEmptyStr
    input_c1_sha256: Sha256Hex
    input_c2_sha256: Sha256Hex
    input_pmtiles_sha256: Sha256Hex
    pmtiles_bytes: PositiveInt
    c3_artifact: ArtifactDigestEntry
    c4_artifact: ArtifactDigestEntry
    c6a_artifact: ArtifactDigestEntry
    reconciliation_artifact: ArtifactDigestEntry
    c5_shards: tuple[ArtifactDigestEntry, ...]
    c6b_shards: tuple[ArtifactDigestEntry, ...]
    max_c5_shard_bytes: PositiveInt
    max_c6b_shard_bytes: PositiveInt
    total_static_release_bytes: PositiveInt

    @model_validator(mode="after")
    def _validate_ceilings_and_sorting(self) -> CouplingBuildManifest:
        if self.reference_cutoff_date.isoformat() != REFERENCE_CUTOFF_DATE:
            raise ValueError("reference_cutoff_date mismatch in CouplingBuildManifest.")
        if self.run_seed_master != RUN_SEED_MASTER:
            raise ValueError("run_seed_master mismatch in CouplingBuildManifest.")
        if self.pmtiles_bytes >= MAX_PMTILES_BYTES:
            raise ValueError(f"pmtiles_bytes {self.pmtiles_bytes} >= {MAX_PMTILES_BYTES}.")
        if self.c4_artifact.bytes >= MAX_C4_BYTES:
            raise ValueError(f"C4 bytes {self.c4_artifact.bytes} >= {MAX_C4_BYTES}.")
        if self.c6a_artifact.bytes >= MAX_C6A_BYTES:
            raise ValueError(f"C6a bytes {self.c6a_artifact.bytes} >= {MAX_C6A_BYTES}.")

        c5_paths = [item.relpath for item in self.c5_shards]
        if len(set(c5_paths)) != len(c5_paths) or c5_paths != sorted(c5_paths):
            raise ValueError("c5_shards must be unique and sorted by relpath.")
        c6b_paths = [item.relpath for item in self.c6b_shards]
        if len(set(c6b_paths)) != len(c6b_paths) or c6b_paths != sorted(c6b_paths):
            raise ValueError("c6b_shards must be unique and sorted by relpath.")

        if self.max_c5_shard_bytes >= MAX_C5_SHARD_BYTES:
            raise ValueError(
                f"max_c5_shard_bytes {self.max_c5_shard_bytes} >= {MAX_C5_SHARD_BYTES}."
            )
        if self.max_c6b_shard_bytes >= MAX_C6B_SHARD_BYTES:
            raise ValueError(
                f"max_c6b_shard_bytes {self.max_c6b_shard_bytes} >= {MAX_C6B_SHARD_BYTES}."
            )

        expected_static_bytes = (
            self.pmtiles_bytes
            + self.c4_artifact.bytes
            + self.c6a_artifact.bytes
            + sum(item.bytes for item in self.c5_shards)
            + sum(item.bytes for item in self.c6b_shards)
        )
        if self.total_static_release_bytes != expected_static_bytes:
            raise ValueError(
                f"total_static_release_bytes ({self.total_static_release_bytes}) != "
                f"expected sum ({expected_static_bytes})."
            )
        if self.total_static_release_bytes >= MAX_STATIC_RELEASE_BYTES:
            raise ValueError(
                f"total_static_release_bytes {self.total_static_release_bytes} >= "
                f"{MAX_STATIC_RELEASE_BYTES}."
            )
        return self


@dataclass(frozen=True, slots=True)
class Stage3CResult:
    """In-memory and written outputs from Stage 3C post-coupling assembly."""

    c4_geojson: ClinicSummaryGeoJSON
    c5_shards: dict[str, ClinicDashboardShard]
    reconciliation: CouplingReconciliationReport
    build_manifest: CouplingBuildManifest


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CouplingReconciliationError(f"Expected integer scalar from DuckDB, got {value!r}.")
    return value


def _sql_literal(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _remove_db_files(db_path: Path) -> None:
    for candidate in (db_path, Path(f"{db_path}.wal")):
        if candidate.exists():
            candidate.unlink()


def _stage_coupling_duckdb(
    session: DuckDbSession,
    clinical_db_path: Path,
    coupling_table: SpatialCouplingTable,
) -> None:
    session.execute(f"ATTACH {_sql_literal(clinical_db_path)} AS m2 (READ_ONLY)")
    session.execute(
        """
        CREATE TABLE c3_spatial_coupling (
            patient_id VARCHAR PRIMARY KEY,
            raw_home_lat DOUBLE NOT NULL,
            raw_home_lon DOUBLE NOT NULL,
            snapped_home_lat DOUBLE NOT NULL,
            snapped_home_lon DOUBLE NOT NULL,
            assigned_clinic_id VARCHAR NOT NULL,
            drive_seconds INTEGER NOT NULL,
            drive_tenths_mile INTEGER NOT NULL,
            catchment_band VARCHAR NOT NULL,
            reassigned_from_straight_line BOOLEAN NOT NULL,
            tie_band_allocated BOOLEAN NOT NULL
        )
        """
    )
    session.executemany(
        """
        INSERT INTO c3_spatial_coupling (
            patient_id,
            raw_home_lat,
            raw_home_lon,
            snapped_home_lat,
            snapped_home_lon,
            assigned_clinic_id,
            drive_seconds,
            drive_tenths_mile,
            catchment_band,
            reassigned_from_straight_line,
            tie_band_allocated
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row.patient_id,
                row.raw_home_lat,
                row.raw_home_lon,
                row.snapped_home_lat,
                row.snapped_home_lon,
                row.assigned_clinic_id,
                row.drive_seconds,
                row.drive_tenths_mile,
                row.catchment_band.value,
                row.reassigned_from_straight_line,
                row.tie_band_allocated,
            )
            for row in coupling_table.rows
        ],
    )

    # Verify 100% alive-patient 1-to-1 coverage between m2.patients and C3.
    deceased_cnt = session.fetch_int(
        "SELECT CAST(COUNT(*) AS BIGINT) FROM m2.patients WHERE deathdate IS NOT NULL"
    )
    if deceased_cnt != 0:
        raise CouplingReconciliationError(
            f"M2 patients table contains {deceased_cnt} non-alive rows."
        )
    missing_in_c3 = session.fetch_int(
        """
        SELECT CAST(COUNT(*) AS BIGINT)
        FROM m2.patients p
        LEFT JOIN c3_spatial_coupling c3 ON p.id = c3.patient_id
        WHERE c3.patient_id IS NULL
        """
    )
    extra_in_c3 = session.fetch_int(
        """
        SELECT CAST(COUNT(*) AS BIGINT)
        FROM c3_spatial_coupling c3
        LEFT JOIN m2.patients p ON c3.patient_id = p.id
        WHERE p.id IS NULL
        """
    )
    if missing_in_c3 != 0 or extra_in_c3 != 0:
        raise CouplingReconciliationError(
            f"C3 patient set mismatch vs m2.patients: missing={missing_in_c3}, extra={extra_in_c3}."
        )

    view_statements = (
        """
        CREATE OR REPLACE VIEW v_encounters_all_coupled AS
        SELECT
            e.id AS encounter_id,
            e.start_ts,
            e.patient,
            e.organization,
            LOWER(TRIM(e.encounterclass)) AS encounterclass,
            (c.clinic_id IS NOT NULL) AS is_direct_c1,
            c3.assigned_clinic_id AS coupled_clinic_id
        FROM m2.encounters e
        LEFT JOIN m2.c1_clinics c ON e.organization = c.synthea_org_uuid
        INNER JOIN c3_spatial_coupling c3 ON e.patient = c3.patient_id
        """,
        """
        CREATE OR REPLACE VIEW v_encounters_24m_coupled AS
        SELECT
            encounter_id,
            start_ts,
            strftime(timezone('UTC', start_ts), '%Y-%m') AS year_month,
            patient,
            encounterclass,
            is_direct_c1,
            coupled_clinic_id
        FROM v_encounters_all_coupled
        WHERE start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
        """
        CREATE OR REPLACE VIEW v_procedures_24m_raw_coupled AS
        SELECT
            e.encounter_id,
            p.start_ts,
            COALESCE(p.stop_ts, p.start_ts) AS stop_ts_norm,
            strftime(timezone('UTC', p.start_ts), '%Y-%m') AS year_month,
            p.patient,
            p.code,
            p.description,
            e.is_direct_c1,
            e.coupled_clinic_id
        FROM m2.procedures p
        INNER JOIN v_encounters_all_coupled e ON p.encounter = e.encounter_id
        WHERE p.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND p.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
        """
        CREATE OR REPLACE VIEW v_procedures_24m_reconciled_coupled AS
        WITH ranked AS (
            SELECT
                encounter_id,
                start_ts,
                stop_ts_norm,
                year_month,
                patient,
                code,
                description,
                is_direct_c1,
                coupled_clinic_id,
                ROW_NUMBER() OVER (
                    PARTITION BY encounter_id, start_ts, stop_ts_norm, code, description
                    ORDER BY start_ts ASC
                ) AS rn
            FROM v_procedures_24m_raw_coupled
        )
        SELECT
            encounter_id,
            start_ts,
            year_month,
            patient,
            code,
            description,
            is_direct_c1,
            coupled_clinic_id
        FROM ranked
        WHERE rn = 1
        """,
        """
        CREATE OR REPLACE VIEW v_labs_24m_coupled AS
        SELECT
            e.encounter_id,
            o.obs_ts,
            strftime(timezone('UTC', o.obs_ts), '%Y-%m') AS year_month,
            o.patient,
            o.code,
            o.description,
            e.is_direct_c1,
            e.coupled_clinic_id
        FROM m2.observations o
        INNER JOIN v_encounters_all_coupled e ON o.encounter = e.encounter_id
        WHERE LOWER(TRIM(COALESCE(o.category, ''))) = 'laboratory'
          AND o.obs_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND o.obs_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
        """
        CREATE OR REPLACE VIEW v_imaging_24m_coupled AS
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
            e.is_direct_c1,
            e.coupled_clinic_id
        FROM m2.imaging_studies i
        INNER JOIN v_encounters_all_coupled e ON i.encounter = e.encounter_id
        WHERE i.study_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND i.study_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """,
    )
    for stmt in view_statements:
        session.execute(stmt)


def _query_m2_grand_totals(session: DuckDbSession) -> dict[str, int]:
    """Query M2 staged 24m grand totals directly from read-only attached M2 DuckDB."""
    enc_total = session.fetch_int(
        """
        SELECT CAST(COUNT(*) AS BIGINT)
        FROM m2.encounters
        WHERE start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """
    )
    proc_total = session.fetch_int(
        """
        WITH dedup AS (
            SELECT DISTINCT
                p.encounter,
                p.start_ts,
                COALESCE(p.stop_ts, p.start_ts) AS stop_ts_norm,
                p.code,
                p.description
            FROM m2.procedures p
            INNER JOIN m2.encounters e ON p.encounter = e.id
            WHERE p.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND p.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        )
        SELECT CAST(COUNT(*) AS BIGINT) FROM dedup
        """
    )
    lab_total = session.fetch_int(
        """
        SELECT CAST(COUNT(*) AS BIGINT)
        FROM m2.observations o
        INNER JOIN m2.encounters e ON o.encounter = e.id
        WHERE LOWER(TRIM(COALESCE(o.category, ''))) = 'laboratory'
          AND o.obs_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND o.obs_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """
    )
    img_total = session.fetch_int(
        """
        SELECT CAST(COUNT(*) AS BIGINT)
        FROM m2.imaging_studies i
        INNER JOIN m2.encounters e ON i.encounter = e.id
        WHERE i.study_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
          AND i.study_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
        """
    )
    patients_total = session.fetch_int("SELECT CAST(COUNT(*) AS BIGINT) FROM m2.patients")
    return {
        "patients": patients_total,
        "encounters": enc_total,
        "procedures": proc_total,
        "labs": lab_total,
        "imaging": img_total,
    }


def _write_compact_bytes(payload: bytes, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _write_pretty_model(model: StrictContractModel, path: Path) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(model.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False)
    encoded = (text + "\n").encode("utf-8")
    path.write_bytes(encoded)
    return len(encoded), hashlib.sha256(encoded).hexdigest()


def run_stage3c(
    *,
    paths: CouplingPaths,
    cohort: CohortMode,
    registry: ClinicRegistry,
    c1_sha256: str,
    c2_sha256: str,
    pmtiles_sha256: str,
    pmtiles_bytes: int,
    valhalla_version: str,
    stage3a_result: Stage3AResult,
    c6a_matrix: PeerMatrixPack,
    c6a_telemetry: C6aTelemetry,
    c6b_shards: Mapping[str, ClinicRouteShard],
    c6b_telemetry: C6bTelemetry,
    nearest_peers_by_clinic: Mapping[str, tuple[NearestPeerSummary, ...]],
    raw_isochrones_by_clinic: Mapping[str, RawClinicIsochrones],
    m2_reconciliation: ReconciliationBaseline | None = None,
) -> Stage3CResult:
    """Execute Stage 3C post-coupling DuckDB re-aggregation, C4/C5 assembly, and manifest."""
    coupling_table = stage3a_result.coupling_table
    clinical_db_path = paths.clinical_duckdb_path(cohort)
    coupling_db_path = paths.coupling_duckdb_path(cohort)
    _remove_db_files(coupling_db_path)

    with DuckDbSession(coupling_db_path) as session:
        _stage_coupling_duckdb(session, clinical_db_path, coupling_table)
        m2_totals = _query_m2_grand_totals(session)
        if m2_reconciliation is not None:
            t2 = m2_reconciliation.tier2_countywide
            if (
                t2.total_staged_patients != m2_totals["patients"]
                or t2.encounters_24m.staged_24m_grand_total != m2_totals["encounters"]
                or t2.procedures_24m_reconciled.staged_24m_grand_total != m2_totals["procedures"]
                or t2.labs_24m.staged_24m_grand_total != m2_totals["labs"]
                or t2.imaging_24m.staged_24m_grand_total != m2_totals["imaging"]
            ):
                raise CouplingReconciliationError(
                    "Attached M2 clinical_staging.duckdb disagrees with M2 ReconciliationBaseline."
                )

        # 1. Panel demographics using exact 2026-01-01 birthday arithmetic.
        panel_sizes: dict[str, int] = defaultdict(int)
        age_counts: dict[str, dict[AgeBand, int]] = {
            c.clinic_id: {band: 0 for band in AgeBand} for c in registry.clinics
        }
        sex_counts: dict[str, dict[str, int]] = {
            c.clinic_id: {"F": 0, "M": 0, "O": 0} for c in registry.clinics
        }
        for row in session.fetchall(
            """
            WITH patient_ages AS (
                SELECT
                    c3.assigned_clinic_id AS clinic_id,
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
                FROM c3_spatial_coupling c3
                INNER JOIN m2.patients p ON c3.patient_id = p.id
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
        ):
            cid = str(row[0])
            band = AgeBand(str(row[1]))
            sex_bucket = str(row[2])
            cnt = _as_int(row[3])
            panel_sizes[cid] += cnt
            age_counts[cid][band] += cnt
            sex_counts[cid][sex_bucket] += cnt

        # 2. Monthly direct + downstream encounter counts and domain rollups.
        direct_enc_monthly: dict[tuple[str, str], int] = defaultdict(int)
        direct_proc_monthly: dict[tuple[str, str], int] = defaultdict(int)
        direct_lab_monthly: dict[tuple[str, str], int] = defaultdict(int)
        direct_img_monthly: dict[tuple[str, str], int] = defaultdict(int)
        downstream_ref_monthly: dict[tuple[str, str], int] = defaultdict(int)

        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
            FROM v_encounters_24m_coupled
            WHERE is_direct_c1 = TRUE
            GROUP BY coupled_clinic_id, year_month
            """
        ):
            direct_enc_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
            FROM v_procedures_24m_reconciled_coupled
            WHERE is_direct_c1 = TRUE
            GROUP BY coupled_clinic_id, year_month
            """
        ):
            direct_proc_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
            FROM v_labs_24m_coupled
            WHERE is_direct_c1 = TRUE
            GROUP BY coupled_clinic_id, year_month
            """
        ):
            direct_lab_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
            FROM v_imaging_24m_coupled
            WHERE is_direct_c1 = TRUE
            GROUP BY coupled_clinic_id, year_month
            """
        ):
            direct_img_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, year_month, CAST(COUNT(*) AS BIGINT)
            FROM v_encounters_24m_coupled
            WHERE is_direct_c1 = FALSE
            GROUP BY coupled_clinic_id, year_month
            """
        ):
            downstream_ref_monthly[(str(row[0]), str(row[1]))] = _as_int(row[2])

        downstream_proc_totals: dict[str, int] = defaultdict(int)
        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, CAST(COUNT(*) AS BIGINT)
            FROM v_procedures_24m_reconciled_coupled
            WHERE is_direct_c1 = FALSE
            GROUP BY coupled_clinic_id
            """
        ):
            downstream_proc_totals[str(row[0])] = _as_int(row[1])

        downstream_lab_totals: dict[str, int] = defaultdict(int)
        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, CAST(COUNT(*) AS BIGINT)
            FROM v_labs_24m_coupled
            WHERE is_direct_c1 = FALSE
            GROUP BY coupled_clinic_id
            """
        ):
            downstream_lab_totals[str(row[0])] = _as_int(row[1])

        downstream_img_totals: dict[str, int] = defaultdict(int)
        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, CAST(COUNT(*) AS BIGINT)
            FROM v_imaging_24m_coupled
            WHERE is_direct_c1 = FALSE
            GROUP BY coupled_clinic_id
            """
        ):
            downstream_img_totals[str(row[0])] = _as_int(row[1])

        # 3. Direct top-25 SNOMED procedures & LOINC labs, plus imaging by (modality, body_site).
        top_procs_by_clinic: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
        for row in session.fetchall(
            """
            SELECT
                coupled_clinic_id,
                code,
                MIN(description) AS description,
                CAST(COUNT(*) AS BIGINT) AS cnt
            FROM v_procedures_24m_reconciled_coupled
            WHERE is_direct_c1 = TRUE
            GROUP BY coupled_clinic_id, code
            ORDER BY coupled_clinic_id ASC, cnt DESC, code ASC
            """
        ):
            top_procs_by_clinic[str(row[0])].append((str(row[1]), str(row[2]), _as_int(row[3])))

        top_labs_by_clinic: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
        for row in session.fetchall(
            """
            SELECT
                coupled_clinic_id,
                code,
                MIN(description) AS description,
                CAST(COUNT(*) AS BIGINT) AS cnt
            FROM v_labs_24m_coupled
            WHERE is_direct_c1 = TRUE
            GROUP BY coupled_clinic_id, code
            ORDER BY coupled_clinic_id ASC, cnt DESC, code ASC
            """
        ):
            top_labs_by_clinic[str(row[0])].append((str(row[1]), str(row[2]), _as_int(row[3])))

        imaging_by_clinic: dict[str, dict[tuple[str, str], list[int]]] = defaultdict(
            lambda: defaultdict(lambda: [0, 0])
        )
        for row in session.fetchall(
            """
            SELECT coupled_clinic_id, modality, body_site, is_direct_c1, CAST(COUNT(*) AS BIGINT)
            FROM v_imaging_24m_coupled
            GROUP BY coupled_clinic_id, modality, body_site, is_direct_c1
            """
        ):
            idx = 0 if bool(row[3]) else 1
            imaging_by_clinic[str(row[0])][(str(row[1]), str(row[2]))][idx] += _as_int(row[4])

    # Precompute per-clinic drive-time medians & straight-line reassignment % from C3.
    drive_secs_by_clinic: dict[str, list[int]] = defaultdict(list)
    reassigned_by_clinic: dict[str, int] = defaultdict(int)
    all_patient_points: list[Point] = []
    patient_coords: list[tuple[float, float]] = []
    for row in coupling_table.rows:
        drive_secs_by_clinic[row.assigned_clinic_id].append(row.drive_seconds)
        if row.reassigned_from_straight_line:
            reassigned_by_clinic[row.assigned_clinic_id] += 1
        all_patient_points.append(Point(row.snapped_home_lon, row.snapped_home_lat))
        patient_coords.append((row.snapped_home_lon, row.snapped_home_lat))
    patient_points_array = build_patient_points_array(patient_coords)

    window_bounds = WindowBounds(
        window_start_date=WINDOW_START_DATE,
        window_end_date=WINDOW_END_DATE,
    )

    c5_shards: dict[str, ClinicDashboardShard] = {}
    c5_bytes_map: dict[str, bytes] = {}
    c4_features: list[ClinicSummaryFeature] = []
    tier1_rows: list[Tier1PostCouplingClinicRow] = []

    for clinic in registry.clinics:
        cid = clinic.clinic_id
        panel_size = panel_sizes[cid]
        if panel_size <= 0:
            raise CouplingReconciliationError(f"Clinic '{cid}' ended Stage 3C with panel_size=0.")
        drive_list = drive_secs_by_clinic[cid]
        if len(drive_list) != panel_size:
            raise CouplingReconciliationError(
                f"Drive list len ({len(drive_list)}) != panel_size ({panel_size}) for '{cid}'."
            )
        median_drive = max(1, round(statistics.median(drive_list)))
        reassigned_pct = round(100.0 * reassigned_by_clinic[cid] / panel_size, 2)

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
        downstream_proc_24m = downstream_proc_totals[cid]
        downstream_lab_24m = downstream_lab_totals[cid]
        downstream_img_24m = downstream_img_totals[cid]

        top_procs = tuple(
            SnomedProcedureCount(snomed_code=code, description=desc, count_24m=cnt)
            for code, desc, cnt in top_procs_by_clinic[cid][:TOP_PROCEDURES_LIMIT]
        )
        top_labs = tuple(
            LoincLabCount(loinc_code=code, description=desc, count_24m=cnt)
            for code, desc, cnt in top_labs_by_clinic[cid][:TOP_LABS_LIMIT]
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

        demographics = PanelDemographics(
            age_bands=age_counts[cid],
            sex_distribution=SexDistribution(
                female=sex_counts[cid]["F"],
                male=sex_counts[cid]["M"],
                other_or_unknown=sex_counts[cid]["O"],
            ),
        )
        metadata = ClinicMetadata(
            clinic_id=cid,
            facility_name=clinic.facility_name,
            address=clinic.address,
            city=clinic.city,
            synthea_city=clinic.synthea_city,
            zip_code=clinic.zip_code,
            facility_type=clinic.facility_type,
            snapped_lat=clinic.snapped_lat,
            snapped_lon=clinic.snapped_lon,
        )
        nearest_peers = nearest_peers_by_clinic[cid]
        raw_iso = raw_isochrones_by_clinic[cid]

        chosen_c5: ClinicDashboardShard | None = None
        chosen_c5_raw: bytes = b""
        for tol in ISOCHRONE_SIMPLIFY_TOLERANCES:
            iso_fc = build_quantized_isochrone_collection(
                raw_iso,
                all_patient_points,
                simplify_tolerance=tol,
                patient_points_array=patient_points_array,
            )
            catchment_20m = iso_fc.features[1].properties.patient_count
            candidate_c5 = ClinicDashboardShard(
                cohort_mode=cohort,
                clinic_metadata=metadata,
                window_bounds=window_bounds,
                headline_kpis=HeadlineKPIs(
                    panel_size=panel_size,
                    direct_clinic_encounters_24m=direct_enc_24m,
                    direct_clinic_procedures_24m=direct_proc_24m,
                    direct_clinic_labs_24m=direct_lab_24m,
                    direct_clinic_imaging_24m=direct_img_24m,
                    downstream_hospital_referrals_24m=downstream_ref_24m,
                    downstream_hospital_procedures_24m=downstream_proc_24m,
                    downstream_hospital_imaging_24m=downstream_img_24m,
                    median_drive_seconds=median_drive,
                    catchment_20m_patients=catchment_20m,
                    reassigned_from_straight_line_pct=reassigned_pct,
                ),
                top_procedures_by_snomed=top_procs,
                top_labs_by_loinc=top_labs,
                imaging_by_modality=tuple(img_items),
                monthly_utilization_24m=monthly_points,
                panel_demographics=demographics,
                isochrone_10_20_30_geojson=iso_fc,
                nearest_15_peers=nearest_peers,
            )
            raw_bytes = canonical_json_bytes(candidate_c5)
            if len(raw_bytes) < MAX_C5_SHARD_BYTES:
                chosen_c5 = candidate_c5
                chosen_c5_raw = raw_bytes
                break

        if chosen_c5 is None:
            raise CouplingIsochroneError(
                f"C5 shard for clinic '{cid}' exceeds {MAX_C5_SHARD_BYTES} bytes across all "
                "isochrone simplification tolerances."
            )

        assert_c5_byte_ceiling(chosen_c5_raw, cid)
        validate_route_shard_against_dashboard(c6b_shards[cid], chosen_c5)
        c5_shards[cid] = chosen_c5
        c5_bytes_map[cid] = chosen_c5_raw

        c4_features.append(
            ClinicSummaryFeature(
                geometry=GeoJSONPoint(coordinates=(clinic.snapped_lon, clinic.snapped_lat)),
                properties=ClinicSummaryProperties(
                    clinic_id=cid,
                    snapped_lon=clinic.snapped_lon,
                    snapped_lat=clinic.snapped_lat,
                    facility_name=clinic.facility_name,
                    city=clinic.city,
                    panel_size=panel_size,
                    proc_count_24m=direct_proc_24m,
                    lab_count_24m=direct_lab_24m,
                    img_count_24m=direct_img_24m + downstream_img_24m,
                    median_drive_seconds=median_drive,
                    catchment_20m_patients=chosen_c5.headline_kpis.catchment_20m_patients,
                ),
            )
        )
        tier1_rows.append(
            Tier1PostCouplingClinicRow(
                clinic_id=cid,
                panel_size=panel_size,
                direct_encounters_24m=direct_enc_24m,
                direct_procedures_24m=direct_proc_24m,
                direct_labs_24m=direct_lab_24m,
                direct_imaging_24m=direct_img_24m,
                downstream_referrals_24m=downstream_ref_24m,
                downstream_procedures_24m=downstream_proc_24m,
                downstream_labs_24m=downstream_lab_24m,
                downstream_imaging_24m=downstream_img_24m,
                median_drive_seconds=median_drive,
                catchment_20m_patients=chosen_c5.headline_kpis.catchment_20m_patients,
                reassigned_from_straight_line_pct=reassigned_pct,
            )
        )

    c4_geojson = ClinicSummaryGeoJSON(features=canonical_sort_c4_features(c4_features))
    c4_bytes = canonical_json_bytes(c4_geojson)
    assert_c4_byte_ceiling(c4_bytes)

    # Two-Tier Zero-Delta Reconciliation checks.
    c4_panel_sum = sum(f.properties.panel_size for f in c4_geojson.features)
    c5_panel_sum = sum(s.headline_kpis.panel_size for s in c5_shards.values())
    if not (c4_panel_sum == c5_panel_sum == m2_totals["patients"] == len(coupling_table.rows)):
        raise CouplingReconciliationError(
            f"Patient panel mismatch: c4={c4_panel_sum}, c5={c5_panel_sum}, "
            f"m2={m2_totals['patients']}, c3={len(coupling_table.rows)}."
        )

    c5_dir_enc = sum(s.headline_kpis.direct_clinic_encounters_24m for s in c5_shards.values())
    c5_down_enc = sum(s.headline_kpis.downstream_hospital_referrals_24m for s in c5_shards.values())
    c5_dir_proc = sum(s.headline_kpis.direct_clinic_procedures_24m for s in c5_shards.values())
    c5_down_proc = sum(
        s.headline_kpis.downstream_hospital_procedures_24m for s in c5_shards.values()
    )
    c5_dir_lab = sum(s.headline_kpis.direct_clinic_labs_24m for s in c5_shards.values())
    t1_down_lab = sum(r.downstream_labs_24m for r in tier1_rows)
    c5_dir_img = sum(s.headline_kpis.direct_clinic_imaging_24m for s in c5_shards.values())
    c5_down_img = sum(s.headline_kpis.downstream_hospital_imaging_24m for s in c5_shards.values())

    c4_proc_sum = sum(f.properties.proc_count_24m for f in c4_geojson.features)
    c4_lab_sum = sum(f.properties.lab_count_24m for f in c4_geojson.features)
    c4_img_sum = sum(f.properties.img_count_24m for f in c4_geojson.features)

    if c4_proc_sum != c5_dir_proc or c4_lab_sum != c5_dir_lab:
        raise CouplingReconciliationError("C4 proc/lab sum disagrees with C5 direct sums.")
    if c4_img_sum != c5_dir_img + c5_down_img:
        raise CouplingReconciliationError("C4 img sum disagrees with C5 direct+downstream sum.")

    panels_sorted = sorted(r.panel_size for r in tier1_rows)
    reconciliation = CouplingReconciliationReport(
        cohort_mode=cohort,
        window_bounds=window_bounds,
        input_c1_sha256=c1_sha256,
        input_c2_sha256=c2_sha256,
        c3_sha256=canonical_sha256(coupling_table),
        stage3a_telemetry=stage3a_result.telemetry,
        c6a_telemetry=c6a_telemetry,
        c6b_border_rerouted_pair_count=c6b_telemetry.border_rerouted_pair_count,
        panel_min=panels_sorted[0],
        panel_median=round(statistics.median(panels_sorted)),
        panel_max=panels_sorted[-1],
        tier1_clinics=tuple(sorted(tier1_rows, key=lambda r: r.clinic_id)),
        tier2_patients_coupled=m2_totals["patients"],
        tier2_encounters=DomainZeroDeltaCheck(
            m2_staged_grand_total=m2_totals["encounters"],
            post_coupling_direct_24m=c5_dir_enc,
            post_coupling_downstream_24m=c5_down_enc,
            post_coupling_total_24m=c5_dir_enc + c5_down_enc,
            c4_sum_24m=c5_dir_enc + c5_down_enc,
            c5_direct_sum_24m=c5_dir_enc,
            c5_downstream_sum_24m=c5_down_enc,
        ),
        tier2_procedures=DomainZeroDeltaCheck(
            m2_staged_grand_total=m2_totals["procedures"],
            post_coupling_direct_24m=c5_dir_proc,
            post_coupling_downstream_24m=c5_down_proc,
            post_coupling_total_24m=c5_dir_proc + c5_down_proc,
            c4_sum_24m=c4_proc_sum,
            c5_direct_sum_24m=c5_dir_proc,
            c5_downstream_sum_24m=c5_down_proc,
        ),
        tier2_labs=DomainZeroDeltaCheck(
            m2_staged_grand_total=m2_totals["labs"],
            post_coupling_direct_24m=c5_dir_lab,
            post_coupling_downstream_24m=t1_down_lab,
            post_coupling_total_24m=c5_dir_lab + t1_down_lab,
            c4_sum_24m=c4_lab_sum,
            c5_direct_sum_24m=c5_dir_lab,
            c5_downstream_sum_24m=t1_down_lab,
        ),
        tier2_imaging=DomainZeroDeltaCheck(
            m2_staged_grand_total=m2_totals["imaging"],
            post_coupling_direct_24m=c5_dir_img,
            post_coupling_downstream_24m=c5_down_img,
            post_coupling_total_24m=c5_dir_img + c5_down_img,
            c4_sum_24m=c4_img_sum,
            c5_direct_sum_24m=c5_dir_img,
            c5_downstream_sum_24m=c5_down_img,
        ),
    )

    # Write all M3 artifacts to off-repo scratch.
    c3_bytes_len, c3_file_sha = _write_pretty_model(coupling_table, paths.c3_path(cohort))
    c4_file_sha = _write_compact_bytes(c4_bytes, paths.c4_path(cohort))
    c6a_bytes = canonical_json_bytes(c6a_matrix)
    c6a_file_sha = _write_compact_bytes(c6a_bytes, paths.c6a_path(cohort))
    rec_bytes_len, rec_file_sha = _write_pretty_model(
        reconciliation, paths.reconciliation_path(cohort)
    )

    c5_entries: list[ArtifactDigestEntry] = []
    c6b_entries: list[ArtifactDigestEntry] = []
    for cid in sorted(c5_shards):
        c5_raw = c5_bytes_map[cid]
        c5_sha = _write_compact_bytes(c5_raw, paths.c5_shard_path(cohort, cid))
        c5_entries.append(
            ArtifactDigestEntry(relpath=f"c5/{cid}.json", bytes=len(c5_raw), sha256=c5_sha)
        )
        c6b_raw = canonical_json_bytes(c6b_shards[cid])
        c6b_sha = _write_compact_bytes(c6b_raw, paths.c6b_shard_path(cohort, cid))
        c6b_entries.append(
            ArtifactDigestEntry(relpath=f"c6b/{cid}.json", bytes=len(c6b_raw), sha256=c6b_sha)
        )

    total_static_bytes = (
        pmtiles_bytes
        + len(c4_bytes)
        + len(c6a_bytes)
        + sum(item.bytes for item in c5_entries)
        + sum(item.bytes for item in c6b_entries)
    )

    build_manifest = CouplingBuildManifest(
        cohort_mode=cohort,
        reference_cutoff_date=WINDOW_END_DATE,
        run_seed_master=RUN_SEED_MASTER,
        thread_pool_size=1,
        valhalla_version=valhalla_version,
        input_c1_sha256=c1_sha256,
        input_c2_sha256=c2_sha256,
        input_pmtiles_sha256=pmtiles_sha256,
        pmtiles_bytes=pmtiles_bytes,
        c3_artifact=ArtifactDigestEntry(
            relpath="c3_spatial_coupling.json", bytes=c3_bytes_len, sha256=c3_file_sha
        ),
        c4_artifact=ArtifactDigestEntry(
            relpath="c4_clinic_summary.geojson", bytes=len(c4_bytes), sha256=c4_file_sha
        ),
        c6a_artifact=ArtifactDigestEntry(
            relpath="c6a_peer_matrix.json", bytes=len(c6a_bytes), sha256=c6a_file_sha
        ),
        reconciliation_artifact=ArtifactDigestEntry(
            relpath="reconciliation_coupling.json", bytes=rec_bytes_len, sha256=rec_file_sha
        ),
        c5_shards=tuple(c5_entries),
        c6b_shards=tuple(c6b_entries),
        max_c5_shard_bytes=max(item.bytes for item in c5_entries),
        max_c6b_shard_bytes=max(item.bytes for item in c6b_entries),
        total_static_release_bytes=total_static_bytes,
    )

    assert_coupling_hygiene_clean(
        c4_geojson, "C4 ClinicSummaryGeoJSON", check_full_text_tokens=False
    )
    assert_coupling_hygiene_clean(
        reconciliation, "CouplingReconciliationReport", check_full_text_tokens=True
    )
    assert_coupling_hygiene_clean(
        build_manifest, "CouplingBuildManifest", check_full_text_tokens=True
    )
    _write_pretty_model(build_manifest, paths.build_manifest_path(cohort))

    return Stage3CResult(
        c4_geojson=c4_geojson,
        c5_shards=c5_shards,
        reconciliation=reconciliation,
        build_manifest=build_manifest,
    )
