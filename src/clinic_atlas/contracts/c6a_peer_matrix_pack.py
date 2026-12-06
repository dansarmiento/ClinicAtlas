"""Contract C6a: Dense N x N flat row-major peer matrix pack (< 4 MB uncompressed)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, model_validator

from clinic_atlas.contracts.c1_clinic_registry import ClinicRegistry
from clinic_atlas.contracts.common import (
    NonEmptyStr,
    NonNegativeInt,
    StrictContractModel,
    assert_byte_ceiling,
)
from clinic_atlas.contracts.constants import (
    MAX_C6A_BYTES,
    MAX_IMPLIED_SPEED_MPH,
    MIN_IMPLIED_SPEED_MPH,
    MIN_ROAD_TO_HAVERSINE_RATIO,
    MINI_COHORT_CLINIC_COUNT,
    PROD_CLINIC_COUNT,
    SPEED_CHECK_MIN_TENTHS_MILE,
)
from clinic_atlas.contracts.geo import haversine_miles


class PeerMatrixPack(StrictContractModel):
    """Contract C6a: Full dense N x N peer matrix encoded as flat row-major 1D arrays."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: Literal["prod", "mini"]
    clinic_id_index_order: tuple[NonEmptyStr, ...]
    duration_seconds_matrix: tuple[NonNegativeInt, ...]
    distance_tenths_mile_matrix: tuple[NonNegativeInt, ...]

    @model_validator(mode="after")
    def _validate_matrix(self) -> PeerMatrixPack:
        expected_n = PROD_CLINIC_COUNT if self.cohort_mode == "prod" else MINI_COHORT_CLINIC_COUNT
        n = len(self.clinic_id_index_order)
        if n != expected_n:
            raise ValueError(
                f"Expected {expected_n} clinics in clinic_id_index_order for "
                f"cohort_mode='{self.cohort_mode}', got {n}."
            )
        ids = list(self.clinic_id_index_order)
        if len(set(ids)) != n:
            raise ValueError("Duplicate clinic_id in clinic_id_index_order.")
        if ids != sorted(ids):
            raise ValueError("clinic_id_index_order must be canonically sorted ascending.")

        expected_len = n * n
        if len(self.duration_seconds_matrix) != expected_len:
            raise ValueError(
                f"duration_seconds_matrix length must equal N*N ({expected_len}), "
                f"got {len(self.duration_seconds_matrix)}."
            )
        if len(self.distance_tenths_mile_matrix) != expected_len:
            raise ValueError(
                f"distance_tenths_mile_matrix length must equal N*N ({expected_len}), "
                f"got {len(self.distance_tenths_mile_matrix)}."
            )

        durations = self.duration_seconds_matrix
        distances = self.distance_tenths_mile_matrix
        for i in range(n):
            row_offset = i * n
            for j in range(n):
                idx = row_offset + j
                sec = durations[idx]
                tenths = distances[idx]
                if i == j:
                    if sec != 0 or tenths != 0:
                        raise ValueError(
                            f"Diagonal cell ({i}, {j}) must be 0/0, got {sec}s / {tenths} tenths."
                        )
                    continue

                if sec <= 0:
                    raise ValueError(
                        f"Off-diagonal duration ({i}, {j}) must be > 0 seconds, got {sec}."
                    )
                if tenths <= 0:
                    raise ValueError(
                        f"Off-diagonal distance ({i}, {j}) must be > 0 tenths of a mile, "
                        f"got {tenths}."
                    )
                if tenths >= SPEED_CHECK_MIN_TENTHS_MILE:
                    miles = tenths / 10.0
                    hours = sec / 3600.0
                    mph = miles / hours
                    if not (MIN_IMPLIED_SPEED_MPH < mph < MAX_IMPLIED_SPEED_MPH):
                        raise ValueError(
                            f"Off-diagonal pair ({i}, {j}) implied speed {mph:.2f} mph "
                            f"violates strict ({MIN_IMPLIED_SPEED_MPH}, {MAX_IMPLIED_SPEED_MPH}) "
                            "mph band."
                        )
        return self


def validate_peer_matrix_against_registry(
    matrix: PeerMatrixPack,
    registry: ClinicRegistry,
) -> None:
    """Validate C6a index parity and >= 0.98 * Haversine lower bound against C1."""
    if matrix.cohort_mode != registry.cohort_mode:
        raise ValueError(
            f"Cohort mode mismatch: matrix='{matrix.cohort_mode}' vs "
            f"registry='{registry.cohort_mode}'."
        )
    registry_ids = tuple(clinic.clinic_id for clinic in registry.clinics)
    if matrix.clinic_id_index_order != registry_ids:
        raise ValueError("C6a clinic_id_index_order does not match C1 ClinicRegistry order.")

    n = len(registry.clinics)
    coords = [(clinic.snapped_lat, clinic.snapped_lon) for clinic in registry.clinics]
    distances = matrix.distance_tenths_mile_matrix
    for i in range(n):
        lat_i, lon_i = coords[i]
        row_offset = i * n
        for j in range(n):
            if i == j:
                continue
            lat_j, lon_j = coords[j]
            hav_miles = haversine_miles(lat_i, lon_i, lat_j, lon_j)
            road_miles = distances[row_offset + j] / 10.0
            if road_miles < MIN_ROAD_TO_HAVERSINE_RATIO * hav_miles:
                raise ValueError(
                    f"Pair ({registry_ids[i]}, {registry_ids[j]}) road distance "
                    f"{road_miles:.3f} mi < {MIN_ROAD_TO_HAVERSINE_RATIO} * Haversine "
                    f"({hav_miles:.3f} mi)."
                )


def assert_c6a_byte_ceiling(payload: BaseModel | bytes) -> int:
    """Assert C6a uncompressed serialized JSON payload is strictly below 4,000,000 bytes."""
    return assert_byte_ceiling(payload, MAX_C6A_BYTES, "C6a PeerMatrixPack")
