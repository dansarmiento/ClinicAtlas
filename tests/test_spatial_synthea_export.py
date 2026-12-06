"""Unit tests for dual Synthea provider CSV export and JAR header parity."""

from __future__ import annotations

import csv
import zipfile
from pathlib import Path

import pytest
from tests.conftest import make_clinic_registry

from clinic_atlas.spatial.synthea_export import (
    UnsupportedSyntheaColumnError,
    export_dual_synthea_facility_csvs,
    inspect_synthea_jar_provider_headers,
    verify_synthea_csv_parity,
)


def _build_fake_synthea_jar(
    jar_path: Path,
    primary_cols: list[str],
    urgent_cols: list[str],
) -> None:
    with zipfile.ZipFile(jar_path, "w") as archive:
        archive.writestr("providers/primary_care_facilities.csv", ",".join(primary_cols) + "\n")
        archive.writestr("providers/urgent_care_facilities.csv", ",".join(urgent_cols) + "\n")


def test_dual_synthea_export_and_adaptive_jar_header_parity(tmp_path: Path) -> None:
    mini = make_clinic_registry("mini")
    jar_path = tmp_path / "synthea.jar"
    jar_primary = ["Id", "Name", "Address", "City", "State", "Zip", "LAT", "LON", "utilization"]
    jar_urgent = ["id", "name", "address", "city", "state", "zip", "LAT", "LON", "hasSpecialties"]
    _build_fake_synthea_jar(jar_path, jar_primary, jar_urgent)

    headers = inspect_synthea_jar_provider_headers(jar_path)
    assert headers["primary_care_facilities"] == tuple(jar_primary)
    assert headers["urgent_care_facilities"] == tuple(jar_urgent)

    out_dir = tmp_path / "synthea_out"
    paths = export_dual_synthea_facility_csvs(
        mini,
        out_dir,
        primary_columns=headers["primary_care_facilities"],
        urgent_columns=headers["urgent_care_facilities"],
    )
    verify_synthea_csv_parity(
        mini,
        paths["primary_care_facilities"],
        expected_columns=headers["primary_care_facilities"],
    )
    verify_synthea_csv_parity(
        mini,
        paths["urgent_care_facilities"],
        expected_columns=headers["urgent_care_facilities"],
    )

    # Verify Synthea v4.0.0 19-column provider_num / npi / fips_county schema parity
    v4_cols = [
        "provider_num",
        "npi",
        "name",
        "address",
        "city",
        "state",
        "zip",
        "fips_county",
        "lat",
        "lon",
        "phone",
        "provider_type_code",
        "category",
        "emergency",
        "upin",
        "pin",
        "region_code",
        "bed_count",
        "clia_lab_number",
    ]
    v4_jar = tmp_path / "synthea_v4.jar"
    _build_fake_synthea_jar(v4_jar, v4_cols, v4_cols)
    v4_headers = inspect_synthea_jar_provider_headers(v4_jar)
    v4_dir = tmp_path / "synthea_v4"
    v4_paths = export_dual_synthea_facility_csvs(
        mini,
        v4_dir,
        primary_columns=v4_headers["primary_care_facilities"],
        urgent_columns=v4_headers["urgent_care_facilities"],
    )
    verify_synthea_csv_parity(mini, v4_paths["primary_care_facilities"], expected_columns=v4_cols)
    verify_synthea_csv_parity(mini, v4_paths["urgent_care_facilities"], expected_columns=v4_cols)

    # Also verify full 500-clinic prod export
    prod = make_clinic_registry("prod")
    prod_dir = tmp_path / "synthea_prod"
    prod_paths = export_dual_synthea_facility_csvs(prod, prod_dir)
    verify_synthea_csv_parity(prod, prod_paths["primary_care_facilities"])
    verify_synthea_csv_parity(prod, prod_paths["urgent_care_facilities"])


