"""Order-invariant California HCAI/CDPH clinic ingestion and strict filtering."""

from __future__ import annotations

import csv
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from clinic_atlas.contracts.constants import (
    FORBIDDEN_BILLING_FIELD_TOKENS,
    POINT_COORD_DECIMALS,
)
from clinic_atlas.contracts.geo import assert_mainland_la_point
from clinic_atlas.contracts.municipality import MunicipalityNormalizationMap
from clinic_atlas.spatial.config import (
    ALLOWED_HCAI_FACILITY_CATEGORIES,
    ALLOWED_HCAI_STATUSES,
    FORBIDDEN_HCAI_CATEGORY_TOKENS,
)
from clinic_atlas.spatial.tiger import MainlandLaPolygon

_PO_BOX_RE = re.compile(r"\bP\.?\s*O\.?\s*BOX\b|\bPOST\s+OFFICE\s+BOX\b", re.IGNORECASE)
_ZIP_RE = re.compile(r"^(\d{5})(?:-\d{4})?$")

_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "clinic_id": ("OSHPD_ID", "FACID", "FACILITY_ID", "CLINIC_ID"),
    "facility_name": ("FACNAME", "FACILITY_NAME", "NAME"),
    "category": (
        "FAC_FDR",
        "FAC_TYPE_DESC",
        "FACILITY_CATEGORY_NAME",
        "LICENSE_CATEGORY_DESCRIPTION",
        "LICENSE_CATEGORY_DESC",
        "FAC_TYPE_CODE",
        "CATEGORY_NAME",
    ),
    "status": (
        "FAC_STATUS_TYPE_CODE",
        "FAC_STATUS_DESC",
        "LICENSE_STATUS_DESCRIPTION",
        "STATUS",
        "FAC_STATUS",
    ),
    "county": ("COUNTY_NAME", "COUNTY"),
    "address": ("ADDRESS", "STREET_ADDRESS", "FAC_ADDRESS"),
    "city": ("CITY", "FAC_CITY"),
    "zip_code": ("ZIP", "ZIP_CODE", "FAC_ZIP"),
    "lat": ("LATITUDE", "LAT"),
    "lon": ("LONGITUDE", "LON", "LONG"),
}


class DuplicateClinicIdError(ValueError):
    """Raised when duplicate clinic_id rows have conflicting field values."""

    def __init__(self, conflicting_ids: tuple[str, ...]) -> None:
        self.conflicting_ids = conflicting_ids
        joined = ", ".join(conflicting_ids)
        super().__init__(
            f"Conflicting duplicate clinic_id rows detected ({len(conflicting_ids)}): {joined}"
        )


class UnmappedMunicipalityError(ValueError):
    """Raised after scanning the full CSV when one or more LA cities lack normalization."""

    def __init__(self, unmapped_counts: Mapping[str, int]) -> None:
        self.unmapped_counts = dict(sorted(unmapped_counts.items()))
        summary = ", ".join(f"{city} ({count})" for city, count in self.unmapped_counts.items())
        super().__init__(
            f"Unmapped LA County municipalities detected ({len(self.unmapped_counts)}): {summary}"
        )


@dataclass(frozen=True, slots=True)
class BoundaryDiscrepancy:
    """Single clinic accepted by official TIGER/Line PIP but rejected by Layer 0 guard."""

    clinic_id: str
    city: str
    raw_lat: float
    raw_lon: float
    detail: str


class BoundaryDiscrepancyError(ValueError):
    """Fail-closed escalation when TIGER/Line accepts clinics rejected by Layer 0 guard."""

    def __init__(self, discrepancies: tuple[BoundaryDiscrepancy, ...]) -> None:
        self.discrepancies = discrepancies
        lines = "; ".join(
            f"{item.clinic_id} ({item.city}, {item.raw_lat:.6f}, {item.raw_lon:.6f}): {item.detail}"
            for item in discrepancies
        )
        super().__init__(
            f"TIGER/Line vs Layer 0 Mainland LA boundary discrepancies ({len(discrepancies)}): "
            f"{lines}"
        )


