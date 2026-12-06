"""Contract C1: Curated Mainland LA Clinic Registry (500 prod / 15 mini-cohort)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import model_validator

from clinic_atlas.contracts.common import (
    Lat6,
    Lon6,
    NonEmptyStr,
    NonNegativeFiniteFloat,
    StrictContractModel,
    ZipCode5,
)
from clinic_atlas.contracts.constants import (
    MAX_SNAP_OFFSET_METERS,
    MIN_CLINIC_SEPARATION_METERS,
    MINI_COHORT_CLINIC_COUNT,
    PROD_CLINIC_COUNT,
    SNAP_OFFSET_HAVERSINE_TOLERANCE_METERS,
)
from clinic_atlas.contracts.geo import assert_mainland_la_point, haversine_meters

# ~500m latitude degree window used as a fast pre-filter before Haversine evaluation
_LAT_PREFILTER_DEGREES: float = 0.0045


class ClinicRecord(StrictContractModel):
    """Single curated Mainland LA County clinic entry in C1."""

    clinic_id: NonEmptyStr
    facility_name: NonEmptyStr
    address: NonEmptyStr
    city: NonEmptyStr
    synthea_city: NonEmptyStr
    zip_code: ZipCode5
    facility_type: NonEmptyStr
    raw_lat: Lat6
    raw_lon: Lon6
    snapped_lat: Lat6
    snapped_lon: Lon6
    snap_offset_meters: NonNegativeFiniteFloat

    @model_validator(mode="after")
    def _validate_spatial_invariants(self) -> ClinicRecord:
        assert_mainland_la_point(self.raw_lat, self.raw_lon)
        assert_mainland_la_point(self.snapped_lat, self.snapped_lon)
        if self.snap_offset_meters > MAX_SNAP_OFFSET_METERS:
            raise ValueError(
                f"snap_offset_meters {self.snap_offset_meters} exceeds {MAX_SNAP_OFFSET_METERS} m."
            )
        actual_offset = haversine_meters(
            self.raw_lat,
            self.raw_lon,
            self.snapped_lat,
            self.snapped_lon,
        )
        if actual_offset > MAX_SNAP_OFFSET_METERS:
            raise ValueError(
                f"Actual raw-to-snapped distance {actual_offset:.2f} m exceeds "
                f"{MAX_SNAP_OFFSET_METERS} m."
            )
        if abs(self.snap_offset_meters - actual_offset) > SNAP_OFFSET_HAVERSINE_TOLERANCE_METERS:
            raise ValueError(
                f"snap_offset_meters ({self.snap_offset_meters:.2f} m) diverges from "
                f"Haversine offset ({actual_offset:.2f} m) by more than "
                f"{SNAP_OFFSET_HAVERSINE_TOLERANCE_METERS} m."
            )
        return self


def canonical_sort_clinics(records: Sequence[ClinicRecord]) -> tuple[ClinicRecord, ...]:
    """Return clinic records canonically sorted ascending by clinic_id."""
    return tuple(sorted(records, key=lambda item: item.clinic_id))


class ClinicRegistry(StrictContractModel):
    """Contract C1: Immutable Mainland LA County clinic registry."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: Literal["prod", "mini"]
    clinics: tuple[ClinicRecord, ...]

    @model_validator(mode="after")
    def _validate_registry(self) -> ClinicRegistry:
        expected_count = (
            PROD_CLINIC_COUNT if self.cohort_mode == "prod" else MINI_COHORT_CLINIC_COUNT
        )
        if len(self.clinics) != expected_count:
            raise ValueError(
                f"Expected {expected_count} clinics for cohort_mode='{self.cohort_mode}', "
                f"got {len(self.clinics)}."
            )

        ids = [clinic.clinic_id for clinic in self.clinics]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate clinic_id detected in ClinicRegistry.")
        if ids != sorted(ids):
            raise ValueError("ClinicRegistry.clinics must be canonically sorted by clinic_id.")

        indexed = sorted(
            enumerate(self.clinics),
            key=lambda pair: (pair[1].snapped_lat, pair[1].snapped_lon),
        )
        total = len(indexed)
        for pos in range(total):
            _, clinic_a = indexed[pos]
            for nxt in range(pos + 1, total):
                _, clinic_b = indexed[nxt]
                if (clinic_b.snapped_lat - clinic_a.snapped_lat) > _LAT_PREFILTER_DEGREES:
                    break
                dist = haversine_meters(
                    clinic_a.snapped_lat,
                    clinic_a.snapped_lon,
                    clinic_b.snapped_lat,
                    clinic_b.snapped_lon,
                )
                if dist < MIN_CLINIC_SEPARATION_METERS:
                    raise ValueError(
                        f"Clinics {clinic_a.clinic_id} and {clinic_b.clinic_id} are separated "
                        f"by {dist:.2f} m (< {MIN_CLINIC_SEPARATION_METERS} m minimum)."
                    )
        return self