def test_synthea_export_rejects_unknown_or_billing_columns_and_coord_drift(tmp_path: Path) -> None:
    mini = make_clinic_registry("mini")
    out_dir = tmp_path / "bad_export"

    with pytest.raises(UnsupportedSyntheaColumnError, match="forbidden billing token"):
        export_dual_synthea_facility_csvs(mini, out_dir, primary_columns=["id", "payer"])

    with pytest.raises(UnsupportedSyntheaColumnError, match="unknown_col"):
        export_dual_synthea_facility_csvs(mini, out_dir, urgent_columns=["id", "unknown_col"])

    valid_paths = export_dual_synthea_facility_csvs(mini, tmp_path / "valid")
    primary_csv = valid_paths["primary_care_facilities"]
    with primary_csv.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
        fieldnames = list(rows[0].keys())
    rows[0]["LAT"] = "34.000000"
    with primary_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(ValueError, match="LAT/LON mismatch"):
        verify_synthea_csv_parity(mini, primary_csv)

    # Regression checks for non-ED, role type code, state, fips_county, and NPI uniqueness
    v4_cols = [
        "provider_num",
        "npi",
        "name",
        "address",
        "city",
        "state",
        "zip",
        "fips_county",
        "lat",
        "lon",
        "phone",
        "provider_type_code",
        "category",
        "emergency",
        "upin",
        "pin",
        "region_code",
        "bed_count",
        "clia_lab_number",
    ]
    v4_dir = tmp_path / "v4_regressions"
    v4_paths = export_dual_synthea_facility_csvs(
        mini,
        v4_dir,
        primary_columns=v4_cols,
        urgent_columns=v4_cols,
    )
    v4_primary = v4_paths["primary_care_facilities"]
    v4_urgent = v4_paths["urgent_care_facilities"]
    verify_synthea_csv_parity(
        mini, v4_primary, expected_columns=v4_cols, expected_facility_role="PRIMARY_CARE"
    )
    verify_synthea_csv_parity(
        mini, v4_urgent, expected_columns=v4_cols, expected_facility_role="URGENT_CARE"
    )

    with v4_primary.open("r", encoding="utf-8", newline="") as handle:
        v4_rows = list(csv.DictReader(handle))
    assert all(r["emergency"] == "" and r["bed_count"] == "" for r in v4_rows)
    assert all(r["category"] == "21-01" and r["provider_type_code"] == "00-04" for r in v4_rows)
    with v4_urgent.open("r", encoding="utf-8", newline="") as handle:
        urg_rows = list(csv.DictReader(handle))
    assert all(r["emergency"] == "" and r["bed_count"] == "" for r in urg_rows)
    assert all(r["category"] == "" and r["provider_type_code"] == "12-70" for r in urg_rows)

    def _mutate_and_check(
        source_csv: Path,
        target_name: str,
        field: str,
        value: str,
        role: str,
        match: str,
    ) -> None:
        with source_csv.open("r", encoding="utf-8", newline="") as handle:
            mutated = list(csv.DictReader(handle))
        mutated[0][field] = value
        mut_path = tmp_path / target_name
        with mut_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=v4_cols, lineterminator="\n")
            writer.writeheader()
            writer.writerows(mutated)
        role_arg = "PRIMARY_CARE" if role == "PRIMARY_CARE" else "URGENT_CARE"
        with pytest.raises(ValueError, match=match):
            verify_synthea_csv_parity(
                mini, mut_path, expected_columns=v4_cols, expected_facility_role=role_arg
            )

    _mutate_and_check(v4_primary, "ed_true.csv", "emergency", "true", "PRIMARY_CARE", "emergency")
    _mutate_and_check(v4_urgent, "ed_yes.csv", "emergency", "Yes", "URGENT_CARE", "emergency")
    _mutate_and_check(
        v4_primary,
        "bad_type.csv",
        "provider_type_code",
        "12-70",
        "PRIMARY_CARE",
        "provider_type_code",
    )
    _mutate_and_check(v4_primary, "bad_state.csv", "state", "NV", "PRIMARY_CARE", "state mismatch")
    _mutate_and_check(
        v4_primary, "bad_fips.csv", "fips_county", "059", "PRIMARY_CARE", "fips_county mismatch"
    )
    _mutate_and_check(
        v4_primary, "bad_npi.csv", "npi", "12345", "PRIMARY_CARE", "malformed 10-digit NPI"
    )
    _mutate_and_check(
        v4_primary, "dup_npi.csv", "npi", v4_rows[1]["npi"], "PRIMARY_CARE", "duplicate NPI"
    )
