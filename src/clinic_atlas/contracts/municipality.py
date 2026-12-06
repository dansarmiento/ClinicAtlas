"""LA County Municipality Normalization Map contract and offline CSV validator."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Literal

from pydantic import model_validator

from clinic_atlas.contracts.common import NonEmptyStr, StrictContractModel


class MunicipalityNormalizationMap(StrictContractModel):
    """Maps normalized uppercase HCAI/CDPH city aliases to exact Synthea LA County city names."""

    schema_version: Literal["1.0"] = "1.0"
    validation_mode: Literal["M0_SYNTHETIC_FIXTURE", "OFFICIAL_SYNTHEA_JAR"]
    excluded_island_municipalities: tuple[NonEmptyStr, ...]
    mappings: dict[NonEmptyStr, NonEmptyStr]

    @model_validator(mode="after")
    def _validate_map(self) -> MunicipalityNormalizationMap:
        excluded_upper = {item.strip().upper() for item in self.excluded_island_municipalities}
        if "AVALON" not in excluded_upper:
            raise ValueError(
                "excluded_island_municipalities must explicitly include 'AVALON' "
                "(Santa Catalina Island exclusion guard)."
            )
        if not self.mappings:
            raise ValueError("MunicipalityNormalizationMap.mappings must not be empty.")

        keys = list(self.mappings.keys())
        if keys != sorted(keys):
            raise ValueError(
                "MunicipalityNormalizationMap.mappings keys must be canonically sorted."
            )
        for source_alias, target_city in self.mappings.items():
            if source_alias != source_alias.upper():
                raise ValueError(f"Source municipality alias '{source_alias}' must be uppercase.")
            if source_alias in excluded_upper:
                raise ValueError(f"Excluded island municipality '{source_alias}' cannot be mapped.")
            if target_city.strip().upper() in excluded_upper:
                raise ValueError(
                    f"Target city '{target_city}' for '{source_alias}' is an excluded "
                    "island municipality."
                )
        return self


def validate_municipality_map_against_demographics(
    norm_map: MunicipalityNormalizationMap,
    demographics_csv_path: Path,
) -> set[str]:
    """Verify 100% of normalized target cities exist in LA County Synthea demographics.csv."""
    if not demographics_csv_path.is_file():
        raise FileNotFoundError(f"Demographics CSV not found: {demographics_csv_path}")

    la_cities: set[str] = set()
    with demographics_csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        field_set = set(reader.fieldnames or ())
        v4_cols = {"STNAME", "CTYNAME", "NAME"}
        m0_cols = {"STATE", "COUNTY", "NAME"}
        if v4_cols.issubset(field_set):
            state_col, county_col = "STNAME", "CTYNAME"
        elif m0_cols.issubset(field_set):
            state_col, county_col = "STATE", "COUNTY"
        else:
            raise ValueError(
                f"Demographics CSV {demographics_csv_path} missing required columns "
                f"({v4_cols} or {m0_cols})."
            )
        for row in reader:
            state = (row.get(state_col) or "").strip()
            county = (row.get(county_col) or "").strip()
            name = (row.get("NAME") or "").strip()
            if state == "California" and county in {"Los Angeles", "Los Angeles County"}:
                if not name:
                    raise ValueError(
                        f"Blank California / Los Angeles County NAME row detected in "
                        f"{demographics_csv_path}."
                    )
                if name in la_cities:
                    raise ValueError(
                        f"Duplicate California / Los Angeles County NAME '{name}' detected in "
                        f"{demographics_csv_path}."
                    )
                la_cities.add(name)

    if not la_cities:
        raise ValueError(
            f"No California / Los Angeles County rows found in {demographics_csv_path}."
        )

    excluded_upper = {item.strip().upper() for item in norm_map.excluded_island_municipalities}
    unmatched: list[str] = []
    for alias, target_city in norm_map.mappings.items():
        if target_city.strip().upper() in excluded_upper:
            raise ValueError(
                f"Excluded island municipality '{target_city}' referenced by '{alias}'."
            )
        if target_city not in la_cities:
            unmatched.append(f"{alias}->{target_city}")

    if unmatched:
        raise ValueError(
            f"Municipality targets missing from LA County demographics.csv: {unmatched}."
        )
    return set(norm_map.mappings.values())
