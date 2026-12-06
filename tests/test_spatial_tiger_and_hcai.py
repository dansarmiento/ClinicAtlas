"""Unit tests for Layer 1 TIGER/Line island stripping, Shapely PIP, and HCAI ingestion."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import cast

import pytest

from clinic_atlas.contracts.municipality import MunicipalityNormalizationMap
from clinic_atlas.spatial.hcai import (
    BoundaryDiscrepancyError,
    DuplicateClinicIdError,
    UnmappedMunicipalityError,
    load_and_filter_hcai_clinics,
)
from clinic_atlas.spatial.tiger import (
    load_mainland_la_polygon,
    strip_channel_islands,
    write_stripped_tiger_geojson,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TIGER_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "tiger_la_synthetic_m1_fixture.geojson"
_HCAI_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "hcai_synthetic_m1_fixture.csv"
_MAP_PATH = _REPO_ROOT / "manifests" / "la_municipality_map.json"


_HCAI_HEADER = [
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


def _write_csv_rows(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(_HCAI_HEADER)
        writer.writerows(rows)


def _load_norm_map() -> MunicipalityNormalizationMap:
    raw: object = json.loads(_MAP_PATH.read_text(encoding="utf-8"))
    return MunicipalityNormalizationMap.model_validate(raw)


def test_strip_channel_islands_and_shapely_hole_pip(tmp_path: Path) -> None:
    raw_obj: object = json.loads(_TIGER_FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(raw_obj, dict)
    polygon = strip_channel_islands(cast("dict[str, object]", raw_obj))

    # Mainland LA points accepted
    assert polygon.contains_point(34.052235, -118.243683)
    assert polygon.contains_point(33.767000, -118.189200)
    # Channel Islands stripped and rejected
    assert not polygon.contains_point(33.3428, -118.3282)  # Avalon
    assert not polygon.contains_point(33.4436, -118.4979)  # Two Harbors
    assert not polygon.contains_point(32.9000, -118.5000)  # San Clemente
    # Interior polygon hole rejected by Shapely PIP
    assert not polygon.contains_point(34.3000, -118.0000)

    out_path = tmp_path / "la_mainland.geojson"
    sha = write_stripped_tiger_geojson(polygon, out_path)
    assert len(sha) == 64
    reloaded = load_mainland_la_polygon(out_path)
    assert reloaded.contains_point(34.052235, -118.243683)
    assert not reloaded.contains_point(33.3428, -118.3282)


def test_hcai_filtering_exact_dedup_and_row_order_invariance(tmp_path: Path) -> None:
    polygon = load_mainland_la_polygon(_TIGER_FIXTURE)
    norm_map = _load_norm_map()

    candidates, stats = load_and_filter_hcai_clinics(_HCAI_FIXTURE, polygon, norm_map)
    assert [cand.clinic_id for cand in candidates] == [
        "HCAI-001",
        "HCAI-002",
        "HCAI-003",
        "HCAI-004",
        "HCAI-005",
    ]
    assert candidates[1].synthea_city == "Los Angeles"  # HOLLYWOOD -> Los Angeles
    assert candidates[2].zip_code == "90802"  # ZIP+4 normalized to 5 digits
    assert stats.exact_duplicate_rows_collapsed == 1
    assert stats.non_la_county == 1
    assert stats.inactive_status == 1
    assert stats.excluded_category == 5
    assert stats.po_box_or_bad_address == 1
    assert stats.missing_or_invalid_coords == 1
    assert stats.invalid_zip == 1
    assert stats.excluded_island_city == 1
    assert stats.outside_tiger_polygon == 1

    # Reverse CSV row order and verify byte-identical candidate tuple
    with _HCAI_FIXTURE.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    header, body = rows[0], rows[1:]
    reversed_csv = tmp_path / "reversed_hcai.csv"
    with reversed_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(reversed(body))

    rev_candidates, rev_stats = load_and_filter_hcai_clinics(reversed_csv, polygon, norm_map)
    assert rev_candidates == candidates
    assert rev_stats == stats


def test_hcai_conflicting_duplicate_id_fails_closed(tmp_path: Path) -> None:
    polygon = load_mainland_la_polygon(_TIGER_FIXTURE)
    norm_map = _load_norm_map()

    bad_csv = tmp_path / "conflict.csv"
    _write_csv_rows(
        bad_csv,
        [
            [
                "DUP-1",
                "Clinic Alpha",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "100 Main St",
                "Los Angeles",
                "90012",
                "34.052235",
                "-118.243683",
            ],
            [
                "DUP-2",
                "Clinic Beta",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "200 Main St",
                "Los Angeles",
                "90012",
                "34.060000",
                "-118.250000",
            ],
            [
                "DUP-1",
                "Clinic Alpha Renamed",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "100 Main St",
                "Los Angeles",
                "90012",
                "34.052235",
                "-118.243683",
            ],
        ],
    )
    with pytest.raises(DuplicateClinicIdError, match="DUP-1"):
        load_and_filter_hcai_clinics(bad_csv, polygon, norm_map)


def test_hcai_batch_collects_all_unmapped_municipalities(tmp_path: Path) -> None:
    polygon = load_mainland_la_polygon(_TIGER_FIXTURE)
    norm_map = _load_norm_map()

    bad_csv = tmp_path / "unmapped.csv"
    _write_csv_rows(
        bad_csv,
        [
            [
                "U-1",
                "Clinic Z",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "100 Main St",
                "Zeta City",
                "90012",
                "34.052235",
                "-118.243683",
            ],
            [
                "U-2",
                "Clinic A1",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "200 Main St",
                "Alpha Town",
                "90012",
                "34.060000",
                "-118.250000",
            ],
            [
                "U-3",
                "Clinic A2",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "300 Main St",
                "Alpha Town",
                "90012",
                "34.070000",
                "-118.260000",
            ],
        ],
    )
    with pytest.raises(UnmappedMunicipalityError) as exc_info:
        load_and_filter_hcai_clinics(bad_csv, polygon, norm_map)
    assert exc_info.value.unmapped_counts == {"ALPHA TOWN": 2, "ZETA CITY": 1}
    assert "ALPHA TOWN (2), ZETA CITY (1)" in str(exc_info.value)


def test_hcai_batch_collects_tiger_vs_layer0_boundary_discrepancies(tmp_path: Path) -> None:
    # Expand TIGER polygon slightly beyond Layer 0 guard near San Pedro offshore (-118.25, 33.68)
    expanded_tiger = strip_channel_islands(
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [-118.95, 33.66],
                    [-117.64, 33.66],
                    [-117.64, 34.83],
                    [-118.95, 34.83],
                    [-118.95, 33.66],
                ]
            ],
        }
    )
    norm_map = _load_norm_map()

    bad_csv = tmp_path / "boundary_discrepancy.csv"
    _write_csv_rows(
        bad_csv,
        [
            [
                "BD-2",
                "South Edge Two",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "200 Coast Rd",
                "San Pedro",
                "90731",
                "33.680000",
                "-118.250000",
            ],
            [
                "BD-1",
                "South Edge One",
                "Community Clinic",
                "Open",
                "Los Angeles",
                "100 Coast Rd",
                "Long Beach",
                "90802",
                "33.680000",
                "-118.180000",
            ],
        ],
    )
    with pytest.raises(BoundaryDiscrepancyError) as exc_info:
        load_and_filter_hcai_clinics(bad_csv, expanded_tiger, norm_map)
    discrepancies = exc_info.value.discrepancies
    assert [item.clinic_id for item in discrepancies] == ["BD-1", "BD-2"]
    assert "BD-1" in str(exc_info.value)
    assert "BD-2" in str(exc_info.value)
