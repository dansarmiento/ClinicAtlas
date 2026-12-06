"""Hermetic offline unit tests for Stage 3A residential snapping, fallback & tie-band."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import duckdb
import pytest
from tests.conftest import make_clinic_registry

from clinic_atlas.contracts import haversine_miles
from clinic_atlas.coupling.config import MATRIX_MAX_BLOCK, CouplingSnapError
from clinic_atlas.coupling.stage3a import (
    MainlandZipCatalog,
    load_mainland_zip_catalog,
    normalize_city_key,
    normalize_zip5,
    parse_mainland_zip_catalog_rows,
    run_stage3a,
    select_best_residential_edge,
)
from clinic_atlas.spatial.tiger import MainlandLaPolygon, load_mainland_la_polygon

_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def mainland_tiger() -> MainlandLaPolygon:
    return load_mainland_la_polygon(
        _REPO_ROOT / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
    )


class _FakeStage3AValhallaClient:
    """Offline fake Valhalla client for Stage 3A tests."""

    def __init__(
        self,
        *,
        fast_clinic_id: str | None = None,
        zero_time_patient_idx: int | None = None,
        clinic_coords: Sequence[tuple[str, float, float]] = (),
        tie_band_pair: tuple[str, str] | None = None,
    ) -> None:
        self.locate_calls: list[list[dict[str, object]]] = []
        self.matrix_calls: list[tuple[int, int]] = []
        self._fast_clinic_id = fast_clinic_id
        self._zero_time_patient_idx = zero_time_patient_idx
        self._clinic_coords = list(clinic_coords)
        self._tie_band_pair = tie_band_pair
        self._seen_matrix_rows = 0

    def check_status(self) -> dict[str, object]:
        return {
            "version": "3.5.1",
            "available_actions": ["locate", "sources_to_targets", "route", "isochrone"],
        }

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        self.locate_calls.append([dict(loc) for loc in locations])
        results: list[dict[str, object]] = []
        for loc in locations:
            lat = float(str(loc["lat"]))
            lon = float(str(loc["lon"]))
            # Verify residential search_filter is passed on every request.
            assert loc.get("search_filter") == {
                "exclude_ramp": True,
                "exclude_tunnel": True,
                "max_road_class": "primary",
            }
            results.append(
                {
                    "edges": [
                        {
                            "correlated_lat": round(lat + 0.0001, 6),
                            "correlated_lon": round(lon + 0.0001, 6),
                            "edge": {
                                "access": {"car": True},
                                "classification": {
                                    "classification": "residential",
                                    "use": "road",
                                    "link": False,
                                },
                            },
                        }
                    ]
                }
            )
        return results

    def sources_to_targets(
        self,
        sources: Sequence[tuple[float, float]],
        targets: Sequence[tuple[float, float]],
    ) -> list[list[dict[str, object]]]:
        assert len(sources) <= MATRIX_MAX_BLOCK
        assert len(targets) <= MATRIX_MAX_BLOCK
        self.matrix_calls.append((len(sources), len(targets)))

        coord_to_cid = {(lat, lon): cid for cid, lat, lon in self._clinic_coords}
        rows: list[list[dict[str, object]]] = []
        for slat, slon in sources:
            p_idx = self._seen_matrix_rows
            self._seen_matrix_rows += 1
            row_cells: list[dict[str, object]] = []
            for tlat, tlon in targets:
                cid = coord_to_cid.get((tlat, tlon), "")
                miles = max(0.3, haversine_miles(slat, slon, tlat, tlon) * 1.25)
                sec = round((miles / 25.0) * 3600.0)
                if self._tie_band_pair is not None and cid in self._tie_band_pair:
                    # Put both clinics inside a tight 45-second tie-band so seeded balancing fires.
                    sec = 300 if cid == self._tie_band_pair[0] else 345
                elif self._fast_clinic_id is not None and cid == self._fast_clinic_id:
                    sec = 120
                elif self._fast_clinic_id is not None:
                    sec = max(sec, 1200)
                if self._zero_time_patient_idx is not None and p_idx == self._zero_time_patient_idx:
                    sec = 0
                row_cells.append({"time": float(sec), "distance": round(miles, 3)})
            rows.append(row_cells)
        return rows

    def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        exclude_locations: Sequence[tuple[float, float]] = (),
    ) -> dict[str, object]:
        raise NotImplementedError

    def isochrone(
        self,
        origin: tuple[float, float],
        *,
        contours_minutes: Sequence[int] = (10, 20, 30),
        generalize: int = 250,
        denoise: float = 1.0,
    ) -> dict[str, object]:
        raise NotImplementedError


def _write_synthetic_patients_db(
    db_path: Path,
    patient_rows: Sequence[tuple[str, str | None, str | None, float, float, str]],
) -> None:
    con = duckdb.connect(str(db_path))
    try:
        con.execute(
            """
            CREATE TABLE patients (
                id VARCHAR,
                deathdate DATE,
                zip VARCHAR,
                lat DOUBLE,
                lon DOUBLE,
                batch_city VARCHAR
            )
            """
        )
        con.executemany("INSERT INTO patients VALUES (?, ?, ?, ?, ?, ?)", list(patient_rows))
    finally:
        con.close()


def _write_fake_jar(jar_path: Path) -> None:
    csv_body = (
        ",USPS,ST,NAME,ZCTA5,LAT,LON\n"
        "0,California,CA,Los Angeles,90012,34.061500,-118.238500\n"
        "1,California,CA,Long Beach,90802,33.770100,-118.193700\n"
        "2,California,CA,Seal Beach,90740,33.741400,-118.104800\n"
        "3,California,CA,Avalon,90704,33.342800,-118.328200\n"
        "4,California,CA,Pasadena,91101,34.147800,-118.144500\n"
    )
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr("geography/zipcodes.csv", csv_body)


def test_zip_normalization_and_jar_catalog_filtering(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    assert normalize_zip5("90802-1234") == "90802"
    assert normalize_zip5(" 90012 ") == "90012"
    assert normalize_city_key("  long   beach ") == "LONG BEACH"

    tiger = mainland_tiger
    jar_path = tmp_path / "synthea.jar"
    _write_fake_jar(jar_path)
    catalog = load_mainland_zip_catalog(jar_path, tiger)
    assert set(catalog.by_zip) == {"90012", "90802", "91101"}
    assert "90740" not in catalog.by_zip  # Orange County excluded
    assert "90704" not in catalog.by_zip  # Catalina Island excluded
    assert "LONG BEACH" in catalog.by_city

    with pytest.raises(CouplingSnapError, match="0 valid centroids"):
        parse_mainland_zip_catalog_rows(
            [
                {
                    "ST": "CA",
                    "ZCTA5": "90704",
                    "LAT": "33.3428",
                    "LON": "-118.3282",
                    "NAME": "Avalon",
                }
            ],
            tiger,
        )


def test_residential_locate_edge_tiering_and_filtering(
    mainland_tiger: MainlandLaPolygon,
) -> None:
    tiger = mainland_tiger
    raw_lat, raw_lon = 34.052200, -118.243700

    # Motorway, track, low-reach (<50), and non-car edges are rejected while residential
    # beats closer service_road.
    locate_item = {
        "edges": [
            {
                "inbound_reach": 50,
                "outbound_reach": 50,
                "correlated_lat": 34.052205,
                "correlated_lon": -118.243705,
                "edge": {
                    "access": {"car": True},
                    "classification": {
                        "classification": "service_other",
                        "use": "track",
                        "link": False,
                    },
                },
            },
            {
                "inbound_reach": 12,
                "outbound_reach": 12,
                "correlated_lat": 34.052208,
                "correlated_lon": -118.243708,
                "edge": {
                    "access": {"car": True},
                    "classification": {
                        "classification": "residential",
                        "use": "road",
                        "link": False,
                    },
                },
            },
            {
                "inbound_reach": 50,
                "outbound_reach": 50,
                "correlated_lat": 34.052210,
                "correlated_lon": -118.243710,
                "edge": {
                    "access": {"car": True},
                    "classification": {"classification": "motorway", "use": "road", "link": False},
                },
            },
            {
                "inbound_reach": 50,
                "outbound_reach": 50,
                "correlated_lat": 34.052220,
                "correlated_lon": -118.243720,
                "edge": {
                    "access": {"car": False},
                    "classification": {
                        "classification": "residential",
                        "use": "road",
                        "link": False,
                    },
                },
            },
            {
                "inbound_reach": 50,
                "outbound_reach": 50,
                "correlated_lat": 34.052230,
                "correlated_lon": -118.243730,
                "edge": {
                    "access": {"car": True},
                    "classification": {
                        "classification": "service_other",
                        "use": "service_road",
                        "link": False,
                    },
                },
            },
            {
                "inbound_reach": 50,
                "outbound_reach": 50,
                "correlated_lat": 34.052400,
                "correlated_lon": -118.243900,
                "edge": {
                    "access": {"car": True},
                    "classification": {
                        "classification": "residential",
                        "use": "road",
                        "link": False,
                    },
                },
            },
        ]
    }
    chosen = select_best_residential_edge(
        raw_lat,
        raw_lon,
        locate_item,
        tiger,
        max_offset_meters=1000.0,
    )
    assert chosen == (34.052400, -118.243900)


def test_stage3a_zip_fallback_zero_clamp_tie_band_and_anti_starvation(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    tiger = mainland_tiger
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea.jar"
    _write_fake_jar(jar_path)
    zip_catalog: MainlandZipCatalog = load_mainland_zip_catalog(jar_path, tiger)

    # Create 22 patients:
    # - 18 in Mainland LA
    # - 2 in Orange County Seal Beach (90740, batch_city="Long Beach" -> city fallback)
    # - 2 in Long Beach Harbor water (zip="90802" -> zip fallback)
    rows: list[tuple[str, str | None, str | None, float, float, str]] = []
    for idx in range(18):
        clinic = registry.clinics[idx % 15]
        rows.append(
            (
                f"PAT-{idx:04d}",
                None,
                "90012",
                round(clinic.snapped_lat + 0.0003, 6),
                round(clinic.snapped_lon + 0.0003, 6),
                "Los Angeles",
            )
        )
    rows.append(("PAT-0018", None, "90740", 33.741400, -118.104800, "Long Beach"))
    rows.append(("PAT-0019", None, "90740", 33.741500, -118.104900, "Long Beach"))
    rows.append(("PAT-0020", None, "90802", 33.688384, -118.150000, "Long Beach"))
    rows.append(("PAT-0021", None, "90802", 33.689000, -118.151000, "Long Beach"))

    db_path = tmp_path / "m2.duckdb"
    _write_synthetic_patients_db(db_path, rows)

    clinic_coords = [(c.clinic_id, c.snapped_lat, c.snapped_lon) for c in registry.clinics]
    client = _FakeStage3AValhallaClient(
        fast_clinic_id="CL-0001",
        zero_time_patient_idx=0,
        clinic_coords=clinic_coords,
        tie_band_pair=("CL-0001", "CL-0002"),
    )

    res = run_stage3a(db_path, registry, tiger, zip_catalog, client)
    assert res.telemetry.total_patients == 22
    assert res.telemetry.primary_snapped_count == 18
    assert res.telemetry.zip_fallback_count == 2
    assert res.telemetry.city_fallback_count == 2
    assert res.telemetry.raw_outside_tiger_count == 4
    assert res.telemetry.zero_drive_seconds_clamped_count >= 1
    assert res.telemetry.tie_band_allocated_count >= 1
    assert res.telemetry.anti_starvation_repair_count >= 1

    panel_counts = {c.clinic_id: 0 for c in registry.clinics}
    for r in res.coupling_table.rows:
        panel_counts[r.assigned_clinic_id] += 1
        assert tiger.contains_point(r.snapped_home_lat, r.snapped_home_lon)
    assert min(panel_counts.values()) >= 1  # Zero empty panels across all 15 clinics

    # Determinism check: reversed DB insertion order yields identical C3 table JSON.
    db_rev = tmp_path / "m2_rev.duckdb"
    _write_synthetic_patients_db(db_rev, list(reversed(rows)))
    res_rev = run_stage3a(
        db_rev,
        registry,
        tiger,
        zip_catalog,
        _FakeStage3AValhallaClient(
            fast_clinic_id="CL-0001",
            zero_time_patient_idx=0,
            clinic_coords=clinic_coords,
            tie_band_pair=("CL-0001", "CL-0002"),
        ),
    )
    assert json.dumps(res.coupling_table.model_dump(mode="json"), sort_keys=True) == json.dumps(
        res_rev.coupling_table.model_dump(mode="json"), sort_keys=True
    )


def test_stage3a_rejects_deceased_staged_patient(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    tiger = mainland_tiger
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea.jar"
    _write_fake_jar(jar_path)
    zip_catalog = load_mainland_zip_catalog(jar_path, tiger)

    db_path = tmp_path / "deceased.duckdb"
    _write_synthetic_patients_db(
        db_path,
        [("PAT-DEAD", "2025-02-01", "90012", 34.05, -118.24, "Los Angeles")],
    )
    with pytest.raises(CouplingSnapError, match="deathdate"):
        run_stage3a(db_path, registry, tiger, zip_catalog, _FakeStage3AValhallaClient())


def test_stage3a_promotes_unreachable_primary_snap_to_zip_fallback(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea.jar"
    _write_fake_jar(jar_path)
    zip_catalog = load_mainland_zip_catalog(jar_path, mainland_tiger)

    rows = [
        (
            f"PAT-{idx:04d}",
            None,
            "90012",
            round(registry.clinics[idx % 15].snapped_lat + 0.0003, 6),
            round(registry.clinics[idx % 15].snapped_lon + 0.0003, 6),
            "Los Angeles",
        )
        for idx in range(16)
    ]
    db_path = tmp_path / "gated.duckdb"
    _write_synthetic_patients_db(db_path, rows)

    class _GatedFirstPatientClient(_FakeStage3AValhallaClient):
        def __init__(self) -> None:
            super().__init__()
            self._first_src: tuple[float, float] | None = None

        def sources_to_targets(
            self,
            sources: Sequence[tuple[float, float]],
            targets: Sequence[tuple[float, float]],
        ) -> list[list[dict[str, object]]]:
            grid = super().sources_to_targets(sources, targets)
            if self._first_src is None:
                self._first_src = sources[0]
                # Make patient 0's primary snap unreachable across all clinics.
                grid[0] = [{"time": None, "distance": None} for _ in targets]
            return grid

    res = run_stage3a(db_path, registry, mainland_tiger, zip_catalog, _GatedFirstPatientClient())
    assert res.telemetry.total_patients == 16
    assert res.telemetry.primary_snapped_count == 15
    assert res.telemetry.zip_fallback_count == 1
