"""Positive and negative tests for Contract C3 (SpatialCouplingTable)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from tests.conftest import make_coupling_table

from clinic_atlas.contracts import (
    CatchmentBand,
    SpatialCouplingRow,
    SpatialCouplingTable,
    canonical_sort_coupling_rows,
)


def test_c3_valid_coupling_table_passes() -> None:
    table = make_coupling_table()
    assert len(table.rows) == 4
    assert canonical_sort_coupling_rows(table.rows[::-1]) == table.rows


def test_c3_rejects_drive_seconds_band_mismatch_and_non_positive() -> None:
    row = make_coupling_table().rows[0].model_dump()
    bad_zero = dict(row)
    bad_zero["drive_seconds"] = 0
    with pytest.raises(ValidationError):
        SpatialCouplingRow.model_validate(bad_zero)

    bad_band = dict(row)
    bad_band["drive_seconds"] = 900
    bad_band["catchment_band"] = CatchmentBand.BAND_0_10
    with pytest.raises(ValidationError, match="10_20"):
        SpatialCouplingRow.model_validate(bad_band)


def test_c3_rejects_non_strict_bool_channel_islands_7dec_and_unsorted() -> None:
    table = make_coupling_table()
    row = table.rows[0].model_dump()

    for bad_bool in (1, "true"):
        bad = dict(row)
        bad["tie_band_allocated"] = bad_bool
        with pytest.raises(ValidationError):
            SpatialCouplingRow.model_validate(bad)

    catalina = dict(row)
    catalina["raw_home_lat"] = 33.3428
    catalina["raw_home_lon"] = -118.3282
    with pytest.raises(ValidationError, match="Santa Catalina"):
        SpatialCouplingRow.model_validate(catalina)

    seven_dec = dict(row)
    seven_dec["snapped_home_lat"] = 34.0401001
    with pytest.raises(ValidationError, match="exceeding limit of 6"):
        SpatialCouplingRow.model_validate(seven_dec)

    with pytest.raises(ValidationError, match="sorted canonically"):
        SpatialCouplingTable(rows=table.rows[::-1])


def test_c3_raw_home_allows_socal_border_jitter_while_snapped_home_stays_strict_la() -> None:
    row = make_coupling_table().rows[0].model_dump()

    # Orange County Seal Beach ZCTA jitter & Long Beach Harbor water accepted on raw_home_*
    # when snapped_home_* lies strictly inside Mainland LA County.
    for raw_lat, raw_lon in ((33.7414, -118.1048), (33.688384, -118.15)):
        border_row = dict(row)
        border_row["raw_home_lat"] = raw_lat
        border_row["raw_home_lon"] = raw_lon
        validated = SpatialCouplingRow.model_validate(border_row)
        assert validated.raw_home_lat == raw_lat
        assert validated.raw_home_lon == raw_lon

    # raw_home_* still rejects San Clemente Island and out-of-SoCal points.
    san_clemente = dict(row)
    san_clemente["raw_home_lat"] = 32.9
    san_clemente["raw_home_lon"] = -118.5
    with pytest.raises(ValidationError, match="San Clemente"):
        SpatialCouplingRow.model_validate(san_clemente)

    sf_point = dict(row)
    sf_point["raw_home_lat"] = 37.7749
    sf_point["raw_home_lon"] = -122.4194
    with pytest.raises(ValidationError, match="Southern California"):
        SpatialCouplingRow.model_validate(sf_point)

    # snapped_home_* strictly rejects OC, Long Beach Harbor water, and Channel Islands.
    for bad_snapped_lat, bad_snapped_lon, match in (
        (33.7414, -118.08, "Mainland Los Angeles County"),
        (33.688384, -118.15, "Mainland Los Angeles County"),
        (33.3428, -118.3282, "Santa Catalina"),
    ):
        bad_snapped = dict(row)
        bad_snapped["snapped_home_lat"] = bad_snapped_lat
        bad_snapped["snapped_home_lon"] = bad_snapped_lon
        with pytest.raises(ValidationError, match=match):
            SpatialCouplingRow.model_validate(bad_snapped)
