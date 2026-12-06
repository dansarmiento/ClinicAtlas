"""Hermetic offline tests for Gate G2 (src/clinic_atlas/gates/g2.py)."""

from __future__ import annotations

import csv
import json
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from shapely.geometry import Polygon

from clinic_atlas.clinical.synthea import build_c1_provider_mappings, synthea_provider_uuid
from clinic_atlas.contracts import (
    MAINLAND_LA_COUNTY_GUARD_RING,
    CityBatchSpec,
    ClinicRegistry,
    encode_polyline,
    haversine_miles,
)
from clinic_atlas.gates.g2 import (
    G2CheckStatus,
    G2Report,
    _check_4dec_coords,  # pyright: ignore[reportPrivateUsage]
    _scan_json_hygiene,  # pyright: ignore[reportPrivateUsage]
    run_g2,
)
from clinic_atlas.spatial.tiger import MainlandLaPolygon

_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cached_tiger() -> MainlandLaPolygon:
    return MainlandLaPolygon(geometry=Polygon(MAINLAND_LA_COUNTY_GUARD_RING))


class _FakeG2SyntheaRunner:
    """Hermetic fake SyntheaRunner writing deterministic 8-table CSVs for Gate G2 tests."""

    def __init__(self, registry: ClinicRegistry, *, tamper_run2: bool = False) -> None:
        self._tamper_run2 = tamper_run2
        self._calls = 0
        pc = _REPO_ROOT / "data" / "spatial" / "synthea" / "mini" / "primary_care_facilities.csv"
        uc = _REPO_ROOT / "data" / "spatial" / "synthea" / "mini" / "urgent_care_facilities.csv"
        self._mappings_by_city: dict[str, list[tuple[str, str, float, float]]] = {}
        for m in build_c1_provider_mappings(registry, pc, uc):
            self._mappings_by_city.setdefault(m.synthea_city, []).append(
                (m.synthea_org_uuid, m.facility_name, m.snapped_lat, m.snapped_lon)
            )

    def run_city_batch(
        self,
        batch: CityBatchSpec,
        batch_dir: Path,
        properties_path: Path,
    ) -> Path:
        assert properties_path.is_file()
        self._calls += 1
        csv_dir = batch_dir / "output" / "csv"
        csv_dir.mkdir(parents=True, exist_ok=True)
        city_orgs = self._mappings_by_city[batch.synthea_city]

        orgs_rows: list[list[str]] = []
        prov_rows: list[list[str]] = []
        pat_rows: list[list[str]] = []
        enc_rows: list[list[str]] = []
        proc_rows: list[list[str]] = []
        obs_rows: list[list[str]] = []
        img_rows: list[list[str]] = []
        cond_rows: list[list[str]] = []

        for idx, (org_uuid, name, lat, lon) in enumerate(city_orgs):
            orgs_rows.append(
                [
                    org_uuid,
                    name,
                    "100 Main St",
                    batch.synthea_city,
                    "CA",
                    "90012",
                    f"{lat:.6f}",
                    f"{lon:.6f}",
                    "000",
                    "1000.0",
                    "1",
                ]
            )
            prov_id = synthea_provider_uuid(f"{batch.seed_s}", f"prov-{org_uuid}")
            prov_rows.append(
                [
                    prov_id,
                    org_uuid,
                    f"Dr {idx}",
                    "F",
                    "GP",
                    "100",
                    batch.synthea_city,
                    "CA",
                    "90012",
                    f"{lat:.6f}",
                    f"{lon:.6f}",
                    "1",
                    "1",
                ]
            )
            pat_id = f"pat-{batch.seed_s}-{idx}"
            enc_id = f"enc-{batch.seed_s}-{idx}"
            if self._tamper_run2 and self._calls > 3 and idx == 0:
                enc_id = f"{enc_id}-tampered"
            pat_rows.append(
                [
                    pat_id,
                    "1988-05-10",
                    "",
                    "999",
                    "D1",
                    "P1",
                    "Ms",
                    "Jane",
                    "A",
                    "Doe",
                    "",
                    "",
                    "S",
                    "white",
                    "nonhispanic",
                    "F",
                    "LA",
                    "100",
                    batch.synthea_city,
                    "California",
                    "LA",
                    "037",
                    "90012",
                    f"{lat:.6f}",
                    f"{lon:.6f}",
                    "10.0",
                    "10.0",
                    "50000",
                ]
            )
            enc_rows.append(
                [
                    enc_id,
                    "2025-03-10T10:00:00Z",
                    "2025-03-10T10:30:00Z",
                    pat_id,
                    org_uuid,
                    prov_id,
                    "payer-1",
                    "wellness",
                    "123",
                    "Checkup",
                    "100",
                    "100",
                    "0",
                    "",
                    "",
                ]
            )
            proc_rows.append(
                [
                    "2025-03-10T10:05:00Z",
                    "",
                    pat_id,
                    enc_id,
                    "http://snomed.info/sct",
                    "430193006",
                    "Medication reconciliation",
                    "0.0",
                    "",
                    "",
                ]
            )
            obs_rows.append(
                [
                    "2025-03-10T10:10:00Z",
                    pat_id,
                    enc_id,
                    "laboratory",
                    "4548-4",
                    "Hemoglobin A1c",
                    "5.5",
                    "%",
                    "numeric",
                ]
            )
            img_rows.append(
                [
                    f"img-{batch.seed_s}-{idx}",
                    "2025-03-10T10:15:00Z",
                    pat_id,
                    enc_id,
                    "ser",
                    "39607008",
                    "Lung",
                    "CR",
                    "Computed Radiography",
                    "inst",
                    "sop",
                    "desc",
                    "code",
                ]
            )
            cond_rows.append(
                [
                    "2025-03-10",
                    "",
                    pat_id,
                    enc_id,
                    "http://snomed.info/sct",
                    "44054006",
                    "Diabetes",
                ]
            )

        specs = {
            "conditions.csv": (
                ["START", "STOP", "PATIENT", "ENCOUNTER", "SYSTEM", "CODE", "DESCRIPTION"],
                cond_rows,
            ),
            "encounters.csv": (
                [
                    "Id",
                    "START",
                    "STOP",
                    "PATIENT",
                    "ORGANIZATION",
                    "PROVIDER",
                    "PAYER",
                    "ENCOUNTERCLASS",
                    "CODE",
                    "DESCRIPTION",
                    "BASE_ENCOUNTER_COST",
                    "TOTAL_CLAIM_COST",
                    "PAYER_COVERAGE",
                    "REASONCODE",
                    "REASONDESCRIPTION",
                ],
                enc_rows,
            ),
            "imaging_studies.csv": (
                [
                    "Id",
                    "DATE",
                    "PATIENT",
                    "ENCOUNTER",
                    "SERIES_UID",
                    "BODYSITE_CODE",
                    "BODYSITE_DESCRIPTION",
                    "MODALITY_CODE",
                    "MODALITY_DESCRIPTION",
                    "INSTANCE_UID",
                    "SOP_CODE",
                    "SOP_DESCRIPTION",
                    "PROCEDURE_CODE",
                ],
                img_rows,
            ),
            "observations.csv": (
                [
                    "DATE",
                    "PATIENT",
                    "ENCOUNTER",
                    "CATEGORY",
                    "CODE",
                    "DESCRIPTION",
                    "VALUE",
                    "UNITS",
                    "TYPE",
                ],
                obs_rows,
            ),
            "organizations.csv": (
                [
                    "Id",
                    "NAME",
                    "ADDRESS",
                    "CITY",
                    "STATE",
                    "ZIP",
                    "LAT",
                    "LON",
                    "PHONE",
                    "REVENUE",
                    "UTILIZATION",
                ],
                orgs_rows,
            ),
            "patients.csv": (
                [
                    "Id",
                    "BIRTHDATE",
                    "DEATHDATE",
                    "SSN",
                    "DRIVERS",
                    "PASSPORT",
                    "PREFIX",
                    "FIRST",
                    "MIDDLE",
                    "LAST",
                    "SUFFIX",
                    "MAIDEN",
                    "MARITAL",
                    "RACE",
                    "ETHNICITY",
                    "GENDER",
                    "BIRTHPLACE",
                    "ADDRESS",
                    "CITY",
                    "STATE",
                    "COUNTY",
                    "FIPS",
                    "ZIP",
                    "LAT",
                    "LON",
                    "HEALTHCARE_EXPENSES",
                    "HEALTHCARE_COVERAGE",
                    "INCOME",
                ],
                pat_rows,
            ),
            "procedures.csv": (
                [
                    "START",
                    "STOP",
                    "PATIENT",
                    "ENCOUNTER",
                    "SYSTEM",
                    "CODE",
                    "DESCRIPTION",
                    "BASE_COST",
                    "REASONCODE",
                    "REASONDESCRIPTION",
                ],
                proc_rows,
            ),
            "providers.csv": (
                [
                    "Id",
                    "ORGANIZATION",
                    "NAME",
                    "GENDER",
                    "SPECIALITY",
                    "ADDRESS",
                    "CITY",
                    "STATE",
                    "ZIP",
                    "LAT",
                    "LON",
                    "ENCOUNTERS",
                    "PROCEDURES",
                ],
                prov_rows,
            ),
        }
        for fname, (hdr, body_rows) in specs.items():
            with (csv_dir / fname).open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(hdr)
                writer.writerows(body_rows)
        return csv_dir


