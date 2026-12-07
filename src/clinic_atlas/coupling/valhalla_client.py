"""Uncached pure-stdlib HTTP client for local OrbStack Valhalla routing endpoints."""

from __future__ import annotations

import contextlib
import http.client
import json
import threading
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Protocol, Self, cast

from clinic_atlas.contracts.constants import POINT_COORD_DECIMALS
from clinic_atlas.coupling.config import (
    ISOCHRONE_DENOISE,
    ISOCHRONE_GENERALIZE_METERS,
    CouplingRoutingError,
)
from clinic_atlas.spatial.config import ValhallaConfig, resolve_valhalla_config


def _as_dict(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return cast("dict[str, object]", value)
    return None


def _as_list(value: object) -> list[object] | None:
    if isinstance(value, list):
        return cast("list[object]", value)
    return None


class CouplingValhallaClient(Protocol):
    """Protocol abstracting Valhalla HTTP calls for offline hermetic unit tests."""

    def check_status(self) -> dict[str, object]:
        """Query GET /status and return parsed JSON object."""
        ...

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        """Query POST /locate (verbose auto costing) for a batch of locations."""
        ...

    def sources_to_targets(
        self,
        sources: Sequence[tuple[float, float]],
        targets: Sequence[tuple[float, float]],
    ) -> list[list[dict[str, object]]]:
        """Query POST /sources_to_targets (auto costing, miles) and return 2D cell grid."""
        ...

    def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        exclude_locations: Sequence[tuple[float, float]] = (),
    ) -> dict[str, object]:
        """Query POST /route (auto costing, miles) with optional exclude_locations."""
        ...

    def isochrone(
        self,
        origin: tuple[float, float],
        *,
        contours_minutes: Sequence[int] = (10, 20, 30),
        generalize: int = ISOCHRONE_GENERALIZE_METERS,
        denoise: float = ISOCHRONE_DENOISE,
    ) -> dict[str, object]:
        """Query POST /isochrone (auto costing, polygon contours) for a clinic origin."""
        ...


