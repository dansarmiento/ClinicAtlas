"""Unit tests for PMTiles v3 header/budget/bbox, zero-URL style.json, & M1 verify."""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import struct
import zipfile
from pathlib import Path

import pytest
from tests.conftest import make_clinic_records

from clinic_atlas.contracts.c1_clinic_registry import ClinicRegistry
from clinic_atlas.contracts.constants import MAX_PMTILES_BYTES
from clinic_atlas.contracts.geo import haversine_meters
from clinic_atlas.spatial.basemap import (
    build_neutral_light_style,
    parse_pmtiles_v3_header,
    verify_pmtiles_artifact,
    verify_style_json,
    write_neutral_light_style,
)
from clinic_atlas.spatial.config import resolve_spatial_output_paths
from clinic_atlas.spatial.curate import load_c1_registry_json
from clinic_atlas.spatial.synthea_export import verify_synthea_csv_parity
from clinic_atlas.spatial.tiger import load_mainland_la_polygon
from clinic_atlas.spatial.valhalla import SnapResult
from clinic_atlas.spatial.verify import (
    run_spatial_build,
    verify_locked_assets_on_disk,
    verify_m1_artifacts,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TIGER_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "tiger_la_synthetic_m1_fixture.geojson"


def _pack_pmtiles_v3_header(
    *,
    magic: bytes = b"PMTiles",
    spec_version: int = 3,
    tile_type: int = 1,
    min_lon: float = -118.96,
    min_lat: float = 33.68,
    max_lon: float = -117.63,
    max_lat: float = 34.84,
) -> bytes:
    return struct.pack(
        "<7sB11Q6B4iB2i",
        magic,
        spec_version,
        127,
        0,
        127,
        0,
        127,
        0,
        127,
        0,
        0,
        0,
        0,
        1,
        2,
        2,
        tile_type,
        0,
        14,
        round(min_lon * 1e7),
        round(min_lat * 1e7),
        round(max_lon * 1e7),
        round(max_lat * 1e7),
        10,
        round(-118.24 * 1e7),
        round(34.05 * 1e7),
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_pmtiles_v3_header_budget_bbox_and_sha_validation(tmp_path: Path) -> None:
    valid_pm = tmp_path / "la_mainland.pmtiles"
    valid_pm.write_bytes(_pack_pmtiles_v3_header() + b"\x00" * 64)
    sha = _sha256_file(valid_pm)

    header = parse_pmtiles_v3_header(valid_pm)
    assert header.spec_version == 3
    assert header.tile_type == 1
    assert header.file_size_bytes == 127 + 64
    assert verify_pmtiles_artifact(valid_pm, expected_sha256=sha) == header

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_pmtiles_artifact(valid_pm, expected_sha256="0" * 64)

    bad_magic = tmp_path / "bad_magic.pmtiles"
    bad_magic.write_bytes(_pack_pmtiles_v3_header(magic=b"NotPMT!"))
    with pytest.raises(ValueError, match="Invalid PMTiles magic"):
        parse_pmtiles_v3_header(bad_magic)

    bad_ver = tmp_path / "bad_ver.pmtiles"
    bad_ver.write_bytes(_pack_pmtiles_v3_header(spec_version=2))
    with pytest.raises(ValueError, match="Unsupported PMTiles spec version"):
        parse_pmtiles_v3_header(bad_ver)

    bad_bbox = tmp_path / "bad_bbox.pmtiles"
    bad_bbox.write_bytes(_pack_pmtiles_v3_header(min_lon=-118.50, max_lon=-118.00))
    with pytest.raises(ValueError, match="do not cover required Mainland LA"):
        verify_pmtiles_artifact(bad_bbox)

    oversized = tmp_path / "oversized.pmtiles"
    with oversized.open("wb") as handle:
        handle.write(_pack_pmtiles_v3_header())
        handle.truncate(MAX_PMTILES_BYTES)
    with pytest.raises(ValueError, match="meets or exceeds"):
        verify_pmtiles_artifact(oversized)


def test_style_json_matches_committed_and_enforces_zero_urls_and_staged_assets(
    tmp_path: Path,
) -> None:
    committed_style = _REPO_ROOT / "data" / "spatial" / "basemap" / "style.json"
    assert committed_style.is_file()
    assert verify_style_json(committed_style) == []

    emitted = tmp_path / "style.json"
    _ = write_neutral_light_style(emitted)
    assert emitted.read_bytes() == committed_style.read_bytes()

    # Staged basemap assets verification
    basemap_dir = tmp_path / "basemap"
    (basemap_dir / "sprites").mkdir(parents=True)
    (basemap_dir / "glyphs" / "Noto Sans Regular").mkdir(parents=True)
    (basemap_dir / "glyphs" / "Noto Sans Medium").mkdir(parents=True)
    (basemap_dir / "la_mainland.pmtiles").write_bytes(_pack_pmtiles_v3_header())
    (basemap_dir / "sprites" / "light.json").write_text("{}\n", encoding="utf-8")
    (basemap_dir / "sprites" / "light.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (basemap_dir / "glyphs" / "Noto Sans Regular" / "0-255.pbf").write_bytes(b"pbf")
    assert len(verify_style_json(emitted, staged_basemap_dir=basemap_dir)) == 1  # missing Medium

    (basemap_dir / "glyphs" / "Noto Sans Medium" / "0-255.pbf").write_bytes(b"pbf")
    assert verify_style_json(emitted, staged_basemap_dir=basemap_dir) == []

    # External URL or local file URI or root-anchored path must fail
    bad_url = copy.deepcopy(build_neutral_light_style())
    bad_url["glyphs"] = "ht" + "tps://cdn.example.invalid/{fontstack}/{range}.pbf"
    bad_path = tmp_path / "bad_url.json"
    bad_path.write_text(json.dumps(bad_url), encoding="utf-8")
    assert any("External URL forbidden" in err for err in verify_style_json(bad_path))

    bad_file = copy.deepcopy(build_neutral_light_style())
    bad_file["sprite"] = "fi" + "le:///tmp/sprites/light"
    bad_file_path = tmp_path / "bad_file.json"
    bad_file_path.write_text(json.dumps(bad_file), encoding="utf-8")
    assert any("Local URI forbidden" in err for err in verify_style_json(bad_file_path))


def _stage_synthetic_m1_workspace(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    repo = tmp_path / "repo"
    scratch = tmp_path / "scratch"
    (repo / "manifests").mkdir(parents=True)
    (repo / "src" / "clinic_atlas").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname='clinic-atlas'\n", encoding="utf-8")
    for sub in (
        "raw/hcai",
        "raw/osm",
        "raw/synthea",
        "raw/tiger",
        "tools/synthea",
        "containers",
        "basemap/sprites",
        "basemap/glyphs/Noto Sans Regular",
        "basemap/glyphs/Noto Sans Medium",
    ):
        (scratch / sub).mkdir(parents=True, exist_ok=True)

    # 1. TIGER GeoJSON
    tiger_dst = scratch / "raw" / "tiger" / "la_county_mainland_no_islands.geojson"
    tiger_dst.write_bytes(_TIGER_FIXTURE.read_bytes())

    # 2. HCAI CSV with 18 clinics: 6 each in Los Angeles, Long Beach, Pasadena (15 target = 5+5+5)
    hcai_dst = scratch / "raw" / "hcai" / "cdph_licensed_clinics.csv"
    base_records = make_clinic_records(18)
    cities = ("Los Angeles", "Long Beach", "Pasadena")
    with hcai_dst.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            [
                "OSHPD_ID",
                "FACNAME",
                "FAC_TYPE_DESC",
                "FAC_STATUS_DESC",
                "COUNTY_NAME",
                "ADDRESS",
                "CITY",
                "ZIP",
                "LATITUDE",
                "LONGITUDE",
            ]
        )
        for idx, rec in enumerate(base_records):
            city = cities[idx % 3]
            writer.writerow(
                [
                    rec.clinic_id,
                    rec.facility_name,
                    rec.facility_type,
                    "Open",
                    "Los Angeles",
                    rec.address,
                    city,
                    rec.zip_code,
                    f"{rec.raw_lat:.6f}",
                    f"{rec.raw_lon:.6f}",
                ]
            )

    # 3. Synthea demographics + JAR
    demo_dst = scratch / "raw" / "synthea" / "ca_la_demographics.csv"
    demo_dst.write_bytes(
        (_REPO_ROOT / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv").read_bytes()
    )
    jar_dst = scratch / "tools" / "synthea" / "synthea-with-dependencies.jar"
    cols = "id,name,address,city,state,zip,LAT,LON\n"
    with zipfile.ZipFile(jar_dst, "w") as archive:
        archive.writestr("providers/primary_care_facilities.csv", cols)
        archive.writestr("providers/urgent_care_facilities.csv", cols)

    # 4. Dummy SoCal OSM PBF, Valhalla digest, PMTiles + staged glyphs/sprites
    osm_dst = scratch / "raw" / "osm" / "socal-latest.osm.pbf"
    osm_dst.write_bytes(b"synthetic-osm-pbf")
    oci_digest = "sha256:" + ("a" * 64)
    val_dst = scratch / "containers" / "valhalla_image_digest.txt"
    val_dst.write_text(oci_digest + "\n", encoding="utf-8")

    pm_dst = scratch / "basemap" / "la_mainland.pmtiles"
    pm_dst.write_bytes(_pack_pmtiles_v3_header() + b"\x01\x02")
    (scratch / "basemap" / "sprites" / "light.json").write_text("{}\n", encoding="utf-8")
    (scratch / "basemap" / "sprites" / "light.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (scratch / "basemap" / "glyphs" / "Noto Sans Regular" / "0-255.pbf").write_bytes(b"pbf")
    (scratch / "basemap" / "glyphs" / "Noto Sans Medium" / "0-255.pbf").write_bytes(b"pbf")

    # 5. Locked synthetic manifests self-contained against m0_fixture
    norm_payload = {
        "schema_version": "1.0",
        "validation_mode": "OFFICIAL_SYNTHEA_JAR",
        "excluded_island_municipalities": ["AVALON", "TWO HARBORS"],
        "mappings": {
            "HOLLYWOOD": "Los Angeles",
            "LONG BEACH": "Long Beach",
            "LOS ANGELES": "Los Angeles",
            "PASADENA": "Pasadena",
        },
    }
    (repo / "manifests" / "la_municipality_map.json").write_text(
        json.dumps(norm_payload, indent=2), encoding="utf-8"
    )

    lock_payload = json.loads(
        (_REPO_ROOT / "manifests" / "input_lock.json").read_text(encoding="utf-8")
    )
    lock_payload["active_milestone"] = "M1"
    for entry in lock_payload["assets"]:
        entry["status"] = "LOCKED"
        entry["source_url"] = "synthetic-local-fixture"
        entry["acquired_date"] = "2026-12-06"
        target_path = scratch / entry["expected_scratch_relpath"]
        entry["sha256"] = (
            oci_digest if entry["digest_kind"] == "oci_digest" else _sha256_file(target_path)
        )
    (repo / "manifests" / "input_lock.json").write_text(
        json.dumps(lock_payload, indent=2), encoding="utf-8"
    )

    return repo, scratch, {"CLINIC_ATLAS_SCRATCH_DIR": str(scratch)}


class _DeterministicTestLocator:
    def __init__(self, lat_shift: float = 0.000100) -> None:
        self._lat_shift = lat_shift

    def locate(self, lat: float, lon: float) -> SnapResult:
        snapped_lat = round(lat + self._lat_shift, 6)
        snapped_lon = round(lon, 6)
        return SnapResult(
            snapped_lat=snapped_lat,
            snapped_lon=snapped_lon,
            snap_offset_meters=round(haversine_meters(lat, lon, snapped_lat, snapped_lon), 2),
            drivable=True,
            rejection_reason=None,
        )


def test_verify_locked_assets_and_double_run_determinism(tmp_path: Path) -> None:
    repo, scratch, env = _stage_synthetic_m1_workspace(tmp_path)
    digests = verify_locked_assets_on_disk(repo, env=env)
    assert len(digests) == 7

    # Tampered file fails lock-check
    osm_file = scratch / "raw" / "osm" / "socal-latest.osm.pbf"
    prev_osm = osm_file.read_bytes()
    osm_file.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_locked_assets_on_disk(repo, env=env)
    osm_file.write_bytes(prev_osm)

    # Run build -> verify double-run determinism with fresh locators
    call_count = 0

    def _fresh_locator() -> _DeterministicTestLocator:
        nonlocal call_count
        call_count += 1
        return _DeterministicTestLocator()

    output_dir = repo / "data" / "spatial"
    _ = run_spatial_build(
        repo,
        output_root=output_dir,
        locator=_fresh_locator(),
        env=env,
        target_prod_count=15,
        mini_per_city=5,
    )
    call_count = 0
    report = verify_m1_artifacts(
        repo,
        locator_factory=_fresh_locator,
        env=env,
        output_root=output_dir,
        target_prod_count=15,
        mini_per_city=5,
    )
    assert call_count == 2  # fresh uncached locator created for Run 1 and Run 2
    assert report.prod_clinic_count == 15
    assert report.mini_clinic_count == 15
    assert len(report.double_run_sha256s) == 8

    # Non-deterministic locator between runs fails closed
    shifts = iter([0.000100, 0.000200])

    def _drifting_locator() -> _DeterministicTestLocator:
        return _DeterministicTestLocator(lat_shift=next(shifts))

    with pytest.raises(ValueError, match="Double-run determinism mismatch"):
        verify_m1_artifacts(
            repo,
            locator_factory=_drifting_locator,
            env=env,
            output_root=output_dir,
            target_prod_count=15,
            mini_per_city=5,
        )


def test_committed_data_spatial_artifacts_pass_offline_validation() -> None:
    """Offline validation of committed data/spatial/ artifacts (no scratch dir required)."""
    paths = resolve_spatial_output_paths(_REPO_ROOT / "data" / "spatial")

    tiger_poly = load_mainland_la_polygon(paths.tiger_geojson)
    assert tiger_poly.contains_point(34.052235, -118.243683)
    assert not tiger_poly.contains_point(33.3428, -118.3282)  # Avalon
    assert not tiger_poly.contains_point(32.9000, -118.5000)  # San Clemente

    prod_reg: ClinicRegistry = load_c1_registry_json(paths.c1_prod)
    mini_reg: ClinicRegistry = load_c1_registry_json(paths.c1_mini)
    assert len(prod_reg.clinics) == 500
    assert len(mini_reg.clinics) == 15

    for clinic in prod_reg.clinics:
        assert tiger_poly.contains_point(clinic.raw_lat, clinic.raw_lon)
        assert tiger_poly.contains_point(clinic.snapped_lat, clinic.snapped_lon)
        assert clinic.snap_offset_meters <= 150.0

    min_pair = min(
        haversine_meters(a.snapped_lat, a.snapped_lon, b.snapped_lat, b.snapped_lon)
        for idx, a in enumerate(prod_reg.clinics)
        for b in prod_reg.clinics[idx + 1 :]
    )
    assert min_pair >= 400.0

    primary_care_prod = sum(1 for c in prod_reg.clinics if c.facility_type == "PRIMARY CARE CLINIC")
    assert primary_care_prod >= 450

    prod_ids = {c.clinic_id for c in prod_reg.clinics}
    assert {c.clinic_id for c in mini_reg.clinics}.issubset(prod_ids)
    assert all(c.facility_type == "PRIMARY CARE CLINIC" for c in mini_reg.clinics)
    mini_city_counts = {
        city: sum(1 for c in mini_reg.clinics if c.synthea_city == city)
        for city in ("Los Angeles", "Long Beach", "Pasadena")
    }
    assert mini_city_counts == {"Los Angeles": 5, "Long Beach": 5, "Pasadena": 5}

    v4_header = (
        "provider_num",
        "npi",
        "name",
        "address",
        "city",
        "state",
        "zip",
        "fips_county",
        "lat",
        "lon",
        "phone",
        "provider_type_code",
        "category",
        "emergency",
        "upin",
        "pin",
        "region_code",
        "bed_count",
        "clia_lab_number",
    )
    verify_synthea_csv_parity(
        prod_reg,
        paths.synthea_prod_dir / "primary_care_facilities.csv",
        expected_columns=v4_header,
        expected_facility_role="PRIMARY_CARE",
    )
    verify_synthea_csv_parity(
        prod_reg,
        paths.synthea_prod_dir / "urgent_care_facilities.csv",
        expected_columns=v4_header,
        expected_facility_role="URGENT_CARE",
    )
    verify_synthea_csv_parity(
        mini_reg,
        paths.synthea_mini_dir / "primary_care_facilities.csv",
        expected_columns=v4_header,
        expected_facility_role="PRIMARY_CARE",
    )
    verify_synthea_csv_parity(
        mini_reg,
        paths.synthea_mini_dir / "urgent_care_facilities.csv",
        expected_columns=v4_header,
        expected_facility_role="URGENT_CARE",
    )
    assert verify_style_json(paths.style_json) == []
