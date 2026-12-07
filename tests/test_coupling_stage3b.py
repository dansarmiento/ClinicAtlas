"""Hermetic offline tests for Stage 3B (C6a matrix, C6b routes, 4-dec isochrones)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon, shape
from shapely.prepared import prep
from tests.conftest import make_clinic_registry

from clinic_atlas.contracts import (
    MAX_C6B_SHARD_BYTES,
    assert_c6b_byte_ceiling,
    assert_mainland_la_point,
    decode_polyline,
    encode_polyline,
    haversine_miles,
)
from clinic_atlas.coupling.config import (
    MAX_ROUTE_EXCLUDE_ATTEMPTS,
    CouplingRoutingError,
)
from clinic_atlas.coupling.stage3b import (
    RawClinicIsochrones,
    build_c6a_peer_matrix,
    build_c6b_route_shards,
    build_patient_points_array,
    build_quantized_isochrone_collection,
    compute_nearest_peers_by_clinic,
    count_covered_points,
    fetch_and_clip_all_isochrones,
    fetch_and_clip_clinic_isochrones,
    geodesic_area_sq_km,
)
from clinic_atlas.spatial.tiger import MainlandLaPolygon, load_mainland_la_polygon

_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def mainland_tiger() -> MainlandLaPolygon:
    return load_mainland_la_polygon(
        _REPO_ROOT / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
    )


class _FakeStage3BValhallaClient:
    """Offline fake Valhalla client for C6a, C6b border reroutes, and isochrones."""

    def __init__(
        self,
        *,
        bad_ratio_pair: bool = False,
        oc_detour_first_call: bool = False,
        always_exit_mainland: bool = False,
        dense_route_pts: bool = False,
    ) -> None:
        self._bad_ratio_pair = bad_ratio_pair
        self._oc_detour_first_call = oc_detour_first_call
        self._always_exit_mainland = always_exit_mainland
        self._dense_route_pts = dense_route_pts
        self.matrix_block_sizes: list[tuple[int, int]] = []
        self.route_excludes_seen: list[tuple[tuple[float, float], ...]] = []

    def check_status(self) -> dict[str, object]:
        return {
            "version": "3.5.1",
            "available_actions": ["locate", "sources_to_targets", "route", "isochrone"],
        }

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        raise NotImplementedError

    def sources_to_targets(
        self,
        sources: Sequence[tuple[float, float]],
        targets: Sequence[tuple[float, float]],
    ) -> list[list[dict[str, object]]]:
        self.matrix_block_sizes.append((len(sources), len(targets)))
        rows: list[list[dict[str, object]]] = []
        for slat, slon in sources:
            row_cells: list[dict[str, object]] = []
            for tlat, tlon in targets:
                if (slat, slon) == (tlat, tlon):
                    row_cells.append({"time": 0.0, "distance": 0.0})
                    continue
                hav = haversine_miles(slat, slon, tlat, tlon)
                dist = hav * (0.5 if self._bad_ratio_pair else 1.22)
                sec = (dist / 28.0) * 3600.0
                row_cells.append({"time": sec, "distance": dist})
            rows.append(row_cells)
        return rows

    def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        exclude_locations: Sequence[tuple[float, float]] = (),
    ) -> dict[str, object]:
        self.route_excludes_seen.append(tuple(exclude_locations))
        lat1, lon1 = origin
        lat2, lon2 = destination
        if self._always_exit_mainland:
            shift = len(exclude_locations) * 0.0002
            pts = [
                origin,
                (round(33.782150 - shift, 6), round(-118.092200 + shift, 6)),
                (round(33.780150 - shift, 6), round(-118.090200 + shift, 6)),
                destination,
            ]
        elif self._oc_detour_first_call and not exclude_locations and lat1 < 33.96:
            # Inject an Orange County midpoint (> 250m from endpoints) failing Mainland LA guard.
            pts = [origin, (33.782150, -118.092200), (33.780150, -118.090200), destination]
        elif (
            self._dense_route_pts
            and abs(lat1 - 33.9502) < 0.001
            and abs(lon1 + 118.3798) < 0.001
            and abs(lat2 - 33.9502) < 0.001
            and abs(lon2 + 118.3658) < 0.001
        ):
            # Generate 11,000 zig-zagged vertices on clinic 0 -> 1 to exceed 25 KB raw
            # and exercise adaptive endpoint-preserving simplification (< 25 KB).
            pts = [
                (
                    round(lat1 + (lat2 - lat1) * (k / 11000.0) + (0.00003 if k % 2 else 0.0), 6),
                    round(lon1 + (lon2 - lon1) * (k / 11000.0), 6),
                )
                for k in range(11001)
            ]
        else:
            mid = (round((lat1 + lat2) / 2.0, 6), round((lon1 + lon2) / 2.0, 6))
            pts = [origin, mid, destination]
        return {"trip": {"legs": [{"shape": encode_polyline(pts, precision=6)}]}}

    def isochrone(
        self,
        origin: tuple[float, float],
        *,
        contours_minutes: Sequence[int] = (10, 20, 30),
        generalize: int = 250,
        denoise: float = 1.0,
    ) -> dict[str, object]:
        lat, lon = origin
        # Return in reverse [30, 20, 10] order just like live Valhalla 3.5.1.
        features: list[dict[str, object]] = []
        for minutes in reversed(list(contours_minutes)):
            delta = 0.02 * (minutes / 10.0)
            ring = [
                [lon - delta, lat - delta],
                [lon + delta, lat - delta],
                [lon + delta, lat + delta],
                [lon - delta, lat + delta],
                [lon - delta, lat - delta],
            ]
            features.append(
                {
                    "type": "Feature",
                    "properties": {"contour": minutes},
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                }
            )
        return {"type": "FeatureCollection", "features": features}


def test_c6a_matrix_validation_and_bad_ratio_rejection() -> None:
    registry = make_clinic_registry("mini")
    client = _FakeStage3BValhallaClient()
    matrix, telemetry = build_c6a_peer_matrix(registry, client)
    assert client.matrix_block_sizes == [(15, 15)]
    assert len(matrix.duration_seconds_matrix) == 225
    assert telemetry.min_road_to_haversine_ratio >= 0.98
    assert 5.0 < telemetry.min_implied_mph <= telemetry.max_implied_mph < 75.0

    with pytest.raises(CouplingRoutingError, match="Haversine"):
        build_c6a_peer_matrix(registry, _FakeStage3BValhallaClient(bad_ratio_pair=True))


def test_c6b_border_reroute_simplification_and_failure_cap() -> None:
    registry = make_clinic_registry("mini")
    matrix, _ = build_c6a_peer_matrix(registry, _FakeStage3BValhallaClient())
    peers = compute_nearest_peers_by_clinic(registry, matrix)

    reroute_client = _FakeStage3BValhallaClient(oc_detour_first_call=True)
    shards, telemetry = build_c6b_route_shards(registry, peers, reroute_client)
    assert telemetry.total_route_pairs == 15 * 14
    assert telemetry.border_rerouted_pair_count > 0
    assert telemetry.max_shard_bytes < MAX_C6B_SHARD_BYTES
    for cid, shard in shards.items():
        assert list(shard.peer_polylines) == sorted(shard.peer_polylines)
        assert assert_c6b_byte_ceiling(shard, cid) < MAX_C6B_SHARD_BYTES
        for encoded in shard.peer_polylines.values():
            for lat, lon in decode_polyline(encoded, precision=5):
                assert_mainland_la_point(lat, lon)

    dense_client = _FakeStage3BValhallaClient(dense_route_pts=True)
    dense_shards, dense_tel = build_c6b_route_shards(registry, peers, dense_client)
    assert dense_tel.max_shard_bytes < MAX_C6B_SHARD_BYTES
    assert len(dense_shards) == 15

    # Fails closed when route refuses to stay inside Mainland LA after MAX_ROUTE_EXCLUDE_ATTEMPTS.
    always_bad = _FakeStage3BValhallaClient(always_exit_mainland=True)
    with pytest.raises(
        CouplingRoutingError, match=f"{MAX_ROUTE_EXCLUDE_ATTEMPTS} exclude_locations reroutes"
    ):
        build_c6b_route_shards(registry, peers, always_bad)


def test_isochrone_clipping_per_band_quantization_and_reloaded_pip(
    mainland_tiger: MainlandLaPolygon,
) -> None:
    tiger = mainland_tiger
    registry = make_clinic_registry("mini")
    clinic = registry.clinics[0]
    raw_iso: RawClinicIsochrones = fetch_and_clip_clinic_isochrones(
        clinic,
        tiger,
        _FakeStage3BValhallaClient(),
    )

    # Also test sliver removal + zero post-union simplify monotonicity.
    tiny_sliver = Polygon(
        [
            (-118.30, 34.00),
            (-118.2995, 34.00),
            (-118.2995, 34.0005),
            (-118.30, 34.0005),
            (-118.30, 34.00),
        ]
    )
    assert geodesic_area_sq_km(tiny_sliver) < 0.01

    patient_pts = [
        Point(clinic.snapped_lon, clinic.snapped_lat),
        Point(clinic.snapped_lon + 0.025, clinic.snapped_lat + 0.025),
        Point(clinic.snapped_lon + 0.045, clinic.snapped_lat + 0.045),
    ]
    fc = build_quantized_isochrone_collection(raw_iso, patient_pts, simplify_tolerance=0.001)
    dumped = json.loads(json.dumps(fc.model_dump(mode="json")))
    areas = [feat["properties"]["area_sq_km"] for feat in dumped["features"]]
    counts = [feat["properties"]["patient_count"] for feat in dumped["features"]]
    assert areas[0] < areas[1] < areas[2]
    assert counts == [1, 2, 3]
    for feat in dumped["features"]:
        geom = shape(feat["geometry"])
        assert geom.is_valid
        assert (
            sum(1 for pt in patient_pts if prep(geom).covers(pt))
            == (feat["properties"]["patient_count"])
        )

    # Vectorized array PIP parity check
    pts_arr = build_patient_points_array(patient_pts)
    fc_vec = build_quantized_isochrone_collection(
        raw_iso, [], simplify_tolerance=0.001, patient_points_array=pts_arr
    )
    assert fc_vec == fc
    for feat in dumped["features"]:
        geom = shape(feat["geometry"])
        assert isinstance(geom, Polygon)
        assert count_covered_points(geom, pts_arr) == feat["properties"]["patient_count"]


def test_stage3b_parallel_max_workers_4_bitwise_parity(
    mainland_tiger: MainlandLaPolygon,
) -> None:
    registry = make_clinic_registry("mini")
    client = _FakeStage3BValhallaClient(oc_detour_first_call=True)

    c6a_seq, tel_seq = build_c6a_peer_matrix(registry, client, max_workers=1)
    c6a_par, tel_par = build_c6a_peer_matrix(registry, client, max_workers=4)
    assert c6a_seq == c6a_par
    assert tel_seq == tel_par

    peers = compute_nearest_peers_by_clinic(registry, c6a_seq)
    c6b_seq, c6b_tel_seq = build_c6b_route_shards(registry, peers, client, max_workers=1)
    c6b_par, c6b_tel_par = build_c6b_route_shards(registry, peers, client, max_workers=4)
    assert c6b_seq == c6b_par
    assert c6b_tel_seq == c6b_tel_par

    iso_seq = fetch_and_clip_all_isochrones(registry.clinics, mainland_tiger, client, max_workers=1)
    iso_par = fetch_and_clip_all_isochrones(registry.clinics, mainland_tiger, client, max_workers=4)
    assert list(iso_seq.keys()) == list(iso_par.keys())
    for cid in iso_seq:
        assert iso_seq[cid].clipped_by_minutes.keys() == iso_par[cid].clipped_by_minutes.keys()
        for mins in iso_seq[cid].clipped_by_minutes:
            assert (
                iso_seq[cid].clipped_by_minutes[mins].equals(iso_par[cid].clipped_by_minutes[mins])
            )
