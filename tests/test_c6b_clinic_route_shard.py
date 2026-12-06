"""Positive and negative tests for Contract C6b (ClinicRouteShard)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from tests.conftest import make_c5_dashboard_shard, make_c6b_route_shard

from clinic_atlas.contracts import (
    MAX_C6B_SHARD_BYTES,
    ClinicRouteShard,
    assert_c6b_byte_ceiling,
    canonical_json_bytes,
    encode_polyline,
    validate_route_shard_against_dashboard,
)


def test_c6b_valid_route_shard_and_c5_coverage_pass() -> None:
    dashboard = make_c5_dashboard_shard("mini")
    shard = make_c6b_route_shard("mini")
    assert shard.polyline_precision == 5
    validate_route_shard_against_dashboard(shard, dashboard)
    assert assert_c6b_byte_ceiling(shard, shard.origin_clinic_id) < MAX_C6B_SHARD_BYTES


@pytest.mark.parametrize("bad_precision", [4, 6, True])
def test_c6b_rejects_wrong_polyline_precision(bad_precision: object) -> None:
    base: dict[str, Any] = make_c6b_route_shard("mini").model_dump()
    base["polyline_precision"] = bad_precision
    with pytest.raises(ValidationError):
        ClinicRouteShard.model_validate(base)


def test_c6b_rejects_malformed_catalina_self_and_c5_mismatch() -> None:
    dashboard = make_c5_dashboard_shard("mini")
    shard = make_c6b_route_shard("mini")
    base: dict[str, Any] = shard.model_dump()

    bad_poly = dict(base)
    bad_routes = dict(base["peer_polylines"])
    first_peer = next(iter(bad_routes))
    bad_routes[first_peer] = encode_polyline([(34.05223, -118.24368), (33.3428, -118.3282)], 5)
    bad_poly["peer_polylines"] = bad_routes
    with pytest.raises(ValidationError, match="Santa Catalina"):
        ClinicRouteShard.model_validate(bad_poly)

    empty_poly = dict(base)
    empty_routes = dict(base["peer_polylines"])
    empty_routes[first_peer] = ""
    empty_poly["peer_polylines"] = empty_routes
    with pytest.raises(ValidationError):
        ClinicRouteShard.model_validate(empty_poly)

    overflow_poly = dict(base)
    overflow_routes = dict(base["peer_polylines"])
    overflow_routes[first_peer] = ("~" * 250 + "?") * 4
    overflow_poly["peer_polylines"] = overflow_routes
    with pytest.raises(ValidationError, match="overflow"):
        ClinicRouteShard.model_validate(overflow_poly)

    # Mismatched peer key against C5.nearest_15_peers
    mismatched_routes = dict(base["peer_polylines"])
    mismatched_routes.pop(first_peer)
    mismatched_routes["CL-9999"] = encode_polyline(
        [(34.05223, -118.24368), (34.06223, -118.25368)], 5
    )
    mismatched_shard = ClinicRouteShard(
        cohort_mode="mini",
        origin_clinic_id=shard.origin_clinic_id,
        polyline_precision=5,
        peer_polylines=dict(sorted(mismatched_routes.items())),
    )
    with pytest.raises(ValueError, match=r"diverge from C5\.nearest_15_peers"):
        validate_route_shard_against_dashboard(mismatched_shard, dashboard)

    oversized = canonical_json_bytes(shard) + b"x" * MAX_C6B_SHARD_BYTES
    with pytest.raises(ValueError, match="ceiling"):
        assert_c6b_byte_ceiling(oversized, shard.origin_clinic_id)
