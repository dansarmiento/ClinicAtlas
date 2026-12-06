"""Tests for LA Municipality Normalization Map and synthetic M0 demographics guard."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from clinic_atlas.contracts import (
    MunicipalityNormalizationMap,
    resolve_scratch_asset_path,
    validate_municipality_map_against_demographics,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_map_dict() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        (_REPO_ROOT / "manifests" / "la_municipality_map.json").read_text(encoding="utf-8")
    )
    return raw


def test_repo_municipality_map_passes_against_official_synthea_and_m0_fixture(
    tmp_path: Path,
) -> None:
    live_map = MunicipalityNormalizationMap.model_validate(_load_map_dict())
    assert live_map.validation_mode == "OFFICIAL_SYNTHEA_JAR"
    official_demo = resolve_scratch_asset_path(_REPO_ROOT, "raw/synthea/ca_la_demographics.csv")
    live_matched = validate_municipality_map_against_demographics(live_map, official_demo)
    assert "Los Angeles" in live_matched
    assert "Avalon" not in live_matched

    # Verify M0 fixture schema (STATE, COUNTY, NAME) against an M0 synthetic map
    m0_payload = copy.deepcopy(_load_map_dict())
    m0_payload["validation_mode"] = "M0_SYNTHETIC_FIXTURE"
    m0_payload["mappings"] = {"HOLLYWOOD": "Los Angeles", "LONG BEACH": "Long Beach"}
    m0_map = MunicipalityNormalizationMap.model_validate(m0_payload)
    fixture = _REPO_ROOT / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv"
    m0_matched = validate_municipality_map_against_demographics(m0_map, fixture)
    assert m0_matched == {"Los Angeles", "Long Beach"}

    # Verify Synthea v4.0.0 schema (STNAME, CTYNAME, NAME) positive and negative cases
    v4_csv = tmp_path / "v4_demo.csv"
    v4_csv.write_text(
        "ID,COUNTY,NAME,STNAME,CTYNAME\n"
        "1,37,Los Angeles,California,Los Angeles County\n"
        "2,37,Long Beach,California,Los Angeles County\n",
        encoding="utf-8-sig",
    )
    assert validate_municipality_map_against_demographics(m0_map, v4_csv) == {
        "Los Angeles",
        "Long Beach",
    }

    bad_cols_csv = tmp_path / "missing_cols.csv"
    bad_cols_csv.write_text("FOO,BAR\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required columns"):
        validate_municipality_map_against_demographics(m0_map, bad_cols_csv)

    blank_name_csv = tmp_path / "blank_name.csv"
    blank_name_csv.write_text(
        "STNAME,CTYNAME,NAME\n"
        "California,Los Angeles County,Los Angeles\n"
        "California,Los Angeles County,\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Blank California / Los Angeles County NAME"):
        validate_municipality_map_against_demographics(m0_map, blank_name_csv)

    dup_name_csv = tmp_path / "dup_name.csv"
    dup_name_csv.write_text(
        "STNAME,CTYNAME,NAME\n"
        "California,Los Angeles County,Los Angeles\n"
        "California,Los Angeles County,Los Angeles\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate California / Los Angeles County NAME"):
        validate_municipality_map_against_demographics(m0_map, dup_name_csv)


def test_municipality_map_rejects_avalon_and_unmatched_target(tmp_path: Path) -> None:
    base = _load_map_dict()

    with_avalon = copy.deepcopy(base)
    with_avalon["mappings"]["AVALON"] = "Avalon"
    with_avalon["mappings"] = dict(sorted(with_avalon["mappings"].items()))
    with pytest.raises(ValidationError, match="Excluded island"):
        MunicipalityNormalizationMap.model_validate(with_avalon)

    with_unknown_target = copy.deepcopy(base)
    with_unknown_target["mappings"]["ATLANTIS"] = "Atlantis"
    with_unknown_target["mappings"] = dict(sorted(with_unknown_target["mappings"].items()))
    norm_map = MunicipalityNormalizationMap.model_validate(with_unknown_target)
    fixture = _REPO_ROOT / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv"
    with pytest.raises(ValueError, match="missing from LA County"):
        validate_municipality_map_against_demographics(norm_map, fixture)

    empty_csv = tmp_path / "bad.csv"
    empty_csv.write_text(
        "STATE,COUNTY,NAME\nCalifornia,San Diego County,San Diego\n",
        encoding="utf-8",
    )
    valid_map = MunicipalityNormalizationMap.model_validate(base)
    with pytest.raises(ValueError, match="No California / Los Angeles County rows"):
        validate_municipality_map_against_demographics(valid_map, empty_csv)
