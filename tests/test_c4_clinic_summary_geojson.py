"""Positive and negative tests for Contract C4 (ClinicSummaryGeoJSON)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from tests.conftest import make_c4_geojson

from clinic_atlas.contracts import (
    MAX_C4_BYTES,
    ClinicSummaryFeature,
    ClinicSummaryGeoJSON,
    assert_c4_byte_ceiling,
    canonical_json_bytes,
    canonical_sort_c4_features,
)


def test_c4_valid_geojson_and_byte_ceiling_pass() -> None:
    geojson = make_c4_geojson("mini")
    size = assert_c4_byte_ceiling(geojson)
    assert 0 < size < MAX_C4_BYTES
    assert canonical_sort_c4_features(geojson.features[::-1]) == geojson.features

    prod_geojson = make_c4_geojson("prod")
    prod_size = assert_c4_byte_ceiling(prod_geojson)
    assert prod_size < MAX_C4_BYTES


def test_c4_rejects_coord_mismatch_unsorted_7dec_and_oversized_payload() -> None:
    geojson = make_c4_geojson("mini")
    feat = geojson.features[0].model_dump()

    bad_coord = dict(feat)
    bad_coord["geometry"] = {"type": "Point", "coordinates": [-118.25, 34.05]}
    with pytest.raises(ValidationError, match="do not match"):
        ClinicSummaryFeature.model_validate(bad_coord)

    bad_dec = dict(feat)
    bad_dec["geometry"] = {"type": "Point", "coordinates": [-118.3798001, 33.9502]}
    with pytest.raises(ValidationError, match="exceeding limit of 6"):
        ClinicSummaryFeature.model_validate(bad_dec)

    with pytest.raises(ValidationError, match="sorted by clinic_id"):
        ClinicSummaryGeoJSON(
            features=(geojson.features[1], geojson.features[0], *geojson.features[2:])
        )

    oversized = canonical_json_bytes(geojson) + b" " * MAX_C4_BYTES
    with pytest.raises(ValueError, match="ceiling"):
        assert_c4_byte_ceiling(oversized)
