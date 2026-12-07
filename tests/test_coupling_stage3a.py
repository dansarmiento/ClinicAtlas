"""Hermetic offline unit tests for Stage 3A residential snapping, fallback & tie-band."""

from __future__ import annotations

import http.client
import json
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import duckdb
import pytest
from tests.conftest import make_clinic_registry

from clinic_atlas.contracts import haversine_meters, haversine_miles
from clinic_atlas.coupling.config import MATRIX_MAX_BLOCK, CouplingRoutingError, CouplingSnapError
from clinic_atlas.coupling.stage3a import (
    MainlandZipCatalog,
    StagedPatient,
    evaluate_top_candidates,
    load_mainland_zip_catalog,
    normalize_city_key,
    normalize_zip5,
    parse_mainland_zip_catalog_rows,
    resolve_clinic_routing_coords,
    run_stage3a,
    select_best_residential_edge,
)
from clinic_atlas.coupling.valhalla_client import HttpCouplingValhallaClient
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


def test_keepalive_reconnect_spatial_presort_and_442_batch_split(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    # 1. Thread-local keep-alive reconnect on transient RemoteDisconnected + close()
    created_conns: list[object] = []

    class _FakeResp:
        def __init__(self, body: bytes) -> None:
            self._body = body
            self.status = 200
            self.will_close = False

        def read(self) -> bytes:
            return self._body

    class _FakeConn:
        def __init__(self, idx: int) -> None:
            self.idx = idx
            self.closed = False
            self.calls = 0

        def request(
            self,
            method: str,
            path: str,
            body: bytes | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> None:
            _ = (method, path, body, headers)
            self.calls += 1

        def getresponse(self) -> _FakeResp:
            if self.idx == 0 and self.calls == 2:
                raise http.client.RemoteDisconnected("stale keep-alive")
            return _FakeResp(b'{"version":"3.5.1"}')

        def close(self) -> None:
            self.closed = True

    def _fake_http_conn(*_args: object, **_kwargs: object) -> _FakeConn:
        conn = _FakeConn(len(created_conns))
        created_conns.append(conn)
        return conn

    monkeypatch.setattr(
        "clinic_atlas.coupling.valhalla_client.http.client.HTTPConnection", _fake_http_conn
    )
    client = HttpCouplingValhallaClient()
    assert client.check_status() == {"version": "3.5.1"}
    assert client.check_status() == {"version": "3.5.1"}
    assert len(created_conns) == 2
    client.close()
    assert all(getattr(c, "closed", False) for c in created_conns)

    # 2. Multi-patient HTTP 400 error-442 split retry + spatial pre-sort
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea.jar"
    _write_fake_jar(jar_path)
    zip_catalog = load_mainland_zip_catalog(jar_path, mainland_tiger)

    rows = [
        (
            f"PAT-{idx:04d}",
            None,
            "90012",
            round(registry.clinics[idx % 15].snapped_lat + 0.0002 + idx * 0.00001, 6),
            round(registry.clinics[idx % 15].snapped_lon + 0.0002, 6),
            "Los Angeles",
        )
        for idx in range(20)
    ]
    db_path = tmp_path / "split442.duckdb"
    _write_synthetic_patients_db(db_path, rows)

    class _Batch442Client(_FakeStage3AValhallaClient):
        def __init__(self) -> None:
            super().__init__()
            self._bad_coord: tuple[float, float] | None = None

        def sources_to_targets(
            self,
            sources: Sequence[tuple[float, float]],
            targets: Sequence[tuple[float, float]],
        ) -> list[list[dict[str, object]]]:
            if self._bad_coord is None:
                self._bad_coord = sources[0]
            if self._bad_coord in sources:
                raise CouplingRoutingError(
                    'Valhalla POST /sources_to_targets returned HTTP 400: {"error_code":442}'
                )
            return super().sources_to_targets(sources, targets)

    res = run_stage3a(db_path, registry, mainland_tiger, zip_catalog, _Batch442Client())
    assert res.telemetry.total_patients == 20
    assert res.telemetry.primary_snapped_count == 19
    assert res.telemetry.zip_fallback_count == 1
    assert [r.patient_id for r in res.coupling_table.rows] == sorted(
        r.patient_id for r in res.coupling_table.rows
    )

    # 3. Spatial pre-sort activates only when len(clinics) > MATRIX_MAX_BLOCK (e.g. prod),
    # packing 30 3-region interleaved patients into <=3 batches (vs ~15 un-presorted),
    # while <=25 preserves canonical patient_id batching.
    prod_clinics = list(make_clinic_registry("prod").clinics)
    lat_sorted = sorted(prod_clinics, key=lambda c: c.snapped_lat)
    south_clinic = lat_sorted[0]
    central_clinic = lat_sorted[len(lat_sorted) // 2]
    north_clinic = lat_sorted[-1]
    anchors = (south_clinic, central_clinic, north_clinic)

    interleaved_pats = [
        StagedPatient(
            patient_id=f"PAT-{idx:04d}",
            zip5="90012",
            batch_city="Los Angeles",
            raw_lat=anchors[idx % 3].snapped_lat,
            raw_lon=anchors[idx % 3].snapped_lon,
        )
        for idx in range(30)
    ]
    snapped_map = {p.patient_id: (p.raw_lat, p.raw_lon) for p in interleaved_pats}

    presort_client = _FakeStage3AValhallaClient()
    _, routes_prod, _, _ = evaluate_top_candidates(
        interleaved_pats, snapped_map, prod_clinics, presort_client
    )
    assert set(routes_prod) == {p.patient_id for p in interleaved_pats}
    assert len(presort_client.matrix_calls) <= 3

    subset_25 = list(dict.fromkeys([*anchors, *lat_sorted[:25]]))[:MATRIX_MAX_BLOCK]
    mini_order_client = _FakeStage3AValhallaClient()
    _, routes_25, _, _ = evaluate_top_candidates(
        interleaved_pats, snapped_map, subset_25, mini_order_client
    )
    assert set(routes_25) == {p.patient_id for p in interleaved_pats}
    assert [src_cnt for src_cnt, _ in mini_order_client.matrix_calls] == [25, 5]


def test_stage3a_cascades_unreachable_zip_fallback_to_alt_city_zip_then_clinic_and_fails_closed(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea_multi_la.jar"
    csv_body = (
        ",USPS,ST,NAME,ZCTA5,LAT,LON\n"
        "0,California,CA,Los Angeles,90021,34.029036,-118.237870\n"
        "1,California,CA,Los Angeles,90013,34.045380,-118.240474\n"
        "2,California,CA,Pasadena,91101,34.147800,-118.144500\n"
    )
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr("geography/zipcodes.csv", csv_body)
    zip_catalog = load_mainland_zip_catalog(jar_path, mainland_tiger)

    # 16 patients: PAT-0000 sits offshore (fallback to 90021 -> unreachable -> alt LA zip 90013);
    # PAT-0001 sits offshore in Long Beach (no alternate LB zip -> fallback to nearest city clinic).
    rows = [
        ("PAT-0000", None, "90021", 33.900000, -118.700000, "Los Angeles"),
        ("PAT-0001", None, "90802", 33.900000, -118.700000, "Long Beach"),
    ] + [
        (
            f"PAT-{idx:04d}",
            None,
            "90012",
            round(registry.clinics[idx % 15].snapped_lat + 0.0003, 6),
            round(registry.clinics[idx % 15].snapped_lon + 0.0003, 6),
            "Los Angeles",
        )
        for idx in range(2, 16)
    ]
    db_path = tmp_path / "cascade.duckdb"
    _write_synthetic_patients_db(db_path, rows)

    class _CascadeClient(_FakeStage3AValhallaClient):
        def sources_to_targets(
            self,
            sources: Sequence[tuple[float, float]],
            targets: Sequence[tuple[float, float]],
        ) -> list[list[dict[str, object]]]:
            # Locate shifts ZIP 90021 by (+0.0001, +0.0001); fail it with 442.
            bad_zip_pt = (34.029136, -118.237770)
            if bad_zip_pt in sources:
                raise CouplingRoutingError(
                    'Valhalla POST /sources_to_targets returned HTTP 400: {"error_code":442}'
                )
            # Also make Long Beach clinic anchor fail on 442 only in AllDead variant below.
            return super().sources_to_targets(sources, targets)

    res = run_stage3a(db_path, registry, mainland_tiger, zip_catalog, _CascadeClient())
    assert res.telemetry.total_patients == 16
    assert (
        res.telemetry.primary_snapped_count
        + res.telemetry.zip_fallback_count
        + res.telemetry.city_fallback_count
    ) == 16
    assert res.telemetry.city_fallback_count == 2
    by_pid = {r.patient_id: r for r in res.coupling_table.rows}
    assert by_pid["PAT-0000"].snapped_home_lat == 34.04548
    assert by_pid["PAT-0000"].snapped_home_lon == -118.240374

    # Even clinic anchor unreachable must still fail closed with CouplingRoutingError.
    class _UnreachableClinicClient(_CascadeClient):
        def sources_to_targets(
            self,
            sources: Sequence[tuple[float, float]],
            targets: Sequence[tuple[float, float]],
        ) -> list[list[dict[str, object]]]:
            if len(sources) == 1 and any(
                haversine_meters(sources[0][0], sources[0][1], c.snapped_lat, c.snapped_lon) < 50.0
                for c in registry.clinics
            ):
                raise CouplingRoutingError(
                    'Valhalla POST /sources_to_targets returned HTTP 400: {"error_code":442}'
                )
            return super().sources_to_targets(sources, targets)

    lb_only_db = tmp_path / "lb_fail.duckdb"
    _write_synthetic_patients_db(
        lb_only_db,
        [("PAT-FAIL", None, "90802", 33.900000, -118.700000, "Long Beach")],
    )
    with pytest.raises(CouplingRoutingError, match="442"):
        run_stage3a(
            lb_only_db,
            registry,
            mainland_tiger,
            zip_catalog,
            _UnreachableClinicClient(),
        )


def test_resolve_clinic_routing_coords_prefers_road_and_fails_closed(
    mainland_tiger: MainlandLaPolygon,
) -> None:
    registry = make_clinic_registry("mini")
    bad_clinic = registry.clinics[3]
    bad_coord = (bad_clinic.snapped_lat, bad_clinic.snapped_lon)
    service_ok = (round(bad_clinic.snapped_lat + 0.0001, 6), round(bad_clinic.snapped_lon, 6))
    public_road = (round(bad_clinic.snapped_lat + 0.00025, 6), round(bad_clinic.snapped_lon, 6))

    class _ServiceClinicValhallaClient(_FakeStage3AValhallaClient):
        def __init__(self, *, allow_fallback: bool = True) -> None:
            super().__init__()
            self._allow_fallback = allow_fallback

        def locate_batch(
            self, locations: Sequence[Mapping[str, object]]
        ) -> list[dict[str, object]]:
            if not self._allow_fallback:
                return [{"edges": []} for _ in locations]
            return [
                {
                    "edges": [
                        {
                            "correlated_lat": service_ok[0],
                            "correlated_lon": service_ok[1],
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
                            "correlated_lat": public_road[0],
                            "correlated_lon": public_road[1],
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
                for _ in locations
            ]

        def sources_to_targets(
            self,
            sources: Sequence[tuple[float, float]],
            targets: Sequence[tuple[float, float]],
        ) -> list[list[dict[str, object]]]:
            if bad_coord in targets:
                return [
                    [
                        {"time": None, "distance": None}
                        if t == bad_coord
                        else {"time": 120.0, "distance": 1.0}
                        for t in targets
                    ]
                    for _ in sources
                ]
            if bad_coord in sources:
                raise CouplingRoutingError(
                    'Valhalla POST /sources_to_targets returned HTTP 400: {"error_code":442}'
                )
            return super().sources_to_targets(sources, targets)

    resolved = resolve_clinic_routing_coords(
        registry, mainland_tiger, _ServiceClinicValhallaClient(allow_fallback=True)
    )
    assert resolved[bad_clinic.clinic_id] == public_road
    for clinic in registry.clinics:
        if clinic.clinic_id != bad_clinic.clinic_id:
            assert resolved[clinic.clinic_id] == (clinic.snapped_lat, clinic.snapped_lon)

    with pytest.raises(CouplingRoutingError, match="no bidirectional-reachable public road"):
        resolve_clinic_routing_coords(
            registry, mainland_tiger, _ServiceClinicValhallaClient(allow_fallback=False)
        )


def test_stage3a_normalizes_out_of_socal_homonym_raw_home_preserving_telemetry(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea_burbank.jar"
    csv_body = (
        ",USPS,ST,NAME,ZCTA5,LAT,LON\n"
        "0,California,CA,Los Angeles,90012,34.061500,-118.238500\n"
        "1,California,CA,Burbank,91502,34.176817,-118.309323\n"
    )
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr("geography/zipcodes.csv", csv_body)
    zip_catalog = load_mainland_zip_catalog(jar_path, mainland_tiger)

    rows = [
        ("PAT-HOMONYM", None, "91502", 37.311130, -121.956434, "Burbank"),
    ] + [
        (
            f"PAT-{idx:04d}",
            None,
            "90012",
            round(registry.clinics[idx % 15].snapped_lat + 0.0003, 6),
            round(registry.clinics[idx % 15].snapped_lon + 0.0003, 6),
            "Los Angeles",
        )
        for idx in range(1, 16)
    ]
    db_path = tmp_path / "homonym.duckdb"
    _write_synthetic_patients_db(db_path, rows)

    res = run_stage3a(db_path, registry, mainland_tiger, zip_catalog, _FakeStage3AValhallaClient())
    assert res.telemetry.total_patients == 16
    assert res.telemetry.raw_outside_guard_ring_count == 1
    homonym_row = next(r for r in res.coupling_table.rows if r.patient_id == "PAT-HOMONYM")
    assert homonym_row.raw_home_lat == 34.176817
    assert homonym_row.raw_home_lon == -118.309323
    assert mainland_tiger.contains_point(homonym_row.snapped_home_lat, homonym_row.snapped_home_lon)


def test_stage3a_fails_closed_on_channel_islands_raw_home(
    tmp_path: Path,
    mainland_tiger: MainlandLaPolygon,
) -> None:
    registry = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea_islands.jar"
    csv_body = (
        ",USPS,ST,NAME,ZCTA5,LAT,LON\n0,California,CA,Los Angeles,90012,34.061500,-118.238500\n"
    )
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr("geography/zipcodes.csv", csv_body)
    zip_catalog = load_mainland_zip_catalog(jar_path, mainland_tiger)

    island_cases = (
        ("catalina_interior", 33.342800, -118.328200, "Santa Catalina"),
        ("catalina_north_edge", 33.500000, -118.450000, "Santa Catalina"),
        ("san_clemente", 32.900000, -118.500000, "San Clemente"),
    )
    for label, raw_lat, raw_lon, expected_island in island_cases:
        db_path = tmp_path / f"{label}.duckdb"
        _write_synthetic_patients_db(
            db_path,
            [("PAT-ISLAND", None, "90012", raw_lat, raw_lon, "Los Angeles")],
        )
        with pytest.raises(CouplingSnapError, match=expected_island):
            run_stage3a(
                db_path, registry, mainland_tiger, zip_catalog, _FakeStage3AValhallaClient()
            )
