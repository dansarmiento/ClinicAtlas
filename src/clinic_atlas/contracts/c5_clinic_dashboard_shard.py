"""Contract C5: Per-clinic dashboard shard (< 40 KB uncompressed)."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from clinic_atlas.contracts.common import (
    Lat4,
    Lat6,
    Lon4,
    Lon6,
    NonEmptyStr,
    NonNegativeInt,
    PercentageFloat,
    PositiveFiniteFloat,
    PositiveInt,
    StrictContractModel,
    StrictIsoDate,
    YearMonth,
    ZipCode5,
    assert_byte_ceiling,
)
from clinic_atlas.contracts.constants import (
    CLINICAL_WINDOW_MONTHS,
    ISOCHRONE_BANDS_MINUTES,
    MAX_C5_SHARD_BYTES,
    MINI_COHORT_NEAREST_PEERS_COUNT,
    PROD_NEAREST_PEERS_COUNT,
)
from clinic_atlas.contracts.geo import assert_mainland_la_point, ring_signed_area


class ClinicMetadata(StrictContractModel):
    """Static identity and Mainland LA coordinates for a C5 clinic shard."""

    clinic_id: NonEmptyStr
    facility_name: NonEmptyStr
    address: NonEmptyStr
    city: NonEmptyStr
    synthea_city: NonEmptyStr
    zip_code: ZipCode5
    facility_type: NonEmptyStr
    snapped_lat: Lat6
    snapped_lon: Lon6

    @model_validator(mode="after")
    def _validate_coords(self) -> ClinicMetadata:
        assert_mainland_la_point(self.snapped_lat, self.snapped_lon)
        return self


class WindowBounds(StrictContractModel):
    """24-month trailing clinical utilization observation window."""

    window_start_date: StrictIsoDate
    window_end_date: StrictIsoDate
    window_months: Literal[24] = CLINICAL_WINDOW_MONTHS

    @model_validator(mode="after")
    def _validate_dates(self) -> WindowBounds:
        if self.window_start_date >= self.window_end_date:
            raise ValueError("window_start_date must be strictly before window_end_date.")
        return self


class HeadlineKPIs(StrictContractModel):
    """Headline KPIs explicitly separating Direct Clinic vs. Downstream Hospital Referral volume."""

    panel_size: NonNegativeInt
    direct_clinic_encounters_24m: NonNegativeInt
    direct_clinic_procedures_24m: NonNegativeInt
    direct_clinic_labs_24m: NonNegativeInt
    direct_clinic_imaging_24m: NonNegativeInt
    downstream_hospital_referrals_24m: NonNegativeInt
    downstream_hospital_procedures_24m: NonNegativeInt
    downstream_hospital_imaging_24m: NonNegativeInt
    median_drive_seconds: NonNegativeInt
    catchment_20m_patients: NonNegativeInt
    reassigned_from_straight_line_pct: PercentageFloat


class SnomedProcedureCount(StrictContractModel):
    """Top SNOMED procedure frequency item."""

    snomed_code: NonEmptyStr
    description: NonEmptyStr
    count_24m: PositiveInt


class LoincLabCount(StrictContractModel):
    """Top LOINC laboratory test item (strictly CATEGORY='laboratory')."""

    loinc_code: NonEmptyStr
    description: NonEmptyStr
    category: Literal["laboratory"] = "laboratory"
    count_24m: PositiveInt


class ImagingModalityCount(StrictContractModel):
    """Imaging utilization item reconciled across direct clinic and downstream referrals."""

    modality: NonEmptyStr
    body_site: NonEmptyStr
    direct_count_24m: NonNegativeInt
    referral_count_24m: NonNegativeInt
    total_count_24m: NonNegativeInt

    @model_validator(mode="after")
    def _validate_total(self) -> ImagingModalityCount:
        expected_total = self.direct_count_24m + self.referral_count_24m
        if self.total_count_24m != expected_total:
            raise ValueError(
                f"ImagingModalityCount total_count_24m ({self.total_count_24m}) must equal "
                f"direct_count_24m + referral_count_24m ({expected_total})."
            )
        return self


class MonthlyUtilizationPoint(StrictContractModel):
    """Single YYYY-MM utilization time-series bucket."""

    year_month: YearMonth
    direct_encounters: NonNegativeInt
    direct_procedures: NonNegativeInt
    direct_labs: NonNegativeInt
    direct_imaging: NonNegativeInt
    downstream_hospital_referrals: NonNegativeInt


class AgeBand(StrEnum):
    """Canonical age band keys for C5 panel demographics."""

    AGE_0_17 = "0-17"
    AGE_18_34 = "18-34"
    AGE_35_49 = "35-49"
    AGE_50_64 = "50-64"
    AGE_65_PLUS = "65+"


class SexDistribution(StrictContractModel):
    """Sex distribution counts for panel demographics."""

    female: NonNegativeInt
    male: NonNegativeInt
    other_or_unknown: NonNegativeInt = 0


class PanelDemographics(StrictContractModel):
    """Age-band and sex distribution reconciled to total panel_size."""

    age_bands: dict[AgeBand, NonNegativeInt]
    sex_distribution: SexDistribution

    @model_validator(mode="after")
    def _validate_demographics(self) -> PanelDemographics:
        expected_bands = set(AgeBand)
        actual_bands = set(self.age_bands.keys())
        if actual_bands != expected_bands:
            raise ValueError(
                f"age_bands must contain exact keys {sorted(b.value for b in expected_bands)}."
            )
        age_total = sum(self.age_bands.values())
        sex_total = (
            self.sex_distribution.female
            + self.sex_distribution.male
            + self.sex_distribution.other_or_unknown
        )
        if age_total != sex_total:
            raise ValueError(
                f"PanelDemographics age_bands sum ({age_total}) does not match "
                f"sex_distribution sum ({sex_total})."
            )
        return self


def _validate_polygon_rings(rings: tuple[tuple[tuple[float, float], ...], ...]) -> None:
    if not rings:
        raise ValueError("Isochrone Polygon must have at least an outer ring.")
    for ring_idx, ring in enumerate(rings):
        if len(ring) < 4:
            raise ValueError("Isochrone ring must contain at least 4 coordinates.")
        if ring[0] != ring[-1]:
            raise ValueError("Isochrone ring must be closed (first coord == last coord).")
        area = abs(ring_signed_area(ring))
        if ring_idx == 0 and area <= 0.0:
            raise ValueError("Isochrone outer ring must have strictly positive area.")


class IsochronePolygonGeometry(StrictContractModel):
    """GeoJSON Polygon geometry at 4-decimal precision for C5 isochrones."""

    type: Literal["Polygon"]
    coordinates: tuple[tuple[tuple[Lon4, Lat4], ...], ...]

    @model_validator(mode="after")
    def _validate_rings(self) -> IsochronePolygonGeometry:
        _validate_polygon_rings(self.coordinates)
        return self


class IsochroneMultiPolygonGeometry(StrictContractModel):
    """GeoJSON MultiPolygon geometry at 4-decimal precision for C5 isochrones."""

    type: Literal["MultiPolygon"]
    coordinates: tuple[tuple[tuple[tuple[Lon4, Lat4], ...], ...], ...]

    @model_validator(mode="after")
    def _validate_polygons(self) -> IsochroneMultiPolygonGeometry:
        if not self.coordinates:
            raise ValueError("Isochrone MultiPolygon must contain at least one polygon.")
        for polygon in self.coordinates:
            _validate_polygon_rings(polygon)
        return self


IsochroneGeometry = Annotated[
    IsochronePolygonGeometry | IsochroneMultiPolygonGeometry,
    Field(discriminator="type"),
]


class IsochroneBandProperties(StrictContractModel):
    """Metadata for a single 10/20/30-minute Valhalla isochrone contour."""

    contour_minutes: Literal[10, 20, 30]
    area_sq_km: PositiveFiniteFloat
    patient_count: NonNegativeInt


class IsochroneBandFeature(StrictContractModel):
    """Single GeoJSON isochrone band feature."""

    type: Literal["Feature"] = "Feature"
    geometry: IsochroneGeometry
    properties: IsochroneBandProperties


class IsochroneFeatureCollection(StrictContractModel):
    """Monotonic [10, 20, 30] minute isochrone bands at 4-decimal precision."""

    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: tuple[IsochroneBandFeature, IsochroneBandFeature, IsochroneBandFeature]

    @model_validator(mode="after")
    def _validate_monotonic_bands(self) -> IsochroneFeatureCollection:
        contours = tuple(feat.properties.contour_minutes for feat in self.features)
        if contours != ISOCHRONE_BANDS_MINUTES:
            raise ValueError(
                f"Isochrone contours must appear in exact order {ISOCHRONE_BANDS_MINUTES}, "
                f"got {contours}."
            )
        areas = [feat.properties.area_sq_km for feat in self.features]
        counts = [feat.properties.patient_count for feat in self.features]
        if not (areas[0] <= areas[1] <= areas[2]):
            raise ValueError(f"Isochrone area_sq_km must be monotonic 10<=20<=30, got {areas}.")
        if not (counts[0] <= counts[1] <= counts[2]):
            raise ValueError(f"Isochrone patient_count must be monotonic 10<=20<=30, got {counts}.")
        return self


class NearestPeerSummary(StrictContractModel):
    """Nearest peer clinic summary entry inside C5."""

    peer_clinic_id: NonEmptyStr
    facility_name: NonEmptyStr
    city: NonEmptyStr
    drive_seconds: PositiveInt
    drive_tenths_mile: NonNegativeInt


def canonical_sort_peers(peers: Sequence[NearestPeerSummary]) -> tuple[NearestPeerSummary, ...]:
    """Return nearest peers canonically sorted by (drive_seconds, drive_tenths_mile, id)."""
    return tuple(
        sorted(
            peers,
            key=lambda peer: (peer.drive_seconds, peer.drive_tenths_mile, peer.peer_clinic_id),
        )
    )


class ClinicDashboardShard(StrictContractModel):
    """Contract C5: Static per-clinic dashboard JSON shard."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: Literal["prod", "mini"]
    clinic_metadata: ClinicMetadata
    window_bounds: WindowBounds
    headline_kpis: HeadlineKPIs
    top_procedures_by_snomed: tuple[SnomedProcedureCount, ...]
    top_labs_by_loinc: tuple[LoincLabCount, ...]
    imaging_by_modality: tuple[ImagingModalityCount, ...]
    monthly_utilization_24m: tuple[MonthlyUtilizationPoint, ...]
    panel_demographics: PanelDemographics
    isochrone_10_20_30_geojson: IsochroneFeatureCollection
    nearest_15_peers: tuple[NearestPeerSummary, ...]

    @model_validator(mode="after")
    def _validate_dashboard_shard(self) -> ClinicDashboardShard:
        # 1. Demographics vs panel_size reconciliation
        demo_total = sum(self.panel_demographics.age_bands.values())
        if demo_total != self.headline_kpis.panel_size:
            raise ValueError(
                f"panel_demographics total ({demo_total}) must equal "
                f"headline_kpis.panel_size ({self.headline_kpis.panel_size})."
            )

        # 2. Isochrone 20m patient count vs headline catchment_20m_patients reconciliation
        iso_20m_patients = self.isochrone_10_20_30_geojson.features[1].properties.patient_count
        if iso_20m_patients != self.headline_kpis.catchment_20m_patients:
            raise ValueError(
                f"isochrone_10_20_30_geojson[20m].patient_count ({iso_20m_patients}) must equal "
                f"headline_kpis.catchment_20m_patients "
                f"({self.headline_kpis.catchment_20m_patients})."
            )

        # 3. Canonical sorting of clinical top-N / modality lists
        expected_procs = tuple(
            sorted(
                self.top_procedures_by_snomed,
                key=lambda item: (-item.count_24m, item.snomed_code),
            )
        )
        if self.top_procedures_by_snomed != expected_procs:
            raise ValueError(
                "top_procedures_by_snomed must be sorted by (-count_24m, snomed_code)."
            )

        expected_labs = tuple(
            sorted(
                self.top_labs_by_loinc,
                key=lambda item: (-item.count_24m, item.loinc_code),
            )
        )
        if self.top_labs_by_loinc != expected_labs:
            raise ValueError("top_labs_by_loinc must be sorted by (-count_24m, loinc_code).")

        expected_img = tuple(
            sorted(
                self.imaging_by_modality,
                key=lambda item: (-item.total_count_24m, item.modality, item.body_site),
            )
        )
        if self.imaging_by_modality != expected_img:
            raise ValueError(
                "imaging_by_modality must be sorted by (-total_count_24m, modality, body_site)."
            )

        # 4. Exact 24-month strictly ascending monthly series
        if len(self.monthly_utilization_24m) != CLINICAL_WINDOW_MONTHS:
            raise ValueError(
                f"monthly_utilization_24m must have length {CLINICAL_WINDOW_MONTHS}, "
                f"got {len(self.monthly_utilization_24m)}."
            )
        months = [pt.year_month for pt in self.monthly_utilization_24m]
        if len(set(months)) != len(months) or months != sorted(months):
            raise ValueError("monthly_utilization_24m year_month values must be unique and rising.")

        # 5. Nearest peers cardinality, uniqueness, exclusion of self, and canonical order
        expected_peer_count = (
            PROD_NEAREST_PEERS_COUNT
            if self.cohort_mode == "prod"
            else MINI_COHORT_NEAREST_PEERS_COUNT
        )
        if len(self.nearest_15_peers) != expected_peer_count:
            raise ValueError(
                f"Expected {expected_peer_count} nearest peers for cohort_mode='{self.cohort_mode}'"
                f", got {len(self.nearest_15_peers)}."
            )
        peer_ids = [peer.peer_clinic_id for peer in self.nearest_15_peers]
        if self.clinic_metadata.clinic_id in peer_ids:
            raise ValueError("nearest_15_peers must not include origin clinic_id itself.")
        if len(set(peer_ids)) != len(peer_ids):
            raise ValueError("Duplicate peer_clinic_id detected in nearest_15_peers.")
        if self.nearest_15_peers != canonical_sort_peers(self.nearest_15_peers):
            raise ValueError(
                "nearest_15_peers must be sorted by (drive_seconds, drive_tenths_mile, id)."
            )
        return self


def assert_c5_byte_ceiling(payload: BaseModel | bytes, clinic_id: str = "clinic") -> int:
    """Assert C5 uncompressed serialized shard size is strictly below 40,000 bytes."""
    return assert_byte_ceiling(payload, MAX_C5_SHARD_BYTES, f"C5 shard ({clinic_id})")
