"""TIGER/Line Mainland Los Angeles County polygon stripping and Shapely PIP."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from shapely.geometry import MultiPolygon, Point, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.prepared import PreparedGeometry, prep
from shapely.validation import make_valid

from clinic_atlas.contracts.constants import POINT_COORD_DECIMALS
from clinic_atlas.contracts.geo import (
    SAN_CLEMENTE_EXCLUSION_RING,
    SANTA_CATALINA_EXCLUSION_RING,
)

_ISLAND_TEST_POINTS: tuple[tuple[str, float, float], ...] = (
    ("Avalon (Santa Catalina Island)", 33.3428, -118.3282),
    ("Two Harbors (Santa Catalina Island)", 33.4436, -118.4979),
    ("San Clemente Island", 32.9000, -118.5000),
)
_CATALINA_POLY = Polygon(SANTA_CATALINA_EXCLUSION_RING)
_SAN_CLEMENTE_POLY = Polygon(SAN_CLEMENTE_EXCLUSION_RING)
_MIN_MAINLAND_CENTROID_LAT: float = 33.65


def _round_coord_pair(coord: Sequence[float]) -> list[float]:
    return [
        round(float(coord[0]), POINT_COORD_DECIMALS),
        round(float(coord[1]), POINT_COORD_DECIMALS),
    ]


def _polygon_to_geojson_coords(polygon: Polygon) -> list[list[list[float]]]:
    exterior = [_round_coord_pair(pt) for pt in polygon.exterior.coords]
    rings: list[list[list[float]]] = [exterior]
    for interior in polygon.interiors:
        rings.append([_round_coord_pair(pt) for pt in interior.coords])
    return rings


def _geometry_to_geojson(geom: Polygon | MultiPolygon) -> dict[str, object]:
    if isinstance(geom, Polygon):
        return {
            "type": "Polygon",
            "coordinates": _polygon_to_geojson_coords(geom),
        }
    return {
        "type": "MultiPolygon",
        "coordinates": [_polygon_to_geojson_coords(part) for part in geom.geoms],
    }


def _extract_polygons(geom: BaseGeometry) -> list[Polygon]:
    valid = geom if geom.is_valid else make_valid(geom)
    if isinstance(valid, Polygon):
        return [] if valid.is_empty else [valid]
    if isinstance(valid, MultiPolygon):
        return [part for part in valid.geoms if not part.is_empty]
    geoms_attr = getattr(valid, "geoms", None)
    if geoms_attr is not None:
        collected: list[Polygon] = []
        for sub in geoms_attr:
            if isinstance(sub, Polygon) and not sub.is_empty:
                collected.append(sub)
            elif isinstance(sub, MultiPolygon):
                collected.extend(part for part in sub.geoms if not part.is_empty)
        return collected
    return []


def _is_channel_island_polygon(part: Polygon) -> bool:
    if part.intersects(_CATALINA_POLY) or part.intersects(_SAN_CLEMENTE_POLY):
        return True
    centroid = part.centroid
    return float(centroid.y) < _MIN_MAINLAND_CENTROID_LAT


def _is_la_county_feature(props: Mapping[str, object] | None) -> bool:
    if not props:
        return True
    geoid = str(props.get("GEOID") or props.get("GEOID20") or "").strip()
    countyfp = str(props.get("COUNTYFP") or props.get("COUNTYFP20") or "").strip()
    statefp = str(props.get("STATEFP") or props.get("STATEFP20") or "").strip()
    if geoid:
        return geoid == "06037"
    if countyfp:
        return countyfp == "037" and (not statefp or statefp == "06")
    return True


def _as_dict(value: object) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return cast("dict[str, Any]", value)
    return None


def _as_list(value: object) -> list[object] | None:
    if isinstance(value, list):
        return cast("list[object]", value)
    return None


def _extract_candidate_geometries(geojson_obj: Mapping[str, object]) -> list[BaseGeometry]:
    geo_type = geojson_obj.get("type")
    if geo_type == "FeatureCollection":
        features = _as_list(geojson_obj.get("features"))
        if features is None:
            raise ValueError("GeoJSON FeatureCollection 'features' must be a list.")
        geometries: list[BaseGeometry] = []
        for item in features:
            item_dict = _as_dict(item)
            if item_dict is None:
                continue
            props = _as_dict(item_dict.get("properties"))
            if not _is_la_county_feature(props):
                continue
            geom_raw = _as_dict(item_dict.get("geometry"))
            if geom_raw is not None:
                geometries.append(shape(geom_raw))
        return geometries
    if geo_type == "Feature":
        props = _as_dict(geojson_obj.get("properties"))
        if not _is_la_county_feature(props):
            raise ValueError("GeoJSON Feature does not match Los Angeles County (06037).")
        geom_raw = _as_dict(geojson_obj.get("geometry"))
        if geom_raw is None:
            raise ValueError("GeoJSON Feature missing 'geometry' object.")
        return [shape(geom_raw)]
    if geo_type in {"Polygon", "MultiPolygon"}:
        return [shape(cast("dict[str, Any]", dict(geojson_obj)))]
    raise ValueError(f"Unsupported GeoJSON root type: {geo_type!r}.")


@dataclass(frozen=True, slots=True)
class MainlandLaPolygon:
    """Prepared Shapely boundary for Mainland Los Angeles County (Channel Islands excluded)."""

    geometry: Polygon | MultiPolygon
    _prepared: PreparedGeometry[Polygon | MultiPolygon] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self.geometry.is_empty:
            raise ValueError("MainlandLaPolygon geometry must not be empty.")
        if not self.geometry.is_valid:
            raise ValueError("MainlandLaPolygon geometry must be topologically valid.")
        prepared = prep(self.geometry)
        object.__setattr__(self, "_prepared", prepared)
        for label, lat, lon in _ISLAND_TEST_POINTS:
            if prepared.covers(Point(lon, lat)):
                raise ValueError(f"MainlandLaPolygon illegally contains {label} ({lat}, {lon}).")

    def contains_point(self, lat: float, lon: float) -> bool:
        """Return True iff (lat, lon) lies inside or on the Mainland LA polygon boundary."""
        return bool(self._prepared.covers(Point(lon, lat)))

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """Return (min_lon, min_lat, max_lon, max_lat) bounding box."""
        minx, miny, maxx, maxy = self.geometry.bounds
        return (float(minx), float(miny), float(maxx), float(maxy))

    def to_geojson_dict(self) -> dict[str, object]:
        """Serialize Mainland LA boundary into a canonical GeoJSON FeatureCollection."""
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "geoid": "06037",
                        "islands_excluded": [
                            "San Clemente Island",
                            "Santa Catalina Island",
                        ],
                        "name": "Los Angeles County Mainland",
                    },
                    "geometry": _geometry_to_geojson(self.geometry),
                }
            ],
        }


def strip_channel_islands(geojson_obj: Mapping[str, object]) -> MainlandLaPolygon:
    """Strip Santa Catalina and San Clemente Islands from LA County TIGER/Line GeoJSON."""
    raw_geoms = _extract_candidate_geometries(geojson_obj)
    if not raw_geoms:
        raise ValueError("No Los Angeles County (06037) geometries found in GeoJSON input.")

    mainland_parts: list[Polygon] = []
    for geom in raw_geoms:
        for part in _extract_polygons(geom):
            if _is_channel_island_polygon(part):
                continue
            mainland_parts.append(part)

    if not mainland_parts:
        raise ValueError(
            "No Mainland Los Angeles polygons remained after stripping Channel Islands."
        )

    merged = unary_union(mainland_parts)
    if not merged.is_valid:
        merged = make_valid(merged)
    merged_polys = _extract_polygons(merged)
    if not merged_polys:
        raise ValueError("Merged Mainland Los Angeles geometry produced zero polygons.")
    final_geom: Polygon | MultiPolygon = (
        merged_polys[0] if len(merged_polys) == 1 else MultiPolygon(merged_polys)
    )
    return MainlandLaPolygon(geometry=final_geom)


def load_mainland_la_polygon(geojson_path: Path) -> MainlandLaPolygon:
    """Load and verify a stripped Mainland LA County GeoJSON boundary file."""
    if not geojson_path.is_file():
        raise FileNotFoundError(f"Mainland LA GeoJSON file not found: {geojson_path}")
    raw_obj: object = json.loads(geojson_path.read_text(encoding="utf-8"))
    if not isinstance(raw_obj, dict):
        raise ValueError(f"Expected JSON object in {geojson_path}.")
    return strip_channel_islands(cast("dict[str, object]", raw_obj))


def write_stripped_tiger_geojson(polygon: MainlandLaPolygon, output_path: Path) -> str:
    """Write deterministic compact GeoJSON for Mainland LA and return SHA-256 hex digest."""
    payload = polygon.to_geojson_dict()
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(encoded)
    return hashlib.sha256(encoded).hexdigest()
