"""Immutable Layer 1 spatial configuration, HCAI allowlists, and output path specs."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

VALHALLA_HOST_ENV_VAR: str = "CLINIC_ATLAS_VALHALLA_HOST"
VALHALLA_PORT_ENV_VAR: str = "CLINIC_ATLAS_VALHALLA_PORT"
VALHALLA_DEFAULT_HOST: str = "127.0.0.1"
VALHALLA_DEFAULT_PORT: int = 18002
VALHALLA_DEFAULT_TIMEOUT_SECONDS: float = 15.0

MINI_COHORT_CITIES: tuple[str, str, str] = ("Los Angeles", "Long Beach", "Pasadena")
MINI_COHORT_PER_CITY: int = 5

# Minimum Mainland Los Angeles bounding box (min_lon, min_lat, max_lon, max_lat)
MAINLAND_LA_BBOX: tuple[float, float, float, float] = (-118.90, 33.72, -117.65, 34.80)

TIER_0_PRIMARY_CARE_CATEGORIES: frozenset[str] = frozenset(
    {
        "COMMUNITY CLINIC",
        "COMMUNITY CLINIC / FREE CLINIC",
        "COUNTY CLINIC",
        "FEDERALLY QUALIFIED HEALTH CENTER",
        "FQHC",
        "FREE CLINIC",
        "INDIAN HEALTH SERVICE CLINIC",
        "INTERMITTENT CLINIC",
        "OUTPATIENT CLINIC",
        "PRIMARY CARE CLINIC",
        "RURAL HEALTH CLINIC",
    }
)
TIER_1_SPECIALTY_OUTPATIENT_CATEGORIES: frozenset[str] = frozenset(
    {
        "PSYCHOLOGY CLINIC",
        "REHABILITATION CLINIC",
    }
)
TIER_2_RESIDUAL_ADHC_CATEGORIES: frozenset[str] = frozenset({"ADULT DAY HEALTH CARE"})

ALLOWED_HCAI_FACILITY_CATEGORIES: frozenset[str] = (
    TIER_0_PRIMARY_CARE_CATEGORIES
    | TIER_1_SPECIALTY_OUTPATIENT_CATEGORIES
    | TIER_2_RESIDUAL_ADHC_CATEGORIES
)


def facility_type_priority(facility_type: str) -> int:
    """Return deterministic curation priority tier (0=Primary Care, 1=Psych/Rehab, 2=ADHC)."""
    normalized = " ".join(facility_type.strip().upper().split())
    if normalized in TIER_0_PRIMARY_CARE_CATEGORIES:
        return 0
    if normalized in TIER_1_SPECIALTY_OUTPATIENT_CATEGORIES:
        return 1
    if normalized in TIER_2_RESIDUAL_ADHC_CATEGORIES:
        return 2
    raise ValueError(f"Unrecognized HCAI outpatient facility_type: {facility_type!r}.")


FORBIDDEN_HCAI_CATEGORY_TOKENS: frozenset[str] = frozenset(
    {
        "ACUTE",
        "AMBULATORY SURGERY",
        "CHEMICAL DEPENDENCY",
        "CHRONIC DIALYSIS",
        "CONGREGATE",
        "CORRECTIONAL",
        "DIALYSIS",
        "ESRD",
        "HOME HEALTH",
        "HOSPICE",
        "HOSPITAL",
        "INTERMEDIATE CARE",
        "PSYCHIATRIC",
        "SKILLED NURSING",
        "SNF",
        "SURGICAL",
    }
)

ALLOWED_HCAI_STATUSES: frozenset[str] = frozenset({"ACTIVE", "LICENSED", "OPEN"})


@dataclass(frozen=True, slots=True)
class ValhallaConfig:
    """Runtime connection settings for the local OrbStack Valhalla routing service."""

    host: str = VALHALLA_DEFAULT_HOST
    port: int = VALHALLA_DEFAULT_PORT
    timeout_seconds: float = VALHALLA_DEFAULT_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if not self.host.strip():
            raise ValueError("Valhalla host must not be empty.")
        if not (1 <= self.port <= 65535):
            raise ValueError(f"Valhalla port must be in 1..65535, got {self.port}.")
        if self.timeout_seconds <= 0.0:
            raise ValueError(f"Valhalla timeout must be positive, got {self.timeout_seconds}.")


def resolve_valhalla_config(env: Mapping[str, str] | None = None) -> ValhallaConfig:
    """Resolve local Valhalla host and port from environment with safe defaults."""
    environ = os.environ if env is None else env
    raw_host = environ.get(VALHALLA_HOST_ENV_VAR, "").strip()
    host = raw_host or VALHALLA_DEFAULT_HOST

    raw_port = environ.get(VALHALLA_PORT_ENV_VAR, "").strip()
    if raw_port:
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError(f"Invalid integer for {VALHALLA_PORT_ENV_VAR}: {raw_port!r}.") from exc
    else:
        port = VALHALLA_DEFAULT_PORT
    return ValhallaConfig(host=host, port=port)


@dataclass(frozen=True, slots=True)
class SpatialOutputPaths:
    """Canonical committed spatial artifact paths rooted under data/spatial/."""

    root_dir: Path
    tiger_geojson: Path
    c1_prod: Path
    c1_mini: Path
    synthea_prod_dir: Path
    synthea_mini_dir: Path
    style_json: Path


def resolve_spatial_output_paths(output_root: Path) -> SpatialOutputPaths:
    """Build deterministic artifact paths under the given spatial output root."""
    root = output_root.resolve()
    return SpatialOutputPaths(
        root_dir=root,
        tiger_geojson=root / "la_county_mainland_no_islands.geojson",
        c1_prod=root / "c1_clinics_prod.json",
        c1_mini=root / "c1_clinics_mini.json",
        synthea_prod_dir=root / "synthea" / "prod",
        synthea_mini_dir=root / "synthea" / "mini",
        style_json=root / "basemap" / "style.json",
    )


def default_spatial_output_root(repo_root: Path) -> Path:
    """Return the canonical repo-local data/spatial/ output root (strictly outside web/)."""
    return repo_root.resolve() / "data" / "spatial"
