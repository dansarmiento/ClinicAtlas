"""Contract C6b: Per-clinic top-15 encoded polyline route shard (< 25 KB uncompressed)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, model_validator

from clinic_atlas.contracts.c5_clinic_dashboard_shard import ClinicDashboardShard
from clinic_atlas.contracts.common import (
    NonEmptyStr,
    StrictContractModel,
    assert_byte_ceiling,
)
from clinic_atlas.contracts.constants import (
    MAX_C6B_SHARD_BYTES,
    MINI_COHORT_NEAREST_PEERS_COUNT,
    POLYLINE_PRECISION,
    PROD_NEAREST_PEERS_COUNT,
)
from clinic_atlas.contracts.geo import assert_mainland_la_point, decode_polyline


def _require_polyline_precision_five(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value != POLYLINE_PRECISION:
        raise ValueError(f"polyline_precision must strictly equal {POLYLINE_PRECISION}.")
    return value


PolylinePrecisionFive = Annotated[Literal[5], BeforeValidator(_require_polyline_precision_five)]


class ClinicRouteShard(StrictContractModel):
    """Contract C6b: Precision-5 encoded road polylines for top-K nearest peers."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: Literal["prod", "mini"]
    origin_clinic_id: NonEmptyStr
    polyline_precision: PolylinePrecisionFive = POLYLINE_PRECISION
    peer_polylines: dict[NonEmptyStr, NonEmptyStr]

    @model_validator(mode="after")
    def _validate_routes(self) -> ClinicRouteShard:
        expected_peers = (
            PROD_NEAREST_PEERS_COUNT
            if self.cohort_mode == "prod"
            else MINI_COHORT_NEAREST_PEERS_COUNT
        )
        if len(self.peer_polylines) != expected_peers:
            raise ValueError(
                f"Expected {expected_peers} peer_polylines for cohort_mode='{self.cohort_mode}', "
                f"got {len(self.peer_polylines)}."
            )
        if self.origin_clinic_id in self.peer_polylines:
            raise ValueError("peer_polylines must not include origin_clinic_id.")

        keys = list(self.peer_polylines.keys())
        if keys != sorted(keys):
            raise ValueError("peer_polylines keys must be canonically sorted ascending.")

        for peer_id, encoded in self.peer_polylines.items():
            points = decode_polyline(encoded, precision=self.polyline_precision)
            for lat, lon in points:
                try:
                    assert_mainland_la_point(lat, lon)
                except ValueError as exc:
                    raise ValueError(
                        f"Route polyline for peer '{peer_id}' left Mainland LA: {exc}"
                    ) from exc
        return self


def validate_route_shard_against_dashboard(
    shard: ClinicRouteShard,
    dashboard: ClinicDashboardShard,
) -> None:
    """Enforce exact 1-to-1 peer key coverage between C6b and C5.nearest_15_peers."""
    if shard.cohort_mode != dashboard.cohort_mode:
        raise ValueError(
            f"Cohort mode mismatch: C6b='{shard.cohort_mode}' vs C5='{dashboard.cohort_mode}'."
        )
    if shard.origin_clinic_id != dashboard.clinic_metadata.clinic_id:
        raise ValueError(
            f"Origin clinic mismatch: C6b='{shard.origin_clinic_id}' vs "
            f"C5='{dashboard.clinic_metadata.clinic_id}'."
        )
    c6b_peers = set(shard.peer_polylines.keys())
    c5_peers = {peer.peer_clinic_id for peer in dashboard.nearest_15_peers}
    if c6b_peers != c5_peers:
        missing = sorted(c5_peers - c6b_peers)
        extra = sorted(c6b_peers - c5_peers)
        raise ValueError(
            f"C6b peer_polylines keys diverge from C5.nearest_15_peers "
            f"(missing={missing}, extra={extra})."
        )


def assert_c6b_byte_ceiling(payload: BaseModel | bytes, clinic_id: str = "clinic") -> int:
    """Assert C6b uncompressed serialized route shard is strictly below 25,000 bytes."""
    return assert_byte_ceiling(payload, MAX_C6B_SHARD_BYTES, f"C6b route shard ({clinic_id})")