@dataclass(frozen=True, slots=True)
class RawClinicCandidate:
    """Validated, city-normalized HCAI clinic candidate ready for Valhalla snapping."""

    clinic_id: str
    facility_name: str
    address: str
    city: str
    synthea_city: str
    zip_code: str
    facility_type: str
    raw_lat: float
    raw_lon: float


@dataclass(frozen=True, slots=True)
class HcaiFilterStats:
    """Deterministic audit counters from HCAI/CDPH ingestion."""

    total_rows: int
    non_la_county: int
    inactive_status: int
    excluded_category: int
    po_box_or_bad_address: int
    invalid_zip: int
    missing_or_invalid_coords: int
    excluded_island_city: int
    outside_tiger_polygon: int
    exact_duplicate_rows_collapsed: int
    accepted_candidates: int


def _resolve_columns(fieldnames: Sequence[str] | None) -> dict[str, str]:
    if not fieldnames:
        raise ValueError("HCAI CSV file has no header columns.")
    by_upper: dict[str, str] = {}
    for raw_name in fieldnames:
        cleaned = raw_name.lstrip("\ufeff").strip()
        by_upper[cleaned.upper()] = raw_name

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for canonical, aliases in _COLUMN_ALIASES.items():
        match = next((by_upper[alias] for alias in aliases if alias in by_upper), None)
        if match is None:
            missing.append(f"{canonical} ({'/'.join(aliases)})")
        else:
            resolved[canonical] = match
    if missing:
        raise ValueError(f"HCAI CSV missing required columns: {', '.join(missing)}")
    return resolved


def _normalize_county(value: str) -> str:
    upper = " ".join(value.strip().upper().split())
    if upper.endswith(" COUNTY"):
        upper = upper[: -len(" COUNTY")].strip()
    return upper


def _is_eligible_category(category_raw: str) -> bool:
    normalized = " ".join(category_raw.strip().upper().split())
    if not normalized:
        return False
    for token in FORBIDDEN_HCAI_CATEGORY_TOKENS | FORBIDDEN_BILLING_FIELD_TOKENS:
        if token.upper() in normalized:
            return False
    return normalized in ALLOWED_HCAI_FACILITY_CATEGORIES


def _parse_zip5(raw_zip: str) -> str | None:
    match = _ZIP_RE.fullmatch(raw_zip.strip())
    if match is None:
        return None
    return match.group(1)


def _parse_coord_6(raw_val: str, min_val: float, max_val: float) -> float | None:
    stripped = raw_val.strip()
    if not stripped:
        return None
    try:
        parsed = float(stripped)
    except ValueError:
        return None
    if not math.isfinite(parsed) or not (min_val <= parsed <= max_val):
        return None
    return round(parsed, POINT_COORD_DECIMALS)


