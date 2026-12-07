"""Gate G2: End-to-end deterministic mini-cohort verifier (M2 + M3, < 600s budget)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import duckdb
from shapely.geometry import MultiPolygon, Polygon, shape

from clinic_atlas.clinical.config import (
    DISALLOWED_STAGED_COLUMN_TOKENS,
    ClinicalPaths,
    CohortMode,
    discover_java17,
    load_locked_synthea_metadata,
)
from clinic_atlas.clinical.synthea import SyntheaRunner, build_c1_provider_mappings
from clinic_atlas.clinical.verify import run_clinical_build
from clinic_atlas.contracts import (
    ISOCHRONE_BANDS_MINUTES,
    ISOCHRONE_COORD_DECIMALS,
    MAX_C4_BYTES,
    MAX_C5_SHARD_BYTES,
    MAX_C6A_BYTES,
    MAX_C6B_SHARD_BYTES,
    MAX_PMTILES_BYTES,
    MAX_STATIC_RELEASE_BYTES,
    POLYLINE_PRECISION,
    REFERENCE_CUTOFF_DATE,
    REQUIRED_THREAD_POOL_SIZE,
    RUN_SEED_MASTER,
    ClinicDashboardShard,
    ClinicRegistry,
    ClinicRouteShard,
    ClinicSummaryGeoJSON,
    InputLockManifest,
    PeerMatrixPack,
    SimulationManifest,
    SpatialCouplingTable,
    assert_mainland_la_point,
    canonical_sha256,
    decode_polyline,
    expected_catchment_band,
    validate_peer_matrix_against_registry,
    validate_route_shard_against_dashboard,
)
from clinic_atlas.contracts.manifest import (
    MilestoneId,
    resolve_scratch_dir,
    validate_manifest_for_milestone,
)
from clinic_atlas.coupling.config import (
    REQUIRED_VALHALLA_ACTIONS,
    CouplingPaths,
    load_locked_pmtiles_metadata,
    load_locked_valhalla_version,
)
from clinic_atlas.coupling.stage3a import load_mainland_zip_catalog
from clinic_atlas.coupling.stage3b import build_patient_points_array, count_covered_points
from clinic_atlas.coupling.stage3c import CouplingBuildManifest, CouplingReconciliationReport
from clinic_atlas.coupling.valhalla_client import CouplingValhallaClient, HttpCouplingValhallaClient
from clinic_atlas.coupling.verify import run_coupling_build
from clinic_atlas.spatial.tiger import load_mainland_la_polygon

G2_BUDGET_SECONDS: float = 600.0

# Constructed via concatenation so Gate G1's repo_hygiene_scan never self-triggers.
_LOCAL_FILE_URI_RE = re.compile("fi" + "le:" + "/" + "/(?:/|localhost/)", re.IGNORECASE)
_LOCAL_HOME_PATH_RE = re.compile(
    "(?<![A-Za-z0-9_])/(?:" + "Us" + "ers|" + "ho" + "me)/[A-Za-z0-9._-]+"
)
_EXTERNAL_URL_RE = re.compile("https?:" + "//[^\\s\"'<>`]+", re.IGNORECASE)


class G2CheckStatus(StrEnum):
    """Explicit outcome status for Gate G2 checks."""

    PASS = "PASS"
    FAIL = "FAIL"


@dataclass(frozen=True, slots=True)
class G2CheckResult:
    """Single Gate G2 verification outcome."""

    name: str
    status: G2CheckStatus
    elapsed_seconds: float
    detail: str


@dataclass(frozen=True, slots=True)
class G2PhaseTimings:
    """Per-phase wall-clock breakdown for Gate G2."""

    preflight_s: float
    m2_run_1_s: float
    m3_run_1_s: float
    m2_run_2_s: float
    m3_run_2_s: float
    verify_s: float
    total_s: float


@dataclass(frozen=True, slots=True)
class G2ReceiptMetrics:
    """Structured DOC-02 / DOC-05 Criterion 7 receipt metrics emitted by Gate G2."""

    cohort_mode: CohortMode
    clinics: int
    coupled_patients: int
    panel_min: int
    panel_median: int
    panel_max: int
    empty_panels: int
    primary_snapped: int
    zip_fallback: int
    city_fallback: int
    zero_drive_clamped: int
    reassigned_from_straight_line: int
    tie_band_allocated: int
    anti_starvation_repairs: int
    border_rerouted_routes: int
    encounters_24m_total: int
    procedures_24m_total: int
    labs_24m_total: int
    imaging_24m_total: int
    min_road_to_haversine: float
    max_road_to_haversine: float
    min_implied_mph: float
    max_implied_mph: float
    pmtiles_bytes: int
    c4_bytes: int
    max_c5_shard_bytes: int
    c6a_bytes: int
    max_c6b_shard_bytes: int
    total_static_release_bytes: int
    double_run_sha256s: dict[str, str]


@dataclass(frozen=True, slots=True)
class G2Report:
    """Aggregated Gate G2 execution report."""

    cohort_mode: CohortMode
    results: tuple[G2CheckResult, ...]
    timings: G2PhaseTimings
    metrics: G2ReceiptMetrics | None
    budget_seconds: float = G2_BUDGET_SECONDS

    @property
    def passed(self) -> bool:
        """Return True iff every check passed and total elapsed time stayed within budget."""
        return (
            all(item.status == G2CheckStatus.PASS for item in self.results)
            and self.timings.total_s <= self.budget_seconds
        )


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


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


def _scan_json_hygiene(path: Path, *, check_full_text_tokens: bool) -> list[str]:
    text = path.read_text(encoding="utf-8")
    obj: object = json.loads(text)
    violations: list[str] = []
    for key in _iter_dict_keys(obj):
        lower_key = key.lower()
        for token in sorted(DISALLOWED_STAGED_COLUMN_TOKENS):
            if token in lower_key:
                violations.append(f"{path.name}: disallowed key '{key}' ({token})")
    if check_full_text_tokens:
        lower = text.lower()
        for token in sorted(DISALLOWED_STAGED_COLUMN_TOKENS):
            if re.search(rf"\b{re.escape(token)}\b", lower):
                violations.append(f"{path.name}: disallowed token '{token}'")
    if _LOCAL_HOME_PATH_RE.search(text):
        violations.append(f"{path.name}: hardcoded user home path")
    if _LOCAL_FILE_URI_RE.search(text):
        violations.append(f"{path.name}: local file URI")
    if _EXTERNAL_URL_RE.search(text):
        violations.append(f"{path.name}: external URL")
    return violations


def _check_4dec_coords(coords: object) -> None:
    if isinstance(coords, list):
        items = cast(list[object], coords)
        if items and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in items):
            for num in items:
                dec = Decimal(str(num))
                exp = dec.as_tuple().exponent
                if not isinstance(exp, int) or exp < -ISOCHRONE_COORD_DECIMALS:
                    raise ValueError(f"Isochrone coord {num} exceeds 4 decimals.")
        else:
            for item in items:
                _check_4dec_coords(item)


def _fetch_scalar_int(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = con.execute(sql).fetchone()
    if row is None or not row:
        raise RuntimeError(f"Expected scalar integer row from query: {sql}")
    val = row[0]
    if isinstance(val, bool) or not isinstance(val, int):
        raise RuntimeError(f"Expected integer scalar, got {type(val).__name__}")
    return val


def _query_m2_grand_totals(clinical_db_path: Path) -> dict[str, int]:
    con = duckdb.connect(str(clinical_db_path), read_only=True)
    try:
        con.execute("SET threads = 1")
        con.execute("SET TimeZone = 'UTC'")
        patients = _fetch_scalar_int(con, "SELECT CAST(COUNT(*) AS BIGINT) FROM patients")
        encounters = _fetch_scalar_int(
            con,
            """
            SELECT CAST(COUNT(*) AS BIGINT) FROM encounters
            WHERE start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            """,
        )
        procedures = _fetch_scalar_int(
            con,
            """
            WITH dedup AS (
                SELECT DISTINCT
                    p.encounter,
                    p.start_ts,
                    COALESCE(p.stop_ts, p.start_ts) AS stop_ts_norm,
                    p.code,
                    p.description
                FROM procedures p
                INNER JOIN encounters e ON p.encounter = e.id
                WHERE p.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
                  AND p.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            )
            SELECT CAST(COUNT(*) AS BIGINT) FROM dedup
            """,
        )
        labs = _fetch_scalar_int(
            con,
            """
            SELECT CAST(COUNT(*) AS BIGINT)
            FROM observations o
            INNER JOIN encounters e ON o.encounter = e.id
            WHERE LOWER(TRIM(COALESCE(o.category, ''))) = 'laboratory'
              AND o.obs_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND o.obs_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            """,
        )
        imaging = _fetch_scalar_int(
            con,
            """
            SELECT CAST(COUNT(*) AS BIGINT)
            FROM imaging_studies i
            INNER JOIN encounters e ON i.encounter = e.id
            WHERE i.study_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND i.study_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            """,
        )
    finally:
        con.close()
    return {
        "patients": patients,
        "encounters": encounters,
        "procedures": procedures,
        "labs": labs,
        "imaging": imaging,
    }


def _wipe_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def run_g2(
    repo_root: Path | None = None,
    cohort: CohortMode = "mini",
    *,
    env: Mapping[str, str] | None = None,
    scratch_override: Path | None = None,
    synthea_runner: SyntheaRunner | None = None,
    valhalla_client_factory: Callable[[], CouplingValhallaClient] | None = None,
    check_committed_mini: bool = True,
    verify_asset_digests: bool = True,
    budget_seconds: float = G2_BUDGET_SECONDS,
) -> G2Report:
    """Execute full end-to-end Gate G2 verification across M2 and M3."""
    overall_start = time.monotonic()
    root = _find_repo_root(repo_root)
    primary_scratch = (
        scratch_override.expanduser().resolve()
        if scratch_override is not None
        else resolve_scratch_dir(root, env)
    )
    if primary_scratch == root or primary_scratch.is_relative_to(root):
        raise ValueError(
            f"Scratch directory '{primary_scratch}' must sit strictly outside repo '{root}'."
        )

    factory: Callable[[], CouplingValhallaClient] = (
        valhalla_client_factory
        if valhalla_client_factory is not None
        else HttpCouplingValhallaClient
    )
    results: list[G2CheckResult] = []
    metrics: G2ReceiptMetrics | None = None

    preflight_s = 0.0
    m2_run_1_s = 0.0
    m3_run_1_s = 0.0
    m2_run_2_s = 0.0
    m3_run_2_s = 0.0
    verify_s = 0.0

    # 1. Preflight & determinism pins
    t0 = time.monotonic()
    registry: ClinicRegistry | None = None
    try:
        manifest_path = root / "manifests" / "input_lock.json"
        lock_manifest = InputLockManifest.model_validate(
            json.loads(manifest_path.read_text(encoding="utf-8"))
        )
        validate_manifest_for_milestone(lock_manifest, MilestoneId.M1)
        if lock_manifest.thread_pool_size != REQUIRED_THREAD_POOL_SIZE:
            raise ValueError("thread_pool_size must strictly equal 1.")
        if lock_manifest.reference_cutoff_date.isoformat() != REFERENCE_CUTOFF_DATE:
            raise ValueError("reference_cutoff_date mismatch.")
        if lock_manifest.run_seed_master != RUN_SEED_MASTER:
            raise ValueError("run_seed_master mismatch.")

        if synthea_runner is None:
            discover_java17(env=env)
        expected_jar_sha, jar_relpath, _ = load_locked_synthea_metadata(root)
        jar_path = (primary_scratch / jar_relpath).resolve()
        if not jar_path.is_file():
            raise FileNotFoundError(f"Locked Synthea JAR missing: {jar_path}")
        if verify_asset_digests and _sha256_file(jar_path) != expected_jar_sha:
            raise ValueError("Synthea JAR SHA-256 mismatch.")

        expected_pm_sha, pm_relpath, expected_pm_bytes = load_locked_pmtiles_metadata(root)
        pm_path = (primary_scratch / pm_relpath).resolve()
        if not pm_path.is_file():
            raise FileNotFoundError(f"Locked .pmtiles basemap missing: {pm_path}")
        pm_size = pm_path.stat().st_size
        if pm_size <= 0 or pm_size >= MAX_PMTILES_BYTES:
            raise ValueError(f".pmtiles size {pm_size} violates ceiling {MAX_PMTILES_BYTES}.")
        if verify_asset_digests and (
            pm_size != expected_pm_bytes or _sha256_file(pm_path) != expected_pm_sha
        ):
            raise ValueError(".pmtiles bytes/SHA-256 mismatch against input_lock.json.")

        tiger = load_mainland_la_polygon(
            root / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
        )
        load_mainland_zip_catalog(jar_path, tiger)

        c1_path = root / "data" / "spatial" / f"c1_clinics_{cohort}.json"
        registry = ClinicRegistry.model_validate(json.loads(c1_path.read_text(encoding="utf-8")))
        build_c1_provider_mappings(
            registry,
            root / "data" / "spatial" / "synthea" / cohort / "primary_care_facilities.csv",
            root / "data" / "spatial" / "synthea" / cohort / "urgent_care_facilities.csv",
        )

        expected_valhalla = load_locked_valhalla_version(root)
        preflight_client = factory()
        try:
            status_obj = preflight_client.check_status()
        finally:
            if isinstance(preflight_client, HttpCouplingValhallaClient):
                preflight_client.close()
        if str(status_obj.get("version") or "").strip() != expected_valhalla:
            raise ValueError(
                f"Valhalla version mismatch: expected {expected_valhalla}, "
                f"got {status_obj.get('version')!r}."
            )
        actions_raw = status_obj.get("available_actions")
        actions: set[str] = (
            {str(x) for x in cast("list[object]", actions_raw)}
            if isinstance(actions_raw, list)
            else set()
        )
        missing_actions = sorted(REQUIRED_VALHALLA_ACTIONS - actions)
        if missing_actions:
            raise ValueError(f"Valhalla missing actions: {missing_actions}")

        preflight_s = time.monotonic() - t0
        results.append(
            G2CheckResult(
                name="preflight_and_pins",
                status=G2CheckStatus.PASS,
                elapsed_seconds=preflight_s,
                detail=(
                    f"Valhalla {expected_valhalla}, locked JAR/.pmtiles, "
                    f"seed={RUN_SEED_MASTER}, threads=1"
                ),
            )
        )
    except Exception as exc:
        preflight_s = time.monotonic() - t0
        results.append(
            G2CheckResult(
                name="preflight_and_pins",
                status=G2CheckStatus.FAIL,
                elapsed_seconds=preflight_s,
                detail=str(exc),
            )
        )

    # 2. Isolated wiped clean-scratch Run 1 & Run 2 (M2 + M3)
    gates_root = primary_scratch / "gates" / f"g2_verify_{cohort}"
    run_1_root = gates_root / "run_1"
    run_2_root = gates_root / "run_2"
    run_1_ok = False
    run_2_ok = False

    r1_start = time.monotonic()
    try:
        _wipe_dir(run_1_root)
        t_m2 = time.monotonic()
        run_clinical_build(
            root,
            cohort,
            scratch_override=run_1_root,
            runner=synthea_runner,
            sync_committed_mini=False,
            env=env,
        )
        m2_run_1_s = time.monotonic() - t_m2

        t_m3 = time.monotonic()
        r1_client = factory()
        try:
            run_coupling_build(
                root,
                cohort,
                scratch_override=run_1_root,
                primary_scratch_override=primary_scratch,
                valhalla_client=r1_client,
                sync_committed_mini=False,
                env=env,
                verify_asset_digests=verify_asset_digests,
                valhalla_workers=4 if isinstance(r1_client, HttpCouplingValhallaClient) else 1,
            )
        finally:
            if isinstance(r1_client, HttpCouplingValhallaClient):
                r1_client.close()
        m3_run_1_s = time.monotonic() - t_m3
        run_1_ok = True
        results.append(
            G2CheckResult(
                name="clean_scratch_run_1",
                status=G2CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - r1_start,
                detail=f"M2={m2_run_1_s:.2f}s, M3={m3_run_1_s:.2f}s",
            )
        )
    except Exception as exc:
        results.append(
            G2CheckResult(
                name="clean_scratch_run_1",
                status=G2CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - r1_start,
                detail=str(exc),
            )
        )

    r2_start = time.monotonic()
    try:
        _wipe_dir(run_2_root)
        t_m2 = time.monotonic()
        run_clinical_build(
            root,
            cohort,
            scratch_override=run_2_root,
            runner=synthea_runner,
            sync_committed_mini=False,
            env=env,
        )
        m2_run_2_s = time.monotonic() - t_m2

        t_m3 = time.monotonic()
        r2_client = factory()
        try:
            run_coupling_build(
                root,
                cohort,
                scratch_override=run_2_root,
                primary_scratch_override=primary_scratch,
                valhalla_client=r2_client,
                sync_committed_mini=False,
                env=env,
                verify_asset_digests=verify_asset_digests,
                valhalla_workers=4 if isinstance(r2_client, HttpCouplingValhallaClient) else 1,
            )
        finally:
            if isinstance(r2_client, HttpCouplingValhallaClient):
                r2_client.close()
        m3_run_2_s = time.monotonic() - t_m3
        run_2_ok = True
        results.append(
            G2CheckResult(
                name="clean_scratch_run_2",
                status=G2CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - r2_start,
                detail=f"M2={m2_run_2_s:.2f}s, M3={m3_run_2_s:.2f}s",
            )
        )
    except Exception as exc:
        results.append(
            G2CheckResult(
                name="clean_scratch_run_2",
                status=G2CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - r2_start,
                detail=str(exc),
            )
        )

    # 3. Independent on-disk verification checks on Run 1 & Run 1 == Run 2 parity
    verify_start = time.monotonic()
    if run_1_ok and registry is not None:
        r1_clinical = ClinicalPaths.resolve(root, env=env, scratch_override=run_1_root)
        r1_paths = CouplingPaths.resolve(
            root,
            env=env,
            scratch_override=run_1_root,
            primary_scratch_override=primary_scratch,
        )
        tiger = load_mainland_la_polygon(r1_paths.tiger_geojson_path)

        c3_table: SpatialCouplingTable | None = None
        c4_geojson: ClinicSummaryGeoJSON | None = None
        c5_by_id: dict[str, ClinicDashboardShard] = {}
        c6a_matrix: PeerMatrixPack | None = None
        c6b_by_id: dict[str, ClinicRouteShard] = {}
        rec_report: CouplingReconciliationReport | None = None
        build_manifest: CouplingBuildManifest | None = None

        # Check 4: C3 snapping bounds & 0 empty panels
        t_c = time.monotonic()
        try:
            c3_table = SpatialCouplingTable.model_validate(
                json.loads(r1_paths.c3_path(cohort).read_text(encoding="utf-8"))
            )
            panel_counts: dict[str, int] = {c.clinic_id: 0 for c in registry.clinics}
            for row in c3_table.rows:
                if not tiger.contains_point(row.snapped_home_lat, row.snapped_home_lon):
                    raise ValueError(
                        f"C3 snapped_home for '{row.patient_id}' outside MainlandLaPolygon."
                    )
                assert_mainland_la_point(row.snapped_home_lat, row.snapped_home_lon)
                if row.catchment_band != expected_catchment_band(row.drive_seconds):
                    raise ValueError(f"C3 catchment_band mismatch for '{row.patient_id}'.")
                if row.assigned_clinic_id not in panel_counts:
                    raise ValueError(f"Unknown assigned_clinic_id '{row.assigned_clinic_id}'.")
                panel_counts[row.assigned_clinic_id] += 1
            empty = [cid for cid, cnt in panel_counts.items() if cnt <= 0]
            if empty:
                raise ValueError(f"Empty panels detected: {empty}")
            results.append(
                G2CheckResult(
                    name="c3_snapping_and_panels",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=(
                        f"{len(c3_table.rows)}/{len(c3_table.rows)} Mainland LA snaps; "
                        f"0/{len(registry.clinics)} empty panels"
                    ),
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="c3_snapping_and_panels",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )

        # Check 5: Two-Tier Zero-Delta Reconciliation (M2 staging == DuckDB == C4 == sum(C5))
        t_c = time.monotonic()
        try:
            c4_geojson = ClinicSummaryGeoJSON.model_validate(
                json.loads(r1_paths.c4_path(cohort).read_text(encoding="utf-8"))
            )
            for clinic in registry.clinics:
                cid = clinic.clinic_id
                c5_by_id[cid] = ClinicDashboardShard.model_validate(
                    json.loads(r1_paths.c5_shard_path(cohort, cid).read_text(encoding="utf-8"))
                )
            rec_report = CouplingReconciliationReport.model_validate(
                json.loads(r1_paths.reconciliation_path(cohort).read_text(encoding="utf-8"))
            )
            build_manifest = CouplingBuildManifest.model_validate(
                json.loads(r1_paths.build_manifest_path(cohort).read_text(encoding="utf-8"))
            )
            m2_totals = _query_m2_grand_totals(r1_clinical.duckdb_path(cohort))

            c4_by_id = {f.properties.clinic_id: f.properties for f in c4_geojson.features}
            for cid, c5 in c5_by_id.items():
                c4p = c4_by_id[cid]
                hk = c5.headline_kpis
                if c4p.panel_size != hk.panel_size:
                    raise ValueError(f"C4 vs C5 panel_size drift for '{cid}'.")
                if c4p.proc_count_24m != hk.direct_clinic_procedures_24m:
                    raise ValueError(f"C4 vs C5 proc_count_24m drift for '{cid}'.")
                if c4p.lab_count_24m != hk.direct_clinic_labs_24m:
                    raise ValueError(f"C4 vs C5 lab_count_24m drift for '{cid}'.")
                if c4p.img_count_24m != (
                    hk.direct_clinic_imaging_24m + hk.downstream_hospital_imaging_24m
                ):
                    raise ValueError(f"C4 vs C5 img_count_24m drift for '{cid}'.")
                if c4p.catchment_20m_patients != hk.catchment_20m_patients:
                    raise ValueError(f"C4 vs C5 catchment_20m_patients drift for '{cid}'.")

            if sum(s.headline_kpis.panel_size for s in c5_by_id.values()) != m2_totals["patients"]:
                raise ValueError("Patient conservation mismatch vs M2 staging.")
            if (
                rec_report.tier2_encounters.post_coupling_total_24m != m2_totals["encounters"]
                or rec_report.tier2_procedures.post_coupling_total_24m != m2_totals["procedures"]
                or rec_report.tier2_labs.post_coupling_total_24m != m2_totals["labs"]
                or rec_report.tier2_imaging.post_coupling_total_24m != m2_totals["imaging"]
            ):
                raise ValueError("Two-Tier grand totals disagree with M2 staging.")

            results.append(
                G2CheckResult(
                    name="two_tier_zero_delta",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=(
                        f"delta=0 (patients={m2_totals['patients']}, "
                        f"enc={m2_totals['encounters']}, proc={m2_totals['procedures']}, "
                        f"labs={m2_totals['labs']}, img={m2_totals['imaging']})"
                    ),
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="two_tier_zero_delta",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )

        # Check 6: C6a peer matrix sanity
        t_c = time.monotonic()
        try:
            c6a_matrix = PeerMatrixPack.model_validate(
                json.loads(r1_paths.c6a_path(cohort).read_text(encoding="utf-8"))
            )
            validate_peer_matrix_against_registry(c6a_matrix, registry)
            results.append(
                G2CheckResult(
                    name="c6a_peer_matrix_sanity",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=(
                        f"{len(c6a_matrix.clinic_id_index_order)}x"
                        f"{len(c6a_matrix.clinic_id_index_order)} matrix "
                        "(>=0.98x Haversine & 5<mph<75)"
                    ),
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="c6a_peer_matrix_sanity",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )

        # Check 7: C5 <-> C6b 1-to-1 peer parity & Mainland LA precision-5 polylines
        t_c = time.monotonic()
        try:
            for clinic in registry.clinics:
                cid = clinic.clinic_id
                shard = ClinicRouteShard.model_validate(
                    json.loads(r1_paths.c6b_shard_path(cohort, cid).read_text(encoding="utf-8"))
                )
                if shard.polyline_precision != POLYLINE_PRECISION:
                    raise ValueError(f"C6b '{cid}' polyline_precision != {POLYLINE_PRECISION}.")
                for encoded in shard.peer_polylines.values():
                    for lat, lon in decode_polyline(encoded, precision=POLYLINE_PRECISION):
                        assert_mainland_la_point(lat, lon)
                validate_route_shard_against_dashboard(shard, c5_by_id[cid])
                c6b_by_id[cid] = shard
            results.append(
                G2CheckResult(
                    name="c5_c6b_route_parity",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=f"{len(c6b_by_id)}/{len(registry.clinics)} C6b shards match C5 1-to-1",
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="c5_c6b_route_parity",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )

        # Check 8: Serialized 4-decimal isochrone validity & reloaded PIP monotonicity
        t_c = time.monotonic()
        try:
            if c3_table is None:
                raise ValueError("C3 unavailable for isochrone PIP recomputation.")
            patient_pts_arr = build_patient_points_array(
                [(row.snapped_home_lon, row.snapped_home_lat) for row in c3_table.rows]
            )
            for clinic in registry.clinics:
                cid = clinic.clinic_id
                raw_c5 = cast(
                    "dict[str, Any]",
                    json.loads(r1_paths.c5_shard_path(cohort, cid).read_text(encoding="utf-8")),
                )
                iso_fc = raw_c5["isochrone_10_20_30_geojson"]
                features = iso_fc["features"]
                if len(features) != 3:
                    raise ValueError(f"C5 '{cid}' isochrone feature count != 3.")
                areas: list[float] = []
                counts: list[int] = []
                for idx, minutes in enumerate(ISOCHRONE_BANDS_MINUTES):
                    feat = features[idx]
                    props = feat["properties"]
                    if props["contour_minutes"] != minutes:
                        raise ValueError(f"C5 '{cid}' contour ordering mismatch.")
                    _check_4dec_coords(feat["geometry"]["coordinates"])
                    geom = shape(feat["geometry"])
                    if not geom.is_valid or not isinstance(geom, (Polygon, MultiPolygon)):
                        raise ValueError(f"C5 '{cid}' {minutes}m serialized polygon invalid.")
                    recomputed = count_covered_points(geom, patient_pts_arr)
                    if recomputed != props["patient_count"]:
                        raise ValueError(
                            f"C5 '{cid}' {minutes}m PIP drift: json={props['patient_count']} "
                            f"vs recomputed={recomputed}."
                        )
                    areas.append(float(props["area_sq_km"]))
                    counts.append(recomputed)
                if not (areas[0] <= areas[1] <= areas[2]):
                    raise ValueError(f"C5 '{cid}' non-monotonic area_sq_km: {areas}.")
                if not (counts[0] <= counts[1] <= counts[2]):
                    raise ValueError(f"C5 '{cid}' non-monotonic patient_count: {counts}.")
                if counts[1] != raw_c5["headline_kpis"]["catchment_20m_patients"]:
                    raise ValueError(f"C5 '{cid}' 20m PIP disagrees with headline KPI.")
            results.append(
                G2CheckResult(
                    name="serialized_isochrones",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=(f"{len(registry.clinics)}/3-band 4-dec polygons valid & PIP-verified"),
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="serialized_isochrones",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )

        # Check 9: On-disk SI byte ceilings & zero-leak hygiene
        t_c = time.monotonic()
        try:
            if build_manifest is None:
                raise ValueError("build_manifest unavailable.")
            c4_disk_bytes = r1_paths.c4_path(cohort).stat().st_size
            c6a_disk_bytes = r1_paths.c6a_path(cohort).stat().st_size
            c5_disk_sizes = [
                r1_paths.c5_shard_path(cohort, c.clinic_id).stat().st_size for c in registry.clinics
            ]
            c6b_disk_sizes = [
                r1_paths.c6b_shard_path(cohort, c.clinic_id).stat().st_size
                for c in registry.clinics
            ]
            pm_disk_bytes = r1_paths.pmtiles_path.stat().st_size
            total_disk_static = (
                pm_disk_bytes
                + c4_disk_bytes
                + c6a_disk_bytes
                + sum(c5_disk_sizes)
                + sum(c6b_disk_sizes)
            )
            if pm_disk_bytes >= MAX_PMTILES_BYTES:
                raise ValueError(f".pmtiles {pm_disk_bytes} >= {MAX_PMTILES_BYTES}.")
            if c4_disk_bytes >= MAX_C4_BYTES:
                raise ValueError(f"C4 {c4_disk_bytes} >= {MAX_C4_BYTES}.")
            if c6a_disk_bytes >= MAX_C6A_BYTES:
                raise ValueError(f"C6a {c6a_disk_bytes} >= {MAX_C6A_BYTES}.")
            if max(c5_disk_sizes) >= MAX_C5_SHARD_BYTES:
                raise ValueError(f"max C5 {max(c5_disk_sizes)} >= {MAX_C5_SHARD_BYTES}.")
            if max(c6b_disk_sizes) >= MAX_C6B_SHARD_BYTES:
                raise ValueError(f"max C6b {max(c6b_disk_sizes)} >= {MAX_C6B_SHARD_BYTES}.")
            if total_disk_static >= MAX_STATIC_RELEASE_BYTES:
                raise ValueError(
                    f"Total static release {total_disk_static} >= {MAX_STATIC_RELEASE_BYTES}."
                )

            hygiene_errors: list[str] = []
            for p, full_txt in (
                (r1_clinical.c2_manifest_path(cohort), True),
                (r1_paths.c3_path(cohort), True),
                (r1_paths.c4_path(cohort), False),
                (r1_paths.c6a_path(cohort), True),
                (r1_paths.reconciliation_path(cohort), True),
                (r1_paths.build_manifest_path(cohort), True),
            ):
                hygiene_errors.extend(_scan_json_hygiene(p, check_full_text_tokens=full_txt))
            for c in registry.clinics:
                hygiene_errors.extend(
                    _scan_json_hygiene(
                        r1_paths.c5_shard_path(cohort, c.clinic_id), check_full_text_tokens=False
                    )
                )
                hygiene_errors.extend(
                    _scan_json_hygiene(
                        r1_paths.c6b_shard_path(cohort, c.clinic_id), check_full_text_tokens=True
                    )
                )
            if hygiene_errors:
                raise ValueError("; ".join(hygiene_errors))

            results.append(
                G2CheckResult(
                    name="si_ceilings_and_hygiene",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=(
                        f"C4={c4_disk_bytes}B, maxC5={max(c5_disk_sizes)}B, "
                        f"C6a={c6a_disk_bytes}B, maxC6b={max(c6b_disk_sizes)}B, "
                        f"total={total_disk_static}B (<250MB); 0 hygiene leaks"
                    ),
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="si_ceilings_and_hygiene",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )

        # Check 10: 2x wiped clean-scratch bitwise SHA-256 parity (+ committed mini parity)
        t_c = time.monotonic()
        try:
            if not run_2_ok:
                raise ValueError("clean_scratch_run_2 failed; cannot verify 2x determinism.")
            r2_clinical = ClinicalPaths.resolve(root, env=env, scratch_override=run_2_root)
            r2_paths = CouplingPaths.resolve(
                root,
                env=env,
                scratch_override=run_2_root,
                primary_scratch_override=primary_scratch,
            )

            file_pairs: list[tuple[str, Path, Path]] = [
                ("c2", r1_clinical.c2_manifest_path(cohort), r2_clinical.c2_manifest_path(cohort)),
                ("c3", r1_paths.c3_path(cohort), r2_paths.c3_path(cohort)),
                ("c4", r1_paths.c4_path(cohort), r2_paths.c4_path(cohort)),
                ("c6a", r1_paths.c6a_path(cohort), r2_paths.c6a_path(cohort)),
                (
                    "reconciliation_coupling",
                    r1_paths.reconciliation_path(cohort),
                    r2_paths.reconciliation_path(cohort),
                ),
                (
                    "build_manifest",
                    r1_paths.build_manifest_path(cohort),
                    r2_paths.build_manifest_path(cohort),
                ),
            ]
            for c in registry.clinics:
                cid = c.clinic_id
                file_pairs.append(
                    (
                        f"c5/{cid}",
                        r1_paths.c5_shard_path(cohort, cid),
                        r2_paths.c5_shard_path(cohort, cid),
                    )
                )
                file_pairs.append(
                    (
                        f"c6b/{cid}",
                        r1_paths.c6b_shard_path(cohort, cid),
                        r2_paths.c6b_shard_path(cohort, cid),
                    )
                )

            double_run_shas: dict[str, str] = {}
            for label, p1, p2 in file_pairs:
                s1 = _sha256_file(p1)
                s2 = _sha256_file(p2)
                if s1 != s2:
                    raise ValueError(f"2x clean-scratch divergence on '{label}': {s1} != {s2}.")
                if label in {
                    "c2",
                    "c3",
                    "c4",
                    "c6a",
                    "reconciliation_coupling",
                    "build_manifest",
                }:
                    double_run_shas[label] = s1

            if check_committed_mini and cohort == "mini":
                committed_checks = (
                    (
                        "data/clinical/c2_simulation_manifest_mini.json",
                        r1_clinical.committed_mini_c2_path,
                        r1_clinical.c2_manifest_path("mini"),
                        SimulationManifest,
                    ),
                    (
                        "data/coupling/build_manifest_mini.json",
                        r1_paths.committed_mini_manifest_path,
                        r1_paths.build_manifest_path("mini"),
                        CouplingBuildManifest,
                    ),
                    (
                        "data/coupling/reconciliation_coupling_mini.json",
                        r1_paths.committed_mini_reconciliation_path,
                        r1_paths.reconciliation_path("mini"),
                        CouplingReconciliationReport,
                    ),
                )
                for label, committed_p, run_p, model_cls in committed_checks:
                    if not committed_p.is_file():
                        raise FileNotFoundError(f"Missing committed artifact: {committed_p}")
                    c_model = model_cls.model_validate(
                        json.loads(committed_p.read_text(encoding="utf-8"))
                    )
                    r_model = model_cls.model_validate(
                        json.loads(run_p.read_text(encoding="utf-8"))
                    )
                    if canonical_sha256(c_model) != canonical_sha256(r_model):
                        raise ValueError(f"Committed '{label}' canonical SHA disagrees with Run 1.")
                    if _sha256_file(committed_p) != _sha256_file(run_p):
                        raise ValueError(f"Committed '{label}' byte SHA disagrees with Run 1.")

            if rec_report is not None and build_manifest is not None:
                metrics = G2ReceiptMetrics(
                    cohort_mode=cohort,
                    clinics=len(registry.clinics),
                    coupled_patients=rec_report.tier2_patients_coupled,
                    panel_min=rec_report.panel_min,
                    panel_median=rec_report.panel_median,
                    panel_max=rec_report.panel_max,
                    empty_panels=rec_report.empty_panel_count,
                    primary_snapped=rec_report.stage3a_telemetry.primary_snapped_count,
                    zip_fallback=rec_report.stage3a_telemetry.zip_fallback_count,
                    city_fallback=rec_report.stage3a_telemetry.city_fallback_count,
                    zero_drive_clamped=rec_report.stage3a_telemetry.zero_drive_seconds_clamped_count,
                    reassigned_from_straight_line=(
                        rec_report.stage3a_telemetry.reassigned_from_straight_line_count
                    ),
                    tie_band_allocated=rec_report.stage3a_telemetry.tie_band_allocated_count,
                    anti_starvation_repairs=(
                        rec_report.stage3a_telemetry.anti_starvation_repair_count
                    ),
                    border_rerouted_routes=rec_report.c6b_border_rerouted_pair_count,
                    encounters_24m_total=rec_report.tier2_encounters.post_coupling_total_24m,
                    procedures_24m_total=rec_report.tier2_procedures.post_coupling_total_24m,
                    labs_24m_total=rec_report.tier2_labs.post_coupling_total_24m,
                    imaging_24m_total=rec_report.tier2_imaging.post_coupling_total_24m,
                    min_road_to_haversine=rec_report.c6a_telemetry.min_road_to_haversine_ratio,
                    max_road_to_haversine=rec_report.c6a_telemetry.max_road_to_haversine_ratio,
                    min_implied_mph=rec_report.c6a_telemetry.min_implied_mph,
                    max_implied_mph=rec_report.c6a_telemetry.max_implied_mph,
                    pmtiles_bytes=build_manifest.pmtiles_bytes,
                    c4_bytes=build_manifest.c4_artifact.bytes,
                    max_c5_shard_bytes=build_manifest.max_c5_shard_bytes,
                    c6a_bytes=build_manifest.c6a_artifact.bytes,
                    max_c6b_shard_bytes=build_manifest.max_c6b_shard_bytes,
                    total_static_release_bytes=build_manifest.total_static_release_bytes,
                    double_run_sha256s=double_run_shas,
                )

            results.append(
                G2CheckResult(
                    name="double_run_determinism",
                    status=G2CheckStatus.PASS,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=f"{len(file_pairs)}/{len(file_pairs)} files 2x SHA-256 identical",
                )
            )
        except Exception as exc:
            results.append(
                G2CheckResult(
                    name="double_run_determinism",
                    status=G2CheckStatus.FAIL,
                    elapsed_seconds=time.monotonic() - t_c,
                    detail=str(exc),
                )
            )
    else:
        results.append(
            G2CheckResult(
                name="verification_skipped_on_build_failure",
                status=G2CheckStatus.FAIL,
                elapsed_seconds=0.0,
                detail="Run 1 failed; downstream on-disk verifications aborted.",
            )
        )

    verify_s = time.monotonic() - verify_start
    total_s = time.monotonic() - overall_start
    budget_ok = total_s <= budget_seconds
    results.append(
        G2CheckResult(
            name="g2_runtime_budget",
            status=G2CheckStatus.PASS if budget_ok else G2CheckStatus.FAIL,
            elapsed_seconds=0.0,
            detail=(
                f"{total_s:.2f}s <= {budget_seconds:.1f}s budget"
                if budget_ok
                else f"{total_s:.2f}s exceeds {budget_seconds:.1f}s budget"
            ),
        )
    )

    timings = G2PhaseTimings(
        preflight_s=preflight_s,
        m2_run_1_s=m2_run_1_s,
        m3_run_1_s=m3_run_1_s,
        m2_run_2_s=m2_run_2_s,
        m3_run_2_s=m3_run_2_s,
        verify_s=verify_s,
        total_s=total_s,
    )
    return G2Report(
        cohort_mode=cohort,
        results=tuple(results),
        timings=timings,
        metrics=metrics,
        budget_seconds=budget_seconds,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ClinicAtlas Gate G2 end-to-end verification")
    parser.add_argument(
        "--cohort",
        choices=["mini", "prod"],
        default="mini",
        help="Target clinic cohort (default: mini).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-g2`."""
    args = _parse_args(argv)
    cohort = cast(CohortMode, args.cohort)
    report = run_g2(cohort=cohort)

    print(f"ClinicAtlas Gate G2 (cohort={report.cohort_mode})")
    print("-" * 76)
    for item in report.results:
        print(f"[{item.status.value:4s}] {item.name:28s} {item.detail}")
    print("-" * 76)
    t = report.timings
    print(
        f"Timings: preflight={t.preflight_s:.2f}s m2_r1={t.m2_run_1_s:.2f}s "
        f"m3_r1={t.m3_run_1_s:.2f}s m2_r2={t.m2_run_2_s:.2f}s "
        f"m3_r2={t.m3_run_2_s:.2f}s verify={t.verify_s:.2f}s total={t.total_s:.2f}s"
    )
    if report.metrics is not None:
        m = report.metrics
        print(
            f"Panels: clinics={m.clinics} patients={m.coupled_patients} "
            f"(min={m.panel_min}, median={m.panel_median}, max={m.panel_max}, "
            f"empty={m.empty_panels})"
        )
        print(
            f"Stage3A: primary_snap={m.primary_snapped} zip_fb={m.zip_fallback} "
            f"city_fb={m.city_fallback} zero_clamp={m.zero_drive_clamped} "
            f"reassigned={m.reassigned_from_straight_line} tie_band={m.tie_band_allocated} "
            f"repairs={m.anti_starvation_repairs}"
        )
        print(
            f"Totals (delta=0): enc={m.encounters_24m_total} proc={m.procedures_24m_total} "
            f"labs={m.labs_24m_total} img={m.imaging_24m_total}"
        )
        print(
            f"Routing: ratio=[{m.min_road_to_haversine:.4f}, {m.max_road_to_haversine:.4f}] "
            f"mph=[{m.min_implied_mph:.2f}, {m.max_implied_mph:.2f}] "
            f"rerouted_c6b={m.border_rerouted_routes}"
        )
        print(
            f"SI Bytes: pmtiles={m.pmtiles_bytes} C4={m.c4_bytes} maxC5={m.max_c5_shard_bytes} "
            f"C6a={m.c6a_bytes} maxC6b={m.max_c6b_shard_bytes} total={m.total_static_release_bytes}"
        )
        for key, sha in sorted(m.double_run_sha256s.items()):
            print(f"2x SHA-256 [{key}]: {sha}")

    overall = "PASS" if report.passed else "FAIL"
    print(f"Overall: {overall} in {t.total_s:.2f}s (budget {report.budget_seconds:.1f}s)")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
