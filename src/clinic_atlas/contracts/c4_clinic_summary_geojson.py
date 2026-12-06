"""Contract C4: Clinic Summary GeoJSON FeatureCollection (< 500 KB uncompressed)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, model_validator

from clinic_atlas.contracts.common import (
    Lat6,
    Lon6,
    NonEmptyStr,
    NonNegativeInt,
    StrictContractModel,
    assert_byte_ceiling,
)
from clinic_atlas.contracts.constants import ALLOWED_COHORT_SIZES, MAX_C4_BYTES
from clinic_atlas.contracts.geo import assert_mainland_la_point


class GeoJSONPoint(StrictContractModel):
    """GeoJSON Point geometry at 6-decimal precision."""

    type: Literal["Point"] = "Point"
    coordinates: tuple[Lon6, Lat6]

    @model_validator(mode="after")
    def _validate_point(self) -> GeoJSONPoint:
        lon, lat = self.coordinates
        assert_mainland_la_point(lat, lon)
        return self


class ClinicSummaryProperties(StrictContractModel):
    """Summary utilization properties attached to each C4 clinic Point feature."""

    clinic_id: NonEmptyStr
    snapped_lon: Lon6
    snapped_lat: Lat6
    facility_name: NonEmptyStr
    city: NonEmptyStr
    panel_size: NonNegativeInt
    proc_count_24m: NonNegativeInt
    lab_count_24m: NonNegativeInt
    img_count_24m: NonNegativeInt
    median_drive_seconds: NonNegativeInt
    catchment_20m_patients: NonNegativeInt

    @model_validator(mode="after")
    def _validate_properties(self) -> ClinicSummaryProperties:
        if self.panel_size > 0 and self.median_drive_seconds <= 0:
            raise ValueError("median_drive_seconds must be > 0 when panel_size > 0.")
        return self


class ClinicSummaryFeature(StrictContractModel):
    """Single GeoJSON Feature in C4."""

    type: Literal["Feature"] = "Feature"
    geometry: GeoJSONPoint
    properties: ClinicSummaryProperties

    @model_validator(mode="after")
    def _validate_coord_parity(self) -> ClinicSummaryFeature:
        expected = (self.properties.snapped_lon, self.properties.snapped_lat)
        if self.geometry.coordinates != expected:
            raise ValueError(
                f"GeoJSON geometry.coordinates {self.geometry.coordinates} do not match "
                f"properties (snapped_lon, snapped_lat) {expected}."
            )
        return self


def canonical_sort_c4_features(
    features: Sequence[ClinicSummaryFeature],
) -> tuple[ClinicSummaryFeature, ...]:
    """Return C4 features canonically sorted ascending by properties.clinic_id."""
    return tuple(sorted(features, key=lambda feat: feat.properties.clinic_id))


class ClinicSummaryGeoJSON(StrictContractModel):
    """Contract C4: MapLibre GeoJSON source for all clinics in the active cohort."""

    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: tuple[ClinicSummaryFeature, ...]

    @model_validator(mode="after")
    def _validate_collection(self) -> ClinicSummaryGeoJSON:
        if len(self.features) not in ALLOWED_COHORT_SIZES:
            raise ValueError(
                f"C4 FeatureCollection length must be in {sorted(ALLOWED_COHORT_SIZES)}, "
                f"got {len(self.features)}."
            )
        ids = [feat.properties.clinic_id for feat in self.features]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate clinic_id detected in ClinicSummaryGeoJSON.")
        if ids != sorted(ids):
            raise ValueError("ClinicSummaryGeoJSON.features must be sorted by clinic_id.")
        return self


def assert_c4_byte_ceiling(payload: BaseModel | bytes) -> int:
    """Assert C4 uncompressed serialized JSON payload is strictly below 500,000 bytes."""
    return assert_byte_ceiling(payload, MAX_C4_BYTES, "C4 ClinicSummaryGeoJSON")