class HttpCouplingValhallaClient:
    """Thread-local HTTP/1.1 keep-alive client for local OrbStack Valhalla (127.0.0.1:18002)."""

    _RETRYABLE_CONN_ERRORS = (
        http.client.RemoteDisconnected,
        http.client.BadStatusLine,
        BrokenPipeError,
        ConnectionResetError,
    )

    def __init__(self, config: ValhallaConfig | None = None) -> None:
        self._config = config or resolve_valhalla_config()
        self._local = threading.local()
        self._conn_lock = threading.Lock()
        self._open_conns: list[http.client.HTTPConnection] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def config(self) -> ValhallaConfig:
        """Return resolved Valhalla host/port/timeout settings."""
        return self._config

    def _get_thread_conn(self) -> http.client.HTTPConnection:
        conn = cast(
            "http.client.HTTPConnection | None",
            getattr(self._local, "conn", None),
        )
        if conn is not None:
            return conn
        new_conn = http.client.HTTPConnection(
            self._config.host,
            self._config.port,
            timeout=self._config.timeout_seconds,
        )
        self._local.conn = new_conn
        with self._conn_lock:
            self._open_conns.append(new_conn)
        return new_conn

    def _drop_thread_conn(self) -> None:
        conn = cast(
            "http.client.HTTPConnection | None",
            getattr(self._local, "conn", None),
        )
        self._local.conn = None
        if conn is not None:
            with self._conn_lock:
                if conn in self._open_conns:
                    self._open_conns.remove(conn)
            with contextlib.suppress(OSError):
                conn.close()

    def close(self) -> None:
        """Close all tracked thread-local HTTP connections."""
        self._local.conn = None
        with self._conn_lock:
            conns = list(self._open_conns)
            self._open_conns.clear()
        for conn in conns:
            with contextlib.suppress(OSError):
                conn.close()

    def _request_json(
        self,
        method: str,
        path: str,
        body: Mapping[str, object] | None = None,
    ) -> object:
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Connection": "keep-alive",
        }
        payload: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")

        for attempt in range(2):
            conn = self._get_thread_conn()
            try:
                conn.request(method, path, body=payload, headers=headers)
                response = conn.getresponse()
                raw_bytes = response.read()
                if response.will_close:
                    self._drop_thread_conn()
                if response.status != 200:
                    text = raw_bytes.decode("utf-8", errors="replace").strip()
                    raise CouplingRoutingError(
                        f"Valhalla {method} {path} returned HTTP {response.status}: {text}"
                    )
                parsed: object = json.loads(raw_bytes.decode("utf-8"))
                return parsed
            except self._RETRYABLE_CONN_ERRORS:
                self._drop_thread_conn()
                if attempt == 1:
                    raise
        raise CouplingRoutingError(f"Valhalla {method} {path} failed after keep-alive reconnect.")

    def check_status(self) -> dict[str, object]:
        """Query GET /status and verify Valhalla returns a JSON object."""
        parsed = self._request_json("GET", "/status")
        status_dict = _as_dict(parsed)
        if status_dict is None:
            raise CouplingRoutingError("Valhalla /status returned non-object JSON payload.")
        return status_dict

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        """Query POST /locate (verbose auto costing) for a batch of locations."""
        if not locations:
            return []
        payload: dict[str, object] = {
            "locations": list(locations),
            "costing": "auto",
            "verbose": True,
        }
        parsed = self._request_json("POST", "/locate", payload)
        items = _as_list(parsed)
        if items is None or len(items) != len(locations):
            actual = len(items) if items is not None else type(parsed).__name__
            raise CouplingRoutingError(
                f"Valhalla /locate expected {len(locations)} items, got {actual}."
            )
        results: list[dict[str, object]] = []
        for idx, item in enumerate(items):
            item_dict = _as_dict(item)
            if item_dict is None:
                raise CouplingRoutingError(f"Valhalla /locate item[{idx}] is not a JSON object.")
            results.append(item_dict)
        return results

    def sources_to_targets(
        self,
        sources: Sequence[tuple[float, float]],
        targets: Sequence[tuple[float, float]],
    ) -> list[list[dict[str, object]]]:
        """Query POST /sources_to_targets (auto costing, miles) and return 2D matrix."""
        if not sources or not targets:
            raise CouplingRoutingError("sources_to_targets requires non-empty sources and targets.")
        payload: dict[str, object] = {
            "sources": [
                {
                    "lat": round(lat, POINT_COORD_DECIMALS),
                    "lon": round(lon, POINT_COORD_DECIMALS),
                }
                for lat, lon in sources
            ],
            "targets": [
                {
                    "lat": round(lat, POINT_COORD_DECIMALS),
                    "lon": round(lon, POINT_COORD_DECIMALS),
                }
                for lat, lon in targets
            ],
            "costing": "auto",
            "units": "miles",
        }
        parsed = self._request_json("POST", "/sources_to_targets", payload)
        parsed_dict = _as_dict(parsed)
        if parsed_dict is None:
            raise CouplingRoutingError("Valhalla /sources_to_targets returned non-object payload.")
        matrix_raw = _as_list(parsed_dict.get("sources_to_targets"))
        if matrix_raw is None or len(matrix_raw) != len(sources):
            raise CouplingRoutingError(
                f"Valhalla /sources_to_targets expected {len(sources)} rows."
            )
        rows: list[list[dict[str, object]]] = []
        for r_idx, row_raw in enumerate(matrix_raw):
            row_list = _as_list(row_raw)
            if row_list is None or len(row_list) != len(targets):
                raise CouplingRoutingError(
                    f"Valhalla /sources_to_targets row[{r_idx}] expected {len(targets)} cols."
                )
            row_cells: list[dict[str, object]] = []
            for c_idx, cell_raw in enumerate(row_list):
                cell_dict = _as_dict(cell_raw)
                if cell_dict is None:
                    raise CouplingRoutingError(
                        f"Valhalla /sources_to_targets cell[{r_idx}][{c_idx}] is not an object."
                    )
                row_cells.append(cell_dict)
            rows.append(row_cells)
        return rows

    def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        exclude_locations: Sequence[tuple[float, float]] = (),
    ) -> dict[str, object]:
        """Query POST /route (auto costing, miles) with optional exclude_locations."""
        payload: dict[str, object] = {
            "locations": [
                {
                    "lat": round(origin[0], POINT_COORD_DECIMALS),
                    "lon": round(origin[1], POINT_COORD_DECIMALS),
                },
                {
                    "lat": round(destination[0], POINT_COORD_DECIMALS),
                    "lon": round(destination[1], POINT_COORD_DECIMALS),
                },
            ],
            "costing": "auto",
            "units": "miles",
        }
        if exclude_locations:
            payload["exclude_locations"] = [
                {
                    "lat": round(lat, POINT_COORD_DECIMALS),
                    "lon": round(lon, POINT_COORD_DECIMALS),
                }
                for lat, lon in exclude_locations
            ]
        parsed = self._request_json("POST", "/route", payload)
        route_dict = _as_dict(parsed)
        if route_dict is None:
            raise CouplingRoutingError("Valhalla /route returned non-object payload.")
        return route_dict

    def isochrone(
        self,
        origin: tuple[float, float],
        *,
        contours_minutes: Sequence[int] = (10, 20, 30),
        generalize: int = ISOCHRONE_GENERALIZE_METERS,
        denoise: float = ISOCHRONE_DENOISE,
    ) -> dict[str, object]:
        """Query POST /isochrone (auto costing, polygon contours) for a clinic origin."""
        payload: dict[str, object] = {
            "locations": [
                {
                    "lat": round(origin[0], POINT_COORD_DECIMALS),
                    "lon": round(origin[1], POINT_COORD_DECIMALS),
                }
            ],
            "costing": "auto",
            "contours": [{"time": int(m)} for m in contours_minutes],
            "polygons": True,
            "denoise": float(denoise),
            "generalize": int(generalize),
        }
        parsed = self._request_json("POST", "/isochrone", payload)
        iso_dict = _as_dict(parsed)
        if iso_dict is None:
            raise CouplingRoutingError("Valhalla /isochrone returned non-object payload.")
        return iso_dict
