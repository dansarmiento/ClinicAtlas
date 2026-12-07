"""Input Lock Manifest discriminated union and off-repo scratch path contract."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from datetime import date
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from clinic_atlas.contracts.c2_simulation_manifest import ThreadPoolOne
from clinic_atlas.contracts.common import (
    NonEmptyStr,
    NonNegativeInt,
    OciDigest,
    Sha256Hex,
    StrictContractModel,
    StrictIsoDate,
)
from clinic_atlas.contracts.constants import (
    DEFAULT_SCRATCH_SUBPATH,
    PINNED_PYTHON_VERSION,
    PINNED_UV_MIN_VERSION,
    REFERENCE_CUTOFF_DATE,
    RUN_SEED_MASTER,
    SCRATCH_DIR_ENV_VAR,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_OCI_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _validate_scratch_relpath(value: str) -> str:
    if value.startswith("/") or value.endswith("/"):
        raise ValueError(f"Scratch relpath '{value}' must not start or end with '/'.")
    if "\\" in value:
        raise ValueError(f"Scratch relpath '{value}' must use POSIX forward slashes, not '\\'.")
    if _WIN_DRIVE_RE.match(value):
        raise ValueError(f"Scratch relpath '{value}' must not contain a Windows drive prefix.")
    if "//" in value:
        raise ValueError(f"Scratch relpath '{value}' must not contain empty path segments.")
    raw_parts = value.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts):
        raise ValueError(
            f"Scratch relpath '{value}' must not contain '.', '..', or empty segments."
        )
    posix = PurePosixPath(value)
    if posix.is_absolute() or any(part in {".", ".."} for part in posix.parts):
        raise ValueError(f"Invalid scratch relpath '{value}'.")
    return value


ScratchRelPath = Annotated[NonEmptyStr, AfterValidator(_validate_scratch_relpath)]


class MilestoneId(StrEnum):
    """Ordered ClinicAtlas delivery milestones."""

    M0 = "M0"
    M1 = "M1"
    M2 = "M2"
    M3 = "M3"
    M4 = "M4"
    M5 = "M5"


MILESTONE_ORDER: dict[MilestoneId, int] = {
    MilestoneId.M0: 0,
    MilestoneId.M1: 1,
    MilestoneId.M2: 2,
    MilestoneId.M3: 3,
    MilestoneId.M4: 4,
    MilestoneId.M5: 5,
}


class PendingAssetEntry(StrictContractModel):
    """External asset awaiting acquisition and digest locking at M0->M1 checkpoint."""

    asset_id: NonEmptyStr
    status: Literal["PENDING_M1_CHECKPOINT"]
    required_by_milestone: MilestoneId
    digest_kind: Literal["sha256", "oci_digest"]
    sha256: None = None
    expected_scratch_relpath: ScratchRelPath
    description: NonEmptyStr


class LockedAssetEntry(StrictContractModel):
    """External asset locked with an immutable cryptographic SHA-256 or OCI digest."""

    asset_id: NonEmptyStr
    status: Literal["LOCKED"]
    required_by_milestone: MilestoneId
    digest_kind: Literal["sha256", "oci_digest"]
    sha256: Sha256Hex | OciDigest
    source_url: NonEmptyStr
    acquired_date: StrictIsoDate
    expected_scratch_relpath: ScratchRelPath
    description: NonEmptyStr
    metadata: dict[NonEmptyStr, NonEmptyStr] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_digest_matches_kind(self) -> LockedAssetEntry:
        if self.digest_kind == "sha256" and not _SHA256_RE.fullmatch(self.sha256):
            raise ValueError(
                f"Asset '{self.asset_id}' requires 64-char hex sha256 digest, got '{self.sha256}'."
            )
        if self.digest_kind == "oci_digest" and not _OCI_DIGEST_RE.fullmatch(self.sha256):
            raise ValueError(
                f"Asset '{self.asset_id}' requires 'sha256:<64-hex>' oci_digest, "
                f"got '{self.sha256}'."
            )
        return self


AssetEntry = Annotated[PendingAssetEntry | LockedAssetEntry, Field(discriminator="status")]


class InputLockManifest(StrictContractModel):
    """JSON Input Lock Manifest governing determinism pins and external asset digests."""

    schema_version: Literal["1.0"] = "1.0"
    active_milestone: MilestoneId
    reference_cutoff_date: StrictIsoDate
    run_seed_master: NonNegativeInt
    thread_pool_size: ThreadPoolOne
    python_version: NonEmptyStr
    uv_min_version: NonEmptyStr
    scratch_dir_env_var: Literal["CLINIC_ATLAS_SCRATCH_DIR"]
    assets: tuple[AssetEntry, ...]

    @model_validator(mode="after")
    def _validate_manifest_structure(self) -> InputLockManifest:
        if self.reference_cutoff_date != date.fromisoformat(REFERENCE_CUTOFF_DATE):
            raise ValueError(
                f"reference_cutoff_date must equal '{REFERENCE_CUTOFF_DATE}', "
                f"got '{self.reference_cutoff_date.isoformat()}'."
            )
        if self.run_seed_master != RUN_SEED_MASTER:
            raise ValueError(
                f"run_seed_master must equal {RUN_SEED_MASTER}, got {self.run_seed_master}."
            )
        if not self.assets:
            raise ValueError("InputLockManifest.assets must not be empty.")
        ids = [entry.asset_id for entry in self.assets]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate asset_id in InputLockManifest.assets.")
        if ids != sorted(ids):
            raise ValueError("InputLockManifest.assets must be canonically sorted by asset_id.")
        return self


def validate_manifest_for_milestone(
    manifest: InputLockManifest,
    target_milestone: MilestoneId,
) -> None:
    """Enforce frozen M0 determinism pins and require LOCKED digests for target milestone."""
    if manifest.reference_cutoff_date.isoformat() != REFERENCE_CUTOFF_DATE:
        raise ValueError(
            f"reference_cutoff_date must equal '{REFERENCE_CUTOFF_DATE}', "
            f"got '{manifest.reference_cutoff_date.isoformat()}'."
        )
    if manifest.run_seed_master != RUN_SEED_MASTER:
        raise ValueError(
            f"run_seed_master must equal {RUN_SEED_MASTER}, got {manifest.run_seed_master}."
        )
    if manifest.python_version != PINNED_PYTHON_VERSION:
        raise ValueError(
            f"python_version must equal '{PINNED_PYTHON_VERSION}', got '{manifest.python_version}'."
        )
    if manifest.uv_min_version != PINNED_UV_MIN_VERSION:
        raise ValueError(
            f"uv_min_version must equal '{PINNED_UV_MIN_VERSION}', got '{manifest.uv_min_version}'."
        )

    target_rank = MILESTONE_ORDER[target_milestone]
    blocking = [
        entry.asset_id
        for entry in manifest.assets
        if MILESTONE_ORDER[entry.required_by_milestone] <= target_rank and entry.status != "LOCKED"
    ]
    if blocking:
        raise ValueError(
            f"Milestone {target_milestone.value} blocked by unlocked assets: {blocking}."
        )


def resolve_scratch_dir(
    repo_root: Path,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve CLINIC_ATLAS_SCRATCH_DIR and assert it sits strictly outside the Git repo root."""
    environ = os.environ if env is None else env
    raw_value = environ.get(SCRATCH_DIR_ENV_VAR, "").strip()
    candidate = Path(raw_value) if raw_value else Path.home().joinpath(*DEFAULT_SCRATCH_SUBPATH)

    resolved_repo = repo_root.expanduser().resolve()
    resolved_scratch = candidate.expanduser().resolve()

    if resolved_scratch == resolved_repo or resolved_scratch.is_relative_to(resolved_repo):
        raise ValueError(
            f"Scratch directory '{resolved_scratch}' must reside strictly outside "
            f"Git repository root '{resolved_repo}'."
        )
    return resolved_scratch


def resolve_scratch_asset_path(
    repo_root: Path,
    relpath: str,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Safely join and verify a relative asset path inside the off-repo scratch directory."""
    safe_rel = _validate_scratch_relpath(relpath)
    scratch_root = resolve_scratch_dir(repo_root, env)
    target = (scratch_root / safe_rel).resolve()
    if target == scratch_root or not target.is_relative_to(scratch_root):
        raise ValueError(
            f"Resolved scratch asset path '{target}' escaped scratch root '{scratch_root}'."
        )
    return target
