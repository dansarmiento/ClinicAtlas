"""Dual Synthea provider override CSV exporters and JAR header-parity validators."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from clinic_atlas.contracts.c1_clinic_registry import ClinicRecord, ClinicRegistry
from clinic_atlas.contracts.constants import FORBIDDEN_BILLING_FIELD_TOKENS

SYNTHEA_FACILITY_COLUMNS: tuple[str, ...] = (
    "id",
    "name",
    "address",
    "city",
    "state",
    "zip",
    "phone",
    "type",
    "ownership",
    "emergency",
    "quality",
    "bed_count",
    "LAT",
    "LON",
)

_SUPPORTED_CANONICAL_COLUMNS: frozenset[str] = frozenset(
    {
        "address",
        "bed_count",
        "category",
        "city",
        "clia_lab_number",
        "county",
        "emergency",
        "fips",
        "fips_county",
        "hasspecialties",
        "id",
        "lat",
        "lon",
        "name",
        "npi",
        "ownership",
        "phone",
        "pin",
        "provider_num",
        "provider_type_code",
        "quality",
        "region_code",
        "specialties",
        "state",
        "type",
        "upin",
        "utilization",
        "zip",
    }
)


class UnsupportedSyntheaColumnError(ValueError):
    """Raised when a Synthea provider header contains an unrecognized or billing column."""


def _validate_requested_columns(columns: Sequence[str]) -> tuple[str, ...]:
    if not columns:
        raise UnsupportedSyntheaColumnError("Synthea facility column list must not be empty.")
    cleaned: list[str] = []
    unknown: list[str] = []
    for raw_col in columns:
        col = raw_col.lstrip("\ufeff").strip()
        lower = col.lower()
        if any(token in lower for token in FORBIDDEN_BILLING_FIELD_TOKENS):
            unknown.append(f"{col} (forbidden billing token)")
        elif lower not in _SUPPORTED_CANONICAL_COLUMNS:
            unknown.append(col)
        else:
            cleaned.append(col)
    if unknown:
        raise UnsupportedSyntheaColumnError(
            f"Unsupported or forbidden Synthea facility columns: {', '.join(unknown)}"
        )
    return tuple(cleaned)


def _deterministic_npi(clinic_id: str) -> str:
    digest = hashlib.sha256(clinic_id.encode("utf-8")).hexdigest()
    suffix = int(digest[:12], 16) % 900_000_000 + 100_000_000
    return f"1{suffix:09d}"


def _clinic_row_values(clinic: ClinicRecord, facility_role: str) -> dict[str, str]:
    provider_type_code = "00-04" if facility_role == "PRIMARY_CARE" else "12-70"
    category = "21-01" if facility_role == "PRIMARY_CARE" else ""
    return {
        "id": clinic.clinic_id,
        "provider_num": clinic.clinic_id,
        "npi": _deterministic_npi(clinic.clinic_id),
        "name": clinic.facility_name,
        "address": clinic.address,
        "city": clinic.synthea_city,
        "state": "CA",
        "zip": clinic.zip_code,
        "phone": "000-000-0000",
        "type": facility_role,
        "provider_type_code": provider_type_code,
        "category": category,
        "ownership": "NONPROFIT",
        "emergency": "",
        "quality": "3",
        "bed_count": "",
        "lat": f"{clinic.snapped_lat:.6f}",
        "lon": f"{clinic.snapped_lon:.6f}",
        "hasspecialties": "false",
        "county": "Los Angeles",
        "fips": "06037",
        "fips_county": "037",
        "specialties": "",
        "upin": "",
        "pin": "",
        "region_code": "09",
        "clia_lab_number": "",
        "utilization": "0",
    }


def _write_facility_csv(
    registry: ClinicRegistry,
    output_path: Path,
    facility_role: str,
    columns: Sequence[str],
) -> None:
    ordered_cols = _validate_requested_columns(columns)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(ordered_cols)
        for clinic in registry.clinics:
            value_map = _clinic_row_values(clinic, facility_role)
            writer.writerow([value_map[col.lower()] for col in ordered_cols])


def export_dual_synthea_facility_csvs(
    registry: ClinicRegistry,
    output_dir: Path,
    primary_columns: Sequence[str] = SYNTHEA_FACILITY_COLUMNS,
    urgent_columns: Sequence[str] = SYNTHEA_FACILITY_COLUMNS,
) -> dict[str, Path]:
    """Emit primary_care_facilities.csv and urgent_care_facilities.csv from C1."""
    primary_path = output_dir / "primary_care_facilities.csv"
    urgent_path = output_dir / "urgent_care_facilities.csv"
    _write_facility_csv(registry, primary_path, "PRIMARY_CARE", primary_columns)
    _write_facility_csv(registry, urgent_path, "URGENT_CARE", urgent_columns)
    return {
        "primary_care_facilities": primary_path,
        "urgent_care_facilities": urgent_path,
    }


def _find_jar_entry(archive: zipfile.ZipFile, target_suffix: str) -> str:
    names = archive.namelist()
    exact_matches = [name for name in names if name == target_suffix]
    if exact_matches:
        return exact_matches[0]
    suffix_matches = sorted(
        name for name in names if name.endswith(f"/{target_suffix}") or name.endswith(target_suffix)
    )
    if not suffix_matches:
        raise FileNotFoundError(f"Synthea JAR does not contain provider file '{target_suffix}'.")
    return suffix_matches[0]


def inspect_synthea_jar_provider_headers(jar_path: Path) -> dict[str, tuple[str, ...]]:
    """Inspect bundled primary_care_facilities.csv and urgent_care_facilities.csv headers in JAR."""
    if not jar_path.is_file():
        raise FileNotFoundError(f"Synthea JAR not found: {jar_path}")

    headers: dict[str, tuple[str, ...]] = {}
    targets = {
        "primary_care_facilities": "providers/primary_care_facilities.csv",
        "urgent_care_facilities": "providers/urgent_care_facilities.csv",
    }
    with zipfile.ZipFile(jar_path, "r") as archive:
        for key, target_suffix in targets.items():
            entry_name = _find_jar_entry(archive, target_suffix)
            with archive.open(entry_name, "r") as raw_stream:
                text_stream = io.TextIOWrapper(raw_stream, encoding="utf-8-sig", newline="")
                reader = csv.reader(text_stream)
                header_row = next(reader, None)
            if not header_row:
                raise ValueError(f"Empty CSV header in Synthea JAR entry '{entry_name}'.")
            cleaned = tuple(col.lstrip("\ufeff").strip() for col in header_row)
            headers[key] = cleaned
    return headers


_NPI_RE = re.compile(r"^\d{10}$")


def _resolve_expected_role(
    csv_path: Path,
    expected_facility_role: Literal["PRIMARY_CARE", "URGENT_CARE"] | None,
) -> Literal["PRIMARY_CARE", "URGENT_CARE"] | None:
    if expected_facility_role is not None:
        return expected_facility_role
    lower_name = csv_path.name.lower()
    if "primary_care" in lower_name:
        return "PRIMARY_CARE"
    if "urgent_care" in lower_name:
        return "URGENT_CARE"
    return None


def verify_synthea_csv_parity(
    registry: ClinicRegistry,
    csv_path: Path,
    expected_columns: Sequence[str] | None = None,
    expected_facility_role: Literal["PRIMARY_CARE", "URGENT_CARE"] | None = None,
) -> None:
    """Verify exact header, count, ordering, non-ED outpatient fields, & LAT/LON parity with C1."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"Synthea facility CSV not found: {csv_path}")

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"Synthea facility CSV {csv_path} is missing header row.")
        actual_headers = tuple(col.lstrip("\ufeff").strip() for col in reader.fieldnames)
        if expected_columns is not None and actual_headers != tuple(expected_columns):
            raise ValueError(
                f"Synthea CSV {csv_path.name} header mismatch: expected {tuple(expected_columns)}, "
                f"got {actual_headers}."
            )

        by_lower = {col.lower(): col for col in actual_headers}
        id_col = by_lower.get("provider_num") or by_lower.get("id")
        required_lower = ("city", "zip", "lat", "lon")
        missing = [key for key in required_lower if key not in by_lower]
        if id_col is None:
            missing.insert(0, "id/provider_num")
        if missing:
            raise ValueError(f"Synthea CSV {csv_path.name} missing required columns: {missing}.")

        rows = list(reader)

    if len(rows) != len(registry.clinics):
        raise ValueError(
            f"Synthea CSV {csv_path.name} row count ({len(rows)}) != C1 count "
            f"({len(registry.clinics)})."
        )

    resolved_role = _resolve_expected_role(csv_path, expected_facility_role)
    expected_type_code = (
        "00-04"
        if resolved_role == "PRIMARY_CARE"
        else "12-70"
        if resolved_role == "URGENT_CARE"
        else None
    )
    seen_npis: set[str] = set()

    for idx, (row, clinic) in enumerate(zip(rows, registry.clinics, strict=True)):
        row_id = (row.get(id_col) or "").strip()
        row_city = (row.get(by_lower["city"]) or "").strip()
        row_zip = (row.get(by_lower["zip"]) or "").strip()
        row_lat_raw = (row.get(by_lower["lat"]) or "").strip()
        row_lon_raw = (row.get(by_lower["lon"]) or "").strip()
        if row_id != clinic.clinic_id:
            raise ValueError(
                f"Row {idx} clinic_id mismatch in {csv_path.name}: "
                f"{row_id!r} != {clinic.clinic_id!r}."
            )
        if row_city != clinic.synthea_city:
            raise ValueError(
                f"Row {idx} ({clinic.clinic_id}) city mismatch: {row_city!r} != "
                f"{clinic.synthea_city!r}."
            )
        if row_zip != clinic.zip_code:
            raise ValueError(
                f"Row {idx} ({clinic.clinic_id}) zip mismatch: {row_zip!r} != {clinic.zip_code!r}."
            )
        expected_lat = f"{clinic.snapped_lat:.6f}"
        expected_lon = f"{clinic.snapped_lon:.6f}"
        if row_lat_raw != expected_lat or row_lon_raw != expected_lon:
            raise ValueError(
                f"Row {idx} ({clinic.clinic_id}) LAT/LON mismatch: "
                f"({row_lat_raw}, {row_lon_raw}) != ({expected_lat}, {expected_lon})."
            )

        if "emergency" in by_lower:
            row_emergency = (row.get(by_lower["emergency"]) or "").strip().lower()
            if row_emergency in {"true", "yes"}:
                raise ValueError(
                    f"Row {idx} ({clinic.clinic_id}) in {csv_path.name} illegally enables "
                    f"emergency={row_emergency!r} on an outpatient C1 clinic."
                )

        if expected_type_code is not None and "provider_type_code" in by_lower:
            row_type_code = (row.get(by_lower["provider_type_code"]) or "").strip()
            if row_type_code != expected_type_code:
                raise ValueError(
                    f"Row {idx} ({clinic.clinic_id}) provider_type_code mismatch in "
                    f"{csv_path.name}: {row_type_code!r} != {expected_type_code!r}."
                )

        if "state" in by_lower:
            row_state = (row.get(by_lower["state"]) or "").strip()
            if row_state != "CA":
                raise ValueError(
                    f"Row {idx} ({clinic.clinic_id}) state mismatch: {row_state!r} != 'CA'."
                )

        if "fips_county" in by_lower:
            row_fips = (row.get(by_lower["fips_county"]) or "").strip()
            if row_fips != "037":
                raise ValueError(
                    f"Row {idx} ({clinic.clinic_id}) fips_county mismatch: {row_fips!r} != '037'."
                )

        if "npi" in by_lower:
            row_npi = (row.get(by_lower["npi"]) or "").strip()
            if not _NPI_RE.fullmatch(row_npi):
                raise ValueError(
                    f"Row {idx} ({clinic.clinic_id}) malformed 10-digit NPI: {row_npi!r}."
                )
            if row_npi in seen_npis:
                raise ValueError(
                    f"Row {idx} ({clinic.clinic_id}) duplicate NPI detected: {row_npi!r}."
                )
            seen_npis.add(row_npi)
