"""Pure-stdlib local Valhalla /locate client and deterministic auto-edge selector."""

from __future__ import annotations

import http.client
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, cast

from clinic_atlas.contracts.constants import (
    MAX_SNAP_OFFSET_METERS,
    POINT_COORD_DECIMALS,
)
from clinic_atlas.contracts.geo import haversine_meters
from clinic_atlas.spatial.config import ValhallaConfig, resolve_valhalla_config

_NON_AUTO_USES: frozenset[str] = frozenset(
    {
        "bridleway",
        "cycleway",
        "ferry",
        "footway",
        "other",
        "path",
        "pedestrian",
        "rail",
        "rail_ferry",
        "sidewalk",
        "steps",
    }
)


@dataclass(frozen=True, slots=True)
class SnapResult:
    """Deterministic Valhalla /locate snap outcome for a candidate clinic coordinate."""

    snapped_lat: float
    snapped_lon: float
    snap_offset_meters: float
    drivable: bool
    rejection_reason: str | None = None


class ValhallaLocator(Protocol):
    """Protocol abstracting Valhalla /locate snapping for offline unit tests."""

    def locate(self, lat: float, lon: float) -> SnapResult:
        """Snap a WGS84 (lat, lon) coordinate to the nearest drivable automobile edge."""
        ...


def _as_dict(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return cast("dict[str, object]", value)
    return None


def _as_list(value: object) -> list[object] | None:
    if isinstance(value, list):
        return cast("list[object]", value)
    return None


def _is_drivable_auto_edge(edge_obj: Mapping[str, object]) -> bool:
    nested = _as_dict(edge_obj.get("edge"))
    meta: Mapping[str, object] = nested if nested is not None else edge_obj

    access_raw = _as_dict(meta.get("access"))
    if access_raw is not None and "car" in access_raw and not bool(access_raw.get("car")):
        return False

    use_raw = meta.get("use")
    if isinstance(use_raw, str) and use_raw.strip().lower() in _NON_AUTO_USES:
        return False

    classification = _as_dict(meta.get("classification"))
    if classification is not None:
        cls_use = classification.get("use")
        if isinstance(cls_use, str) and cls_use.strip().lower() in _NON_AUTO_USES:
            return False

    return True


def _extract_finite_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    parsed = float(value)
    return parsed if math.isfinite(parsed) else None


def select_best_drivable_auto_edge(
    raw_lat: float,
    raw_lon: float,
    locate_response: object,
) -> SnapResult:
    """Deterministically select the nearest drivable automobile edge from Valhalla /locate JSON."""
    locations = _as_list(locate_response)
    if locations is None or not locations:
        return SnapResult(
            snapped_lat=round(raw_lat, POINT_COORD_DECIMALS),
            snapped_lon=round(raw_lon, POINT_COORD_DECIMALS),
            snap_offset_meters=0.0,
            drivable=False,
            rejection_reason="empty_locate_response",
        )

    first_location = _as_dict(locations[0])
    if first_location is None:
        return SnapResult(
            snapped_lat=round(raw_lat, POINT_COORD_DECIMALS),
            snapped_lon=round(raw_lon, POINT_COORD_DECIMALS),
            snap_offset_meters=0.0,
            drivable=False,
            rejection_reason="invalid_locate_payload",
        )

    edges_raw = _as_list(first_location.get("edges"))
    if edges_raw is None or not edges_raw:
        return SnapResult(
            snapped_lat=round(raw_lat, POINT_COORD_DECIMALS),
            snapped_lon=round(raw_lon, POINT_COORD_DECIMALS),
            snap_offset_meters=0.0,
            drivable=False,
            rejection_reason="no_drivable_auto_edge",
        )

    rounded_raw_lat = round(raw_lat, POINT_COORD_DECIMALS)
    rounded_raw_lon = round(raw_lon, POINT_COORD_DECIMALS)

    candidates: list[tuple[float, float, float]] = []
    for raw_edge in edges_raw:
        edge_item = _as_dict(raw_edge)
        if edge_item is None:
            continue
        if not _is_drivable_auto_edge(edge_item):
            continue
        corr_lat = _extract_finite_float(edge_item.get("correlated_lat"))
        corr_lon = _extract_finite_float(edge_item.get("correlated_lon"))
        if corr_lat is None or corr_lon is None:
            continue
        snapped_lat = round(corr_lat, POINT_COORD_DECIMALS)
        snapped_lon = round(corr_lon, POINT_COORD_DECIMALS)
        offset_m = round(
            haversine_meters(rounded_raw_lat, rounded_raw_lon, snapped_lat, snapped_lon),
            2,
        )
        candidates.append((offset_m, snapped_lat, snapped_lon))

    if not candidates:
        return SnapResult(
            snapped_lat=rounded_raw_lat,
            snapped_lon=rounded_raw_lon,
            snap_offset_meters=0.0,
            drivable=False,
            rejection_reason="no_drivable_auto_edge",
        )

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    best_offset, best_lat, best_lon = candidates[0]
    if best_offset > MAX_SNAP_OFFSET_METERS:
        return SnapResult(
            snapped_lat=best_lat,
            snapped_lon=best_lon,
            snap_offset_meters=best_offset,
            drivable=True,
            rejection_reason="snap_offset_exceeds_limit",
        )
    return SnapResult(
        snapped_lat=best_lat,
        snapped_lon=best_lon,
        snap_offset_meters=best_offset,
        drivable=True,
        rejection_reason=None,
    )


class HttpValhallaClient:
    """Uncached pure-stdlib HTTP client for local OrbStack Valhalla /status and /locate."""

    def __init__(self, config: ValhallaConfig | None = None) -> None:
        self._config = config or resolve_valhalla_config()

    @property
    def config(self) -> ValhallaConfig:
        """Return resolved Valhalla host/port/timeout settings."""
        return self._config

    def _request_json(
        self,
        method: str,
        path: str,
        body: Mapping[str, object] | None = None,
    ) -> object:
        conn = http.client.HTTPConnection(
            self._config.host,
            self._config.port,
            timeout=self._config.timeout_seconds,
        )
        try:
            headers: dict[str, str] = {"Accept": "application/json"}
            payload: bytes | None = None
            if body is not None:
                headers["Content-Type"] = "application/json"
                payload = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
            conn.request(method, path, body=payload, headers=headers)
            response = conn.getresponse()
            raw_bytes = response.read()
            if response.status != 200:
                text = raw_bytes.decode("utf-8", errors="replace").strip()
                raise RuntimeError(
                    f"Valhalla {method} {path} returned HTTP {response.status}: {text}"
                )
            parsed: object = json.loads(raw_bytes.decode("utf-8"))
            return parsed
        finally:
            conn.close()

    def check_status(self) -> dict[str, object]:
        """Query GET /status and verify Valhalla returns a JSON status object."""
        parsed = self._request_json("GET", "/status")
        status_dict = _as_dict(parsed)
        if status_dict is None:
            raise RuntimeError("Valhalla /status returned non-object JSON payload.")
        return status_dict

    def locate(self, lat: float, lon: float) -> SnapResult:
        """Query POST /locate (verbose auto costing) and snap to the nearest drivable edge."""
        payload: dict[str, object] = {
            "locations": [
                {
                    "lat": round(lat, POINT_COORD_DECIMALS),
                    "lon": round(lon, POINT_COORD_DECIMALS),
                }
            ],
            "costing": "auto",
            "verbose": True,
        }
        parsed = self._request_json("POST", "/locate", payload)
        return select_best_drivable_auto_edge(lat, lon, parsed)