class _FakeG2ValhallaClient:
    """Hermetic fake Valhalla client for Gate G2 tests."""

    def check_status(self) -> dict[str, object]:
        return {
            "version": "3.5.1",
            "available_actions": ["locate", "sources_to_targets", "route", "isochrone"],
        }

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        return [
            {
                "edges": [
                    {
                        "correlated_lat": round(float(str(loc["lat"])) + 0.0001, 6),
                        "correlated_lon": round(float(str(loc["lon"])) + 0.0001, 6),
                        "edge": {
                            "access": {"car": True},
                            "classification": {
                                "classification": "residential",
                                "use": "road",
                                "link": False,
                            },
                        },
                    }
                ]
            }
            for loc in locations
        ]

    def sources_to_targets(
        self,
        sources: Sequence[tuple[float, float]],
        targets: Sequence[tuple[float, float]],
    ) -> list[list[dict[str, object]]]:
        rows: list[list[dict[str, object]]] = []
        for slat, slon in sources:
            row_cells: list[dict[str, object]] = []
            for tlat, tlon in targets:
                if (slat, slon) == (tlat, tlon):
                    row_cells.append({"time": 0.0, "distance": 0.0})
                    continue
                hav = haversine_miles(slat, slon, tlat, tlon)
                dist = max(0.2, hav * 1.2)
                row_cells.append({"time": max(30.0, (dist / 25.0) * 3600.0), "distance": dist})
            rows.append(row_cells)
        return rows

    def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        exclude_locations: Sequence[tuple[float, float]] = (),
    ) -> dict[str, object]:
        mid = (
            round((origin[0] + destination[0]) / 2.0, 6),
            round((origin[1] + destination[1]) / 2.0, 6),
        )
        return {"trip": {"legs": [{"shape": encode_polyline([origin, mid, destination], 6)}]}}

    def isochrone(
        self,
        origin: tuple[float, float],
        *,
        contours_minutes: Sequence[int] = (10, 20, 30),
        generalize: int = 250,
        denoise: float = 1.0,
    ) -> dict[str, object]:
        lat, lon = origin
        features: list[dict[str, object]] = []
        for minutes in contours_minutes:
            d = 0.015 * (minutes / 10.0)
            ring = [
                [lon - d, lat - d],
                [lon + d, lat - d],
                [lon + d, lat + d],
                [lon - d, lat + d],
                [lon - d, lat - d],
            ]
            features.append(
                {
                    "type": "Feature",
                    "properties": {"contour": minutes},
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                }
            )
        return {"type": "FeatureCollection", "features": features}


