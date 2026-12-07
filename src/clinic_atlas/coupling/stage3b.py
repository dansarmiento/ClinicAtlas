"""Stage 3B: Tiled C6a peer matrix, C6b precision-5 routes, and 4-decimal isochrones."""

from __future__ import annotations

import concurrent.futures
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.validation import make_valid

from clinic_atlas.contracts import (
    ISOCHRONE_BANDS_MINUTES,
    ISOCHRONE_COORD_DECIMALS,
    MAX_C6B_SHARD_BYTES,
    MIN_ROAD_TO_HAVERSINE_RATIO,
    MINI_COHORT_NEAREST_PEERS_COUNT,
    POLYLINE_PRECISION,
    PROD_NEAREST_PEERS_COUNT,
    SPEED_CHECK_MIN_TENTHS_MILE,
    ClinicRecord,
    ClinicRegistry,
    ClinicRouteShard,
    FiniteFloat,
    IsochroneBandFeature,
    IsochroneBandProperties,
    IsochroneFeatureCollection,
    IsochroneGeometry,
    IsochroneMultiPolygonGeometry,
    IsochronePolygonGeometry,
    NearestPeerSummary,
    NonNegativeInt,
    PeerMatrixPack,
    StrictContractModel,
    assert_c6a_byte_ceiling,
    assert_c6b_byte_ceiling,
    assert_mainland_la_point,
    canonical_json_bytes,
    canonical_sort_peers,
    decode_polyline,
    encode_polyline,
    haversine_meters,
    haversine_miles,
    ring_signed_area,
    validate_peer_matrix_against_registry,
)
from clinic_atlas.coupling.config import (
    ISOCHRONE_DENOISE,
    ISOCHRONE_GENERALIZE_METERS,
    ISOCHRONE_MIN_SLIVER_SQ_KM,
    MATRIX_MAX_BLOCK,
    MAX_ROUTE_EXCLUDE_ATTEMPTS,
    MIN_EXCLUDE_ENDPOINT_DISTANCE_METERS,
    ROUTE_SIMPLIFY_TOLERANCES,
    CouplingIsochroneError,
    CouplingRoutingError,
)
from clinic_atlas.coupling.valhalla_client import CouplingValhallaClient
from clinic_atlas.spatial.tiger import MainlandLaPolygon

_EARTH_RADIUS_KM: float = 6_371.0088
_GRID_SIZE_4DEC: float = 10.0 ** (-ISOCHRONE_COORD_DECIMALS)
_CONTOUR_LITERALS: tuple[Literal[10], Literal[20], Literal[30]] = (10, 20, 30)


class C6aTelemetry(StrictContractModel):
    """Sanity bounds verified across the C6a N x N peer travel matrix."""

    min_road_to_haversine_ratio: FiniteFloat
    max_road_to_haversine_ratio: FiniteFloat
    min_implied_mph: FiniteFloat
    max_implied_mph: FiniteFloat


class C6bTelemetry(StrictContractModel):
    """Route rerouting and shard size telemetry for C6b route shards."""

    total_route_pairs: NonNegativeInt
    border_rerouted_pair_count: NonNegativeInt
    max_shard_bytes: NonNegativeInt


def _simplify_geom(geom: BaseGeometry, tolerance: float) -> BaseGeometry:
    return cast("BaseGeometry", cast("Any", geom).simplify(tolerance, preserve_topology=True))


def _intersect_geom(geom: BaseGeometry, other: BaseGeometry) -> BaseGeometry:
    return cast("BaseGeometry", cast("Any", geom).intersection(other))


def _set_precision_4dec(geom: BaseGeometry) -> BaseGeometry:
    return cast("BaseGeometry", cast("Any", shapely).set_precision(geom, _GRID_SIZE_4DEC))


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


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _round4(value: float) -> float:
    return _normalize_zero(round(float(value), ISOCHRONE_COORD_DECIMALS))


