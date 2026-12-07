"""Layer 3 preflight, coupling build orchestration, and 2x clean-scratch verification."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from clinic_atlas.clinical.config import CohortMode
from clinic_atlas.clinical.reconciliation import ReconciliationBaseline
from clinic_atlas.contracts import (
    MAX_PMTILES_BYTES,
    ClinicDashboardShard,
    ClinicRegistry,
    ClinicRouteShard,
    ClinicSummaryGeoJSON,
    PeerMatrixPack,
    SimulationManifest,
    SpatialCouplingTable,
    canonical_sha256,
)
from clinic_atlas.coupling.config import (
    DEFAULT_VALHALLA_WORKERS,
    REQUIRED_VALHALLA_ACTIONS,
    CouplingDeterminismError,
    CouplingPaths,
    CouplingPreflightError,
    load_locked_asset_digest_and_relpath,
    load_locked_pmtiles_metadata,
    load_locked_valhalla_version,
)
from clinic_atlas.coupling.stage3a import (
    load_mainland_zip_catalog,
    resolve_clinic_routing_coords,
    run_stage3a,
)
from clinic_atlas.coupling.stage3b import (
    build_c6a_peer_matrix,
    build_c6b_route_shards,
    compute_nearest_peers_by_clinic,
    fetch_and_clip_all_isochrones,
)
from clinic_atlas.coupling.stage3c import (
    CouplingBuildManifest,
    CouplingReconciliationReport,
    assert_coupling_hygiene_clean,
    run_stage3c,
)
from clinic_atlas.coupling.valhalla_client import CouplingValhallaClient, HttpCouplingValhallaClient
from clinic_atlas.spatial.tiger import MainlandLaPolygon, load_mainland_la_polygon


@dataclass(frozen=True, slots=True)
class CouplingPreflightReport:
    """Verified preconditions for running Layer 3 Valhalla coupling."""

    cohort_mode: CohortMode
    valhalla_version: str
    clinic_count: int
    pmtiles_bytes: int
    pmtiles_sha256: str
    synthea_jar_sha256: str
    c1_sha256: str
    c2_sha256: str


@dataclass(frozen=True, slots=True)
class CouplingBuildReceipt:
    """Outputs and canonical digests from a single Layer 3 coupling build."""

    cohort_mode: CohortMode
    c3: SpatialCouplingTable
    c4: ClinicSummaryGeoJSON
    c5_shards: dict[str, ClinicDashboardShard]
    c6a: PeerMatrixPack
    c6b_shards: dict[str, ClinicRouteShard]
    reconciliation: CouplingReconciliationReport
    build_manifest: CouplingBuildManifest
    c3_sha256: str
    c4_sha256: str
    c6a_sha256: str
    reconciliation_sha256: str
    build_manifest_sha256: str


@dataclass(frozen=True, slots=True)
class CouplingVerifyReport:
    """2x clean-scratch bitwise determinism report for Layer 3 coupling."""

    cohort_mode: CohortMode
    double_run_sha256s: dict[str, str]
    clinic_count: int
    coupled_patients: int
    total_static_release_bytes: int


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _write_pretty_model(
    model: CouplingBuildManifest | CouplingReconciliationReport,
    path: Path,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(model.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


def _load_c1_and_tiger(
    paths: CouplingPaths,
    cohort: CohortMode,
) -> tuple[ClinicRegistry, str, MainlandLaPolygon]:
    c1_path = paths.c1_registry_path(cohort)
    if not c1_path.is_file():
        raise CouplingPreflightError(f"Missing C1 registry JSON: {c1_path}")
    registry = ClinicRegistry.model_validate(json.loads(c1_path.read_text(encoding="utf-8")))
    if registry.cohort_mode != cohort:
        raise CouplingPreflightError(
            f"C1 cohort_mode mismatch: expected '{cohort}', got '{registry.cohort_mode}'."
        )
    tiger = load_mainland_la_polygon(paths.tiger_geojson_path)
    return registry, canonical_sha256(registry), tiger


def _verify_valhalla_ready(
    repo_root: Path,
    client: CouplingValhallaClient,
) -> str:
    expected_version = load_locked_valhalla_version(repo_root)
    status = client.check_status()
    actual_version = str(status.get("version") or "").strip()
    if actual_version != expected_version:
        raise CouplingPreflightError(
            f"Valhalla version mismatch: expected '{expected_version}', got '{actual_version}'."
        )
    actions_raw = status.get("available_actions")
    actions: set[str] = (
        {str(item) for item in cast("list[object]", actions_raw)}
        if isinstance(actions_raw, list)
        else set()
    )
    missing_actions = sorted(REQUIRED_VALHALLA_ACTIONS - actions)
    if missing_actions:
        raise CouplingPreflightError(f"Valhalla missing required actions: {missing_actions}")
    return actual_version


def _verify_locked_assets(
    paths: CouplingPaths,
    *,
    verify_digests: bool,
) -> tuple[str, str, int]:
    expected_jar_sha, _ = load_locked_asset_digest_and_relpath(paths.repo_root, "synthea_jar")
    if not paths.synthea_jar_path.is_file():
        raise CouplingPreflightError(f"Locked Synthea JAR missing: {paths.synthea_jar_path}")
    if verify_digests:
        actual_jar_sha = _sha256_file(paths.synthea_jar_path)
        if actual_jar_sha != expected_jar_sha:
            raise CouplingPreflightError(
                f"Synthea JAR SHA-256 mismatch: expected {expected_jar_sha}, got {actual_jar_sha}."
            )

    expected_pm_sha, _, expected_pm_bytes = load_locked_pmtiles_metadata(paths.repo_root)
    if not paths.pmtiles_path.is_file():
        raise CouplingPreflightError(f"Locked .pmtiles basemap missing: {paths.pmtiles_path}")
    actual_pm_bytes = paths.pmtiles_path.stat().st_size
    if actual_pm_bytes <= 0 or actual_pm_bytes >= MAX_PMTILES_BYTES:
        raise CouplingPreflightError(
            f".pmtiles size {actual_pm_bytes} bytes violates (0, {MAX_PMTILES_BYTES})."
        )
    if verify_digests:
        if actual_pm_bytes != expected_pm_bytes:
            raise CouplingPreflightError(
                f".pmtiles byte size mismatch: expected {expected_pm_bytes}, got {actual_pm_bytes}."
            )
        actual_pm_sha = _sha256_file(paths.pmtiles_path)
        if actual_pm_sha != expected_pm_sha:
            raise CouplingPreflightError(
                f".pmtiles SHA-256 mismatch: expected {expected_pm_sha}, got {actual_pm_sha}."
            )
    return expected_jar_sha, expected_pm_sha, actual_pm_bytes


def _load_m2_inputs(
    paths: CouplingPaths,
    cohort: CohortMode,
    c1_sha256: str,
) -> tuple[SimulationManifest, str, ReconciliationBaseline | None]:
    c2_path = paths.clinical_c2_path(cohort)
    db_path = paths.clinical_duckdb_path(cohort)
    if not c2_path.is_file():
        raise CouplingPreflightError(f"M2 C2 manifest missing: {c2_path}")
    if not db_path.is_file():
        raise CouplingPreflightError(f"M2 clinical staging DuckDB missing: {db_path}")

    c2_manifest = SimulationManifest.model_validate(json.loads(c2_path.read_text(encoding="utf-8")))
    if c2_manifest.input_clinic_registry_sha256 != c1_sha256:
        raise CouplingPreflightError(
            "M2 C2 manifest input_clinic_registry_sha256 disagrees with C1 registry."
        )
    rec_path = paths.clinical_reconciliation_path(cohort)
    m2_rec: ReconciliationBaseline | None = None
    if rec_path.is_file():
        m2_rec = ReconciliationBaseline.model_validate(json.loads(rec_path.read_text("utf-8")))
    return c2_manifest, canonical_sha256(c2_manifest), m2_rec


def run_coupling_preflight(
    repo_root: Path,
    cohort: CohortMode = "mini",
    *,
    valhalla_client: CouplingValhallaClient | None = None,
    env: Mapping[str, str] | None = None,
    scratch_override: Path | None = None,
    primary_scratch_override: Path | None = None,
    clinical_scratch_override: Path | None = None,
    verify_asset_digests: bool = True,
) -> CouplingPreflightReport:
    """Verify locked M1/M2 inputs, .pmtiles, Synthea JAR ZIP catalog, and Valhalla 3.5.1."""
    paths = CouplingPaths.resolve(
        repo_root,
        env=env,
        scratch_override=scratch_override,
        primary_scratch_override=primary_scratch_override,
        clinical_scratch_override=clinical_scratch_override,
    )
    registry, c1_sha256, tiger = _load_c1_and_tiger(paths, cohort)
    jar_sha, pmtiles_sha, pmtiles_bytes = _verify_locked_assets(
        paths, verify_digests=verify_asset_digests
    )
    load_mainland_zip_catalog(paths.synthea_jar_path, tiger)
    _, c2_sha256, _ = _load_m2_inputs(paths, cohort, c1_sha256)

    owns_client = valhalla_client is None
    client: CouplingValhallaClient = (
        valhalla_client if valhalla_client is not None else HttpCouplingValhallaClient()
    )
    try:
        valhalla_version = _verify_valhalla_ready(paths.repo_root, client)
        return CouplingPreflightReport(
            cohort_mode=cohort,
            valhalla_version=valhalla_version,
            clinic_count=len(registry.clinics),
            pmtiles_bytes=pmtiles_bytes,
            pmtiles_sha256=pmtiles_sha,
            synthea_jar_sha256=jar_sha,
            c1_sha256=c1_sha256,
            c2_sha256=c2_sha256,
        )
    finally:
        if owns_client and isinstance(client, HttpCouplingValhallaClient):
            client.close()


def run_coupling_build(
    repo_root: Path,
    cohort: CohortMode = "mini",
    *,
    scratch_override: Path | None = None,
    primary_scratch_override: Path | None = None,
    clinical_scratch_override: Path | None = None,
    valhalla_client: CouplingValhallaClient | None = None,
    sync_committed_mini: bool = False,
    env: Mapping[str, str] | None = None,
    verify_asset_digests: bool = True,
    valhalla_workers: int | None = None,
) -> CouplingBuildReceipt:
    """Execute Stage 3A -> Stage 3B -> Stage 3C and write off-repo M3 artifacts."""
    paths = CouplingPaths.resolve(
        repo_root,
        env=env,
        scratch_override=scratch_override,
        primary_scratch_override=primary_scratch_override,
        clinical_scratch_override=clinical_scratch_override,
    )
    registry, c1_sha256, tiger = _load_c1_and_tiger(paths, cohort)
    _, pmtiles_sha, pmtiles_bytes = _verify_locked_assets(
        paths, verify_digests=verify_asset_digests
    )
    _, c2_sha256, m2_rec = _load_m2_inputs(paths, cohort, c1_sha256)

    effective_workers = (
        valhalla_workers
        if valhalla_workers is not None
        else (DEFAULT_VALHALLA_WORKERS if valhalla_client is None else 1)
    )
    if isinstance(effective_workers, bool) or effective_workers < 1:
        raise ValueError(f"valhalla_workers must be >= 1, got {effective_workers!r}.")

    owns_client = valhalla_client is None
    client: CouplingValhallaClient = (
        valhalla_client if valhalla_client is not None else HttpCouplingValhallaClient()
    )
    try:
        valhalla_version = _verify_valhalla_ready(paths.repo_root, client)
        zip_catalog = load_mainland_zip_catalog(paths.synthea_jar_path, tiger)

        # Clean output root so stale shards from prior runs never linger.
        out_root = paths.coupling_root(cohort)
        if out_root.exists():
            shutil.rmtree(out_root)
        out_root.mkdir(parents=True, exist_ok=True)

        # Resolve runtime bidirectional-reachable public road anchors for service-road clinics.
        clinic_routing_coords = resolve_clinic_routing_coords(registry, tiger, client)

        # Stage 3A: Residential snapping + ZIP fallback + 90s tie-band attribution -> C3
        stage3a_res = run_stage3a(
            paths.clinical_duckdb_path(cohort),
            registry,
            tiger,
            zip_catalog,
            client,
            clinic_routing_coords=clinic_routing_coords,
        )

        # Stage 3B: C6a peer matrix, C6b precision-5 routes, and clipped 4-dec isochrones
        c6a_matrix, c6a_telemetry = build_c6a_peer_matrix(
            registry,
            client,
            max_workers=effective_workers,
            clinic_routing_coords=clinic_routing_coords,
        )
        nearest_peers = compute_nearest_peers_by_clinic(registry, c6a_matrix)
        c6b_shards, c6b_telemetry = build_c6b_route_shards(
            registry,
            nearest_peers,
            client,
            max_workers=effective_workers,
            clinic_routing_coords=clinic_routing_coords,
        )
        raw_isochrones = fetch_and_clip_all_isochrones(
            registry.clinics,
            tiger,
            client,
            max_workers=effective_workers,
            clinic_routing_coords=clinic_routing_coords,
        )
    finally:
        if owns_client and isinstance(client, HttpCouplingValhallaClient):
            client.close()

    # Stage 3C: Post-coupling DuckDB re-aggregation, C4/C5, zero-delta reconciliation & manifest
    stage3c_res = run_stage3c(
        paths=paths,
        cohort=cohort,
        registry=registry,
        c1_sha256=c1_sha256,
        c2_sha256=c2_sha256,
        pmtiles_sha256=pmtiles_sha,
        pmtiles_bytes=pmtiles_bytes,
        valhalla_version=valhalla_version,
        stage3a_result=stage3a_res,
        c6a_matrix=c6a_matrix,
        c6a_telemetry=c6a_telemetry,
        c6b_shards=c6b_shards,
        c6b_telemetry=c6b_telemetry,
        nearest_peers_by_clinic=nearest_peers,
        raw_isochrones_by_clinic=raw_isochrones,
        m2_reconciliation=m2_rec,
    )

    if sync_committed_mini and cohort == "mini":
        assert_coupling_hygiene_clean(
            stage3c_res.build_manifest, "committed M3 build_manifest", check_full_text_tokens=True
        )
        assert_coupling_hygiene_clean(
            stage3c_res.reconciliation,
            "committed M3 reconciliation_coupling",
            check_full_text_tokens=True,
        )
        _write_pretty_model(stage3c_res.build_manifest, paths.committed_mini_manifest_path)
        _write_pretty_model(stage3c_res.reconciliation, paths.committed_mini_reconciliation_path)

    return CouplingBuildReceipt(
        cohort_mode=cohort,
        c3=stage3a_res.coupling_table,
        c4=stage3c_res.c4_geojson,
        c5_shards=stage3c_res.c5_shards,
        c6a=c6a_matrix,
        c6b_shards=c6b_shards,
        reconciliation=stage3c_res.reconciliation,
        build_manifest=stage3c_res.build_manifest,
        c3_sha256=canonical_sha256(stage3a_res.coupling_table),
        c4_sha256=canonical_sha256(stage3c_res.c4_geojson),
        c6a_sha256=canonical_sha256(c6a_matrix),
        reconciliation_sha256=canonical_sha256(stage3c_res.reconciliation),
        build_manifest_sha256=canonical_sha256(stage3c_res.build_manifest),
    )


def verify_coupling_determinism(
    repo_root: Path,
    cohort: CohortMode = "mini",
    *,
    valhalla_client_factory: Callable[[], CouplingValhallaClient] | None = None,
    env: Mapping[str, str] | None = None,
    scratch_override: Path | None = None,
    check_committed_mini: bool = True,
    verify_asset_digests: bool = True,
) -> CouplingVerifyReport:
    """Execute 2x wiped clean-scratch coupling builds and assert 100% SHA-256 parity."""
    paths = CouplingPaths.resolve(repo_root, env=env, scratch_override=scratch_override)
    factory: Callable[[], CouplingValhallaClient] = (
        valhalla_client_factory
        if valhalla_client_factory is not None
        else HttpCouplingValhallaClient
    )
    run_1_root = paths.verify_run_root(cohort, 1)
    run_2_root = paths.verify_run_root(cohort, 2)
    for run_root in (run_1_root, run_2_root):
        if run_root.exists():
            shutil.rmtree(run_root)
        run_root.mkdir(parents=True, exist_ok=True)

    receipt_1 = run_coupling_build(
        paths.repo_root,
        cohort,
        scratch_override=run_1_root,
        primary_scratch_override=paths.primary_scratch_root,
        clinical_scratch_override=paths.clinical_scratch_root,
        valhalla_client=factory(),
        sync_committed_mini=False,
        env=env,
        verify_asset_digests=verify_asset_digests,
    )
    receipt_2 = run_coupling_build(
        paths.repo_root,
        cohort,
        scratch_override=run_2_root,
        primary_scratch_override=paths.primary_scratch_root,
        clinical_scratch_override=paths.clinical_scratch_root,
        valhalla_client=factory(),
        sync_committed_mini=False,
        env=env,
        verify_asset_digests=verify_asset_digests,
    )

    pairs = (
        ("c3", receipt_1.c3_sha256, receipt_2.c3_sha256),
        ("c4", receipt_1.c4_sha256, receipt_2.c4_sha256),
        ("c6a", receipt_1.c6a_sha256, receipt_2.c6a_sha256),
        ("reconciliation", receipt_1.reconciliation_sha256, receipt_2.reconciliation_sha256),
        ("build_manifest", receipt_1.build_manifest_sha256, receipt_2.build_manifest_sha256),
    )
    for label, sha1, sha2 in pairs:
        if sha1 != sha2:
            raise CouplingDeterminismError(
                f"M3 {label} SHA-256 diverged between Run 1 and Run 2: {sha1} vs {sha2}."
            )

    run_1_paths = CouplingPaths.resolve(
        paths.repo_root,
        scratch_override=run_1_root,
        primary_scratch_override=paths.primary_scratch_root,
    )
    run_2_paths = CouplingPaths.resolve(
        paths.repo_root,
        scratch_override=run_2_root,
        primary_scratch_override=paths.primary_scratch_root,
    )
    for cid in sorted(receipt_1.c5_shards):
        if _sha256_file(run_1_paths.c5_shard_path(cohort, cid)) != _sha256_file(
            run_2_paths.c5_shard_path(cohort, cid)
        ):
            raise CouplingDeterminismError(f"C5 shard '{cid}' bytes diverged between Run 1 and 2.")
        if _sha256_file(run_1_paths.c6b_shard_path(cohort, cid)) != _sha256_file(
            run_2_paths.c6b_shard_path(cohort, cid)
        ):
            raise CouplingDeterminismError(f"C6b shard '{cid}' bytes diverged between Run 1 and 2.")

    if check_committed_mini and cohort == "mini":
        committed_manifest_path = paths.committed_mini_manifest_path
        committed_rec_path = paths.committed_mini_reconciliation_path
        if not committed_manifest_path.is_file():
            raise CouplingDeterminismError(
                f"Committed verification artifact missing: {committed_manifest_path}"
            )
        if not committed_rec_path.is_file():
            raise CouplingDeterminismError(
                f"Committed verification artifact missing: {committed_rec_path}"
            )
        committed_manifest = CouplingBuildManifest.model_validate(
            json.loads(committed_manifest_path.read_text(encoding="utf-8"))
        )
        assert_coupling_hygiene_clean(committed_manifest, "committed M3 build_manifest")
        if canonical_sha256(committed_manifest) != receipt_1.build_manifest_sha256:
            raise CouplingDeterminismError(
                "Committed data/coupling/build_manifest_mini.json canonical SHA-256 disagrees "
                "with clean-scratch Run 1."
            )
        if _sha256_file(committed_manifest_path) != _sha256_file(
            run_1_paths.build_manifest_path("mini")
        ):
            raise CouplingDeterminismError(
                "Committed data/coupling/build_manifest_mini.json file bytes disagree with Run 1."
            )

        committed_rec = CouplingReconciliationReport.model_validate(
            json.loads(committed_rec_path.read_text(encoding="utf-8"))
        )
        assert_coupling_hygiene_clean(committed_rec, "committed M3 reconciliation_coupling")
        if canonical_sha256(committed_rec) != receipt_1.reconciliation_sha256:
            raise CouplingDeterminismError(
                "Committed data/coupling/reconciliation_coupling_mini.json canonical SHA-256 "
                "disagrees with clean-scratch Run 1."
            )
        if _sha256_file(committed_rec_path) != _sha256_file(
            run_1_paths.reconciliation_path("mini")
        ):
            raise CouplingDeterminismError(
                "Committed data/coupling/reconciliation_coupling_mini.json file bytes disagree "
                "with Run 1."
            )

    return CouplingVerifyReport(
        cohort_mode=cohort,
        double_run_sha256s={
            "build_manifest": receipt_1.build_manifest_sha256,
            "c3": receipt_1.c3_sha256,
            "c4": receipt_1.c4_sha256,
            "c6a": receipt_1.c6a_sha256,
            "reconciliation_coupling": receipt_1.reconciliation_sha256,
        },
        clinic_count=len(receipt_1.c5_shards),
        coupled_patients=receipt_1.reconciliation.tier2_patients_coupled,
        total_static_release_bytes=receipt_1.build_manifest.total_static_release_bytes,
    )