def load_and_filter_hcai_clinics(
    csv_path: Path,
    tiger_polygon: MainlandLaPolygon,
    municipality_map: MunicipalityNormalizationMap,
) -> tuple[tuple[RawClinicCandidate, ...], HcaiFilterStats]:
    """Load HCAI CSV, apply strict Mainland LA eligibility rules, and return sorted candidates."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"HCAI clinics CSV not found: {csv_path}")

    excluded_islands = {
        item.strip().upper() for item in municipality_map.excluded_island_municipalities
    }
    seen_by_id: dict[str, RawClinicCandidate] = {}
    conflicting_ids: set[str] = set()
    unmapped_counts: dict[str, int] = {}
    discrepancies: list[BoundaryDiscrepancy] = []

    total_rows = 0
    non_la_county = 0
    inactive_status = 0
    excluded_category = 0
    po_box_or_bad_address = 0
    invalid_zip = 0
    missing_or_invalid_coords = 0
    excluded_island_city = 0
    outside_tiger_polygon = 0
    exact_duplicate_rows_collapsed = 0

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        cols = _resolve_columns(reader.fieldnames)

        for row in reader:
            total_rows += 1
            county = _normalize_county(row.get(cols["county"]) or "")
            if county != "LOS ANGELES":
                non_la_county += 1
                continue

            status = " ".join((row.get(cols["status"]) or "").strip().upper().split())
            license_desc = " ".join(
                (row.get("LICENSE_STATUS_DESCRIPTION") or "").strip().upper().split()
            )
            if status not in ALLOWED_HCAI_STATUSES or license_desc.startswith("INACTIVE"):
                inactive_status += 1
                continue

            category_clean = " ".join((row.get(cols["category"]) or "").strip().split())
            if not _is_eligible_category(category_clean):
                excluded_category += 1
                continue

            clinic_id = (row.get(cols["clinic_id"]) or "").strip()
            facility_name = " ".join((row.get(cols["facility_name"]) or "").strip().split())
            address = " ".join((row.get(cols["address"]) or "").strip().split())
            if not clinic_id or not facility_name or not address or _PO_BOX_RE.search(address):
                po_box_or_bad_address += 1
                continue

            zip5 = _parse_zip5(row.get(cols["zip_code"]) or "")
            if zip5 is None:
                invalid_zip += 1
                continue

            raw_lat = _parse_coord_6(row.get(cols["lat"]) or "", -90.0, 90.0)
            raw_lon = _parse_coord_6(row.get(cols["lon"]) or "", -180.0, 180.0)
            if raw_lat is None or raw_lon is None:
                missing_or_invalid_coords += 1
                continue

            city_clean = " ".join((row.get(cols["city"]) or "").strip().split())
            city_upper = city_clean.upper()
            if not city_upper:
                unmapped_counts["<BLANK>"] = unmapped_counts.get("<BLANK>", 0) + 1
                continue
            if city_upper in excluded_islands:
                excluded_island_city += 1
                continue

            if not tiger_polygon.contains_point(raw_lat, raw_lon):
                outside_tiger_polygon += 1
                continue

            synthea_city = municipality_map.mappings.get(city_upper)
            if synthea_city is None:
                unmapped_counts[city_upper] = unmapped_counts.get(city_upper, 0) + 1
                continue

            try:
                assert_mainland_la_point(raw_lat, raw_lon)
            except ValueError as exc:
                discrepancies.append(
                    BoundaryDiscrepancy(
                        clinic_id=clinic_id,
                        city=city_clean,
                        raw_lat=raw_lat,
                        raw_lon=raw_lon,
                        detail=str(exc),
                    )
                )
                continue

            candidate = RawClinicCandidate(
                clinic_id=clinic_id,
                facility_name=facility_name,
                address=address,
                city=city_clean,
                synthea_city=synthea_city,
                zip_code=zip5,
                facility_type=category_clean,
                raw_lat=raw_lat,
                raw_lon=raw_lon,
            )
            existing = seen_by_id.get(clinic_id)
            if existing is not None:
                if existing == candidate:
                    exact_duplicate_rows_collapsed += 1
                else:
                    conflicting_ids.add(clinic_id)
                continue
            seen_by_id[clinic_id] = candidate

    if conflicting_ids:
        raise DuplicateClinicIdError(tuple(sorted(conflicting_ids)))
    if unmapped_counts:
        raise UnmappedMunicipalityError(unmapped_counts)
    if discrepancies:
        sorted_discrepancies = tuple(
            sorted(
                discrepancies,
                key=lambda item: (item.clinic_id, item.city, item.raw_lat, item.raw_lon),
            )
        )
        raise BoundaryDiscrepancyError(sorted_discrepancies)

    sorted_candidates = tuple(sorted(seen_by_id.values(), key=lambda item: item.clinic_id))
    stats = HcaiFilterStats(
        total_rows=total_rows,
        non_la_county=non_la_county,
        inactive_status=inactive_status,
        excluded_category=excluded_category,
        po_box_or_bad_address=po_box_or_bad_address,
        invalid_zip=invalid_zip,
        missing_or_invalid_coords=missing_or_invalid_coords,
        excluded_island_city=excluded_island_city,
        outside_tiger_polygon=outside_tiger_polygon,
        exact_duplicate_rows_collapsed=exact_duplicate_rows_collapsed,
        accepted_candidates=len(sorted_candidates),
    )
    return sorted_candidates, stats
