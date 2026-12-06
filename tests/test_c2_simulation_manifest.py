"""Positive and negative tests for Contract C2 (SimulationManifest)."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError
from tests.conftest import SAMPLE_SHA256_A, make_simulation_manifest

from clinic_atlas.contracts import SimulationManifest, canonical_sort_city_batches


def test_c2_valid_manifest_passes() -> None:
    manifest = make_simulation_manifest()
    assert manifest.thread_pool_size == 1
    assert canonical_sort_city_batches(manifest.city_batch_specs[::-1]) == manifest.city_batch_specs


@pytest.mark.parametrize("bad_threads", [0, 2, 4, True, "1"])
def test_c2_rejects_thread_pool_size_not_one(bad_threads: object) -> None:
    payload = make_simulation_manifest().model_dump()
    payload["thread_pool_size"] = bad_threads
    with pytest.raises(ValidationError):
        SimulationManifest.model_validate(payload)


@pytest.mark.parametrize(
    "billing_table",
    ["claims", "claims_transactions", "payers", "payer_transitions", "claims.csv"],
)
def test_c2_rejects_excluded_billing_tables(billing_table: str) -> None:
    payload = make_simulation_manifest().model_dump()
    counts = dict(payload["table_row_counts"])
    hashes = dict(payload["output_table_hashes"])
    counts[billing_table] = 10
    hashes[billing_table] = SAMPLE_SHA256_A
    payload["table_row_counts"] = dict(sorted(counts.items()))
    payload["output_table_hashes"] = dict(sorted(hashes.items()))
    with pytest.raises(ValidationError, match="excluded"):
        SimulationManifest.model_validate(payload)


def test_c2_rejects_key_mismatch_unsorted_batches_and_bad_sha() -> None:
    payload = make_simulation_manifest().model_dump()
    mismatched = dict(payload)
    mismatched["output_table_hashes"] = {"conditions": SAMPLE_SHA256_A}
    with pytest.raises(ValidationError, match="identical key sets"):
        SimulationManifest.model_validate(mismatched)

    unsorted = dict(payload)
    unsorted["city_batch_specs"] = list(reversed(payload["city_batch_specs"]))
    with pytest.raises(ValidationError, match="canonically sorted"):
        SimulationManifest.model_validate(unsorted)

    bad_sha = dict(payload)
    bad_sha["input_clinic_registry_sha256"] = "not-a-sha256"
    with pytest.raises(ValidationError):
        SimulationManifest.model_validate(bad_sha)


def test_c2_rejects_drifted_determinism_pins_and_non_iso_dates() -> None:
    payload = make_simulation_manifest().model_dump()

    bad_seed = dict(payload)
    bad_seed["run_seed_master"] = 999999
    with pytest.raises(ValidationError, match="run_seed_master"):
        SimulationManifest.model_validate(bad_seed)

    for bad_date in (0, 1735689600, True, "2026-01-01T00:00:00", datetime(2026, 1, 1)):
        bad_dt = dict(payload)
        bad_dt["reference_cutoff_date"] = bad_date
        with pytest.raises(ValidationError):
            SimulationManifest.model_validate(bad_dt)

    wrong_cutoff = dict(payload)
    wrong_cutoff["reference_cutoff_date"] = "2025-12-31"
    with pytest.raises(ValidationError, match="reference_cutoff_date"):
        SimulationManifest.model_validate(wrong_cutoff)
