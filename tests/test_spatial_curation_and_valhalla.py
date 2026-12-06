"""Unit tests for Valhalla /locate auto-edge selection, Hamilton curation, & mini-cohort."""

from __future__ import annotations

import http.client
import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from clinic_atlas.contracts.common import canonical_sha256
from clinic_atlas.contracts.constants import PROD_CLINIC_COUNT
from clinic_atlas.spatial.config import ValhallaConfig
from clinic_atlas.spatial.curate import (
    InsufficientClinicsError,
    compute_hamilton_quotas,
    curate_prod_registry,
    select_curated_records,
    select_golden_mini_cohort,
)
from clinic_atlas.spatial.hcai import RawClinicCandidate
from clinic_atlas.spatial.tiger import load_mainland_la_polygon
from clinic_atlas.spatial.valhalla import (
    HttpValhallaClient,
    SnapResult,
    ValhallaLocator,
    select_best_drivable_auto_edge,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TIGER_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "tiger_la_synthetic_m1_fixture.geojson"


class _MappingLocator:
    def __init__(self, responses: Mapping[str, SnapResult], default_offset_lat: float = 0.0001):
        self._responses = responses
        self._default_offset_lat = default_offset_lat

    def locate(self, lat: float, lon: float) -> SnapResult:
        key = f"{lat:.6f},{lon:.6f}"
        if key in self._responses:
            return self._responses[key]
        snapped_lat = round(lat + self._default_offset_lat, 6)
        snapped_lon = round(lon, 6)
        return SnapResult(
            snapped_lat=snapped_lat,
            snapped_lon=snapped_lon,
            snap_offset_meters=11.12,
            drivable=True,
            rejection_reason=None,
        )


def _make_candidate(
    clinic_id: str,
    synthea_city: str,
    lat: float,
    lon: float,
    facility_type: str = "Community Clinic",
) -> RawClinicCandidate:
    return RawClinicCandidate(
        clinic_id=clinic_id,
        facility_name=f"Clinic {clinic_id}",
        address=f"100 {clinic_id} St",
        city=synthea_city,
        synthea_city=synthea_city,
        zip_code="90012",
        facility_type=facility_type,
        raw_lat=round(lat, 6),
        raw_lon=round(lon, 6),
    )


def test_hamilton_quotas_supply_capped_and_alphabetical_tie_break() -> None:
    quotas = compute_hamilton_quotas({"Alpha": 10, "Beta": 10, "Gamma": 10}, 10)
    # Exact 3.333 each -> Alpha gets the 1 remainder slot deterministically
    assert quotas == {"Alpha": 4, "Beta": 3, "Gamma": 3}

    # Exact shares: Small=0.5, Med=2.5, Large=7.0 -> 'Med' beats 'Small' alphabetically on 0.5 tie
    tied = compute_hamilton_quotas({"Small": 1, "Med": 5, "Large": 14}, 10)
    assert sum(tied.values()) == 10
    assert tied == {"Large": 7, "Med": 3, "Small": 0}


def test_select_best_drivable_auto_edge_filters_non_auto_and_breaks_ties() -> None:
    raw_lat = 34.052235
    raw_lon = -118.243683
    payload = [
        {
            "edges": [
                {
                    "correlated_lat": 34.052240,
                    "correlated_lon": -118.243683,
                    "edge": {"use": "footway", "access": {"car": False}},
                },
                {
                    "correlated_lat": 34.052250,
                    "correlated_lon": -118.243683,
                    "edge": {"use": "cycleway", "access": {"car": True}},
                },
                {
                    "correlated_lat": 34.052260,
                    "correlated_lon": -118.243683,
                    "edge": {"use": "ferry", "access": {"car": True}},
                },
                # Two equidistant / deterministic drivable auto edges
                {
                    "correlated_lat": 34.052435,
                    "correlated_lon": -118.243683,
                    "edge": {"use": "road", "access": {"car": True}},
                },
                {
                    "correlated_lat": 34.052335,
                    "correlated_lon": -118.243683,
                    "edge": {"use": "road", "access": {"car": True}},
                },
            ]
        }
    ]
    res = select_best_drivable_auto_edge(raw_lat, raw_lon, payload)
    assert res.drivable is True
    assert res.rejection_reason is None
    assert res.snapped_lat == 34.052335
    assert res.snapped_lon == -118.243683
    assert 10.0 <= res.snap_offset_meters <= 12.0

    # No auto edge -> rejected
    ped_only = [
        {
            "edges": [
                {
                    "correlated_lat": 34.05224,
                    "correlated_lon": -118.24368,
                    "edge": {"use": "pedestrian"},
                }
            ]
        }
    ]
    no_edge = select_best_drivable_auto_edge(raw_lat, raw_lon, ped_only)
    assert no_edge.drivable is False
    assert no_edge.rejection_reason == "no_drivable_auto_edge"

    # > 150m -> rejected
    too_far = [
        {
            "edges": [
                {
                    "correlated_lat": 34.054500,
                    "correlated_lon": -118.243683,
                    "edge": {"use": "road", "access": {"car": True}},
                }
            ]
        }
    ]
    far_res = select_best_drivable_auto_edge(raw_lat, raw_lon, too_far)
    assert far_res.drivable is True
    assert far_res.rejection_reason == "snap_offset_exceeds_limit"
    assert far_res.snap_offset_meters > 150.0


def test_http_valhalla_client_request_response_and_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_calls: list[tuple[str, str, bytes | None, dict[str, str]]] = []
    closed_count = 0

    class _FakeResponse:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self._body = body

        def read(self) -> bytes:
            return self._body

    class _FakeHTTPConnection:
        def __init__(self, host: str, port: int, timeout: float = 0.0) -> None:
            assert host == "127.0.0.1"
            assert port == 18002
            assert timeout == 5.0
            self._next_response = _FakeResponse(200, b"{}")

        def request(
            self,
            method: str,
            path: str,
            body: bytes | None = None,
            headers: Mapping[str, str] | None = None,
        ) -> None:
            recorded_calls.append((method, path, body, dict(headers or {})))
            if method == "GET" and path == "/status":
                self._next_response = _FakeResponse(
                    200, json.dumps({"version": "3.4.0", "has_tiles": True}).encode("utf-8")
                )
            elif method == "POST" and path == "/locate":
                assert body is not None
                req = json.loads(body.decode("utf-8"))
                assert req["costing"] == "auto"
                assert req["verbose"] is True
                loc = req["locations"][0]
                resp = [
                    {
                        "edges": [
                            {
                                "correlated_lat": round(loc["lat"] + 0.0001, 6),
                                "correlated_lon": round(loc["lon"], 6),
                                "edge": {"use": "road", "access": {"car": True}},
                            }
                        ]
                    }
                ]
                self._next_response = _FakeResponse(200, json.dumps(resp).encode("utf-8"))
            else:
                self._next_response = _FakeResponse(503, b"service unavailable")

        def getresponse(self) -> _FakeResponse:
            return self._next_response

        def close(self) -> None:
            nonlocal closed_count
            closed_count += 1

    monkeypatch.setattr(http.client, "HTTPConnection", _FakeHTTPConnection)

    client = HttpValhallaClient(ValhallaConfig(host="127.0.0.1", port=18002, timeout_seconds=5.0))
    status = client.check_status()
    assert status["has_tiles"] is True
    snap = client.locate(34.052235, -118.243683)
    assert snap.drivable is True
    assert snap.rejection_reason is None
    assert snap.snapped_lat == 34.052335
    assert closed_count == 2
    assert [call[1] for call in recorded_calls] == ["/status", "/locate"]


def test_curation_rejects_bad_snap_spacing_and_reallocates_overflow() -> None:
    tiger = load_mainland_la_polygon(_TIGER_FIXTURE)
    # Pasadena has 3 candidates -> initial quota = 2;
    # 2 fail Valhalla/no-edge leaving Pasadena with 1 valid, forcing overflow slot to Los Angeles.
    cands = [
        _make_candidate("A-01", "Pasadena", 34.145000, -118.144000),  # rejected (>150m)
        _make_candidate("A-02", "Pasadena", 34.150000, -118.144000),  # rejected (no edge)
        _make_candidate("A-03", "Pasadena", 34.155000, -118.144000),  # accepted
        _make_candidate("B-01", "Los Angeles", 34.050000, -118.250000),  # accepted
        _make_candidate("B-02", "Los Angeles", 34.051000, -118.250000),  # <400m from B-01 -> skip
        _make_candidate("B-03", "Los Angeles", 34.060000, -118.250000),  # accepted
        _make_candidate("B-04", "Los Angeles", 34.070000, -118.250000),  # accepted via overflow
    ]
    locator: ValhallaLocator = _MappingLocator(
        {
            "34.145000,-118.144000": SnapResult(
                snapped_lat=34.147000,
                snapped_lon=-118.144000,
                snap_offset_meters=222.4,
                drivable=True,
                rejection_reason="snap_offset_exceeds_limit",
            ),
            "34.150000,-118.144000": SnapResult(
                snapped_lat=34.150000,
                snapped_lon=-118.144000,
                snap_offset_meters=0.0,
                drivable=False,
                rejection_reason="no_drivable_auto_edge",
            ),
        }
    )

    records, report = select_curated_records(cands, locator, tiger, target_count=4)
    assert [rec.clinic_id for rec in records] == ["A-03", "B-01", "B-03", "B-04"]
    assert report.rejected_valhalla_offset == 1
    assert report.rejected_valhalla_no_edge == 1
    assert report.rejected_raw_spacing == 1
    assert report.overflow_reallocated_slots >= 1

    # Reversed candidate order produces identical output
    rev_records, _ = select_curated_records(list(reversed(cands)), locator, tiger, target_count=4)
    assert rev_records == records

    # Post-snap < 400m and duplicate snapped coord are rejected cleanly
    post_snap_cands = [
        _make_candidate("C-01", "Long Beach", 33.770000, -118.190000),
        _make_candidate(
            "C-02", "Long Beach", 33.775000, -118.190000
        ),  # raw > 400m, snaps onto C-01!
        _make_candidate("C-03", "Long Beach", 33.785000, -118.190000),  # valid
    ]
    dup_locator = _MappingLocator(
        {
            "33.775000,-118.190000": SnapResult(
                snapped_lat=33.770100,
                snapped_lon=-118.190000,
                snap_offset_meters=11.12,
                drivable=True,
                rejection_reason=None,
            )
        }
    )
    ps_records, ps_report = select_curated_records(
        post_snap_cands, dup_locator, tiger, target_count=2
    )
    assert [rec.clinic_id for rec in ps_records] == ["C-01", "C-03"]
    assert ps_report.rejected_duplicate_snapped_coord == 1

    with pytest.raises(InsufficientClinicsError):
        select_curated_records(post_snap_cands, dup_locator, tiger, target_count=3)


def test_full_500_prod_curation_order_invariance_and_5_5_5_mini_cohort() -> None:
    tiger = load_mainland_la_polygon(_TIGER_FIXTURE)
    cities = ("Los Angeles", "Long Beach", "Pasadena", "Santa Monica", "Burbank")
    candidates: list[RawClinicCandidate] = []
    # Build 550 well-spaced (>= 500m) Mainland LA grid points inside safe LA interior
    idx = 0
    for row in range(22):
        for col in range(25):
            lat = round(33.9000 + row * 0.0080, 6)
            lon = round(-118.3800 + col * 0.0100, 6)
            city = cities[idx % len(cities)]
            candidates.append(_make_candidate(f"CA-{idx:04d}", city, lat, lon))
            idx += 1

    locator = _MappingLocator({})
    prod_reg, report = curate_prod_registry(
        candidates, locator, tiger, target_count=PROD_CLINIC_COUNT
    )
    assert len(prod_reg.clinics) == 500
    assert report.selected_count == 500

    # Shuffled/reversed input yields identical C1 SHA-256
    prod_rev, _ = curate_prod_registry(
        list(reversed(candidates)), locator, tiger, target_count=PROD_CLINIC_COUNT
    )
    assert canonical_sha256(prod_rev) == canonical_sha256(prod_reg)

    mini_reg = select_golden_mini_cohort(prod_reg)
    assert len(mini_reg.clinics) == 15
    prod_ids = {c.clinic_id for c in prod_reg.clinics}
    assert {c.clinic_id for c in mini_reg.clinics}.issubset(prod_ids)
    counts = {
        city: sum(1 for c in mini_reg.clinics if c.synthea_city == city)
        for city in ("Los Angeles", "Long Beach", "Pasadena")
    }
    assert counts == {"Los Angeles": 5, "Long Beach": 5, "Pasadena": 5}


def test_tiered_curation_overrides_lexicographic_facid_and_prioritizes_mini_tier0() -> None:
    tiger = load_mainland_la_polygon(_TIGER_FIXTURE)
    # Build 510 well-spaced candidates:
    # - 30 Tier 2 ADHC clinics with SMALLEST clinic_ids ("060000000"..)
    # - 10 Tier 1 Psychology clinics ("400000000"..)
    # - 490 Tier 0 Primary Care clinics with LARGEST clinic_ids ("630000000"..)
    #   spanning Los Angeles, Long Beach, Pasadena (>= 5 Tier 0 each) + other LA cities.
    # For target=500, ALL 490 Tier 0 + ALL 10 Tier 1 = 500 must be picked ahead of Tier 2!
    cities = ("Los Angeles", "Long Beach", "Pasadena", "Santa Monica", "Burbank")
    candidates: list[RawClinicCandidate] = []
    idx = 0

    def _next_coord(step: int) -> tuple[float, float]:
        row = step // 25
        col = step % 25
        return (round(33.9000 + row * 0.0080, 6), round(-118.3800 + col * 0.0100, 6))

    for i in range(30):
        lat, lon = _next_coord(idx)
        city = cities[i % 3]  # put ADHC in mini-cohort cities with smallest IDs!
        candidates.append(
            _make_candidate(f"0600{i:05d}", city, lat, lon, facility_type="ADULT DAY HEALTH CARE")
        )
        idx += 1

    for i in range(10):
        lat, lon = _next_coord(idx)
        candidates.append(
            _make_candidate(
                f"4000{i:05d}", cities[i % len(cities)], lat, lon, facility_type="PSYCHOLOGY CLINIC"
            )
        )
        idx += 1

    for i in range(490):
        lat, lon = _next_coord(idx)
        candidates.append(
            _make_candidate(
                f"6300{i:05d}",
                cities[i % len(cities)],
                lat,
                lon,
                facility_type="PRIMARY CARE CLINIC",
            )
        )
        idx += 1

    locator = _MappingLocator({})
    prod_reg, _ = curate_prod_registry(candidates, locator, tiger, target_count=PROD_CLINIC_COUNT)
    assert len(prod_reg.clinics) == 500
    assert sum(1 for c in prod_reg.clinics if c.facility_type == "PRIMARY CARE CLINIC") == 490
    assert sum(1 for c in prod_reg.clinics if c.facility_type == "PSYCHOLOGY CLINIC") == 10
    assert sum(1 for c in prod_reg.clinics if c.facility_type == "ADULT DAY HEALTH CARE") == 0

    # Shuffled input produces identical canonical SHA-256
    prod_rev, _ = curate_prod_registry(
        list(reversed(candidates)), locator, tiger, target_count=PROD_CLINIC_COUNT
    )
    assert canonical_sha256(prod_rev) == canonical_sha256(prod_reg)

    # Mini cohort must select strictly Tier 0 PRIMARY CARE CLINIC (15/15) even if Tier 1/2
    # exist in the same city with lexicographically smaller clinic_ids.
    mini_reg = select_golden_mini_cohort(prod_reg)
    assert len(mini_reg.clinics) == 15
    assert all(c.facility_type == "PRIMARY CARE CLINIC" for c in mini_reg.clinics)
