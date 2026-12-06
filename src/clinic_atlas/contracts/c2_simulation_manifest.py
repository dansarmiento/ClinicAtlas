"""Contract C2: Deterministic Synthea simulation manifest (utilization-only)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Annotated, Literal

from pydantic import BeforeValidator, model_validator

from clinic_atlas.contracts.common import (
    NonEmptyStr,
    NonNegativeInt,
    PositiveInt,
    Sha256Hex,
    StrictContractModel,
    StrictIsoDate,
)
from clinic_atlas.contracts.constants import (
    FORBIDDEN_BILLING_FIELD_TOKENS,
    FORBIDDEN_BILLING_TABLES,
    REFERENCE_CUTOFF_DATE,
    REQUIRED_THREAD_POOL_SIZE,
    RUN_SEED_MASTER,
)


def _require_thread_pool_one(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value != REQUIRED_THREAD_POOL_SIZE:
        raise ValueError(
            f"thread_pool_size must strictly equal integer {REQUIRED_THREAD_POOL_SIZE}."
        )
    return value


ThreadPoolOne = Annotated[Literal[1], BeforeValidator(_require_thread_pool_one)]


class CityBatchSpec(StrictContractModel):
    """Deterministic per-municipality Synthea batch seed specification."""

    synthea_city: NonEmptyStr
    population_size: PositiveInt
    seed_s: NonNegativeInt
    clinician_seed_cs: NonNegativeInt


def canonical_sort_city_batches(batches: Sequence[CityBatchSpec]) -> tuple[CityBatchSpec, ...]:
    """Return city batch specs canonically sorted ascending by synthea_city."""
    return tuple(sorted(batches, key=lambda item: item.synthea_city))


def _assert_not_billing_table(table_name: str) -> None:
    normalized = table_name.strip().lower().removesuffix(".csv")
    if normalized in FORBIDDEN_BILLING_TABLES:
        raise ValueError(f"Billing/RCM table '{table_name}' is permanently excluded from C2.")
    for token in FORBIDDEN_BILLING_FIELD_TOKENS:
        if token in normalized:
            raise ValueError(f"Table '{table_name}' contains excluded billing/RCM token '{token}'.")


class SimulationManifest(StrictContractModel):
    """Contract C2: Deterministic Synthea run & output table verification manifest."""

    schema_version: Literal["1.0"] = "1.0"
    run_seed_master: NonNegativeInt
    synthea_version: NonEmptyStr
    reference_cutoff_date: StrictIsoDate
    thread_pool_size: ThreadPoolOne
    city_batch_specs: tuple[CityBatchSpec, ...]
    input_clinic_registry_sha256: Sha256Hex
    table_row_counts: dict[NonEmptyStr, NonNegativeInt]
    output_table_hashes: dict[NonEmptyStr, Sha256Hex]

    @model_validator(mode="after")
    def _validate_manifest(self) -> SimulationManifest:
        if self.run_seed_master != RUN_SEED_MASTER:
            raise ValueError(
                f"run_seed_master must equal {RUN_SEED_MASTER}, got {self.run_seed_master}."
            )
        expected_cutoff = date.fromisoformat(REFERENCE_CUTOFF_DATE)
        if self.reference_cutoff_date != expected_cutoff:
            raise ValueError(
                f"reference_cutoff_date must equal '{REFERENCE_CUTOFF_DATE}', "
                f"got '{self.reference_cutoff_date.isoformat()}'."
            )
        if not self.city_batch_specs:
            raise ValueError("city_batch_specs must not be empty.")
        cities = [batch.synthea_city for batch in self.city_batch_specs]
        if len(set(cities)) != len(cities):
            raise ValueError("Duplicate synthea_city in city_batch_specs.")
        if cities != sorted(cities):
            raise ValueError("city_batch_specs must be canonically sorted by synthea_city.")

        if not self.table_row_counts:
            raise ValueError("table_row_counts must not be empty.")
        count_keys = list(self.table_row_counts.keys())
        hash_keys = list(self.output_table_hashes.keys())
        if count_keys != sorted(count_keys):
            raise ValueError("table_row_counts keys must be canonically sorted.")
        if hash_keys != sorted(hash_keys):
            raise ValueError("output_table_hashes keys must be canonically sorted.")
        if count_keys != hash_keys:
            raise ValueError(
                "table_row_counts and output_table_hashes must have identical key sets."
            )
        for table_name in count_keys:
            _assert_not_billing_table(table_name)
        return self
