"""Stage 1A-1C build orchestration and M1 uncached double-run determinism verification."""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from clinic_atlas.contracts.constants import PROD_CLINIC_COUNT
from clinic_atlas.contracts.manifest import (
    InputLockManifest,
    LockedAssetEntry,
    MilestoneId,
    resolve_scratch_asset_path,
    resolve_scratch_dir,
    validate_manifest_for_milestone,
)
from clinic_atlas.contracts.municipality import (
    MunicipalityNormalizationMap,
    validate_municipality_map_against_demographics,
)
from clinic_atlas.spatial.basemap import (
    PmTilesV3Header,
    verify_pmtiles_artifact,
    verify_style_json,
    write_neutral_light_style,
)
from clinic_atlas.spatial.config import (
    MINI_COHORT_CITIES,
    MINI_COHORT_PER_CITY,
    SpatialOutputPaths,
    default_spatial_output_root,
    resolve_spatial_output_paths,
    resolve_valhalla_config,
)
from clinic_atlas.spatial.curate import (
    CurationReport,
    curate_prod_registry,
    load_c1_registry_json,
    select_golden_mini_cohort,
    write_c1_registry_json,
)
from clinic_atlas.spatial.hcai import HcaiFilterStats, load_and_filter_hcai_clinics
from clinic_atlas.spatial.synthea_export import (
    SYNTHEA_FACILITY_COLUMNS,
    export_dual_synthea_facility_csvs,
    inspect_synthea_jar_provider_headers,
    verify_synthea_csv_parity,
)
from clinic_atlas.spatial.tiger import (
    MainlandLaPolygon,
    load_mainland_la_polygon,
    write_stripped_tiger_geojson,
)
from clinic_atlas.spatial.valhalla import HttpValhallaClient, ValhallaLocator


@dataclass(frozen=True, slots=True)
class SpatialBuildReceipt:
    """Outputs and SHA-256 checksums produced by a single Stage 1A-1C spatial build."""

    output_paths: SpatialOutputPaths
    hcai_stats: HcaiFilterStats
    curation_report: CurationReport
    artifact_sha256s: dict[str, str]
    c1_prod_canonical_sha256: str
    c1_mini_canonical_sha256: str


@dataclass(frozen=True, slots=True)
class M1VerificationReport:
    """Comprehensive Stage 1A-1C verification report including double-run determinism."""

    locked_asset_digests: dict[str, str]
    double_run_sha256s: dict[str, str]
    pmtiles_header: PmTilesV3Header
    prod_clinic_count: int
    mini_clinic_count: int
    style_violations: tuple[str, ...]


def compute_file_sha256(path: Path) -> str:
    """Compute streaming lowercase SHA-256 hex digest for any file on disk."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1_048_576):
            digest.update(chunk)
    return digest.hexdigest()


def _load_locked_manifest(repo_root: Path) -> InputLockManifest:
    manifest_path = repo_root / "manifests" / "input_lock.json"
    raw_obj: object = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest = InputLockManifest.model_validate(raw_obj)
    validate_manifest_for_milestone(manifest, MilestoneId.M1)
    return manifest


def _locked_asset_map(manifest: InputLockManifest) -> dict[str, LockedAssetEntry]:
    result: dict[str, LockedAssetEntry] = {}
    for entry in manifest.assets:
        if isinstance(entry, LockedAssetEntry):
            result[entry.asset_id] = entry
    return result


def verify_locked_assets_on_disk(
    repo_root: Path,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Verify all M1 LOCKED assets exist in scratch dir and match SHA-256 / OCI digests."""
    manifest = _load_locked_manifest(repo_root)
    verified: dict[str, str] = {}

    for entry in manifest.assets:
        if not isinstance(entry, LockedAssetEntry):
            raise ValueError(f"Asset '{entry.asset_id}' is not LOCKED.")
        asset_path = resolve_scratch_asset_path(repo_root, entry.expected_scratch_relpath, env)
        if not asset_path.is_file():
            raise FileNotFoundError(
                f"Locked asset '{entry.asset_id}' missing on disk: {asset_path}"
            )
        if entry.digest_kind == "sha256":
            actual = compute_file_sha256(asset_path)
            if actual != entry.sha256:
                raise ValueError(
                    f"Asset '{entry.asset_id}' SHA-256 mismatch: expected {entry.sha256}, "
                    f"got {actual}."
                )
            verified[entry.asset_id] = actual
        else:
            recorded = asset_path.read_text(encoding="utf-8").strip()
            if recorded != entry.sha256:
                raise ValueError(
                    f"Asset '{entry.asset_id}' OCI digest mismatch in {asset_path}: "
                    f"expected {entry.sha256}, got {recorded!r}."
                )
            verified[entry.asset_id] = recorded
    return verified