def build_c6a_peer_matrix(
    registry: ClinicRegistry,
    valhalla_client: CouplingValhallaClient,
    *,
    max_workers: int = 1,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[PeerMatrixPack, C6aTelemetry]:
    """Build and validate the full dense N x N C6a peer travel matrix via <=25x25 tiling."""
    if isinstance(max_workers, bool) or max_workers < 1:
        raise ValueError(f"max_workers must be >= 1, got {max_workers!r}.")

    clinics = registry.clinics
    n = len(clinics)
    coords = [(c.snapped_lat, c.snapped_lon) for c in clinics]
    route_coords = [
        clinic_routing_coords[c.clinic_id]
        if clinic_routing_coords is not None and c.clinic_id in clinic_routing_coords
        else (c.snapped_lat, c.snapped_lon)
        for c in clinics
    ]
    durations = [0] * (n * n)
    distances = [0] * (n * n)

    tiles = [
        (
            row_start,
            min(n, row_start + MATRIX_MAX_BLOCK),
            col_start,
            min(n, col_start + MATRIX_MAX_BLOCK),
        )
        for row_start in range(0, n, MATRIX_MAX_BLOCK)
        for col_start in range(0, n, MATRIX_MAX_BLOCK)
    ]

    blocks_by_tile: dict[tuple[int, int], list[list[dict[str, object]]]] = {}
    if max_workers == 1 or len(tiles) <= 1:
        for row_start, row_end, col_start, col_end in tiles:
            blocks_by_tile[(row_start, col_start)] = valhalla_client.sources_to_targets(
                route_coords[row_start:row_end],
                route_coords[col_start:col_end],
            )
    else:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(max_workers, len(tiles))
        ) as executor:
            future_map = {
                executor.submit(
                    valhalla_client.sources_to_targets,
                    route_coords[row_start:row_end],
                    route_coords[col_start:col_end],
                ): (row_start, col_start)
                for row_start, row_end, col_start, col_end in tiles
            }
            try:
                for future in concurrent.futures.as_completed(future_map):
                    key = future_map[future]
                    blocks_by_tile[key] = future.result()
            except Exception:
                for pending in future_map:
                    pending.cancel()
                raise

    for row_start, row_end, col_start, col_end in tiles:
        block = blocks_by_tile[(row_start, col_start)]
        for local_i in range(row_end - row_start):
            i = row_start + local_i
            lat_i, lon_i = coords[i]
            for local_j in range(col_end - col_start):
                j = col_start + local_j
                idx = i * n + j
                if i == j:
                    durations[idx] = 0
                    distances[idx] = 0
                    continue
                cell = block[local_i][local_j]
                raw_time = _extract_finite_float(cell.get("time"))
                raw_dist = _extract_finite_float(cell.get("distance"))
                if raw_time is None or raw_dist is None or raw_time <= 0.0 or raw_dist <= 0.0:
                    raise CouplingRoutingError(
                        f"Invalid off-diagonal /sources_to_targets cell ({clinics[i].clinic_id}"
                        f" -> {clinics[j].clinic_id}): {cell!r}"
                    )
                lat_j, lon_j = coords[j]
                hav_miles = haversine_miles(lat_i, lon_i, lat_j, lon_j)
                if raw_dist < MIN_ROAD_TO_HAVERSINE_RATIO * hav_miles:
                    raise CouplingRoutingError(
                        f"Pair ({clinics[i].clinic_id}, {clinics[j].clinic_id}) raw road "
                        f"distance {raw_dist:.4f} mi < {MIN_ROAD_TO_HAVERSINE_RATIO} * "
                        f"Haversine ({hav_miles:.4f} mi)."
                    )
                sec = max(1, round(raw_time))
                tenths = max(1, round(raw_dist * 10.0))
                if (tenths / 10.0) < MIN_ROAD_TO_HAVERSINE_RATIO * hav_miles:
                    tenths += 1
                durations[idx] = sec
                distances[idx] = tenths

    matrix = PeerMatrixPack(
        cohort_mode=registry.cohort_mode,
        clinic_id_index_order=tuple(c.clinic_id for c in clinics),
        duration_seconds_matrix=tuple(durations),
        distance_tenths_mile_matrix=tuple(distances),
    )
    validate_peer_matrix_against_registry(matrix, registry)
    assert_c6a_byte_ceiling(matrix)

    min_ratio = float("inf")
    max_ratio = 0.0
    min_mph = float("inf")
    max_mph = 0.0
    for i in range(n):
        lat_i, lon_i = coords[i]
        row_offset = i * n
        for j in range(n):
            if i == j:
                continue
            lat_j, lon_j = coords[j]
            hav_miles = haversine_miles(lat_i, lon_i, lat_j, lon_j)
            tenths = distances[row_offset + j]
            sec = durations[row_offset + j]
            ratio = (tenths / 10.0) / hav_miles
            min_ratio = min(min_ratio, ratio)
            max_ratio = max(max_ratio, ratio)
            if tenths >= SPEED_CHECK_MIN_TENTHS_MILE:
                mph = (tenths / 10.0) / (sec / 3600.0)
                min_mph = min(min_mph, mph)
                max_mph = max(max_mph, mph)

    telemetry = C6aTelemetry(
        min_road_to_haversine_ratio=round(min_ratio, 4),
        max_road_to_haversine_ratio=round(max_ratio, 4),
        min_implied_mph=round(min_mph, 2) if math.isfinite(min_mph) else 0.0,
        max_implied_mph=round(max_mph, 2) if math.isfinite(max_mph) else 0.0,
    )
    return matrix, telemetry


