"""Offline schema, conservation, byte-ceiling & hygiene tests for committed M3 mini JSONs."""

from __future__ import annotations

import json
from pathlib import Path

from clinic_atlas.clinical.reconciliation import ReconciliationBaseline
from clinic_atlas.contracts import (
    MAX_C4_BYTES,
    MAX_C5_SHARD_BYTES,
    MAX_C6A_BYTES,
    MAX_C6B_SHARD_BYTES,
    MAX_PMTILES_BYTES,
    MAX_STATIC_RELEASE_BYTES,
    ClinicRegistry,
    SimulationManifest,
    canonical_sha256,
)
from clinic_atlas.coupling.stage3c import (
    CouplingBuildManifest,
    CouplingReconciliationReport,
    assert_coupling_hygiene_clean,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def test_committed_m3_mini_manifest_and_reconciliation_zero_delta() -> None:
    c1 = ClinicRegistry.model_validate(
        json.loads((_REPO_ROOT / "data" / "spatial" / "c1_clinics_mini.json").read_text("utf-8"))
    )
    c2 = SimulationManifest.model_validate(
        json.loads(
            (_REPO_ROOT / "data" / "clinical" / "c2_simulation_manifest_mini.json").read_text(
                "utf-8"
            )
        )
    )
    m2_rec = ReconciliationBaseline.model_validate(
        json.loads(
            (_REPO_ROOT / "data" / "clinical" / "reconciliation_baseline_mini.json").read_text(
                "utf-8"
            )
        )
    )

    build_manifest_path = _REPO_ROOT / "data" / "coupling" / "build_manifest_mini.json"
    rec_path = _REPO_ROOT / "data" / "coupling" / "reconciliation_coupling_mini.json"
    assert build_manifest_path.is_file()
    assert rec_path.is_file()

    manifest = CouplingBuildManifest.model_validate(
        json.loads(build_manifest_path.read_text("utf-8"))
    )
    rec = CouplingReconciliationReport.model_validate(json.loads(rec_path.read_text("utf-8")))

    assert_coupling_hygiene_clean(
        manifest, "committed build_manifest_mini", check_full_text_tokens=True
    )
    assert_coupling_hygiene_clean(
        rec, "committed reconciliation_coupling_mini", check_full_text_tokens=True
    )

    expected_c1_sha = canonical_sha256(c1)
    expected_c2_sha = canonical_sha256(c2)
    assert manifest.cohort_mode == "mini"
    assert manifest.input_c1_sha256 == expected_c1_sha
    assert manifest.input_c2_sha256 == expected_c2_sha
    assert rec.cohort_mode == "mini"
    assert rec.input_c1_sha256 == expected_c1_sha
    assert rec.input_c2_sha256 == expected_c2_sha

    assert len(manifest.c5_shards) == 15
    assert len(manifest.c6b_shards) == 15
    assert manifest.pmtiles_bytes < MAX_PMTILES_BYTES
    assert manifest.c4_artifact.bytes < MAX_C4_BYTES
    assert manifest.max_c5_shard_bytes < MAX_C5_SHARD_BYTES
    assert manifest.c6a_artifact.bytes < MAX_C6A_BYTES
    assert manifest.max_c6b_shard_bytes < MAX_C6B_SHARD_BYTES
    assert manifest.total_static_release_bytes < MAX_STATIC_RELEASE_BYTES

    assert len(rec.tier1_clinics) == 15
    assert rec.empty_panel_count == 0
    t2 = m2_rec.tier2_countywide
    assert rec.tier2_patients_coupled == t2.total_staged_patients == 1050
    assert rec.tier2_encounters.delta == 0
    assert rec.tier2_encounters.post_coupling_total_24m == t2.encounters_24m.staged_24m_grand_total
    assert rec.tier2_procedures.delta == 0
    assert (
        rec.tier2_procedures.post_coupling_total_24m
        == t2.procedures_24m_reconciled.staged_24m_grand_total
    )
    assert rec.tier2_labs.delta == 0
    assert rec.tier2_labs.post_coupling_total_24m == t2.labs_24m.staged_24m_grand_total
    assert rec.tier2_imaging.delta == 0
    assert rec.tier2_imaging.post_coupling_total_24m == t2.imaging_24m.staged_24m_grand_total
