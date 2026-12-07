"""Stage 3A: Residential /locate snapping, JAR ZIP fallback & 90s tie-band attribution."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import duckdb

from clinic_atlas.contracts import (
    POINT_COORD_DECIMALS,
    RUN_SEED_MASTER,
    ClinicRecord,
    ClinicRegistry,
    NonNegativeInt,
    PositiveInt,
    SpatialCouplingRow,
    SpatialCouplingTable,
    StrictContractModel,
    assert_mainland_la_point,
    canonical_sort_coupling_rows,
    expected_catchment_band,
    haversine_meters,
)
from clinic_atlas.contracts.geo import (
    SAN_CLEMENTE_EXCLUSION_RING,
    SANTA_CATALINA_EXCLUSION_RING,
    point_in_ring,
)
from clinic_atlas.coupling.config import (
    LOCATE_BATCH_SIZE,
    MATRIX_MAX_BLOCK,
    MAX_FALLBACK_SNAP_OFFSET_METERS,
    MAX_RESIDENTIAL_SNAP_OFFSET_METERS,
    TIE_BAND_SECONDS,
    TOP_CANDIDATE_CLINICS,
    CouplingRoutingError,
    CouplingSnapError,
)
from clinic_atlas.coupling.valhalla_client import CouplingValhallaClient
from clinic_atlas.spatial.tiger import MainlandLaPolygon

_DISALLOWED_EDGE_USES: frozenset[str] = frozenset(
    {
        "bridleway",
        "cycleway",
        "emergency_access",
        "ferry",
        "footway",
        "other",
        "path",
        "pedestrian",
        "rail",
        "rail_ferry",
        "ramp",
        "sidewalk",
        "steps",
        "track",
        "turn_channel",
    }
)
_MIN_LOCATE_REACHABILITY: int = 50
_DISALLOWED_ROAD_CLASSES: frozenset[str] = frozenset({"motorway", "trunk"})
_PREFERRED_STREET_CLASSES: frozenset[str] = frozenset(
    {"residential", "unclassified", "tertiary", "secondary", "primary"}
)
_RESIDENTIAL_SEARCH_FILTER: dict[str, object] = {
    "exclude_ramp": True,
    "exclude_tunnel": True,
    "max_road_class": "primary",
}


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _assert_not_channel_islands_raw_home(patient_id: str, lat: float, lon: float) -> None:
    """Fail closed if a patient's raw home coordinate falls inside a Channel Islands ring."""
    if point_in_ring(lon, lat, SANTA_CATALINA_EXCLUSION_RING):
        raise CouplingSnapError(
            f"Patient '{patient_id}' raw home ({lat}, {lon}) falls inside excluded "
            "Santa Catalina Island boundary."
        )
    if point_in_ring(lon, lat, SAN_CLEMENTE_EXCLUSION_RING):
        raise CouplingSnapError(
            f"Patient '{patient_id}' raw home ({lat}, {lon}) falls inside excluded "
            "San Clemente Island boundary."
        )


def _is_valid_socal_raw_home(lat: float, lon: float) -> bool:
    """Return True when coordinates fall inside C3's Mainland SoCal raw_home envelope."""
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return False
    if point_in_ring(lon, lat, SANTA_CATALINA_EXCLUSION_RING):
        return False
    if point_in_ring(lon, lat, SAN_CLEMENTE_EXCLUSION_RING):
        return False
    return 33.50 <= lat <= 35.10 and -119.30 <= lon <= -117.20


def _round6(value: float) -> float:
    return _normalize_zero(round(float(value), POINT_COORD_DECIMALS))


def normalize_zip5(raw: str | None) -> str:
    """Normalize a US ZIP / ZCTA string into a 5-digit code or empty string."""
    if not raw:
        return ""
    head = raw.strip().split("-", 1)[0]
    digits = "".join(ch for ch in head if ch.isdigit())
    if not digits:
        return ""
    if len(digits) <= 5:
        return digits.zfill(5)
    return digits[:5]


def normalize_city_key(raw: str | None) -> str:
    """Normalize municipality names across Synthea tables and zipcodes.csv."""
    if not raw:
        return ""
    return " ".join(raw.strip().upper().split())


@dataclass(frozen=True, slots=True)
class MainlandZipCatalog:
    """Deterministic Mainland LA County ZCTA centroids extracted from synthea_jar."""

    by_zip: dict[str, tuple[float, float]]
    by_city: dict[str, tuple[tuple[str, float, float], ...]]


def parse_mainland_zip_catalog_rows(
    rows: Sequence[Mapping[str, str]],
    tiger: MainlandLaPolygon,
) -> MainlandZipCatalog:
    """Filter CA ZIP/ZCTA centroid rows strictly to Mainland LA County."""
    by_zip_candidates: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    for row in rows:
        state_code = (row.get("ST") or row.get("STATE") or "").strip().upper()
        if state_code != "CA":
            continue
        zip5 = normalize_zip5(row.get("ZCTA5") or row.get("ZIP"))
        if not zip5:
            continue
        raw_lat_str = (row.get("LAT") or "").strip()
        raw_lon_str = (row.get("LON") or "").strip()
        try:
            lat = _round6(float(raw_lat_str))
            lon = _round6(float(raw_lon_str))
        except ValueError:
            continue
        if not (math.isfinite(lat) and math.isfinite(lon)):
            continue
        if not tiger.contains_point(lat, lon):
            continue
        try:
            assert_mainland_la_point(lat, lon)
        except ValueError:
            continue
        city_key = normalize_city_key(row.get("NAME") or row.get("CITY"))
        by_zip_candidates[zip5].append((lat, lon, city_key))

    by_zip: dict[str, tuple[float, float]] = {}
    city_map: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
    for zip5 in sorted(by_zip_candidates):
        entries = sorted(by_zip_candidates[zip5])
        lat, lon, city_key = entries[0]
        by_zip[zip5] = (lat, lon)
        if city_key:
            city_map[city_key].append((zip5, lat, lon))

    if not by_zip:
        raise CouplingSnapError("Mainland LA ZIP catalog extracted 0 valid centroids.")

    by_city = {
        city_key: tuple(sorted(items, key=lambda item: item[0]))
        for city_key, items in sorted(city_map.items())
    }
    return MainlandZipCatalog(by_zip=by_zip, by_city=by_city)


