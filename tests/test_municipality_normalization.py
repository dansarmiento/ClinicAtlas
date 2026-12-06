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
    validate_municipality_map_against_demographics,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_map_dict() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        (_REPO_ROOT / "manifests" / "la_municipality_map.json").read_text(encoding="utf-8")
    )
    return raw


def test_repo_municipality_map_passes_against_m0_fixture() -> None:
    norm_map = MunicipalityNormalizationMap.model_validate(_load_map_dict())
    fixture = _REPO_ROOT / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv"
    matched = validate_municipality_map_against_demographics(norm_map, fixture)
    assert "Los Angeles" in matched
    assert "Avalon" not in matched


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