def _load_verified_municipality_map(
    repo_root: Path,
    demographics_path: Path,
) -> MunicipalityNormalizationMap:
    map_path = repo_root / "manifests" / "la_municipality_map.json"
    norm_map = MunicipalityNormalizationMap.model_validate(
        json.loads(map_path.read_text(encoding="utf-8"))
    )
    if norm_map.validation_mode != "OFFICIAL_SYNTHEA_JAR":
        raise ValueError(
            "manifests/la_municipality_map.json must be in 'OFFICIAL_SYNTHEA_JAR' mode "
            "before executing M1 spatial build."
        )
    _ = validate_municipality_map_against_demographics(norm_map, demographics_path)
    return norm_map


def run_spatial_build(
    repo_root: Path,
    output_root: Path | None = None,
    locator: ValhallaLocator | None = None,
    env: Mapping[str, str] | None = None,
    target_prod_count: int = PROD_CLINIC_COUNT,
    mini_per_city: int = MINI_COHORT_PER_CITY,
) -> SpatialBuildReceipt:
    """Execute deterministic Stage 1A-1C spatial build from locked off-repo assets."""
    resolved_repo = repo_root.resolve()
    _ = verify_locked_assets_on_disk(resolved_repo, env)
    manifest = _load_locked_manifest(resolved_repo)
    assets = _locked_asset_map(manifest)

    tiger_input = resolve_scratch_asset_path(
        resolved_repo, assets["tiger_la_mainland_polygon"].expected_scratch_relpath, env
    )
    hcai_input = resolve_scratch_asset_path(
        resolved_repo, assets["hcai_cdph_clinics_csv"].expected_scratch_relpath, env
    )
    demographics_input = resolve_scratch_asset_path(
        resolved_repo, assets["synthea_ca_demographics_csv"].expected_scratch_relpath, env
    )
    synthea_jar = resolve_scratch_asset_path(
        resolved_repo, assets["synthea_jar"].expected_scratch_relpath, env
    )

    norm_map = _load_verified_municipality_map(resolved_repo, demographics_input)
    tiger_polygon: MainlandLaPolygon = load_mainland_la_polygon(tiger_input)
    candidates, hcai_stats = load_and_filter_hcai_clinics(hcai_input, tiger_polygon, norm_map)

    active_locator = locator or HttpValhallaClient(resolve_valhalla_config(env))
    cohort_mode = "prod" if target_prod_count == PROD_CLINIC_COUNT else "mini"
    prod_registry, curation_report = curate_prod_registry(
        candidates=candidates,
        locator=active_locator,
        tiger_polygon=tiger_polygon,
        target_count=target_prod_count,
        cohort_mode=cohort_mode,
    )
    mini_registry = select_golden_mini_cohort(
        prod_registry=prod_registry,
        cities=MINI_COHORT_CITIES,
        per_city=mini_per_city,
    )

    jar_headers = inspect_synthea_jar_provider_headers(synthea_jar)
    primary_cols = jar_headers.get("primary_care_facilities", SYNTHEA_FACILITY_COLUMNS)
    urgent_cols = jar_headers.get("urgent_care_facilities", SYNTHEA_FACILITY_COLUMNS)

    paths = resolve_spatial_output_paths(
        output_root if output_root is not None else default_spatial_output_root(resolved_repo)
    )
    _ = write_stripped_tiger_geojson(tiger_polygon, paths.tiger_geojson)
    c1_prod_canonical_sha = write_c1_registry_json(prod_registry, paths.c1_prod)
    c1_mini_canonical_sha = write_c1_registry_json(mini_registry, paths.c1_mini)
    prod_csvs = export_dual_synthea_facility_csvs(
        prod_registry, paths.synthea_prod_dir, primary_cols, urgent_cols
    )
    mini_csvs = export_dual_synthea_facility_csvs(
        mini_registry, paths.synthea_mini_dir, primary_cols, urgent_cols
    )
    _ = write_neutral_light_style(paths.style_json)

    artifact_files: dict[str, Path] = {
        "tiger_geojson": paths.tiger_geojson,
        "c1_prod": paths.c1_prod,
        "c1_mini": paths.c1_mini,
        "synthea_prod_primary_care": prod_csvs["primary_care_facilities"],
        "synthea_prod_urgent_care": prod_csvs["urgent_care_facilities"],
        "synthea_mini_primary_care": mini_csvs["primary_care_facilities"],
        "synthea_mini_urgent_care": mini_csvs["urgent_care_facilities"],
        "style_json": paths.style_json,
    }
    artifact_sha256s = {
        key: compute_file_sha256(file_path) for key, file_path in artifact_files.items()
    }
    return SpatialBuildReceipt(
        output_paths=paths,
        hcai_stats=hcai_stats,
        curation_report=curation_report,
        artifact_sha256s=artifact_sha256s,
        c1_prod_canonical_sha256=c1_prod_canonical_sha,
        c1_mini_canonical_sha256=c1_mini_canonical_sha,
    )


