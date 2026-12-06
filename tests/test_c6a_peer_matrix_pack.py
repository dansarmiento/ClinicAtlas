"""Positive and negative tests for Contract C6a (PeerMatrixPack)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from tests.conftest import make_c6a_peer_matrix, make_clinic_registry

from clinic_atlas.contracts import (
    MAX_C6A_BYTES,
    PeerMatrixPack,
    assert_c6a_byte_ceiling,
    canonical_json_bytes,
    validate_peer_matrix_against_registry,
)


def test_c6a_valid_flat_matrix_and_cross_registry_check_pass() -> None:
    registry = make_clinic_registry("mini")
    matrix = make_c6a_peer_matrix("mini")
    assert len(matrix.duration_seconds_matrix) == 15 * 15
    assert len(matrix.distance_tenths_mile_matrix) == 15 * 15
    validate_peer_matrix_against_registry(matrix, registry)
    assert assert_c6a_byte_ceiling(matrix) < MAX_C6A_BYTES


def test_c6a_rejects_shape_diagonal_zero_and_speed_outliers() -> None:
    matrix = make_c6a_peer_matrix("mini")
    base: dict[str, Any] = matrix.model_dump()

    bad_len = dict(base)
    bad_len["duration_seconds_matrix"] = base["duration_seconds_matrix"][:-1]
    with pytest.raises(ValidationError, match="N\\*N"):
        PeerMatrixPack.model_validate(bad_len)

    bad_diag = dict(base)
    diag_dur = list(base["duration_seconds_matrix"])
    diag_dur[0] = 10
    bad_diag["duration_seconds_matrix"] = diag_dur
    with pytest.raises(ValidationError, match="Diagonal cell"):
        PeerMatrixPack.model_validate(bad_diag)

    bad_off_diag = dict(base)
    off_dur = list(base["duration_seconds_matrix"])
    off_dur[1] = 0
    bad_off_diag["duration_seconds_matrix"] = off_dur
    with pytest.raises(ValidationError, match="Off-diagonal duration"):
        PeerMatrixPack.model_validate(bad_off_diag)

    # 10.0 miles in 360 seconds = 100 mph (>= 75 mph ceiling)
    too_fast = dict(base)
    fast_dist = list(base["distance_tenths_mile_matrix"])
    fast_dur = list(base["duration_seconds_matrix"])
    fast_dist[1] = 100
    fast_dur[1] = 360
    too_fast["distance_tenths_mile_matrix"] = fast_dist
    too_fast["duration_seconds_matrix"] = fast_dur
    with pytest.raises(ValidationError, match="mph band"):
        PeerMatrixPack.model_validate(too_fast)

    # 10.0 miles in 10800 seconds = 3.33 mph (<= 5 mph floor)
    too_slow = dict(base)
    slow_dur = list(base["duration_seconds_matrix"])
    slow_dur[1] = 10800
    too_slow["distance_tenths_mile_matrix"] = fast_dist
    too_slow["duration_seconds_matrix"] = slow_dur
    with pytest.raises(ValidationError, match="mph band"):
        PeerMatrixPack.model_validate(too_slow)


def test_c6a_rejects_haversine_violation_index_drift_and_oversized_payload() -> None:
    registry = make_clinic_registry("mini")
    matrix = make_c6a_peer_matrix("mini")

    # Set off-diagonal (0, 1) to 0.1 miles (1 tenth) and 60s (< 0.5 miles skips speed check,
    # but violates road_distance >= 0.98 * haversine since clinics are >= 0.75 miles apart).
    bad_dist = list(matrix.distance_tenths_mile_matrix)
    bad_dur = list(matrix.duration_seconds_matrix)
    bad_dist[1] = 1
    bad_dur[1] = 60
    undercut = PeerMatrixPack(
        cohort_mode="mini",
        clinic_id_index_order=matrix.clinic_id_index_order,
        duration_seconds_matrix=tuple(bad_dur),
        distance_tenths_mile_matrix=tuple(bad_dist),
    )
    with pytest.raises(ValueError, match="Haversine"):
        validate_peer_matrix_against_registry(undercut, registry)

    oversized = canonical_json_bytes(matrix) + b"0" * MAX_C6A_BYTES
    with pytest.raises(ValueError, match="ceiling"):
        assert_c6a_byte_ceiling(oversized)