def compute_nearest_peers_by_clinic(
    registry: ClinicRegistry,
    matrix: PeerMatrixPack,
) -> dict[str, tuple[NearestPeerSummary, ...]]:
    """Derive exact top-K nearest peers per clinic from C6a (single source for C5 and C6b)."""
    clinics = registry.clinics
    n = len(clinics)
    k = (
        PROD_NEAREST_PEERS_COUNT
        if registry.cohort_mode == "prod"
        else MINI_COHORT_NEAREST_PEERS_COUNT
    )
    durations = matrix.duration_seconds_matrix
    distances = matrix.distance_tenths_mile_matrix

    peers_map: dict[str, tuple[NearestPeerSummary, ...]] = {}
    for i, origin in enumerate(clinics):
        row_offset = i * n
        candidates: list[NearestPeerSummary] = []
        for j, peer in enumerate(clinics):
            if i == j:
                continue
            candidates.append(
                NearestPeerSummary(
                    peer_clinic_id=peer.clinic_id,
                    facility_name=peer.facility_name,
                    city=peer.city,
                    drive_seconds=durations[row_offset + j],
                    drive_tenths_mile=distances[row_offset + j],
                )
            )
        peers_map[origin.clinic_id] = canonical_sort_peers(candidates)[:k]
    return peers_map


def _extract_route_shape(route_response: Mapping[str, object]) -> str:
    trip = _as_dict(route_response.get("trip"))
    if trip is None:
        raise CouplingRoutingError("Valhalla /route response missing 'trip'.")
    legs = _as_list(trip.get("legs"))
    if not legs:
        raise CouplingRoutingError("Valhalla /route response missing 'trip.legs'.")
    leg0 = _as_dict(legs[0])
    if leg0 is None:
        raise CouplingRoutingError("Valhalla /route leg[0] is not a JSON object.")
    shape_raw = leg0.get("shape")
    if not isinstance(shape_raw, str) or not shape_raw:
        raise CouplingRoutingError("Valhalla /route leg[0].shape must be a non-empty string.")
    return shape_raw


def _is_mainland_la_vertex(lat: float, lon: float) -> bool:
    try:
        assert_mainland_la_point(lat, lon)
    except ValueError:
        return False
    return True