def _prepare_g2_scratch(scratch: Path) -> ClinicRegistry:
    jar_path = scratch / "tools" / "synthea" / "synthea-with-dependencies.jar"
    jar_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr(
            "geography/zipcodes.csv",
            ",USPS,ST,NAME,ZCTA5,LAT,LON\n"
            "0,California,CA,Los Angeles,90012,34.061500,-118.238500\n"
            "1,California,CA,Long Beach,90802,33.770100,-118.193700\n"
            "2,California,CA,Pasadena,91101,34.147800,-118.144500\n",
        )
    pmtiles_path = scratch / "basemap" / "la_mainland.pmtiles"
    pmtiles_path.parent.mkdir(parents=True, exist_ok=True)
    pmtiles_path.write_bytes(b"PMTILES_G2_FAKE" * 50)
    return ClinicRegistry.model_validate(
        json.loads((_REPO_ROOT / "data" / "spatial" / "c1_clinics_mini.json").read_text())
    )


def test_g2_full_pass_and_failure_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cached_tiger: MainlandLaPolygon,
) -> None:
    def _load_cached(_path: Path) -> MainlandLaPolygon:
        return cached_tiger

    monkeypatch.setattr("clinic_atlas.gates.g2.load_mainland_la_polygon", _load_cached)
    monkeypatch.setattr("clinic_atlas.coupling.verify.load_mainland_la_polygon", _load_cached)
    scratch = tmp_path / "scratch"
    registry = _prepare_g2_scratch(scratch)

    report = run_g2(
        repo_root=_REPO_ROOT,
        cohort="mini",
        scratch_override=scratch,
        synthea_runner=_FakeG2SyntheaRunner(registry),
        valhalla_client_factory=_FakeG2ValhallaClient,
        check_committed_mini=False,
        verify_asset_digests=False,
    )
    assert report.passed is True
    assert report.metrics is not None
    assert report.metrics.clinics == 15
    assert report.metrics.coupled_patients == 15
    assert report.metrics.empty_panels == 0
    assert report.timings.total_s <= 60.0

    # Budget exhaustion fails closed even when every check passed.
    over_budget = G2Report(
        cohort_mode="mini",
        results=report.results,
        timings=report.timings,
        metrics=report.metrics,
        budget_seconds=0.0001,
    )
    assert over_budget.passed is False

    # Run 1 vs Run 2 divergence triggers double_run_determinism FAIL.
    divergent = run_g2(
        repo_root=_REPO_ROOT,
        cohort="mini",
        scratch_override=scratch,
        synthea_runner=_FakeG2SyntheaRunner(registry, tamper_run2=True),
        valhalla_client_factory=_FakeG2ValhallaClient,
        check_committed_mini=False,
        verify_asset_digests=False,
    )
    assert divergent.passed is False
    div_by_name = {r.name: r for r in divergent.results}
    assert div_by_name["double_run_determinism"].status == G2CheckStatus.FAIL


