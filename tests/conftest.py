"""Shared deterministic builders for C1-C6b positive and negative contract tests."""

from __future__ import annotations

from datetime import date
from typing import Literal

import pytest

from clinic_atlas.contracts import (
    AgeBand,
    CatchmentBand,
    CityBatchSpec,
    ClinicDashboardShard,
    ClinicMetadata,
    ClinicRecord,
    ClinicRegistry,
    ClinicRouteShard,
    ClinicSummaryFeature,
    ClinicSummaryGeoJSON,
    ClinicSummaryProperties,
    GeoJSONPoint,
    HeadlineKPIs,
    ImagingModalityCount,
    IsochroneBandFeature,
    IsochroneBandProperties,
    IsochroneFeatureCollection,
    IsochronePolygonGeometry,
    LoincLabCount,
    MonthlyUtilizationPoint,
    NearestPeerSummary,
    PanelDemographics,
    PeerMatrixPack,
    SexDistribution,
    SimulationManifest,
    SnomedProcedureCount,
    SpatialCouplingRow,
    SpatialCouplingTable,
    WindowBounds,
    encode_polyline,
    expected_catchment_band,
    haversine_meters,
    haversine_miles,
)

SAMPLE_SHA256_A: str = "a" * 64
SAMPLE_SHA256_B: str = "b" * 64


def make_clinic_records(count: int) -> tuple[ClinicRecord, ...]:
    """Generate `count` canonically sorted Mainland LA clinic records spaced >= 1.1 km apart."""
    records: list[ClinicRecord] = []
    cols = 25
    for idx in range(count):
        row = idx // cols
        col = idx % cols
        raw_lat = round(33.950000 + row * 0.010000, 6)
        raw_lon = round(-118.380000 + col * 0.014000, 6)
        snapped_lat = round(raw_lat + 0.000200, 6)
        snapped_lon = round(raw_lon + 0.000200, 6)
        offset_m = round(haversine_meters(raw_lat, raw_lon, snapped_lat, snapped_lon), 2)
        records.append(
            ClinicRecord(
                clinic_id=f"CL-{idx + 1:04d}",
                facility_name=f"LA Community Clinic {idx + 1:04d}",
                address=f"{100 + idx} Main St",
                city="Los Angeles",
                synthea_city="Los Angeles",
                zip_code="90012",
                facility_type="Community Clinic",
                raw_lat=raw_lat,
                raw_lon=raw_lon,
                snapped_lat=snapped_lat,
                snapped_lon=snapped_lon,
                snap_offset_meters=offset_m,
            )
        )
    return tuple(records)


def make_clinic_registry(cohort_mode: Literal["prod", "mini"] = "mini") -> ClinicRegistry:
    """Build a valid C1 ClinicRegistry for mini (15) or prod (500) cohort."""
    count = 500 if cohort_mode == "prod" else 15
    return ClinicRegistry(cohort_mode=cohort_mode, clinics=make_clinic_records(count))


def make_simulation_manifest() -> SimulationManifest:
    """Build a valid C2 SimulationManifest."""
    return SimulationManifest(
        run_seed_master=20260500,
        synthea_version="3.3.0",
        reference_cutoff_date=date(2026, 1, 1),
        thread_pool_size=1,
        city_batch_specs=(
            CityBatchSpec(
                synthea_city="Long Beach",
                population_size=500,
                seed_s=20260501,
                clinician_seed_cs=30260501,
            ),
            CityBatchSpec(
                synthea_city="Los Angeles",
                population_size=1500,
                seed_s=20260502,
                clinician_seed_cs=30260502,
            ),
        ),
        input_clinic_registry_sha256=SAMPLE_SHA256_A,
        table_row_counts={
            "conditions": 4200,
            "encounters": 3100,
            "imaging_studies": 240,
            "observations": 9500,
            "patients": 2000,
            "procedures": 1800,
        },
        output_table_hashes={
            "conditions": SAMPLE_SHA256_A,
            "encounters": SAMPLE_SHA256_B,
            "imaging_studies": SAMPLE_SHA256_A,
            "observations": SAMPLE_SHA256_B,
            "patients": SAMPLE_SHA256_A,
            "procedures": SAMPLE_SHA256_B,
        },
    )


def make_coupling_table() -> SpatialCouplingTable:
    """Build a valid C3 SpatialCouplingTable."""
    rows: list[SpatialCouplingRow] = []
    durations = (420, 900, 1500, 2100)
    for idx, sec in enumerate(durations):
        band: CatchmentBand = expected_catchment_band(sec)
        rows.append(
            SpatialCouplingRow(
                patient_id=f"PAT-{idx + 1:05d}",
                raw_home_lat=round(34.040000 + idx * 0.005000, 6),
                raw_home_lon=round(-118.250000 + idx * 0.005000, 6),
                snapped_home_lat=round(34.040100 + idx * 0.005000, 6),
                snapped_home_lon=round(-118.250100 + idx * 0.005000, 6),
                assigned_clinic_id="CL-0001",
                drive_seconds=sec,
                drive_tenths_mile=25 + idx * 30,
                catchment_band=band,
                reassigned_from_straight_line=(idx % 2 == 1),
                tie_band_allocated=(idx == 2),
            )
        )
    return SpatialCouplingTable(rows=tuple(rows))