def load_mainland_zip_catalog(
    synthea_jar_path: Path,
    tiger: MainlandLaPolygon,
) -> MainlandZipCatalog:
    """Extract Mainland LA County ZIP centroids from locked synthea_jar geography/zipcodes.csv."""
    if not synthea_jar_path.is_file():
        raise CouplingSnapError(f"Locked Synthea JAR not found: {synthea_jar_path}")
    with zipfile.ZipFile(synthea_jar_path, "r") as archive:
        if "geography/zipcodes.csv" not in archive.namelist():
            raise CouplingSnapError("Locked Synthea JAR missing 'geography/zipcodes.csv'.")
        with archive.open("geography/zipcodes.csv", "r") as handle:
            reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8-sig"))
            rows = [dict(row) for row in reader]
    return parse_mainland_zip_catalog_rows(rows, tiger)


def _as_dict(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return cast("dict[str, object]", value)
    return None


def _as_list(value: object) -> list[object] | None:
    if isinstance(value, list):
        return cast("list[object]", value)
    return None


def _extract_finite_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    parsed = float(value)
    return parsed if math.isfinite(parsed) else None


def select_best_residential_edge(
    raw_lat: float,
    raw_lon: float,
    locate_item: Mapping[str, object],
    tiger: MainlandLaPolygon,
    *,
    max_offset_meters: float,
) -> tuple[float, float] | None:
    """Select the nearest valid car-drivable residential/local edge inside Mainland LA."""
    edges_raw = _as_list(locate_item.get("edges"))
    if not edges_raw:
        return None

    candidates: list[tuple[int, float, float, float]] = []
    for raw_edge in edges_raw:
        edge_item = _as_dict(raw_edge)
        if edge_item is None:
            continue
        in_reach = _extract_finite_float(edge_item.get("inbound_reach"))
        out_reach = _extract_finite_float(edge_item.get("outbound_reach"))
        if (in_reach is not None and int(in_reach) < _MIN_LOCATE_REACHABILITY) or (
            out_reach is not None and int(out_reach) < _MIN_LOCATE_REACHABILITY
        ):
            continue
        edge_meta = _as_dict(edge_item.get("edge")) or edge_item
        access_meta = _as_dict(edge_meta.get("access"))
        if access_meta is not None and "car" in access_meta and not bool(access_meta.get("car")):
            continue

        cls_meta = _as_dict(edge_meta.get("classification"))
        link_flag = (
            cls_meta.get("link")
            if cls_meta is not None and "link" in cls_meta
            else edge_meta.get("link")
        )
        if bool(link_flag):
            continue

        road_class_raw = (
            cls_meta.get("classification")
            if cls_meta is not None and "classification" in cls_meta
            else edge_meta.get("classification")
        )
        road_class = str(road_class_raw or "").strip().lower()
        if road_class in _DISALLOWED_ROAD_CLASSES:
            continue

        use_raw = (
            cls_meta.get("use")
            if cls_meta is not None and "use" in cls_meta
            else edge_meta.get("use")
        )
        use_val = str(use_raw or "").strip().lower()
        if use_val in _DISALLOWED_EDGE_USES:
            continue

        corr_lat = _extract_finite_float(edge_item.get("correlated_lat"))
        corr_lon = _extract_finite_float(edge_item.get("correlated_lon"))
        if corr_lat is None or corr_lon is None:
            continue
        slat = _round6(corr_lat)
        slon = _round6(corr_lon)

        if not tiger.contains_point(slat, slon):
            continue
        try:
            assert_mainland_la_point(slat, slon)
        except ValueError:
            continue

        offset_m = haversine_meters(raw_lat, raw_lon, slat, slon)
        if offset_m > max_offset_meters:
            continue

        preference_tier = (
            0 if (use_val == "road" and road_class in _PREFERRED_STREET_CLASSES) else 1
        )
        candidates.append((preference_tier, round(offset_m, 4), slat, slon))

    if not candidates:
        return None
    candidates.sort()
    _, _, best_lat, best_lon = candidates[0]
    return (best_lat, best_lon)


class Stage3ATelemetry(StrictContractModel):
    """Deterministic Stage 3A snapping, fallback, and tie-band balancing metrics."""

    total_patients: PositiveInt
    primary_snapped_count: NonNegativeInt
    zip_fallback_count: NonNegativeInt
    city_fallback_count: NonNegativeInt
    raw_outside_tiger_count: NonNegativeInt
    raw_outside_guard_ring_count: NonNegativeInt
    zero_drive_seconds_clamped_count: NonNegativeInt
    reassigned_from_straight_line_count: NonNegativeInt
    tie_band_allocated_count: NonNegativeInt
    anti_starvation_repair_count: NonNegativeInt


@dataclass(frozen=True, slots=True)
class Stage3AResult:
    """Outputs produced by Stage 3A residential snapping and tie-band attribution."""

    coupling_table: SpatialCouplingTable
    telemetry: Stage3ATelemetry


@dataclass(frozen=True, slots=True)
class StagedPatient:
    """In-memory staged alive patient record for Stage 3A snapping and assignment."""

    patient_id: str
    zip5: str
    batch_city: str
    raw_lat: float
    raw_lon: float


_StagedPatient = StagedPatient


def _load_staged_alive_patients(clinical_db_path: Path) -> list[_StagedPatient]:
    if not clinical_db_path.is_file():
        raise CouplingSnapError(f"M2 clinical staging DuckDB not found: {clinical_db_path}")
    con = duckdb.connect(str(clinical_db_path), read_only=True)
    try:
        con.execute("SET threads = 1")
        rows = cast(
            list[tuple[object, ...]],
            con.execute(
                """
                SELECT id, deathdate, zip, lat, lon, batch_city
                FROM patients
                ORDER BY id ASC
                """
            ).fetchall(),
        )
    finally:
        con.close()

    if not rows:
        raise CouplingSnapError("M2 patients table is empty.")

    patients: list[_StagedPatient] = []
    for row in rows:
        pid = str(row[0])
        if row[1] is not None:
            raise CouplingSnapError(f"Staged patient '{pid}' has non-null deathdate {row[1]!r}.")
        lat_raw = _extract_finite_float(row[3])
        lon_raw = _extract_finite_float(row[4])
        if lat_raw is None or lon_raw is None:
            raise CouplingSnapError(f"Staged patient '{pid}' has invalid lat/lon.")
        patients.append(
            _StagedPatient(
                patient_id=pid,
                zip5=normalize_zip5(None if row[2] is None else str(row[2])),
                batch_city=str(row[5] or ""),
                raw_lat=_round6(lat_raw),
                raw_lon=_round6(lon_raw),
            )
        )
    return patients


def _pick_fallback_anchor(
    patient: _StagedPatient,
    zip_catalog: MainlandZipCatalog,
    clinics: Sequence[ClinicRecord],
) -> tuple[str, float, float]:
    """Return (kind='zip'|'city', lat, lon) inside Mainland LA for a fallback patient."""
    if patient.zip5 in zip_catalog.by_zip:
        zlat, zlon = zip_catalog.by_zip[patient.zip5]
        return ("zip", zlat, zlon)

    city_key = normalize_city_key(patient.batch_city)
    city_zips = zip_catalog.by_city.get(city_key, ())
    if city_zips:
        best_zip = min(
            city_zips,
            key=lambda item: (
                haversine_meters(patient.raw_lat, patient.raw_lon, item[1], item[2]),
                item[0],
            ),
        )
        return ("city", best_zip[1], best_zip[2])

    city_clinics = [
        clinic for clinic in clinics if normalize_city_key(clinic.synthea_city) == city_key
    ]
    pool = city_clinics if city_clinics else list(clinics)
    best_clinic = min(
        pool,
        key=lambda clinic: (
            haversine_meters(
                patient.raw_lat, patient.raw_lon, clinic.snapped_lat, clinic.snapped_lon
            ),
            clinic.clinic_id,
        ),
    )
    return ("city", best_clinic.snapped_lat, best_clinic.snapped_lon)


def _locate_request_payload(lat: float, lon: float) -> dict[str, object]:
    return {
        "lat": _round6(lat),
        "lon": _round6(lon),
        "search_filter": dict(_RESIDENTIAL_SEARCH_FILTER),
    }


def _snap_fallback_subset(
    patients_to_fallback: Sequence[_StagedPatient],
    clinics: Sequence[ClinicRecord],
    tiger: MainlandLaPolygon,
    zip_catalog: MainlandZipCatalog,
    valhalla_client: CouplingValhallaClient,
) -> tuple[dict[str, tuple[float, float]], dict[str, Literal["zip", "city"]]]:
    """Deterministically resolve and snap Mainland LA ZIP/city fallback anchors."""
    ordered = sorted(patients_to_fallback, key=lambda pat: pat.patient_id)
    fb_kinds: dict[str, Literal["zip", "city"]] = {}
    fallback_anchors: list[tuple[_StagedPatient, float, float]] = []
    for pat in ordered:
        kind, anchor_lat, anchor_lon = _pick_fallback_anchor(pat, zip_catalog, clinics)
        fb_kinds[pat.patient_id] = "zip" if kind == "zip" else "city"
        fallback_anchors.append((pat, anchor_lat, anchor_lon))

    snapped_fb: dict[str, tuple[float, float]] = {}
    for start in range(0, len(fallback_anchors), LOCATE_BATCH_SIZE):
        chunk_fb = fallback_anchors[start : start + LOCATE_BATCH_SIZE]
        req_locs = [_locate_request_payload(a_lat, a_lon) for _, a_lat, a_lon in chunk_fb]
        responses = valhalla_client.locate_batch(req_locs)
        for (pat, a_lat, a_lon), item in zip(chunk_fb, responses, strict=True):
            chosen = select_best_residential_edge(
                a_lat,
                a_lon,
                item,
                tiger,
                max_offset_meters=MAX_FALLBACK_SNAP_OFFSET_METERS,
            )
            if chosen is not None:
                snapped_fb[pat.patient_id] = chosen
            else:
                if not tiger.contains_point(a_lat, a_lon):
                    raise CouplingSnapError(
                        f"Fallback anchor ({a_lat}, {a_lon}) for '{pat.patient_id}' "
                        "left Mainland LA."
                    )
                assert_mainland_la_point(a_lat, a_lon)
                snapped_fb[pat.patient_id] = (_round6(a_lat), _round6(a_lon))
    return snapped_fb, fb_kinds


def _snap_patients(
    patients: Sequence[_StagedPatient],
    clinics: Sequence[ClinicRecord],
    tiger: MainlandLaPolygon,
    zip_catalog: MainlandZipCatalog,
    valhalla_client: CouplingValhallaClient,
) -> tuple[
    dict[str, tuple[float, float]],
    dict[str, Literal["primary", "zip", "city"]],
    int,
    int,
]:
    snapped_by_id: dict[str, tuple[float, float]] = {}
    snap_kind_by_id: dict[str, Literal["primary", "zip", "city"]] = {}
    primary_candidates: list[_StagedPatient] = []
    fallback_queue: list[_StagedPatient] = []

    raw_outside_tiger = 0
    raw_outside_guard = 0

    for pat in patients:
        in_tiger = tiger.contains_point(pat.raw_lat, pat.raw_lon)
        if not in_tiger:
            raw_outside_tiger += 1
        try:
            assert_mainland_la_point(pat.raw_lat, pat.raw_lon)
        except ValueError:
            raw_outside_guard += 1

        if in_tiger:
            primary_candidates.append(pat)
        else:
            fallback_queue.append(pat)

    for start in range(0, len(primary_candidates), LOCATE_BATCH_SIZE):
        chunk = primary_candidates[start : start + LOCATE_BATCH_SIZE]
        req_locs = [_locate_request_payload(pat.raw_lat, pat.raw_lon) for pat in chunk]
        responses = valhalla_client.locate_batch(req_locs)
        for pat, item in zip(chunk, responses, strict=True):
            chosen = select_best_residential_edge(
                pat.raw_lat,
                pat.raw_lon,
                item,
                tiger,
                max_offset_meters=MAX_RESIDENTIAL_SNAP_OFFSET_METERS,
            )
            if chosen is not None:
                snapped_by_id[pat.patient_id] = chosen
                snap_kind_by_id[pat.patient_id] = "primary"
            else:
                fallback_queue.append(pat)

    snapped_fb, fb_kinds = _snap_fallback_subset(
        fallback_queue, clinics, tiger, zip_catalog, valhalla_client
    )
    snapped_by_id.update(snapped_fb)
    snap_kind_by_id.update(fb_kinds)

    return (
        snapped_by_id,
        snap_kind_by_id,
        raw_outside_tiger,
        raw_outside_guard,
    )


def _parse_patient_candidate_cells(
    pat: _StagedPatient,
    cand_ids: Sequence[str],
    row_cells: Sequence[Mapping[str, object]],
    target_index: Mapping[str, int],
    *,
    allow_unreachable: bool,
    top_k: int,
) -> tuple[list[tuple[str, int, int]] | None, int]:
    """Parse matrix row cells for one patient into (outcomes | None if unreachable, zero_clamps)."""
    cand_outcomes: list[tuple[str, int, int]] = []
    zero_clamped = 0
    for cid in cand_ids:
        cell = row_cells[target_index[cid]]
        raw_time = _extract_finite_float(cell.get("time"))
        raw_dist = _extract_finite_float(cell.get("distance"))
        if raw_time is None or raw_dist is None or raw_time < 0.0 or raw_dist < 0.0:
            continue
        sec = round(raw_time)
        if sec < 1:
            sec = 1
            zero_clamped += 1
        tenths = max(0, round(raw_dist * 10.0))
        cand_outcomes.append((cid, sec, tenths))
    if not cand_outcomes:
        if allow_unreachable:
            return None, zero_clamped
        raise CouplingRoutingError(
            f"Patient '{pat.patient_id}' has zero reachable candidates in top-{top_k}."
        )
    return cand_outcomes, zero_clamped


def _has_positive_matrix_cell(cell: Mapping[str, object]) -> bool:
    raw_time = _extract_finite_float(cell.get("time"))
    raw_dist = _extract_finite_float(cell.get("distance"))
    return raw_time is not None and raw_dist is not None and raw_time > 0.0 and raw_dist >= 0.0


def _probe_bidirectional_pair(
    valhalla_client: CouplingValhallaClient,
    hub_coord: tuple[float, float],
    cand_coord: tuple[float, float],
) -> bool:
    if cand_coord == hub_coord:
        return True
    try:
        out_grid = valhalla_client.sources_to_targets([hub_coord], [cand_coord])
        in_grid = valhalla_client.sources_to_targets([cand_coord], [hub_coord])
    except CouplingRoutingError as exc:
        if "442" in str(exc):
            return False
        raise
    return _has_positive_matrix_cell(out_grid[0][0]) and _has_positive_matrix_cell(in_grid[0][0])


def _probe_batch_reachability(
    valhalla_client: CouplingValhallaClient,
    hub_coord: tuple[float, float],
    coords: Sequence[tuple[float, float]],
) -> list[bool]:
    reachable = [coord == hub_coord for coord in coords]
    non_hub_indices = [idx for idx, coord in enumerate(coords) if coord != hub_coord]
    if not non_hub_indices:
        return reachable

    test_coords = [coords[idx] for idx in non_hub_indices]
    try:
        out_grid = valhalla_client.sources_to_targets([hub_coord], test_coords)
        in_grid = valhalla_client.sources_to_targets(test_coords, [hub_coord])
        for local_i, orig_idx in enumerate(non_hub_indices):
            reachable[orig_idx] = _has_positive_matrix_cell(
                out_grid[0][local_i]
            ) and _has_positive_matrix_cell(in_grid[local_i][0])
        return reachable
    except CouplingRoutingError as exc:
        if "442" not in str(exc):
            raise

    for orig_idx in non_hub_indices:
        reachable[orig_idx] = _probe_bidirectional_pair(
            valhalla_client, hub_coord, coords[orig_idx]
        )
    return reachable


def resolve_clinic_routing_coords(
    registry: ClinicRegistry,
    tiger: MainlandLaPolygon,
    valhalla_client: CouplingValhallaClient,
    *,
    search_radius_meters: int = 200,
    max_candidates: int = 25,
) -> dict[str, tuple[float, float]]:
    """Resolve bidirectional-reachable Valhalla coords for C1 clinics without altering C1."""
    clinics = registry.clinics
    routing_coords: dict[str, tuple[float, float]] = {
        c.clinic_id: (c.snapped_lat, c.snapped_lon) for c in clinics
    }
    if len(clinics) <= 1:
        return routing_coords

    hub_coord: tuple[float, float] | None = None
    peer_probe_limit = min(len(clinics) - 1, 10)
    for hub_candidate in clinics:
        cand_pt = (hub_candidate.snapped_lat, hub_candidate.snapped_lon)
        peers = [c for c in clinics if c.clinic_id != hub_candidate.clinic_id][:peer_probe_limit]
        peer_pts = [(p.snapped_lat, p.snapped_lon) for p in peers]
        if any(_probe_batch_reachability(valhalla_client, cand_pt, peer_pts)):
            hub_coord = cand_pt
            break

    if hub_coord is None:
        raise CouplingRoutingError(
            "Could not find any bidirectional-reachable reference hub clinic in C1."
        )

    unreachable_clinics: list[ClinicRecord] = []
    for start in range(0, len(clinics), MATRIX_MAX_BLOCK):
        chunk = clinics[start : start + MATRIX_MAX_BLOCK]
        chunk_coords = [(c.snapped_lat, c.snapped_lon) for c in chunk]
        flags = _probe_batch_reachability(valhalla_client, hub_coord, chunk_coords)
        for clinic, is_ok in zip(chunk, flags, strict=True):
            if not is_ok:
                unreachable_clinics.append(clinic)

    for clinic in unreachable_clinics:
        locate_item = valhalla_client.locate_batch(
            [
                {
                    "lat": clinic.snapped_lat,
                    "lon": clinic.snapped_lon,
                    "radius": search_radius_meters,
                    "verbose": True,
                }
            ]
        )[0]
        edges_raw = _as_list(locate_item.get("edges")) or []
        seen_pts: set[tuple[float, float]] = set()
        candidates: list[tuple[int, float, float, float]] = []

        for raw_edge in edges_raw:
            edge_item = _as_dict(raw_edge)
            if edge_item is None:
                continue
            corr_lat = _extract_finite_float(edge_item.get("correlated_lat"))
            corr_lon = _extract_finite_float(edge_item.get("correlated_lon"))
            if corr_lat is None or corr_lon is None:
                continue
            clat = _round6(corr_lat)
            clon = _round6(corr_lon)
            if (clat, clon) in seen_pts:
                continue
            seen_pts.add((clat, clon))

            if not tiger.contains_point(clat, clon):
                continue
            try:
                assert_mainland_la_point(clat, clon)
            except ValueError:
                continue

            edge_meta = _as_dict(edge_item.get("edge")) or edge_item
            access_meta = _as_dict(edge_meta.get("access"))
            if (
                access_meta is not None
                and "car" in access_meta
                and not bool(access_meta.get("car"))
            ):
                continue
            cls_meta = _as_dict(edge_meta.get("classification"))
            link_flag = (
                cls_meta.get("link")
                if cls_meta is not None and "link" in cls_meta
                else edge_meta.get("link")
            )
            if bool(link_flag):
                continue
            road_class_raw = (
                cls_meta.get("classification")
                if cls_meta is not None and "classification" in cls_meta
                else edge_meta.get("classification")
            )
            road_class = str(road_class_raw or "").strip().lower()
            if road_class in _DISALLOWED_ROAD_CLASSES:
                continue
            use_raw = (
                cls_meta.get("use")
                if cls_meta is not None and "use" in cls_meta
                else edge_meta.get("use")
            )
            use_val = str(use_raw or "").strip().lower()
            if use_val in _DISALLOWED_EDGE_USES:
                continue

            offset_m = haversine_meters(clinic.snapped_lat, clinic.snapped_lon, clat, clon)
            tier = 0 if use_val == "road" else 1
            candidates.append((tier, round(offset_m, 4), clat, clon))

        candidates.sort()
        resolved_pt: tuple[float, float] | None = None
        for _, _, clat, clon in candidates[:max_candidates]:
            if _probe_bidirectional_pair(valhalla_client, hub_coord, (clat, clon)):
                resolved_pt = (clat, clon)
                break

        if resolved_pt is None:
            raise CouplingRoutingError(
                f"C1 clinic '{clinic.clinic_id}' has no bidirectional-reachable public road "
                f"within {search_radius_meters}m."
            )
        routing_coords[clinic.clinic_id] = resolved_pt

    return routing_coords


def _evaluate_top_candidates(
    patients: Sequence[_StagedPatient],
    snapped_by_id: Mapping[str, tuple[float, float]],
    clinics: Sequence[ClinicRecord],
    valhalla_client: CouplingValhallaClient,
    *,
    allow_unreachable: bool = False,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[
    dict[str, str],
    dict[str, list[tuple[str, int, int]]],
    int,
    list[_StagedPatient],
]:
    """Prune to top-K straight-line clinics and query batched <=25x25 /sources_to_targets."""
    clinic_coords = {
        c.clinic_id: (
            clinic_routing_coords[c.clinic_id]
            if clinic_routing_coords is not None and c.clinic_id in clinic_routing_coords
            else (c.snapped_lat, c.snapped_lon)
        )
        for c in clinics
    }
    top_k = min(TOP_CANDIDATE_CLINICS, len(clinics))

    nearest_sl_by_id: dict[str, str] = {}
    candidate_ids_by_patient: dict[str, tuple[str, ...]] = {}
    for pat in patients:
        slat, slon = snapped_by_id[pat.patient_id]
        ranked = sorted(
            clinics,
            key=lambda clinic: (
                haversine_meters(slat, slon, clinic.snapped_lat, clinic.snapped_lon),
                clinic.clinic_id,
            ),
        )[:top_k]
        nearest_sl_by_id[pat.patient_id] = ranked[0].clinic_id
        candidate_ids_by_patient[pat.patient_id] = tuple(clinic.clinic_id for clinic in ranked)

    # Spatial pre-sort strictly for <=25x25 block packing when clinic count > MATRIX_MAX_BLOCK.
    # When len(clinics) <= MATRIX_MAX_BLOCK (e.g., 15-clinic mini), every patient's target set
    # fits within one <=25-target block, so canonical patient_id order already yields minimum
    # batch count while preserving exact Valhalla /sources_to_targets batch parity with M3.
    if len(clinics) > MATRIX_MAX_BLOCK:
        packing_order = sorted(
            patients,
            key=lambda pat: (
                nearest_sl_by_id[pat.patient_id],
                candidate_ids_by_patient[pat.patient_id],
                pat.patient_id,
            ),
        )
    else:
        packing_order = list(patients)

    batches: list[tuple[list[_StagedPatient], list[str]]] = []
    cur_pats: list[_StagedPatient] = []
    cur_targets: set[str] = set()
    for pat in packing_order:
        pat_targets = set(candidate_ids_by_patient[pat.patient_id])
        combined_targets = cur_targets | pat_targets
        if cur_pats and (
            len(cur_pats) >= MATRIX_MAX_BLOCK or len(combined_targets) > MATRIX_MAX_BLOCK
        ):
            batches.append((cur_pats, sorted(cur_targets)))
            cur_pats = [pat]
            cur_targets = set(pat_targets)
        else:
            cur_pats.append(pat)
            cur_targets = combined_targets
    if cur_pats:
        batches.append((cur_pats, sorted(cur_targets)))

    routes_by_patient: dict[str, list[tuple[str, int, int]]] = {}
    unreachable_patients: list[_StagedPatient] = []
    zero_clamped_count = 0

    for batch_pats, target_ids in batches:
        src_coords = [snapped_by_id[pat.patient_id] for pat in batch_pats]
        tgt_coords = [clinic_coords[cid] for cid in target_ids]
        target_index = {cid: idx for idx, cid in enumerate(target_ids)}
        try:
            grid = valhalla_client.sources_to_targets(src_coords, tgt_coords)
        except CouplingRoutingError as exc:
            if not (allow_unreachable and "442" in str(exc)):
                raise
            if len(batch_pats) == 1:
                unreachable_patients.append(batch_pats[0])
                continue
            # Split multi-patient HTTP 400 error-442 batch into 1xtop_k individual retries.
            for pat in batch_pats:
                pat_cands = candidate_ids_by_patient[pat.patient_id]
                single_src = [snapped_by_id[pat.patient_id]]
                single_tgts = [clinic_coords[cid] for cid in pat_cands]
                single_idx = {cid: idx for idx, cid in enumerate(pat_cands)}
                try:
                    single_grid = valhalla_client.sources_to_targets(single_src, single_tgts)
                except CouplingRoutingError as single_exc:
                    if "442" in str(single_exc):
                        unreachable_patients.append(pat)
                        continue
                    raise
                outcomes, clamped = _parse_patient_candidate_cells(
                    pat,
                    pat_cands,
                    single_grid[0],
                    single_idx,
                    allow_unreachable=True,
                    top_k=top_k,
                )
                zero_clamped_count += clamped
                if outcomes is None:
                    unreachable_patients.append(pat)
                else:
                    routes_by_patient[pat.patient_id] = outcomes
            continue

        for p_idx, pat in enumerate(batch_pats):
            outcomes, clamped = _parse_patient_candidate_cells(
                pat,
                candidate_ids_by_patient[pat.patient_id],
                grid[p_idx],
                target_index,
                allow_unreachable=allow_unreachable,
                top_k=top_k,
            )
            zero_clamped_count += clamped
            if outcomes is None:
                unreachable_patients.append(pat)
            else:
                routes_by_patient[pat.patient_id] = outcomes

    unreachable_patients.sort(key=lambda pat: pat.patient_id)
    return nearest_sl_by_id, routes_by_patient, zero_clamped_count, unreachable_patients


evaluate_top_candidates = _evaluate_top_candidates


def _tie_band_sort_key(patient_id: str) -> tuple[str, str]:
    digest = hashlib.sha256(f"{RUN_SEED_MASTER}:tie_band:{patient_id}".encode()).hexdigest()
    return (digest, patient_id)


def _assign_panels_with_tie_band(
    patients: Sequence[_StagedPatient],
    clinics: Sequence[ClinicRecord],
    routes_by_patient: Mapping[str, Sequence[tuple[str, int, int]]],
) -> tuple[dict[str, tuple[str, int, int, bool]], int]:
    """Run seeded 90s tie-band least-loaded balancing + anti-starvation repair."""
    panel_counts: dict[str, int] = {clinic.clinic_id: 0 for clinic in clinics}
    fastest_by_patient: dict[str, tuple[str, int, int]] = {}
    route_lookup: dict[str, dict[str, tuple[int, int]]] = {}
    tie_band_by_patient: dict[str, list[tuple[str, int, int]]] = {}

    for pat in patients:
        cands = list(routes_by_patient[pat.patient_id])
        cands.sort(key=lambda item: (item[1], item[2], item[0]))
        fastest = cands[0]
        fastest_by_patient[pat.patient_id] = fastest
        route_lookup[pat.patient_id] = {cid: (sec, tenths) for cid, sec, tenths in cands}
        cutoff_sec = fastest[1] + TIE_BAND_SECONDS
        tie_band_by_patient[pat.patient_id] = [item for item in cands if item[1] <= cutoff_sec]

    ordered_patients = sorted(patients, key=lambda pat: _tie_band_sort_key(pat.patient_id))
    chosen_clinic: dict[str, str] = {}

    for pat in ordered_patients:
        band = tie_band_by_patient[pat.patient_id]
        cid, _, _ = min(band, key=lambda item: (panel_counts[item[0]], item[1], item[2], item[0]))
        chosen_clinic[pat.patient_id] = cid
        panel_counts[cid] += 1

    # Pass 2: deterministic anti-starvation repair guaranteeing 0 empty panels.
    repair_count = 0
    while True:
        empty_clinics = sorted(cid for cid, count in panel_counts.items() if count == 0)
        if not empty_clinics:
            break
        target_cid = empty_clinics[0]

        in_band_donors: list[tuple[int, int, str, str]] = []
        top_k_donors: list[tuple[int, int, str, str]] = []
        for pat in patients:
            donor_cid = chosen_clinic[pat.patient_id]
            if panel_counts[donor_cid] <= 1:
                continue
            cand_map = route_lookup[pat.patient_id]
            if target_cid not in cand_map:
                continue
            target_sec, _ = cand_map[target_cid]
            _, fastest_sec, _ = fastest_by_patient[pat.patient_id]
            donor_sec, _ = cand_map[donor_cid]
            delta_sec = target_sec - donor_sec
            entry = (-panel_counts[donor_cid], delta_sec, pat.patient_id, donor_cid)
            if target_sec <= fastest_sec + TIE_BAND_SECONDS:
                in_band_donors.append(entry)
            else:
                top_k_donors.append(entry)

        candidates = in_band_donors if in_band_donors else top_k_donors
        if not candidates:
            raise CouplingRoutingError(
                f"Anti-starvation repair could not find a donor for empty clinic '{target_cid}'."
            )
        candidates.sort()
        _, _, transfer_pid, donor_cid = candidates[0]
        panel_counts[donor_cid] -= 1
        panel_counts[target_cid] += 1
        chosen_clinic[transfer_pid] = target_cid
        repair_count += 1

    assignments: dict[str, tuple[str, int, int, bool]] = {}
    for pat in patients:
        cid = chosen_clinic[pat.patient_id]
        sec, tenths = route_lookup[pat.patient_id][cid]
        strict_fastest_cid, _, _ = fastest_by_patient[pat.patient_id]
        assignments[pat.patient_id] = (cid, sec, tenths, cid != strict_fastest_cid)
    return assignments, repair_count


def _cascade_unreachable_fallbacks(
    patients_to_resolve: Sequence[_StagedPatient],
    clinics: Sequence[ClinicRecord],
    tiger: MainlandLaPolygon,
    zip_catalog: MainlandZipCatalog,
    valhalla_client: CouplingValhallaClient,
    *,
    snapped_by_id: dict[str, tuple[float, float]],
    snap_kind_by_id: dict[str, Literal["primary", "zip", "city"]],
    nearest_sl_by_id: dict[str, str],
    routes_by_patient: dict[str, list[tuple[str, int, int]]],
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> int:
    """Resolve unreachable ZCTA/city fallbacks via alternate city ZIPs -> city C1 clinic."""
    zip_snap_cache: dict[str, tuple[float, float]] = {}
    additional_clamped = 0

    for pat in sorted(patients_to_resolve, key=lambda item: item.patient_id):
        city_key = normalize_city_key(pat.batch_city)
        alt_zips = sorted(
            (item for item in zip_catalog.by_city.get(city_key, ()) if item[0] != pat.zip5),
            key=lambda item: (
                haversine_meters(pat.raw_lat, pat.raw_lon, item[1], item[2]),
                item[0],
            ),
        )
        resolved = False
        for z_code, z_lat, z_lon in alt_zips[:5]:
            if z_code not in zip_snap_cache:
                loc_item = valhalla_client.locate_batch([_locate_request_payload(z_lat, z_lon)])[0]
                chosen = select_best_residential_edge(
                    z_lat,
                    z_lon,
                    loc_item,
                    tiger,
                    max_offset_meters=MAX_FALLBACK_SNAP_OFFSET_METERS,
                )
                if chosen is None:
                    if not tiger.contains_point(z_lat, z_lon):
                        raise CouplingSnapError(
                            f"Alternate ZIP anchor ({z_lat}, {z_lon}) left Mainland LA."
                        )
                    assert_mainland_la_point(z_lat, z_lon)
                    chosen = (_round6(z_lat), _round6(z_lon))
                zip_snap_cache[z_code] = chosen

            cand_pt = zip_snap_cache[z_code]
            cand_sl, cand_routes, cand_clamped, cand_unreach = _evaluate_top_candidates(
                [pat],
                {pat.patient_id: cand_pt},
                clinics,
                valhalla_client,
                allow_unreachable=True,
                clinic_routing_coords=clinic_routing_coords,
            )
            if not cand_unreach:
                snapped_by_id[pat.patient_id] = cand_pt
                snap_kind_by_id[pat.patient_id] = "city"
                nearest_sl_by_id.update(cand_sl)
                routes_by_patient.update(cand_routes)
                additional_clamped += cand_clamped
                resolved = True
                break

        if not resolved:
            city_clinics = [
                clinic for clinic in clinics if normalize_city_key(clinic.synthea_city) == city_key
            ]
            pool = city_clinics if city_clinics else list(clinics)
            best_clinic = min(
                pool,
                key=lambda clinic: (
                    haversine_meters(
                        pat.raw_lat, pat.raw_lon, clinic.snapped_lat, clinic.snapped_lon
                    ),
                    clinic.clinic_id,
                ),
            )
            raw_clinic_pt = (
                clinic_routing_coords[best_clinic.clinic_id]
                if clinic_routing_coords is not None
                and best_clinic.clinic_id in clinic_routing_coords
                else (best_clinic.snapped_lat, best_clinic.snapped_lon)
            )
            clinic_pt = (_round6(raw_clinic_pt[0]), _round6(raw_clinic_pt[1]))
            cand_sl, cand_routes, cand_clamped, _ = _evaluate_top_candidates(
                [pat],
                {pat.patient_id: clinic_pt},
                clinics,
                valhalla_client,
                allow_unreachable=False,
                clinic_routing_coords=clinic_routing_coords,
            )
            snapped_by_id[pat.patient_id] = clinic_pt
            snap_kind_by_id[pat.patient_id] = "city"
            nearest_sl_by_id.update(cand_sl)
            routes_by_patient.update(cand_routes)
            additional_clamped += cand_clamped

    return additional_clamped


def run_stage3a(
    clinical_db_path: Path,
    registry: ClinicRegistry,
    tiger: MainlandLaPolygon,
    zip_catalog: MainlandZipCatalog,
    valhalla_client: CouplingValhallaClient,
    *,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> Stage3AResult:
    """Execute Stage 3A: residential snapping, ZIP fallback, and tie-band attribution."""
    patients = _load_staged_alive_patients(clinical_db_path)
    for pat in patients:
        _assert_not_channel_islands_raw_home(pat.patient_id, pat.raw_lat, pat.raw_lon)
    (
        snapped_by_id,
        snap_kind_by_id,
        raw_outside_tiger,
        raw_outside_guard,
    ) = _snap_patients(patients, registry.clinics, tiger, zip_catalog, valhalla_client)

    nearest_sl_by_id, routes_by_patient, zero_clamped_count, unreachable = _evaluate_top_candidates(
        patients,
        snapped_by_id,
        registry.clinics,
        valhalla_client,
        allow_unreachable=True,
        clinic_routing_coords=clinic_routing_coords,
    )
    if unreachable:
        primary_unreachable = [
            pat for pat in unreachable if snap_kind_by_id[pat.patient_id] == "primary"
        ]
        fb_unreachable = [
            pat for pat in unreachable if snap_kind_by_id[pat.patient_id] != "primary"
        ]
        primary_fb_still_unreachable: list[_StagedPatient] = []

        if primary_unreachable:
            fb_snaps, fb_kinds = _snap_fallback_subset(
                primary_unreachable,
                registry.clinics,
                tiger,
                zip_catalog,
                valhalla_client,
            )
            snapped_by_id.update(fb_snaps)
            snap_kind_by_id.update(fb_kinds)
            fb_sl, fb_routes, fb_clamped, primary_fb_still_unreachable = _evaluate_top_candidates(
                primary_unreachable,
                snapped_by_id,
                registry.clinics,
                valhalla_client,
                allow_unreachable=True,
                clinic_routing_coords=clinic_routing_coords,
            )
            nearest_sl_by_id.update(fb_sl)
            routes_by_patient.update(fb_routes)
            zero_clamped_count += fb_clamped

        still_unreachable = sorted(
            [*fb_unreachable, *primary_fb_still_unreachable],
            key=lambda pat: pat.patient_id,
        )
        if still_unreachable:
            zero_clamped_count += _cascade_unreachable_fallbacks(
                still_unreachable,
                registry.clinics,
                tiger,
                zip_catalog,
                valhalla_client,
                snapped_by_id=snapped_by_id,
                snap_kind_by_id=snap_kind_by_id,
                nearest_sl_by_id=nearest_sl_by_id,
                routes_by_patient=routes_by_patient,
                clinic_routing_coords=clinic_routing_coords,
            )

    primary_snapped_count = sum(1 for kind in snap_kind_by_id.values() if kind == "primary")
    zip_fallback_count = sum(1 for kind in snap_kind_by_id.values() if kind == "zip")
    city_fallback_count = sum(1 for kind in snap_kind_by_id.values() if kind == "city")
    assignments, repair_count = _assign_panels_with_tie_band(
        patients,
        registry.clinics,
        routes_by_patient,
    )

    rows: list[SpatialCouplingRow] = []
    reassigned_count = 0
    tie_band_count = 0
    for pat in patients:
        _assert_not_channel_islands_raw_home(pat.patient_id, pat.raw_lat, pat.raw_lon)
        slat, slon = snapped_by_id[pat.patient_id]
        if _is_valid_socal_raw_home(pat.raw_lat, pat.raw_lon):
            raw_home_lat = pat.raw_lat
            raw_home_lon = pat.raw_lon
        else:
            _, anchor_lat, anchor_lon = _pick_fallback_anchor(pat, zip_catalog, registry.clinics)
            raw_home_lat = _round6(anchor_lat)
            raw_home_lon = _round6(anchor_lon)
        assigned_cid, drive_sec, drive_tenths, tie_allocated = assignments[pat.patient_id]
        reassigned = assigned_cid != nearest_sl_by_id[pat.patient_id]
        if reassigned:
            reassigned_count += 1
        if tie_allocated:
            tie_band_count += 1
        rows.append(
            SpatialCouplingRow(
                patient_id=pat.patient_id,
                raw_home_lat=raw_home_lat,
                raw_home_lon=raw_home_lon,
                snapped_home_lat=slat,
                snapped_home_lon=slon,
                assigned_clinic_id=assigned_cid,
                drive_seconds=drive_sec,
                drive_tenths_mile=drive_tenths,
                catchment_band=expected_catchment_band(drive_sec),
                reassigned_from_straight_line=reassigned,
                tie_band_allocated=tie_allocated,
            )
        )

    coupling_table = SpatialCouplingTable(rows=canonical_sort_coupling_rows(rows))
    telemetry = Stage3ATelemetry(
        total_patients=len(rows),
        primary_snapped_count=primary_snapped_count,
        zip_fallback_count=zip_fallback_count,
        city_fallback_count=city_fallback_count,
        raw_outside_tiger_count=raw_outside_tiger,
        raw_outside_guard_ring_count=raw_outside_guard,
        zero_drive_seconds_clamped_count=zero_clamped_count,
        reassigned_from_straight_line_count=reassigned_count,
        tie_band_allocated_count=tie_band_count,
        anti_starvation_repair_count=repair_count,
    )
    return Stage3AResult(coupling_table=coupling_table, telemetry=telemetry)