def _pick_exclude_point(
    points: Sequence[tuple[float, float]],
    origin: tuple[float, float],
    destination: tuple[float, float],
) -> tuple[float, float] | None:
    """Choose the midpoint of the first out-of-Mainland-LA segment >= 250m from endpoints."""
    failing_indices = [
        idx for idx, (lat, lon) in enumerate(points) if not _is_mainland_la_vertex(lat, lon)
    ]
    if not failing_indices:
        return None

    # Identify first contiguous run of failing vertices.
    run: list[int] = [failing_indices[0]]
    for idx in failing_indices[1:]:
        if idx == run[-1] + 1:
            run.append(idx)
        else:
            break

    def _safe_from_endpoints(pt: tuple[float, float]) -> bool:
        d_orig = haversine_meters(pt[0], pt[1], origin[0], origin[1])
        d_dest = haversine_meters(pt[0], pt[1], destination[0], destination[1])
        return (
            d_orig >= MIN_EXCLUDE_ENDPOINT_DISTANCE_METERS
            and d_dest >= MIN_EXCLUDE_ENDPOINT_DISTANCE_METERS
        )

    mid_idx = run[len(run) // 2]
    if _safe_from_endpoints(points[mid_idx]):
        return points[mid_idx]

    safe_candidates = [points[idx] for idx in failing_indices if _safe_from_endpoints(points[idx])]
    if not safe_candidates:
        raise CouplingRoutingError(
            "Out-of-Mainland-LA route vertices lie within 250 m of clinic endpoints; "
            "cannot safely exclude."
        )
    return max(
        safe_candidates,
        key=lambda pt: min(
            haversine_meters(pt[0], pt[1], origin[0], origin[1]),
            haversine_meters(pt[0], pt[1], destination[0], destination[1]),
        ),
    )


def _fetch_mainland_route_points(
    origin: ClinicRecord,
    peer: ClinicRecord,
    valhalla_client: CouplingValhallaClient,
    *,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[tuple[tuple[float, float], ...], bool]:
    origin_coord = (
        clinic_routing_coords[origin.clinic_id]
        if clinic_routing_coords is not None and origin.clinic_id in clinic_routing_coords
        else (origin.snapped_lat, origin.snapped_lon)
    )
    peer_coord = (
        clinic_routing_coords[peer.clinic_id]
        if clinic_routing_coords is not None and peer.clinic_id in clinic_routing_coords
        else (peer.snapped_lat, peer.snapped_lon)
    )
    excludes: list[tuple[float, float]] = []

    for _attempt in range(MAX_ROUTE_EXCLUDE_ATTEMPTS + 1):
        resp = valhalla_client.route(origin_coord, peer_coord, exclude_locations=excludes)
        shape6 = _extract_route_shape(resp)
        pts6 = decode_polyline(shape6, precision=6)
        enc5 = encode_polyline(pts6, precision=POLYLINE_PRECISION)
        pts5 = decode_polyline(enc5, precision=POLYLINE_PRECISION)
        bad_pt = _pick_exclude_point(pts5, origin_coord, peer_coord)
        if bad_pt is None:
            return pts5, bool(excludes)
        if bad_pt in excludes:
            raise CouplingRoutingError(
                f"Route {origin.clinic_id} -> {peer.clinic_id} repeated exclude point {bad_pt}."
            )
        excludes.append(bad_pt)

    raise CouplingRoutingError(
        f"Route {origin.clinic_id} -> {peer.clinic_id} still exited Mainland LA after "
        f"{MAX_ROUTE_EXCLUDE_ATTEMPTS} exclude_locations reroutes."
    )


def _build_single_clinic_c6b_shard(
    origin: ClinicRecord,
    peers: Sequence[NearestPeerSummary],
    clinic_by_id: Mapping[str, ClinicRecord],
    cohort_mode: Literal["mini", "prod"],
    valhalla_client: CouplingValhallaClient,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[ClinicRouteShard, int, int, int]:
    raw_points_by_peer: dict[str, tuple[tuple[float, float], ...]] = {}
    pair_count = 0
    rerouted_count = 0
    for peer_summary in peers:
        peer_rec = clinic_by_id[peer_summary.peer_clinic_id]
        pts5, was_rerouted = _fetch_mainland_route_points(
            origin,
            peer_rec,
            valhalla_client,
            clinic_routing_coords=clinic_routing_coords,
        )
        pair_count += 1
        if was_rerouted:
            rerouted_count += 1
        raw_points_by_peer[peer_rec.clinic_id] = pts5

    chosen_shard: ClinicRouteShard | None = None
    chosen_size = 0
    for tol in ROUTE_SIMPLIFY_TOLERANCES:
        encoded_map: dict[str, str] = {}
        for peer_id in sorted(raw_points_by_peer):
            pts = raw_points_by_peer[peer_id]
            if tol > 0.0 and len(pts) > 2:
                ls = LineString([(lon, lat) for lat, lon in pts])
                simplified = _simplify_geom(ls, tol)
                coords_seq = cast("Sequence[tuple[float, float]]", cast("Any", simplified).coords)
                simp_pts = [
                    (round(float(y), POLYLINE_PRECISION), round(float(x), POLYLINE_PRECISION))
                    for x, y in coords_seq
                ]
                if len(simp_pts) < 2:
                    simp_pts = [pts[0], pts[-1]]
            else:
                simp_pts = list(pts)
            enc5 = encode_polyline(simp_pts, precision=POLYLINE_PRECISION)
            decoded_check = decode_polyline(enc5, precision=POLYLINE_PRECISION)
            if len(decoded_check) < 2:
                raise CouplingRoutingError(
                    f"Simplified route {origin.clinic_id} -> {peer_id} dropped below 2 pts."
                )
            for lat, lon in decoded_check:
                assert_mainland_la_point(lat, lon)
            encoded_map[peer_id] = enc5

        candidate = ClinicRouteShard(
            cohort_mode=cohort_mode,
            origin_clinic_id=origin.clinic_id,
            polyline_precision=POLYLINE_PRECISION,
            peer_polylines=encoded_map,
        )
        size_bytes = len(canonical_json_bytes(candidate))
        if size_bytes < MAX_C6B_SHARD_BYTES:
            assert_c6b_byte_ceiling(candidate, origin.clinic_id)
            chosen_shard = candidate
            chosen_size = size_bytes
            break

    if chosen_shard is None:
        raise CouplingRoutingError(
            f"C6b route shard for '{origin.clinic_id}' exceeds {MAX_C6B_SHARD_BYTES} bytes "
            "across all simplification tolerances."
        )
    return chosen_shard, pair_count, rerouted_count, chosen_size


def build_c6b_route_shards(
    registry: ClinicRegistry,
    nearest_peers_by_clinic: Mapping[str, Sequence[NearestPeerSummary]],
    valhalla_client: CouplingValhallaClient,
    *,
    max_workers: int = 1,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> tuple[dict[str, ClinicRouteShard], C6bTelemetry]:
    """Build C6b precision-5 route shards with border rerouting & adaptive simplification."""
    if isinstance(max_workers, bool) or max_workers < 1:
        raise ValueError(f"max_workers must be >= 1, got {max_workers!r}.")

    clinic_by_id = {c.clinic_id: c for c in registry.clinics}
    per_clinic_results: dict[str, tuple[ClinicRouteShard, int, int, int]] = {}

    if max_workers == 1 or len(registry.clinics) <= 1:
        for origin in registry.clinics:
            per_clinic_results[origin.clinic_id] = _build_single_clinic_c6b_shard(
                origin,
                nearest_peers_by_clinic[origin.clinic_id],
                clinic_by_id,
                registry.cohort_mode,
                valhalla_client,
                clinic_routing_coords=clinic_routing_coords,
            )
    else:
        worker_count = min(max_workers, len(registry.clinics))
        with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_map = {
                executor.submit(
                    _build_single_clinic_c6b_shard,
                    origin,
                    nearest_peers_by_clinic[origin.clinic_id],
                    clinic_by_id,
                    registry.cohort_mode,
                    valhalla_client,
                    clinic_routing_coords,
                ): origin.clinic_id
                for origin in registry.clinics
            }
            try:
                for future in concurrent.futures.as_completed(future_map):
                    cid = future_map[future]
                    per_clinic_results[cid] = future.result()
            except Exception:
                for pending in future_map:
                    pending.cancel()
                raise

    shards: dict[str, ClinicRouteShard] = {}
    total_pairs = 0
    rerouted_pairs = 0
    max_shard_bytes = 0
    for origin in registry.clinics:
        shard, pair_cnt, rerouted_cnt, size_bytes = per_clinic_results[origin.clinic_id]
        shards[origin.clinic_id] = shard
        total_pairs += pair_cnt
        rerouted_pairs += rerouted_cnt
        max_shard_bytes = max(max_shard_bytes, size_bytes)

    return shards, C6bTelemetry(
        total_route_pairs=total_pairs,
        border_rerouted_pair_count=rerouted_pairs,
        max_shard_bytes=max_shard_bytes,
    )


def geodesic_area_sq_km(geom: Polygon | MultiPolygon) -> float:
    """Compute pure-stdlib local authalic geodesic area in square kilometers."""

    def _ring_area_sq_km(coords: Sequence[tuple[float, float]]) -> float:
        if len(coords) < 4:
            return 0.0
        mean_lat = sum(pt[1] for pt in coords[:-1]) / max(1, len(coords) - 1)
        cos_lat = math.cos(math.radians(mean_lat))
        projected = [
            (
                math.radians(lon) * _EARTH_RADIUS_KM * cos_lat,
                math.radians(lat) * _EARTH_RADIUS_KM,
            )
            for lon, lat in coords
        ]
        return abs(ring_signed_area(projected))

    def _poly_area_sq_km(poly: Polygon) -> float:
        total = _ring_area_sq_km([(float(x), float(y)) for x, y in poly.exterior.coords])
        for hole in poly.interiors:
            total -= _ring_area_sq_km([(float(x), float(y)) for x, y in hole.coords])
        return max(0.0, total)

    if isinstance(geom, Polygon):
        return _poly_area_sq_km(geom)
    return sum(_poly_area_sq_km(part) for part in geom.geoms)


def _extract_polygon_parts(geom: BaseGeometry) -> list[Polygon]:
    valid = geom if geom.is_valid else make_valid(geom)
    parts: list[Polygon] = []
    if isinstance(valid, Polygon):
        if not valid.is_empty and valid.area > 0.0:
            parts.append(valid)
    elif isinstance(valid, MultiPolygon):
        parts.extend(p for p in valid.geoms if not p.is_empty and p.area > 0.0)
    else:
        geoms_attr = getattr(valid, "geoms", None)
        if geoms_attr is not None:
            for sub in geoms_attr:
                if isinstance(sub, Polygon) and not sub.is_empty and sub.area > 0.0:
                    parts.append(sub)
                elif isinstance(sub, MultiPolygon):
                    parts.extend(p for p in sub.geoms if not p.is_empty and p.area > 0.0)
    return parts


def _dedup_consecutive_4dec(coords: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    rounded: list[tuple[float, float]] = []
    for x, y in coords:
        pt = (_round4(x), _round4(y))
        if not rounded or rounded[-1] != pt:
            rounded.append(pt)
    if rounded and rounded[0] != rounded[-1]:
        rounded.append(rounded[0])
    return rounded


def _sanitize_polygon_rings(poly: Polygon) -> Polygon | None:
    ext = _dedup_consecutive_4dec([(float(x), float(y)) for x, y in poly.exterior.coords])
    if len(ext) < 4 or abs(ring_signed_area(ext)) <= 0.0:
        return None
    holes: list[list[tuple[float, float]]] = []
    for hole in poly.interiors:
        hcoords = _dedup_consecutive_4dec([(float(x), float(y)) for x, y in hole.coords])
        if len(hcoords) >= 4 and abs(ring_signed_area(hcoords)) > 0.0:
            holes.append(hcoords)
    candidate = Polygon(ext, holes)
    if not candidate.is_valid:
        fixed = make_valid(candidate)
        parts = _extract_polygon_parts(fixed)
        if not parts:
            return None
        candidate = max(parts, key=lambda item: item.area)
    if candidate.is_empty or candidate.area <= 0.0:
        return None
    return candidate


def _clean_grid_polygons(geom: BaseGeometry) -> Polygon | MultiPolygon:
    """Snap to 0.0001° grid, repair topology, and strip degenerate rings / -0.0 floats."""
    snapped = _set_precision_4dec(geom)
    cleaned_parts: list[Polygon] = []
    for part in _extract_polygon_parts(snapped):
        sanitized = _sanitize_polygon_rings(part)
        if sanitized is not None:
            cleaned_parts.append(sanitized)
    if not cleaned_parts:
        raise CouplingIsochroneError("Isochrone geometry collapsed to empty after 4-dec cleanup.")
    if len(cleaned_parts) == 1:
        return cleaned_parts[0]
    merged = unary_union(cleaned_parts)
    final_parts = [
        p for part in _extract_polygon_parts(merged) if (p := _sanitize_polygon_rings(part))
    ]
    if not final_parts:
        raise CouplingIsochroneError("Isochrone union collapsed to empty after 4-dec cleanup.")
    return final_parts[0] if len(final_parts) == 1 else MultiPolygon(final_parts)


def _clip_and_prune_slivers(geom: BaseGeometry, tiger: MainlandLaPolygon) -> Polygon | MultiPolygon:
    clipped = _intersect_geom(geom, tiger.geometry)
    parts = _extract_polygon_parts(clipped)
    if not parts:
        raise CouplingIsochroneError("Isochrone intersection with MainlandLaPolygon is empty.")
    kept = [p for p in parts if geodesic_area_sq_km(p) >= ISOCHRONE_MIN_SLIVER_SQ_KM]
    if not kept:
        kept = [max(parts, key=lambda item: item.area)]
    return kept[0] if len(kept) == 1 else MultiPolygon(kept)


def _polygon_to_coords_4dec(poly: Polygon) -> tuple[tuple[tuple[float, float], ...], ...]:
    rings: list[tuple[tuple[float, float], ...]] = []
    ext = tuple(_dedup_consecutive_4dec([(float(x), float(y)) for x, y in poly.exterior.coords]))
    rings.append(ext)
    for hole in poly.interiors:
        hcoords = tuple(_dedup_consecutive_4dec([(float(x), float(y)) for x, y in hole.coords]))
        if len(hcoords) >= 4 and abs(ring_signed_area(hcoords)) > 0.0:
            rings.append(hcoords)
    return tuple(rings)


def _geometry_to_geojson_dict(geom: Polygon | MultiPolygon) -> dict[str, object]:
    if isinstance(geom, Polygon):
        return {
            "type": "Polygon",
            "coordinates": [list(map(list, ring)) for ring in _polygon_to_coords_4dec(geom)],
        }
    return {
        "type": "MultiPolygon",
        "coordinates": [
            [list(map(list, ring)) for ring in _polygon_to_coords_4dec(part)] for part in geom.geoms
        ],
    }


def fetch_raw_isochrones(
    clinic: ClinicRecord,
    valhalla_client: CouplingValhallaClient,
    *,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> dict[int, Polygon | MultiPolygon]:
    """Fetch 10/20/30-min Valhalla /isochrone polygons indexed by integer contour minutes."""
    origin_coord = (
        clinic_routing_coords[clinic.clinic_id]
        if clinic_routing_coords is not None and clinic.clinic_id in clinic_routing_coords
        else (clinic.snapped_lat, clinic.snapped_lon)
    )
    resp = valhalla_client.isochrone(
        origin_coord,
        contours_minutes=ISOCHRONE_BANDS_MINUTES,
        generalize=ISOCHRONE_GENERALIZE_METERS,
        denoise=ISOCHRONE_DENOISE,
    )
    features = _as_list(resp.get("features"))
    if not features:
        raise CouplingIsochroneError(
            f"Valhalla /isochrone returned no features for clinic '{clinic.clinic_id}'."
        )
    by_minute: dict[int, Polygon | MultiPolygon] = {}
    for feat_raw in features:
        feat = _as_dict(feat_raw)
        if feat is None:
            continue
        props = _as_dict(feat.get("properties"))
        geom_raw = _as_dict(feat.get("geometry"))
        if props is None or geom_raw is None:
            continue
        contour_num = _extract_finite_float(props.get("contour"))
        if contour_num is None:
            continue
        contour_int = round(contour_num)
        if contour_int not in ISOCHRONE_BANDS_MINUTES:
            continue
        geom_obj = shape(cast("dict[str, Any]", dict(geom_raw)))
        parts = _extract_polygon_parts(geom_obj)
        if not parts:
            raise CouplingIsochroneError(
                f"Empty isochrone geometry for clinic '{clinic.clinic_id}' contour {contour_int}m."
            )
        by_minute[contour_int] = parts[0] if len(parts) == 1 else MultiPolygon(parts)

    missing = [m for m in ISOCHRONE_BANDS_MINUTES if m not in by_minute]
    if missing:
        raise CouplingIsochroneError(
            f"Valhalla /isochrone missing contours {missing} for clinic '{clinic.clinic_id}'."
        )
    return by_minute


@dataclass(frozen=True, slots=True)
class RawClinicIsochrones:
    """Raw clipped Valhalla 10/20/30-min isochrone polygons for one clinic."""

    clinic_id: str
    clipped_by_minutes: dict[int, Polygon | MultiPolygon]


def fetch_and_clip_clinic_isochrones(
    clinic: ClinicRecord,
    tiger: MainlandLaPolygon,
    valhalla_client: CouplingValhallaClient,
    *,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> RawClinicIsochrones:
    """Fetch 10/20/30-min Valhalla isochrones and clip strictly to MainlandLaPolygon."""
    raw = fetch_raw_isochrones(clinic, valhalla_client, clinic_routing_coords=clinic_routing_coords)
    clipped = {m: _clip_and_prune_slivers(raw[m], tiger) for m in ISOCHRONE_BANDS_MINUTES}
    return RawClinicIsochrones(clinic_id=clinic.clinic_id, clipped_by_minutes=clipped)


def fetch_and_clip_all_isochrones(
    clinics: Sequence[ClinicRecord],
    tiger: MainlandLaPolygon,
    valhalla_client: CouplingValhallaClient,
    *,
    max_workers: int = 1,
    clinic_routing_coords: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, RawClinicIsochrones]:
    """Fetch and clip 10/20/30-min isochrones across clinics in canonical clinic_id order."""
    if isinstance(max_workers, bool) or max_workers < 1:
        raise ValueError(f"max_workers must be >= 1, got {max_workers!r}.")

    ordered_clinics = sorted(clinics, key=lambda c: c.clinic_id)
    if max_workers == 1 or len(ordered_clinics) <= 1:
        return {
            clinic.clinic_id: fetch_and_clip_clinic_isochrones(
                clinic,
                tiger,
                valhalla_client,
                clinic_routing_coords=clinic_routing_coords,
            )
            for clinic in ordered_clinics
        }

    by_id: dict[str, RawClinicIsochrones] = {}
    worker_count = min(max_workers, len(ordered_clinics))
    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_map = {
            executor.submit(
                fetch_and_clip_clinic_isochrones,
                clinic,
                tiger,
                valhalla_client,
                clinic_routing_coords=clinic_routing_coords,
            ): (clinic.clinic_id)
            for clinic in ordered_clinics
        }
        try:
            for future in concurrent.futures.as_completed(future_map):
                cid = future_map[future]
                by_id[cid] = future.result()
        except Exception:
            for pending in future_map:
                pending.cancel()
            raise

    return {clinic.clinic_id: by_id[clinic.clinic_id] for clinic in ordered_clinics}


def build_patient_points_array(
    points: Sequence[Point] | Sequence[tuple[float, float]],
) -> Any:
    """Build a contiguous Shapely 2.x point array from Point objects or (lon, lat) tuples."""
    if not points:
        return cast("Any", shapely).points([])
    coords = [
        (float(pt.x), float(pt.y)) if isinstance(pt, Point) else (float(pt[0]), float(pt[1]))
        for pt in points
    ]
    return cast("Any", shapely).points(coords)


def count_covered_points(geom: Polygon | MultiPolygon, points_array: Any) -> int:
    """Count points covered by `geom` using vectorized Shapely 2.x GEOS predicates."""
    if len(points_array) == 0:
        return 0
    cast("Any", shapely).prepare(geom)
    mask = cast("Any", shapely).covers(geom, points_array)
    return int(mask.sum())


def build_quantized_isochrone_collection(
    raw_isochrones: RawClinicIsochrones,
    all_patient_points: Sequence[Point],
    *,
    simplify_tolerance: float,
    patient_points_array: Any | None = None,
) -> IsochroneFeatureCollection:
    """Quantize 10/20/30m isochrones to 4 decimals and measure reloaded JSON area & PIP."""
    pts_array = (
        patient_points_array
        if patient_points_array is not None
        else build_patient_points_array(all_patient_points)
    )
    # Step 1 (Tightening 1): Simplify & snap each band to 0.0001 deg FIRST.
    snapped_bands: dict[int, Polygon | MultiPolygon] = {}
    for minutes in ISOCHRONE_BANDS_MINUTES:
        clipped_geom = raw_isochrones.clipped_by_minutes[minutes]
        simplified = _simplify_geom(clipped_geom, simplify_tolerance)
        snapped_bands[minutes] = _clean_grid_polygons(simplified)

    # Step 2 (Tightening 1): Monotonic unions strictly on 0.0001 grid (no post-union simplify).
    nested_bands: dict[int, Polygon | MultiPolygon] = {}
    nested_bands[10] = snapped_bands[10]
    nested_bands[20] = _clean_grid_polygons(unary_union([nested_bands[10], snapped_bands[20]]))
    nested_bands[30] = _clean_grid_polygons(unary_union([nested_bands[20], snapped_bands[30]]))

    # Step 3: Serialize geometry -> reload JSON -> validate non-crossing & compute area + PIP.
    band_features: list[IsochroneBandFeature] = []
    for minutes in _CONTOUR_LITERALS:
        geom_dict = _geometry_to_geojson_dict(nested_bands[minutes])
        reloaded_dict = cast("dict[str, Any]", json.loads(json.dumps(geom_dict, allow_nan=False)))
        reloaded_geom = shape(reloaded_dict)
        if not reloaded_geom.is_valid or not isinstance(reloaded_geom, (Polygon, MultiPolygon)):
            raise CouplingIsochroneError(
                f"Serialized 4-decimal isochrone ({raw_isochrones.clinic_id}, {minutes}m) "
                "failed topological validity."
            )

        area_sq_km = round(geodesic_area_sq_km(reloaded_geom), 4)
        if area_sq_km <= 0.0:
            raise CouplingIsochroneError(
                f"Serialized 4-decimal isochrone ({raw_isochrones.clinic_id}, {minutes}m) "
                "has non-positive area."
            )
        patient_count = count_covered_points(reloaded_geom, pts_array)

        contract_geom: IsochroneGeometry
        if reloaded_dict["type"] == "Polygon":
            contract_geom = IsochronePolygonGeometry.model_validate(reloaded_dict)
        else:
            contract_geom = IsochroneMultiPolygonGeometry.model_validate(reloaded_dict)

        band_features.append(
            IsochroneBandFeature(
                geometry=contract_geom,
                properties=IsochroneBandProperties(
                    contour_minutes=minutes,
                    area_sq_km=area_sq_km,
                    patient_count=patient_count,
                ),
            )
        )

    return IsochroneFeatureCollection(
        features=(band_features[0], band_features[1], band_features[2]),
    )