def make_c4_geojson(cohort_mode: Literal["prod", "mini"] = "mini") -> ClinicSummaryGeoJSON:
    """Build a valid C4 ClinicSummaryGeoJSON matching make_clinic_registry."""
    registry = make_clinic_registry(cohort_mode)
    features: list[ClinicSummaryFeature] = []
    for idx, clinic in enumerate(registry.clinics):
        features.append(
            ClinicSummaryFeature(
                geometry=GeoJSONPoint(coordinates=(clinic.snapped_lon, clinic.snapped_lat)),
                properties=ClinicSummaryProperties(
                    clinic_id=clinic.clinic_id,
                    snapped_lon=clinic.snapped_lon,
                    snapped_lat=clinic.snapped_lat,
                    facility_name=clinic.facility_name,
                    city=clinic.city,
                    panel_size=120 + idx,
                    proc_count_24m=300 + idx,
                    lab_count_24m=600 + idx,
                    img_count_24m=0 if idx == 0 else 40 + idx,
                    median_drive_seconds=780,
                    catchment_20m_patients=95 + idx,
                ),
            )
        )
    return ClinicSummaryGeoJSON(features=tuple(features))


def _make_monthly_points() -> tuple[MonthlyUtilizationPoint, ...]:
    points: list[MonthlyUtilizationPoint] = []
    for month_offset in range(24):
        year = 2024 + (month_offset // 12)
        month = (month_offset % 12) + 1
        points.append(
            MonthlyUtilizationPoint(
                year_month=f"{year:04d}-{month:02d}",
                direct_encounters=20 + (month_offset % 5),
                direct_procedures=12 + (month_offset % 4),
                direct_labs=30 + (month_offset % 6),
                direct_imaging=0,
                downstream_hospital_referrals=4 + (month_offset % 3),
            )
        )
    return tuple(points)


def _make_isochrones(lat: float, lon: float) -> IsochroneFeatureCollection:
    bands: list[tuple[Literal[10, 20, 30], float, float, int]] = [
        (10, 0.015, 8.5, 45),
        (20, 0.030, 24.2, 95),
        (30, 0.050, 52.0, 118),
    ]
    features: list[IsochroneBandFeature] = []
    for minutes, delta, area_sq_km, patient_count in bands:
        x0 = round(lon - delta, 4)
        x1 = round(lon + delta, 4)
        y0 = round(lat - delta, 4)
        y1 = round(lat + delta, 4)
        ring: tuple[tuple[float, float], ...] = (
            (x0, y0),
            (x1, y0),
            (x1, y1),
            (x0, y1),
            (x0, y0),
        )
        features.append(
            IsochroneBandFeature(
                geometry=IsochronePolygonGeometry(type="Polygon", coordinates=(ring,)),
                properties=IsochroneBandProperties(
                    contour_minutes=minutes,
                    area_sq_km=area_sq_km,
                    patient_count=patient_count,
                ),
            )
        )
    return IsochroneFeatureCollection(features=(features[0], features[1], features[2]))


def make_c5_dashboard_shard(cohort_mode: Literal["prod", "mini"] = "mini") -> ClinicDashboardShard:
    """Build a valid C5 ClinicDashboardShard reconciled with C1 and C6b."""
    registry = make_clinic_registry(cohort_mode)
    origin = registry.clinics[0]
    peer_limit = 15 if cohort_mode == "prod" else 14
    peers: list[NearestPeerSummary] = []
    for peer_idx in range(1, peer_limit + 1):
        peer_clinic = registry.clinics[peer_idx]
        hav_miles = haversine_miles(
            origin.snapped_lat,
            origin.snapped_lon,
            peer_clinic.snapped_lat,
            peer_clinic.snapped_lon,
        )
        miles = max(0.8, round(hav_miles * 1.18, 1))
        peers.append(
            NearestPeerSummary(
                peer_clinic_id=peer_clinic.clinic_id,
                facility_name=peer_clinic.facility_name,
                city=peer_clinic.city,
                drive_seconds=max(120, round((miles / 30.0) * 3600)),
                drive_tenths_mile=round(miles * 10),
            )
        )
    peers.sort(key=lambda p: (p.drive_seconds, p.drive_tenths_mile, p.peer_clinic_id))

    return ClinicDashboardShard(
        cohort_mode=cohort_mode,
        clinic_metadata=ClinicMetadata(
            clinic_id=origin.clinic_id,
            facility_name=origin.facility_name,
            address=origin.address,
            city=origin.city,
            synthea_city=origin.synthea_city,
            zip_code=origin.zip_code,
            facility_type=origin.facility_type,
            snapped_lat=origin.snapped_lat,
            snapped_lon=origin.snapped_lon,
        ),
        window_bounds=WindowBounds(
            window_start_date=date(2024, 1, 1),
            window_end_date=date(2026, 1, 1),
        ),
        headline_kpis=HeadlineKPIs(
            panel_size=120,
            direct_clinic_encounters_24m=510,
            direct_clinic_procedures_24m=300,
            direct_clinic_labs_24m=600,
            direct_clinic_imaging_24m=0,
            downstream_hospital_referrals_24m=85,
            downstream_hospital_procedures_24m=42,
            downstream_hospital_imaging_24m=19,
            median_drive_seconds=780,
            catchment_20m_patients=95,
            reassigned_from_straight_line_pct=18.5,
        ),
        top_procedures_by_snomed=(
            SnomedProcedureCount(
                snomed_code="430193006",
                description="Medication reconciliation",
                count_24m=140,
            ),
            SnomedProcedureCount(
                snomed_code="171207006",
                description="Depression screening",
                count_24m=95,
            ),
        ),
        top_labs_by_loinc=(
            LoincLabCount(
                loinc_code="4548-4",
                description="Hemoglobin A1c/Hemoglobin.total in Blood",
                count_24m=210,
            ),
            LoincLabCount(
                loinc_code="2093-3",
                description="Cholesterol [Mass/volume] in Serum or Plasma",
                count_24m=180,
            ),
        ),
        imaging_by_modality=(
            ImagingModalityCount(
                modality="XR",
                body_site="Chest",
                direct_count_24m=0,
                referral_count_24m=19,
                total_count_24m=19,
            ),
            ImagingModalityCount(
                modality="US",
                body_site="Abdomen",
                direct_count_24m=0,
                referral_count_24m=0,
                total_count_24m=0,
            ),
        ),
        monthly_utilization_24m=_make_monthly_points(),
        panel_demographics=PanelDemographics(
            age_bands={
                AgeBand.AGE_0_17: 20,
                AgeBand.AGE_18_34: 30,
                AgeBand.AGE_35_49: 28,
                AgeBand.AGE_50_64: 24,
                AgeBand.AGE_65_PLUS: 18,
            },
            sex_distribution=SexDistribution(female=66, male=54, other_or_unknown=0),
        ),
        isochrone_10_20_30_geojson=_make_isochrones(origin.snapped_lat, origin.snapped_lon),
        nearest_15_peers=tuple(peers),
    )


def make_c6a_peer_matrix(cohort_mode: Literal["prod", "mini"] = "mini") -> PeerMatrixPack:
    """Build a valid C6a flat row-major N*N PeerMatrixPack reconciled with C1."""
    registry = make_clinic_registry(cohort_mode)
    n = len(registry.clinics)
    durations: list[int] = []
    distances: list[int] = []
    for i in range(n):
        ci = registry.clinics[i]
        for j in range(n):
            if i == j:
                durations.append(0)
                distances.append(0)
                continue
            cj = registry.clinics[j]
            hav_miles = haversine_miles(
                ci.snapped_lat, ci.snapped_lon, cj.snapped_lat, cj.snapped_lon
            )
            road_miles = max(0.6, round(hav_miles * 1.18, 1))
            tenths = max(1, round(road_miles * 10))
            seconds = max(60, round((road_miles / 30.0) * 3600))
            durations.append(seconds)
            distances.append(tenths)
    return PeerMatrixPack(
        cohort_mode=cohort_mode,
        clinic_id_index_order=tuple(clinic.clinic_id for clinic in registry.clinics),
        duration_seconds_matrix=tuple(durations),
        distance_tenths_mile_matrix=tuple(distances),
    )


def make_c6b_route_shard(cohort_mode: Literal["prod", "mini"] = "mini") -> ClinicRouteShard:
    """Build a valid C6b ClinicRouteShard matching make_c5_dashboard_shard."""
    registry = make_clinic_registry(cohort_mode)
    dashboard = make_c5_dashboard_shard(cohort_mode)
    clinic_by_id = {clinic.clinic_id: clinic for clinic in registry.clinics}
    origin = clinic_by_id[dashboard.clinic_metadata.clinic_id]
    polylines: dict[str, str] = {}
    for peer in sorted(dashboard.nearest_15_peers, key=lambda p: p.peer_clinic_id):
        dest = clinic_by_id[peer.peer_clinic_id]
        mid_lat = round((origin.snapped_lat + dest.snapped_lat) / 2.0, 5)
        mid_lon = round((origin.snapped_lon + dest.snapped_lon) / 2.0, 5)
        polylines[peer.peer_clinic_id] = encode_polyline(
            [
                (round(origin.snapped_lat, 5), round(origin.snapped_lon, 5)),
                (mid_lat, mid_lon),
                (round(dest.snapped_lat, 5), round(dest.snapped_lon, 5)),
            ],
            precision=5,
        )
    return ClinicRouteShard(
        cohort_mode=cohort_mode,
        origin_clinic_id=origin.clinic_id,
        polyline_precision=5,
        peer_polylines=polylines,
    )


@pytest.fixture
def mini_registry() -> ClinicRegistry:
    return make_clinic_registry("mini")