def verify_m1_artifacts(
    repo_root: Path,
    locator_factory: Callable[[], ValhallaLocator] | None = None,
    env: Mapping[str, str] | None = None,
    output_root: Path | None = None,
    target_prod_count: int = PROD_CLINIC_COUNT,
    mini_per_city: int = MINI_COHORT_PER_CITY,
) -> M1VerificationReport:
    """Verify locked assets, uncached double-run SHA-256 parity, C1/Synthea, PMTiles, & style."""
    resolved_repo = repo_root.resolve()
    locked_digests = verify_locked_assets_on_disk(resolved_repo, env)
    manifest = _load_locked_manifest(resolved_repo)
    assets = _locked_asset_map(manifest)

    synthea_jar = resolve_scratch_asset_path(
        resolved_repo, assets["synthea_jar"].expected_scratch_relpath, env
    )
    jar_headers = inspect_synthea_jar_provider_headers(synthea_jar)

    committed_paths = resolve_spatial_output_paths(
        output_root if output_root is not None else default_spatial_output_root(resolved_repo)
    )
    committed_files: dict[str, Path] = {
        "tiger_geojson": committed_paths.tiger_geojson,
        "c1_prod": committed_paths.c1_prod,
        "c1_mini": committed_paths.c1_mini,
        "synthea_prod_primary_care": committed_paths.synthea_prod_dir
        / "primary_care_facilities.csv",
        "synthea_prod_urgent_care": committed_paths.synthea_prod_dir / "urgent_care_facilities.csv",
        "synthea_mini_primary_care": committed_paths.synthea_mini_dir
        / "primary_care_facilities.csv",
        "synthea_mini_urgent_care": committed_paths.synthea_mini_dir / "urgent_care_facilities.csv",
        "style_json": committed_paths.style_json,
    }
    for key, file_path in committed_files.items():
        if not file_path.is_file():
            raise FileNotFoundError(f"Expected committed M1 artifact '{key}' missing: {file_path}")

    committed_shas = {key: compute_file_sha256(path) for key, path in committed_files.items()}

    make_locator: Callable[[], ValhallaLocator] = locator_factory or (
        lambda: HttpValhallaClient(resolve_valhalla_config(env))
    )

    with tempfile.TemporaryDirectory(prefix="clinic_atlas_m1_verify_") as tmp_base:
        tmp_path = Path(tmp_base)
        run1 = run_spatial_build(
            resolved_repo,
            output_root=tmp_path / "run1",
            locator=make_locator(),
            env=env,
            target_prod_count=target_prod_count,
            mini_per_city=mini_per_city,
        )
        run2 = run_spatial_build(
            resolved_repo,
            output_root=tmp_path / "run2",
            locator=make_locator(),
            env=env,
            target_prod_count=target_prod_count,
            mini_per_city=mini_per_city,
        )

    for key in committed_files:
        sha_c = committed_shas[key]
        sha_1 = run1.artifact_sha256s[key]
        sha_2 = run2.artifact_sha256s[key]
        if not (sha_c == sha_1 == sha_2):
            raise ValueError(
                f"Double-run determinism mismatch for '{key}': "
                f"committed={sha_c}, run1={sha_1}, run2={sha_2}."
            )

    # Validate C1 registries, Shapely TIGER PIP, mini subset relationship, and Synthea CSV parity
    tiger_poly = load_mainland_la_polygon(committed_paths.tiger_geojson)
    prod_registry = load_c1_registry_json(committed_paths.c1_prod)
    mini_registry = load_c1_registry_json(committed_paths.c1_mini)

    prod_ids = {clinic.clinic_id for clinic in prod_registry.clinics}
    for clinic in prod_registry.clinics:
        if not tiger_poly.contains_point(clinic.raw_lat, clinic.raw_lon) or not (
            tiger_poly.contains_point(clinic.snapped_lat, clinic.snapped_lon)
        ):
            raise ValueError(
                f"Prod clinic '{clinic.clinic_id}' lies outside committed "
                "Mainland LA TIGER polygon."
            )

    for clinic in mini_registry.clinics:
        if clinic.clinic_id not in prod_ids:
            raise ValueError(f"Mini-cohort clinic '{clinic.clinic_id}' is not a member of prod C1.")

    verify_synthea_csv_parity(
        prod_registry,
        committed_files["synthea_prod_primary_care"],
        jar_headers["primary_care_facilities"],
        expected_facility_role="PRIMARY_CARE",
    )
    verify_synthea_csv_parity(
        prod_registry,
        committed_files["synthea_prod_urgent_care"],
        jar_headers["urgent_care_facilities"],
        expected_facility_role="URGENT_CARE",
    )
    verify_synthea_csv_parity(
        mini_registry,
        committed_files["synthea_mini_primary_care"],
        jar_headers["primary_care_facilities"],
        expected_facility_role="PRIMARY_CARE",
    )
    verify_synthea_csv_parity(
        mini_registry,
        committed_files["synthea_mini_urgent_care"],
        jar_headers["urgent_care_facilities"],
        expected_facility_role="URGENT_CARE",
    )

    pmtiles_path = resolve_scratch_asset_path(
        resolved_repo, assets["protomaps_pmtiles_build"].expected_scratch_relpath, env
    )
    pmtiles_header = verify_pmtiles_artifact(
        pmtiles_path,
        expected_sha256=assets["protomaps_pmtiles_build"].sha256,
    )

    scratch_root = resolve_scratch_dir(resolved_repo, env)
    style_violations = tuple(
        verify_style_json(
            committed_paths.style_json,
            staged_basemap_dir=scratch_root / "basemap",
        )
    )
    if style_violations:
        raise ValueError(f"MapLibre style.json verification failed: {'; '.join(style_violations)}")

    return M1VerificationReport(
        locked_asset_digests=locked_digests,
        double_run_sha256s=committed_shas,
        pmtiles_header=pmtiles_header,
        prod_clinic_count=len(prod_registry.clinics),
        mini_clinic_count=len(mini_registry.clinics),
        style_violations=style_violations,
    )
