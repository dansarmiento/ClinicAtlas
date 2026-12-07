"""Layer 3 coupling configuration, thresholds, exceptions, and off-repo scratch paths."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from clinic_atlas.clinical.config import CohortMode
from clinic_atlas.contracts.constants import MAX_PMTILES_BYTES
from clinic_atlas.contracts.manifest import (
    InputLockManifest,
    resolve_scratch_asset_path,
    resolve_scratch_dir,
)

EXPECTED_VALHALLA_VERSION: str = "3.5.1"
DEFAULT_VALHALLA_WORKERS: int = 4
LOCATE_BATCH_SIZE: int = 100
MATRIX_MAX_BLOCK: int = 25
TOP_CANDIDATE_CLINICS: int = 10
TIE_BAND_SECONDS: int = 90
MAX_RESIDENTIAL_SNAP_OFFSET_METERS: float = 1000.0
MAX_FALLBACK_SNAP_OFFSET_METERS: float = 2000.0
MIN_EXCLUDE_ENDPOINT_DISTANCE_METERS: float = 250.0
MAX_ROUTE_EXCLUDE_ATTEMPTS: int = 24

ISOCHRONE_GENERALIZE_METERS: int = 250
ISOCHRONE_DENOISE: float = 1.0
ISOCHRONE_MIN_SLIVER_SQ_KM: float = 0.01
ISOCHRONE_SIMPLIFY_TOLERANCES: tuple[float, ...] = (
    0.001,
    0.002,
    0.003,
    0.005,
    0.008,
    0.012,
    0.0180,
)
ROUTE_SIMPLIFY_TOLERANCES: tuple[float, ...] = (
    0.0,
    0.00005,
    0.00010,
    0.00015,
    0.00025,
    0.00040,
    0.00060,
    0.00100,
    0.00150,
)

REQUIRED_VALHALLA_ACTIONS: frozenset[str] = frozenset(
    {"locate", "sources_to_targets", "route", "isochrone"}
)


class CouplingPreflightError(RuntimeError):
    """Raised when locked M1/M2 inputs or Valhalla service preconditions fail."""


class CouplingSnapError(RuntimeError):
    """Raised when residential /locate snapping or ZIP fallback fails."""


class CouplingRoutingError(RuntimeError):
    """Raised when Valhalla /sources_to_targets or /route checks fail."""


class CouplingIsochroneError(RuntimeError):
    """Raised when 10/20/30-minute isochrone quantization or PIP checks fail."""


class CouplingReconciliationError(ValueError):
    """Raised when post-coupling Two-Tier Zero-Delta reconciliation or hygiene fails."""


class CouplingDeterminismError(RuntimeError):
    """Raised when clean-scratch 2x coupling verification produces divergent digests."""


@dataclass(frozen=True, slots=True)
class CouplingPaths:
    """Resolved repository inputs and strictly off-repo scratch paths for Layer 3."""

    repo_root: Path
    scratch_root: Path
    primary_scratch_root: Path
    clinical_scratch_root: Path
    synthea_jar_path: Path
    pmtiles_path: Path

    @classmethod
    def resolve(
        cls,
        repo_root: Path,
        *,
        env: Mapping[str, str] | None = None,
        scratch_override: Path | None = None,
        primary_scratch_override: Path | None = None,
        clinical_scratch_override: Path | None = None,
    ) -> CouplingPaths:
        """Resolve repository inputs and strictly off-repo scratch directories."""
        resolved_repo = repo_root.expanduser().resolve()
        if scratch_override is not None:
            resolved_scratch = scratch_override.expanduser().resolve()
            if resolved_scratch == resolved_repo or resolved_scratch.is_relative_to(resolved_repo):
                raise ValueError(
                    f"Scratch directory '{resolved_scratch}' must reside strictly outside "
                    f"Git repository root '{resolved_repo}'."
                )
        else:
            resolved_scratch = None

        if primary_scratch_override is not None:
            resolved_primary = primary_scratch_override.expanduser().resolve()
            if resolved_primary == resolved_repo or resolved_primary.is_relative_to(resolved_repo):
                raise ValueError(
                    f"Scratch directory '{resolved_primary}' must reside strictly outside "
                    f"Git repository root '{resolved_repo}'."
                )
        elif resolved_scratch is not None:
            resolved_primary = resolved_scratch
        else:
            resolved_primary = resolve_scratch_dir(resolved_repo, env)

        if resolved_scratch is None:
            resolved_scratch = resolved_primary

        if clinical_scratch_override is not None:
            resolved_clinical = clinical_scratch_override.expanduser().resolve()
            if resolved_clinical == resolved_repo or resolved_clinical.is_relative_to(
                resolved_repo
            ):
                raise ValueError(
                    f"Scratch directory '{resolved_clinical}' must reside strictly outside "
                    f"Git repository root '{resolved_repo}'."
                )
        else:
            resolved_clinical = resolved_scratch

        _, jar_relpath = load_locked_asset_digest_and_relpath(resolved_repo, "synthea_jar")
        _, pmtiles_relpath = load_locked_asset_digest_and_relpath(
            resolved_repo, "protomaps_pmtiles_build"
        )
        use_primary_override = primary_scratch_override is not None or scratch_override is not None
        jar_path = (
            (resolved_primary / jar_relpath).resolve()
            if use_primary_override
            else resolve_scratch_asset_path(resolved_repo, jar_relpath, env)
        )
        pmtiles_path = (
            (resolved_primary / pmtiles_relpath).resolve()
            if use_primary_override
            else resolve_scratch_asset_path(resolved_repo, pmtiles_relpath, env)
        )
        return cls(
            repo_root=resolved_repo,
            scratch_root=resolved_scratch,
            primary_scratch_root=resolved_primary,
            clinical_scratch_root=resolved_clinical,
            synthea_jar_path=jar_path,
            pmtiles_path=pmtiles_path,
        )

    @property
    def input_lock_path(self) -> Path:
        return self.repo_root / "manifests" / "input_lock.json"

    def c1_registry_path(self, cohort: CohortMode) -> Path:
        return self.repo_root / "data" / "spatial" / f"c1_clinics_{cohort}.json"

    @property
    def tiger_geojson_path(self) -> Path:
        return self.repo_root / "data" / "spatial" / "la_county_mainland_no_islands.geojson"

    def clinical_root(self, cohort: CohortMode) -> Path:
        return self.clinical_scratch_root / "clinical" / cohort

    def clinical_duckdb_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "clinical_staging.duckdb"

    def clinical_c2_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "c2_simulation_manifest.json"

    def clinical_reconciliation_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "reconciliation_baseline.json"

    def coupling_root(self, cohort: CohortMode) -> Path:
        return self.scratch_root / "coupling" / cohort

    def coupling_duckdb_path(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "coupling_staging.duckdb"

    def c3_path(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "c3_spatial_coupling.json"

    def c4_path(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "c4_clinic_summary.geojson"

    def c5_dir(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "c5"

    def c5_shard_path(self, cohort: CohortMode, clinic_id: str) -> Path:
        return self.c5_dir(cohort) / f"{clinic_id}.json"

    def c6a_path(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "c6a_peer_matrix.json"

    def c6b_dir(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "c6b"

    def c6b_shard_path(self, cohort: CohortMode, clinic_id: str) -> Path:
        return self.c6b_dir(cohort) / f"{clinic_id}.json"

    def reconciliation_path(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "reconciliation_coupling.json"

    def build_manifest_path(self, cohort: CohortMode) -> Path:
        return self.coupling_root(cohort) / "build_manifest.json"

    def verify_run_root(self, cohort: CohortMode, run_index: int) -> Path:
        return self.scratch_root / "coupling" / f"verify_{cohort}" / f"run_{run_index}"

    @property
    def committed_mini_manifest_path(self) -> Path:
        return self.repo_root / "data" / "coupling" / "build_manifest_mini.json"

    @property
    def committed_mini_reconciliation_path(self) -> Path:
        return self.repo_root / "data" / "coupling" / "reconciliation_coupling_mini.json"


def _load_manifest(repo_root: Path) -> InputLockManifest:
    manifest_path = repo_root / "manifests" / "input_lock.json"
    if not manifest_path.is_file():
        raise CouplingPreflightError(f"Missing InputLockManifest: {manifest_path}")
    return InputLockManifest.model_validate(json.loads(manifest_path.read_text(encoding="utf-8")))


def load_locked_asset_digest_and_relpath(repo_root: Path, asset_id: str) -> tuple[str, str]:
    """Return (digest, expected_scratch_relpath) for a LOCKED asset in input_lock.json."""
    manifest = _load_manifest(repo_root)
    entry = next((item for item in manifest.assets if item.asset_id == asset_id), None)
    if entry is None or entry.status != "LOCKED":
        raise CouplingPreflightError(
            f"Asset '{asset_id}' must be LOCKED in manifests/input_lock.json."
        )
    return entry.sha256, entry.expected_scratch_relpath


def load_locked_pmtiles_metadata(repo_root: Path) -> tuple[str, str, int]:
    """Return (sha256, scratch_relpath, locked_bytes) for locked protomaps_pmtiles_build."""
    manifest = _load_manifest(repo_root)
    entry = next(
        (item for item in manifest.assets if item.asset_id == "protomaps_pmtiles_build"),
        None,
    )
    if entry is None or entry.status != "LOCKED":
        raise CouplingPreflightError(
            "Asset 'protomaps_pmtiles_build' must be LOCKED in manifests/input_lock.json."
        )
    raw_bytes = entry.metadata.get("bytes", "").strip()
    if not raw_bytes.isdigit():
        raise CouplingPreflightError(
            "Missing or invalid metadata.bytes on locked 'protomaps_pmtiles_build' asset."
        )
    locked_bytes = int(raw_bytes)
    if locked_bytes <= 0 or locked_bytes >= MAX_PMTILES_BYTES:
        raise CouplingPreflightError(
            f"Locked .pmtiles size {locked_bytes} violates (0, {MAX_PMTILES_BYTES}) SI ceiling."
        )
    return entry.sha256, entry.expected_scratch_relpath, locked_bytes


def load_locked_valhalla_version(repo_root: Path) -> str:
    """Return pinned Valhalla version from locked orbstack_valhalla_image asset."""
    manifest = _load_manifest(repo_root)
    entry = next(
        (item for item in manifest.assets if item.asset_id == "orbstack_valhalla_image"),
        None,
    )
    if entry is None or entry.status != "LOCKED":
        raise CouplingPreflightError(
            "Asset 'orbstack_valhalla_image' must be LOCKED in manifests/input_lock.json."
        )
    version = entry.metadata.get("valhalla_version", "").strip()
    if not version:
        raise CouplingPreflightError(
            "Missing metadata.valhalla_version on locked 'orbstack_valhalla_image'."
        )
    return version
