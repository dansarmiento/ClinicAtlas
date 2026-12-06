"""Immutable Layer 0 constants, determinism pins, precision rules, and byte ceilings."""

from __future__ import annotations

from typing import Final, Literal

# Determinism pins (DOC-02 / ADR-0001)
REFERENCE_CUTOFF_DATE: str = "2026-01-01"
RUN_SEED_MASTER: int = 20260500
REQUIRED_THREAD_POOL_SIZE: Final[Literal[1]] = 1
PINNED_PYTHON_VERSION: str = "3.12.16"
PINNED_UV_MIN_VERSION: str = ">=0.13.10"

# Cohort cardinalities
PROD_CLINIC_COUNT: int = 500
MINI_COHORT_CLINIC_COUNT: int = 15
ALLOWED_COHORT_SIZES: frozenset[int] = frozenset({MINI_COHORT_CLINIC_COUNT, PROD_CLINIC_COUNT})
PROD_NEAREST_PEERS_COUNT: int = 15
MINI_COHORT_NEAREST_PEERS_COUNT: int = 14

# Precision split
POINT_COORD_DECIMALS: int = 6
ISOCHRONE_COORD_DECIMALS: int = 4
POLYLINE_PRECISION: Final[Literal[5]] = 5

# Spatial & routing validation thresholds
MAX_SNAP_OFFSET_METERS: float = 150.0
SNAP_OFFSET_HAVERSINE_TOLERANCE_METERS: float = 5.0
MIN_CLINIC_SEPARATION_METERS: float = 400.0
MIN_ROAD_TO_HAVERSINE_RATIO: float = 0.98
SPEED_CHECK_MIN_TENTHS_MILE: int = 5
MIN_IMPLIED_SPEED_MPH: float = 5.0
MAX_IMPLIED_SPEED_MPH: float = 75.0
ISOCHRONE_BANDS_MINUTES: tuple[int, int, int] = (10, 20, 30)
CLINICAL_WINDOW_MONTHS: Final[Literal[24]] = 24

# Hard static byte ceilings (SI decimal bytes)
MAX_PMTILES_BYTES: int = 90_000_000
MAX_C4_BYTES: int = 500_000
MAX_C5_SHARD_BYTES: int = 40_000
MAX_C6A_BYTES: int = 4_000_000
MAX_C6B_SHARD_BYTES: int = 25_000
MAX_STATIC_RELEASE_BYTES: int = 250_000_000

# Permanent US healthcare billing / RCM exclusion lists
FORBIDDEN_BILLING_TABLES: frozenset[str] = frozenset(
    {
        "claims",
        "claims_transactions",
        "payers",
        "payer_transitions",
    }
)
FORBIDDEN_BILLING_FIELD_TOKENS: frozenset[str] = frozenset(
    {
        "claim",
        "payer",
        "copay",
        "coinsurance",
        "deductible",
        "reimbursement",
        "billed_amount",
        "allowed_amount",
        "rcm",
    }
)

# Off-repo scratch contract
SCRATCH_DIR_ENV_VAR: str = "CLINIC_ATLAS_SCRATCH_DIR"
DEFAULT_SCRATCH_SUBPATH: tuple[str, str] = ("Developer", "ClinicAtlas-scratch")
