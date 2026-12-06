"""Positive and negative tests for Contract C5 (ClinicDashboardShard)."""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

import pytest
from pydantic import ValidationError
from tests.conftest import make_c5_dashboard_shard

from clinic_atlas.contracts import (
    MAX_C5_SHARD_BYTES,
    ClinicDashboardShard,
    assert_c5_byte_ceiling,
    canonical_json_bytes,
)


def test_c5_valid_shards_and_byte_ceiling_pass() -> None:
    mini = make_c5_dashboard_shard("mini")
    assert len(mini.nearest_15_peers) == 14
    assert mini.headline_kpis.direct_clinic_imaging_24m == 0
    assert mini.imaging_by_modality[1].total_count_24m == 0
    assert assert_c5_byte_ceiling(mini, mini.clinic_metadata.clinic_id) < MAX_C5_SHARD_BYTES

    prod = make_c5_dashboard_shard("prod")
    assert len(prod.nearest_15_peers) == 15
    assert assert_c5_byte_ceiling(prod, prod.clinic_metadata.clinic_id) < MAX_C5_SHARD_BYTES


def test_c5_rejects_kpi_reconciliation_and_imaging_drift() -> None:
    base: dict[str, Any] = make_c5_dashboard_shard("mini").model_dump()

    bad_pct = copy.deepcopy(base)
    bad_pct["headline_kpis"]["reassigned_from_straight_line_pct"] = 105.0
    with pytest.raises(ValidationError, match=r"100\.0"):
        ClinicDashboardShard.model_validate(bad_pct)

    bad_none_img = copy.deepcopy(base)
    bad_none_img["headline_kpis"]["direct_clinic_imaging_24m"] = None
    with pytest.raises(ValidationError):
        ClinicDashboardShard.model_validate(bad_none_img)

    bad_img_total = copy.deepcopy(base)
    bad_img_total["imaging_by_modality"][0]["total_count_24m"] = 99
    with pytest.raises(ValidationError, match="direct_count_24m \\+ referral_count_24m"):
        ClinicDashboardShard.model_validate(bad_img_total)

    bad_iso_patients = copy.deepcopy(base)
    bad_iso_patients["isochrone_10_20_30_geojson"]["features"][1]["properties"]["patient_count"] = (
        94
    )
    with pytest.raises(ValidationError, match="catchment_20m_patients"):
        ClinicDashboardShard.model_validate(bad_iso_patients)

    bad_demo_sum = copy.deepcopy(base)
    bad_demo_sum["panel_demographics"]["age_bands"]["0-17"] = 21
    bad_demo_sum["panel_demographics"]["sex_distribution"]["female"] = 67
    with pytest.raises(ValidationError, match="panel_size"):
        ClinicDashboardShard.model_validate(bad_demo_sum)


def test_c5_rejects_loinc_isochrone_peer_and_byte_ceiling_violations() -> None:
    shard = make_c5_dashboard_shard("mini")
    base: dict[str, Any] = shard.model_dump()

    bad_loinc = copy.deepcopy(base)
    bad_loinc["top_labs_by_loinc"][0]["category"] = "vital-signs"
    with pytest.raises(ValidationError):
        ClinicDashboardShard.model_validate(bad_loinc)

    bad_5dec_iso = copy.deepcopy(base)
    coords_list = bad_5dec_iso["isochrone_10_20_30_geojson"]["features"][0]["geometry"][
        "coordinates"
    ]
    ring = list(coords_list[0])
    ring[1] = [round(float(ring[1][0]) + 0.00001, 5), ring[1][1]]
    bad_5dec_iso["isochrone_10_20_30_geojson"]["features"][0]["geometry"]["coordinates"] = [ring]
    with pytest.raises(ValidationError, match="exceeding limit of 4"):
        ClinicDashboardShard.model_validate(bad_5dec_iso)

    non_monotonic_area = copy.deepcopy(base)
    non_monotonic_area["isochrone_10_20_30_geojson"]["features"][1]["properties"]["area_sq_km"] = (
        5.0
    )
    with pytest.raises(ValidationError, match="monotonic"):
        ClinicDashboardShard.model_validate(non_monotonic_area)

    self_peer = copy.deepcopy(base)
    self_peer["nearest_15_peers"][0]["peer_clinic_id"] = shard.clinic_metadata.clinic_id
    with pytest.raises(ValidationError, match="origin clinic_id"):
        ClinicDashboardShard.model_validate(self_peer)

    wrong_peer_count = copy.deepcopy(base)
    wrong_peer_count["nearest_15_peers"] = wrong_peer_count["nearest_15_peers"][:-1]
    with pytest.raises(ValidationError, match="Expected 14 nearest peers"):
        ClinicDashboardShard.model_validate(wrong_peer_count)

    oversized = canonical_json_bytes(shard) + b"x" * MAX_C5_SHARD_BYTES
    with pytest.raises(ValueError, match="ceiling"):
        assert_c5_byte_ceiling(oversized, shard.clinic_metadata.clinic_id)

    for bad_date in (0, "2024-01-01T00:00:00", datetime(2024, 1, 1)):
        bad_window = copy.deepcopy(base)
        bad_window["window_bounds"]["window_start_date"] = bad_date
        with pytest.raises(ValidationError):
            ClinicDashboardShard.model_validate(bad_window)
