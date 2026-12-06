"""Contract C3: Patient-to-clinic road-time spatial coupling table."""

from __future__ import annotations

import math
from collections.abc import Sequence
from enum import StrEnum
from typing import Literal

from pydantic import model_validator

from clinic_atlas.contracts.common import (
    Lat6,
    Lon6,
    NonEmptyStr,
    NonNegativeInt,
    PositiveInt,
    StrictBool,
    StrictContractModel,
)
from clinic_atlas.contracts.geo import (
    SAN_CLEMENTE_EXCLUSION_RING,
    SANTA_CATALINA_EXCLUSION_RING,
    assert_mainland_la_point,
    point_in_ring,
)

# Bounded Southern California mainland envelope for verbatim Synthea raw_home_* audit inputs
# (accommodates LA County border ZCTA jitter and Long Beach Harbor coordinates while
# strictly excluding Santa Catalina & San Clemente Islands and out-of-region coordinates).
_RAW_HOME_MIN_LAT: float = 33.50
_RAW_HOME_MAX_LAT: float = 35.10
_RAW_HOME_MIN_LON: float = -119.30
_RAW_HOME_MAX_LON: float = -117.20


def _assert_raw_home_socal_no_islands(lat: float, lon: float) -> None:
    """Validate verbatim Synthea raw_home_* coordinates excluding Channel Islands."""
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise ValueError("Coordinates must be finite floats.")
    if point_in_ring(lon, lat, SANTA_CATALINA_EXCLUSION_RING):
        raise ValueError(
            f"Point ({lat}, {lon}) falls inside excluded Santa Catalina Island boundary."
        )
    if point_in_ring(lon, lat, SAN_CLEMENTE_EXCLUSION_RING):
        raise ValueError(
            f"Point ({lat}, {lon}) falls inside excluded San Clemente Island boundary."
        )
    if not (
        _RAW_HOME_MIN_LAT <= lat <= _RAW_HOME_MAX_LAT
        and _RAW_HOME_MIN_LON <= lon <= _RAW_HOME_MAX_LON
    ):
        raise ValueError(
            f"Raw home point ({lat}, {lon}) is outside Southern California mainland envelope "
            f"[{_RAW_HOME_MIN_LAT}, {_RAW_HOME_MAX_LAT}] x "
            f"[{_RAW_HOME_MIN_LON}, {_RAW_HOME_MAX_LON}]."
        )


class CatchmentBand(StrEnum):
    """Drive-time catchment band categories."""

    BAND_0_10 = "0_10"
    BAND_10_20 = "10_20"
    BAND_20_30 = "20_30"
    OVER_30 = "over_30"


def expected_catchment_band(drive_seconds: int) -> CatchmentBand:
    """Map positive integer drive seconds to canonical CatchmentBand."""
    if drive_seconds <= 600:
        return CatchmentBand.BAND_0_10
    if drive_seconds <= 1200:
        return CatchmentBand.BAND_10_20
    if drive_seconds <= 1800:
        return CatchmentBand.BAND_20_30
    return CatchmentBand.OVER_30


class SpatialCouplingRow(StrictContractModel):
    """Single patient-to-clinic Valhalla routing assignment row in C3."""

    patient_id: NonEmptyStr
    raw_home_lat: Lat6
    raw_home_lon: Lon6
    snapped_home_lat: Lat6
    snapped_home_lon: Lon6
    assigned_clinic_id: NonEmptyStr
    drive_seconds: PositiveInt
    drive_tenths_mile: NonNegativeInt
    catchment_band: CatchmentBand
    reassigned_from_straight_line: StrictBool
    tie_band_allocated: StrictBool

    @model_validator(mode="after")
    def _validate_row(self) -> SpatialCouplingRow:
        _assert_raw_home_socal_no_islands(self.raw_home_lat, self.raw_home_lon)
        assert_mainland_la_point(self.snapped_home_lat, self.snapped_home_lon)
        expected = expected_catchment_band(self.drive_seconds)
        if self.catchment_band != expected:
            raise ValueError(
                f"drive_seconds={self.drive_seconds} requires catchment_band='{expected.value}', "
                f"got '{self.catchment_band.value}'."
            )
        return self


def canonical_sort_coupling_rows(
    rows: Sequence[SpatialCouplingRow],
) -> tuple[SpatialCouplingRow, ...]:
    """Return coupling rows canonically sorted ascending by patient_id."""
    return tuple(sorted(rows, key=lambda row: row.patient_id))


class SpatialCouplingTable(StrictContractModel):
    """Contract C3: Canonically sorted patient-to-clinic coupling collection."""

    schema_version: Literal["1.0"] = "1.0"
    rows: tuple[SpatialCouplingRow, ...]

    @model_validator(mode="after")
    def _validate_table(self) -> SpatialCouplingTable:
        if not self.rows:
            raise ValueError("SpatialCouplingTable.rows must not be empty.")
        patient_ids = [row.patient_id for row in self.rows]
        if len(set(patient_ids)) != len(patient_ids):
            raise ValueError("Duplicate patient_id detected in SpatialCouplingTable.")
        if patient_ids != sorted(patient_ids):
            raise ValueError("SpatialCouplingTable.rows must be sorted canonically by patient_id.")
        return self
