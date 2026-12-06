"""Positive and negative tests for Contract C1 (ClinicRegistry)."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError
from tests.conftest import make_clinic_records, make_clinic_registry

from clinic_atlas.contracts import (
    ClinicRecord,
    ClinicRegistry,
    assert_mainland_la_point,
    canonical_sort_clinics,
    haversine_meters,
)


def test_c1_mini_and_prod_registries_pass() -> None:
    mini = make_clinic_registry("mini")
    prod = make_clinic_registry("prod")
    assert len(mini.clinics) == 15
    assert len(prod.clinics) == 500
    assert_mainland_la_point(34.052235, -118.243683)  # Downtown LA
    assert_mainland_la_point(33.770050, -118.193740)  # Long Beach
    assert_mainland_la_point(34.686785, -118.154163)  # Lancaster


@pytest.mark.parametrize(
    ("label", "lat", "lon"),
    [
        ("Downtown LA", 34.0522, -118.2437),
        ("Long Beach harbor", 33.7670, -118.1892),
        ("San Pedro", 33.7361, -118.2923),
        ("Rancho Palos Verdes Point Vicente", 33.7412, -118.4107),
        ("Palos Verdes Estates", 33.7886, -118.3965),
        ("Malibu", 34.0259, -118.7798),
        ("Lancaster", 34.6868, -118.1542),
        ("Palmdale", 34.5794, -118.1165),
        ("Santa Clarita", 34.3917, -118.5426),
        ("Claremont", 34.0967, -117.7198),
        ("Claremont HCAI 630012012", 34.112223, -117.699206),
        ("Pomona", 34.0551, -117.7500),
        ("Diamond Bar", 34.0286, -117.8103),
        ("Whittier", 33.9792, -118.0328),
        ("Cerritos", 33.8583, -118.0648),
        ("Agoura Hills", 34.1364, -118.7745),
        ("Westlake Village LA side", 34.1458, -118.8056),
        ("Venice/Marina del Rey", 33.9803, -118.4517),
        ("Lakewood", 33.8536, -118.1339),
        ("La Mirada", 33.9172, -118.0120),
        ("La Verne", 34.1008, -117.7678),
        ("San Dimas", 34.1067, -117.8067),
        ("Acton", 34.4700, -118.1967),
        ("Gorman", 34.7936, -118.8520),
        ("Hawaiian Gardens", 33.8314, -118.0728),
        ("Rancho Palos Verdes Lunada Bay", 33.7670, -118.4230),
    ],
)
def test_c1_accepts_mainland_la_points(label: str, lat: float, lon: float) -> None:
    assert_mainland_la_point(lat, lon)


@pytest.mark.parametrize(
    ("label", "lat", "lon"),
    [
        ("Avalon (Santa Catalina Island)", 33.3428, -118.3282),
        ("Two Harbors (Santa Catalina Island)", 33.4436, -118.4979),
        ("San Clemente Island", 32.9000, -118.5000),
        ("Offshore Pacific", 33.9000, -118.7000),
        ("San Diego (Out of LA County)", 32.7157, -117.1611),
        ("Anaheim (Orange County)", 33.8366, -117.9143),
        ("Thousand Oaks (Ventura County)", 34.1706, -118.8376),
        ("Ontario (San Bernardino County)", 34.0633, -117.6509),
        ("Montclair (San Bernardino County)", 34.0775, -117.6898),
        ("Upland (San Bernardino County)", 34.0975, -117.6484),
        ("Chino (San Bernardino County)", 34.0122, -117.6889),
        ("Chino Hills (San Bernardino County)", 33.9898, -117.7326),
        ("La Habra (Orange County)", 33.9319, -117.9461),
        ("Los Alamitos (Orange County)", 33.8031, -118.0726),
        ("Seal Beach (Orange County)", 33.7414, -118.1048),
        ("Cypress (Orange County)", 33.8169, -118.0373),
        ("Buena Park (Orange County)", 33.8675, -117.9981),
        ("Brea (Orange County)", 33.9167, -117.9001),
        ("Rancho Cucamonga (San Bernardino County)", 34.1064, -117.5931),
        ("Simi Valley (Ventura County)", 34.2694, -118.7815),
        ("Rosamond (Kern County)", 34.8641, -118.1634),
        ("Bell Canyon (Ventura County)", 34.2050, -118.6850),
        ("Simi Valley East / Rocky Peak (Ventura County)", 34.2650, -118.6800),
        ("East Simi Valley / Yosemite Ave (Ventura County)", 34.2700, -118.6950),
        ("West La Palma (Orange County)", 33.8492, -118.0439),
    ],
)
def test_c1_rejects_channel_islands_and_out_of_county(label: str, lat: float, lon: float) -> None:
    base = make_clinic_records(1)[0].model_dump()
    base["raw_lat"] = lat
    base["raw_lon"] = lon
    base["snapped_lat"] = lat
    base["snapped_lon"] = lon
    base["snap_offset_meters"] = 0.0
    with pytest.raises(ValidationError):
        ClinicRecord.model_validate(base)


def test_c1_rejects_excessive_or_forged_snap_offset() -> None:
    base = make_clinic_records(1)[0].model_dump()
    # Real offset is ~28m; forging 100.0m (> 5m divergence) must fail
    forged = dict(base)
    forged["snap_offset_meters"] = 100.0
    with pytest.raises(ValidationError, match="diverges from Haversine"):
        ClinicRecord.model_validate(forged)

    # Actual distance > 150m must fail even if snap_offset_meters matches Haversine
    far_snapped_lat = round(float(base["raw_lat"]) + 0.002000, 6)
    far_offset = round(
        haversine_meters(
            float(base["raw_lat"]),
            float(base["raw_lon"]),
            far_snapped_lat,
            float(base["raw_lon"]),
        ),
        2,
    )
    too_far = dict(base)
    too_far["snapped_lat"] = far_snapped_lat
    too_far["snapped_lon"] = base["raw_lon"]
    too_far["snap_offset_meters"] = far_offset
    with pytest.raises(ValidationError, match=r"150\.0"):
        ClinicRecord.model_validate(too_far)


def test_c1_rejects_close_pair_unsorted_duplicate_and_extra_fields() -> None:
    records = list(make_clinic_records(15))
    # Pairwise separation < 400m
    close_payload = records[0].model_dump()
    close_payload["clinic_id"] = records[1].clinic_id
    close_payload["raw_lat"] = round(records[0].raw_lat + 0.001000, 6)
    close_payload["snapped_lat"] = round(records[0].snapped_lat + 0.001000, 6)
    close_records = [records[0], ClinicRecord.model_validate(close_payload), *records[2:]]
    with pytest.raises(ValidationError, match=r"400\.0 m"):
        ClinicRegistry(cohort_mode="mini", clinics=tuple(close_records))

    # Unsorted
    unsorted = (records[1], records[0], *records[2:])
    with pytest.raises(ValidationError, match="canonically sorted"):
        ClinicRegistry(cohort_mode="mini", clinics=unsorted)
    assert canonical_sort_clinics(unsorted) == tuple(records)

    # Duplicate ID
    dup_payload = records[1].model_dump()
    dup_payload["clinic_id"] = records[0].clinic_id
    with pytest.raises(ValidationError, match="Duplicate clinic_id"):
        ClinicRegistry(
            cohort_mode="mini",
            clinics=(records[0], ClinicRecord.model_validate(dup_payload), *records[2:]),
        )

    # Wrong cohort count
    with pytest.raises(ValidationError, match="Expected 500 clinics"):
        ClinicRegistry(cohort_mode="prod", clinics=tuple(records))

    # 7-decimal precision, NaN, and extra field
    bad_precision = records[0].model_dump()
    bad_precision["raw_lat"] = 34.0522351
    with pytest.raises(ValidationError, match="exceeding limit of 6"):
        ClinicRecord.model_validate(bad_precision)

    bad_nan = records[0].model_dump()
    bad_nan["snap_offset_meters"] = math.nan
    with pytest.raises(ValidationError):
        ClinicRecord.model_validate(bad_nan)

    bad_extra = records[0].model_dump()
    bad_extra["undeclared"] = 123
    with pytest.raises(ValidationError):
        ClinicRecord.model_validate(bad_extra)
