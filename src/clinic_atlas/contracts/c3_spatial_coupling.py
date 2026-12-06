"""Contract C3: Patient-to-clinic road-time spatial coupling table."""

from __future__ import annotations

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
from clinic_atlas.contracts.geo import assert_mainland_la_point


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
        assert_mainland_la_point(self.raw_home_lat, self.raw_home_lon)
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