def test_g2_hygiene_and_4dec_coord_helpers(tmp_path: Path) -> None:
    clean_json = tmp_path / "clean.json"
    clean_json.write_text('{"clinic_id":"CL-1","panel_size":10}\n', encoding="utf-8")
    assert _scan_json_hygiene(clean_json, check_full_text_tokens=True) == []

    bad_key = tmp_path / "bad_key.json"
    bad_key.write_text('{"copay_amount": 5}\n', encoding="utf-8")
    assert _scan_json_hygiene(bad_key, check_full_text_tokens=False)

    bad_home = tmp_path / "bad_home.json"
    bad_home.write_text('{"note": "/' + 'Users/alice/file.csv"}\n', encoding="utf-8")
    assert _scan_json_hygiene(bad_home, check_full_text_tokens=False)

    bad_uri = tmp_path / "bad_uri.json"
    bad_uri.write_text('{"note": "fi' + 'le:///tmp/x.json"}\n', encoding="utf-8")
    assert _scan_json_hygiene(bad_uri, check_full_text_tokens=False)

    bad_url = tmp_path / "bad_url.json"
    bad_url.write_text('{"note": "https:' + '//example.invalid/x"}\n', encoding="utf-8")
    assert _scan_json_hygiene(bad_url, check_full_text_tokens=False)

    _check_4dec_coords([[[[-118.2437, 34.0522], [-118.24, 34.05]]]])
    with pytest.raises(ValueError, match="exceeds 4 decimals"):
        _check_4dec_coords([[[[-118.24371, 34.0522]]]])
