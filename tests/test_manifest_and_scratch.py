"""Tests for Input Lock Manifest milestone state machine and off-repo scratch resolution."""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.conftest import SAMPLE_SHA256_A

from clinic_atlas.contracts import (
    InputLockManifest,
    MilestoneId,
    resolve_scratch_asset_path,
    resolve_scratch_dir,
    validate_manifest_for_milestone,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_repo_manifest_dict() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        (_REPO_ROOT / "manifests" / "input_lock.json").read_text(encoding="utf-8")
    )
    return raw


def test_repo_manifest_is_locked_at_m1_and_pending_manifest_blocks_m1() -> None:
    manifest = InputLockManifest.model_validate(_load_repo_manifest_dict())
    assert manifest.active_milestone == MilestoneId.M5
    assert len(manifest.assets) == 7
    assert all(entry.status == "LOCKED" for entry in manifest.assets)
    assert all(entry.required_by_milestone == MilestoneId.M1 for entry in manifest.assets)
    validate_manifest_for_milestone(manifest, MilestoneId.M0)
    validate_manifest_for_milestone(manifest, MilestoneId.M1)
    validate_manifest_for_milestone(manifest, MilestoneId.M2)
    validate_manifest_for_milestone(manifest, MilestoneId.M3)
    validate_manifest_for_milestone(manifest, MilestoneId.M4)
    validate_manifest_for_milestone(manifest, MilestoneId.M5)

    pending_payload = copy.deepcopy(_load_repo_manifest_dict())
    pending_payload["active_milestone"] = "M0"
    for entry in pending_payload["assets"]:
        entry["status"] = "PENDING_M1_CHECKPOINT"
        entry["sha256"] = None
        entry.pop("source_url", None)
        entry.pop("acquired_date", None)
        entry.pop("metadata", None)
    pending_manifest = InputLockManifest.model_validate(pending_payload)
    validate_manifest_for_milestone(pending_manifest, MilestoneId.M0)
    with pytest.raises(ValueError, match="blocked by unlocked assets"):
        validate_manifest_for_milestone(pending_manifest, MilestoneId.M1)


def test_manifest_passes_m1_when_all_assets_locked_and_rejects_bad_oci_digest() -> None:
    payload = copy.deepcopy(_load_repo_manifest_dict())
    for entry in payload["assets"]:
        entry["status"] = "LOCKED"
        entry["source_url"] = "https://example.invalid/pinned-asset"
        entry["acquired_date"] = "2026-12-06"
        entry["sha256"] = (
            f"sha256:{SAMPLE_SHA256_A}" if entry["digest_kind"] == "oci_digest" else SAMPLE_SHA256_A
        )

    locked = InputLockManifest.model_validate(payload)
    validate_manifest_for_milestone(locked, MilestoneId.M1)

    bad_oci = copy.deepcopy(payload)
    for entry in bad_oci["assets"]:
        if entry["digest_kind"] == "oci_digest":
            entry["sha256"] = SAMPLE_SHA256_A  # missing sha256: prefix
    with pytest.raises(ValidationError, match="oci_digest"):
        InputLockManifest.model_validate(bad_oci)


def test_resolve_scratch_dir_enforces_outside_repo_root(tmp_path: Path) -> None:
    fake_repo = tmp_path / "ClinicAtlas"
    fake_repo.mkdir()
    inside_repo = fake_repo / "scratch"
    inside_repo.mkdir()

    with pytest.raises(ValueError, match="strictly outside"):
        resolve_scratch_dir(fake_repo, {"CLINIC_ATLAS_SCRATCH_DIR": str(fake_repo)})
    with pytest.raises(ValueError, match="strictly outside"):
        resolve_scratch_dir(fake_repo, {"CLINIC_ATLAS_SCRATCH_DIR": str(inside_repo)})

    outside = tmp_path / "ClinicAtlas-scratch"
    resolved = resolve_scratch_dir(fake_repo, {"CLINIC_ATLAS_SCRATCH_DIR": str(outside)})
    assert resolved == outside.resolve()

    asset_target = resolve_scratch_asset_path(
        fake_repo,
        "raw/hcai/cdph_licensed_clinics.csv",
        {"CLINIC_ATLAS_SCRATCH_DIR": str(outside)},
    )
    assert asset_target == (outside.resolve() / "raw" / "hcai" / "cdph_licensed_clinics.csv")

    with pytest.raises(ValueError, match=r"\.\."):
        resolve_scratch_asset_path(
            fake_repo,
            "../ClinicAtlas/AGENTS.md",
            {"CLINIC_ATLAS_SCRATCH_DIR": str(outside)},
        )


def test_manifest_rejects_drifted_pins_non_iso_dates_and_unsafe_relpaths() -> None:
    payload = copy.deepcopy(_load_repo_manifest_dict())

    bad_seed = copy.deepcopy(payload)
    bad_seed["run_seed_master"] = 999999
    with pytest.raises(ValidationError, match="run_seed_master"):
        InputLockManifest.model_validate(bad_seed)

    for bad_date in (0, "2026-01-01T00:00:00", datetime(2026, 1, 1), "2025-12-31"):
        bad_dt = copy.deepcopy(payload)
        bad_dt["reference_cutoff_date"] = bad_date
        with pytest.raises(ValidationError):
            InputLockManifest.model_validate(bad_dt)

    for bad_rel in ("/etc/passwd", "../ClinicAtlas/AGENTS.md", "raw/./file.csv", r"raw\file.csv"):
        bad_asset = copy.deepcopy(payload)
        bad_asset["assets"][0]["expected_scratch_relpath"] = bad_rel
        with pytest.raises(ValidationError):
            InputLockManifest.model_validate(bad_asset)
