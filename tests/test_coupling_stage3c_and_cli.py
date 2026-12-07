"""Hermetic offline tests for Stage 3C DuckDB re-aggregation, manifest & CLI verify."""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import duckdb
import pytest
from shapely.geometry import Polygon

from clinic_atlas.clinical.reconciliation import (
    DomainConservationRow,
    EncounterClassBreakdown,
    ProcedureReconciliationAudit,
    ReconciliationBaseline,
    Tier1ClinicReconciliation,
    Tier2CountywideConservation,
)
from clinic_atlas.contracts import (
    MAINLAND_LA_COUNTY_GUARD_RING,
    MAX_C4_BYTES,
    MAX_C5_SHARD_BYTES,
    MAX_C6A_BYTES,
    MAX_C6B_SHARD_BYTES,
    MAX_STATIC_RELEASE_BYTES,
    CityBatchSpec,
    ClinicRegistry,
    SimulationManifest,
    WindowBounds,
    canonical_sha256,
    encode_polyline,
    haversine_miles,
)
from clinic_atlas.coupling.cli import main as coupling_cli_main
from clinic_atlas.coupling.config import (
    CouplingDeterminismError,
    CouplingPaths,
    CouplingReconciliationError,
)
from clinic_atlas.coupling.stage3a import load_mainland_zip_catalog, run_stage3a
from clinic_atlas.coupling.stage3b import (
    build_c6a_peer_matrix,
    build_c6b_route_shards,
    compute_nearest_peers_by_clinic,
    fetch_and_clip_clinic_isochrones,
)
from clinic_atlas.coupling.stage3c import run_stage3c
from clinic_atlas.coupling.verify import (
    run_coupling_preflight,
    verify_coupling_determinism,
)
from clinic_atlas.spatial.tiger import MainlandLaPolygon, load_mainland_la_polygon

_REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cached_tiger() -> MainlandLaPolygon:
    return load_mainland_la_polygon(
        _REPO_ROOT / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
    )


@pytest.fixture(scope="module")
def fast_tiger() -> MainlandLaPolygon:
    return MainlandLaPolygon(geometry=Polygon(MAINLAND_LA_COUNTY_GUARD_RING))


@pytest.fixture(scope="module")
def mini_registry() -> ClinicRegistry:
    return ClinicRegistry.model_validate(
        json.loads((_REPO_ROOT / "data" / "spatial" / "c1_clinics_mini.json").read_text())
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _FakeFullCouplingValhallaClient:
    """Hermetic fake Valhalla client covering all 4 actions for Stage 3C/CLI tests."""

    def __init__(self, *, shift_run2: bool = False) -> None:
        self._shift_run2 = shift_run2

    def check_status(self) -> dict[str, object]:
        return {
            "version": "3.5.1",
            "available_actions": ["locate", "sources_to_targets", "route", "isochrone"],
        }

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        delta = 0.0002 if self._shift_run2 else 0.0001
        out: list[dict[str, object]] = []
        for loc in locations:
            lat = float(str(loc["lat"]))
            lon = float(str(loc["lon"]))
            out.append(
                {
                    "edges": [
                        {
                            "correlated_lat": round(lat + delta, 6),
                            "correlated_lon": round(lon + delta, 6),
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
            )
        return out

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
                sec = max(30.0, (dist / 25.0) * 3600.0)
                if self._shift_run2:
                    sec += 5.0
                row_cells.append({"time": sec, "distance": dist})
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


def _seed_fake_m2_scratch(
    scratch_root: Path,
    registry: ClinicRegistry,
) -> tuple[SimulationManifest, ReconciliationBaseline]:
    """Populate a complete hermetic M2 mini scratch workspace without running Java."""
    jar_path = scratch_root / "tools" / "synthea" / "synthea-with-dependencies.jar"
    jar_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(jar_path, "w") as zf:
        zf.writestr(
            "geography/zipcodes.csv",
            ",USPS,ST,NAME,ZCTA5,LAT,LON\n"
            "0,California,CA,Los Angeles,90012,34.061500,-118.238500\n"
            "1,California,CA,Long Beach,90802,33.770100,-118.193700\n"
            "2,California,CA,Pasadena,91101,34.147800,-118.144500\n",
        )

    pmtiles_path = scratch_root / "basemap" / "la_mainland.pmtiles"
    pmtiles_path.parent.mkdir(parents=True, exist_ok=True)
    pmtiles_path.write_bytes(b"PMTILES_FAKE" * 100)

    clin_dir = scratch_root / "clinical" / "mini"
    clin_dir.mkdir(parents=True, exist_ok=True)
    db_path = clin_dir / "clinical_staging.duckdb"
    con = duckdb.connect(str(db_path))
    try:
        con.execute("SET threads = 1")
        con.execute("SET TimeZone = 'UTC'")
        con.execute(
            """
            CREATE TABLE c1_clinics (
                clinic_id VARCHAR PRIMARY KEY,
                synthea_org_uuid VARCHAR UNIQUE NOT NULL,
                facility_name VARCHAR NOT NULL,
                synthea_city VARCHAR NOT NULL,
                snapped_lat DOUBLE NOT NULL,
                snapped_lon DOUBLE NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE patients (
                id VARCHAR PRIMARY KEY,
                birthdate DATE NOT NULL,
                deathdate DATE,
                gender VARCHAR NOT NULL,
                zip VARCHAR,
                lat DOUBLE,
                lon DOUBLE,
                batch_city VARCHAR NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE encounters (
                id VARCHAR PRIMARY KEY,
                start_ts TIMESTAMPTZ NOT NULL,
                patient VARCHAR NOT NULL,
                organization VARCHAR NOT NULL,
                encounterclass VARCHAR NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE procedures (
                start_ts TIMESTAMPTZ NOT NULL,
                stop_ts TIMESTAMPTZ,
                patient VARCHAR NOT NULL,
                encounter VARCHAR NOT NULL,
                code VARCHAR NOT NULL,
                description VARCHAR NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE observations (
                obs_ts TIMESTAMPTZ NOT NULL,
                patient VARCHAR NOT NULL,
                encounter VARCHAR NOT NULL,
                category VARCHAR,
                code VARCHAR NOT NULL,
                description VARCHAR NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE imaging_studies (
                id VARCHAR PRIMARY KEY,
                study_ts TIMESTAMPTZ NOT NULL,
                patient VARCHAR NOT NULL,
                encounter VARCHAR NOT NULL,
                modality_code VARCHAR,
                modality_description VARCHAR,
                bodysite_code VARCHAR,
                bodysite_description VARCHAR
            )
            """
        )

        for idx, c in enumerate(registry.clinics):
            org_uuid = f"org-{c.clinic_id}"
            con.execute(
                "INSERT INTO c1_clinics VALUES (?, ?, ?, ?, ?, ?)",
                [
                    c.clinic_id,
                    org_uuid,
                    c.facility_name,
                    c.synthea_city,
                    c.snapped_lat,
                    c.snapped_lon,
                ],
            )
            pat_id = f"PAT-{idx:03d}"
            # Include one Seal Beach OC jitter row and one harbor water row.
            if idx == 0:
                plat, plon, pzip = 33.7414, -118.1048, "90740"
            elif idx == 1:
                plat, plon, pzip = 33.688384, -118.15, "90802"
            else:
                plat, plon, pzip = c.snapped_lat, c.snapped_lon, c.zip_code
            con.execute(
                "INSERT INTO patients VALUES (?, DATE '1986-01-01', NULL, ?, ?, ?, ?, ?)",
                [pat_id, "F" if idx % 2 == 0 else "M", pzip, plat, plon, c.synthea_city],
            )
            # Direct C1 encounter + downstream hospital encounter
            e_dir = f"ENC-D-{idx:03d}"
            e_hosp = f"ENC-H-{idx:03d}"
            con.execute(
                "INSERT INTO encounters VALUES "
                "(?, TIMESTAMPTZ '2025-03-15 12:00:00+00', ?, ?, 'wellness')",
                [e_dir, pat_id, org_uuid],
            )
            con.execute(
                "INSERT INTO encounters VALUES "
                "(?, TIMESTAMPTZ '2025-04-15 12:00:00+00', ?, 'org-hosp', 'ambulatory')",
                [e_hosp, pat_id],
            )
            con.execute(
                "INSERT INTO procedures VALUES "
                "(TIMESTAMPTZ '2025-03-15 12:15:00+00', NULL, ?, ?, "
                "'430193006', 'Medication reconciliation')",
                [pat_id, e_dir],
            )
            con.execute(
                "INSERT INTO procedures VALUES "
                "(TIMESTAMPTZ '2025-04-15 12:15:00+00', NULL, ?, ?, "
                "'710824005', 'Assessment of health')",
                [pat_id, e_hosp],
            )
            con.execute(
                "INSERT INTO observations VALUES "
                "(TIMESTAMPTZ '2025-03-15 12:20:00+00', ?, ?, 'laboratory', "
                "'4548-4', 'Hemoglobin A1c')",
                [pat_id, e_dir],
            )
            con.execute(
                "INSERT INTO observations VALUES "
                "(TIMESTAMPTZ '2025-04-15 12:20:00+00', ?, ?, 'laboratory', '2339-0', 'Glucose')",
                [pat_id, e_hosp],
            )
            con.execute(
                "INSERT INTO observations VALUES "
                "(TIMESTAMPTZ '2025-03-15 12:25:00+00', ?, ?, 'vital-signs', "
                "'8302-2', 'Body Height')",
                [pat_id, e_dir],
            )
            con.execute(
                "INSERT INTO imaging_studies VALUES "
                "(?, TIMESTAMPTZ '2025-04-15 12:30:00+00', ?, ?, "
                "'CR', 'Computed Radiography', '39607008', 'Lung')",
                [f"IMG-{idx:03d}", pat_id, e_hosp],
            )

        # Add 1 unempaneled patient with only a downstream encounter (verifies M2->M3 absorption)
        c0 = registry.clinics[0]
        con.execute(
            "INSERT INTO patients VALUES ('PAT-UNEMP', DATE '1990-06-01', NULL, 'F', ?, ?, ?, ?)",
            [c0.zip_code, c0.snapped_lat, c0.snapped_lon, c0.synthea_city],
        )
        con.execute(
            "INSERT INTO encounters VALUES "
            "('ENC-UNEMP', TIMESTAMPTZ '2025-05-01 10:00:00+00', "
            "'PAT-UNEMP', 'org-hosp', 'ambulatory')"
        )
        con.execute(
            "INSERT INTO procedures VALUES "
            "(TIMESTAMPTZ '2025-05-01 10:15:00+00', NULL, 'PAT-UNEMP', 'ENC-UNEMP', "
            "'710824005', 'Assessment of health')"
        )
        con.execute(
            "INSERT INTO observations VALUES "
            "(TIMESTAMPTZ '2025-05-01 10:20:00+00', 'PAT-UNEMP', 'ENC-UNEMP', "
            "'laboratory', '2339-0', 'Glucose')"
        )
    finally:
        con.close()

    c1_sha = canonical_sha256(registry)
    c2_manifest = SimulationManifest(
        run_seed_master=20260500,
        synthea_version="4.0.0",
        reference_cutoff_date=date(2026, 1, 1),
        thread_pool_size=1,
        city_batch_specs=tuple(
            CityBatchSpec(
                synthea_city=city,
                population_size=5,
                seed_s=100 + idx,
                clinician_seed_cs=200 + idx,
            )
            for idx, city in enumerate(sorted({c.synthea_city for c in registry.clinics}))
        ),
        input_clinic_registry_sha256=c1_sha,
        table_row_counts={
            "conditions": 0,
            "encounters": 31,
            "imaging_studies": 15,
            "observations": 46,
            "organizations": 16,
            "patients": 16,
            "procedures": 31,
            "providers": 15,
        },
        output_table_hashes={
            t: "a" * 64
            for t in (
                "conditions",
                "encounters",
                "imaging_studies",
                "observations",
                "organizations",
                "patients",
                "procedures",
                "providers",
            )
        },
    )
    (clin_dir / "c2_simulation_manifest.json").write_text(
        json.dumps(c2_manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    m2_rec = ReconciliationBaseline(
        cohort_mode="mini",
        window_bounds=WindowBounds(
            window_start_date=date(2024, 1, 1), window_end_date=date(2026, 1, 1)
        ),
        input_clinic_registry_sha256=c1_sha,
        c2_manifest_sha256=canonical_sha256(c2_manifest),
        encounter_class_breakdown=(
            EncounterClassBreakdown(
                encounterclass="ambulatory",
                direct_c1_24m=0,
                downstream_empaneled_24m=15,
                unempaneled_non_c1_24m=1,
                total_24m=16,
            ),
            EncounterClassBreakdown(
                encounterclass="wellness",
                direct_c1_24m=15,
                downstream_empaneled_24m=0,
                unempaneled_non_c1_24m=0,
                total_24m=15,
            ),
        ),
        tier1_clinics=tuple(
            Tier1ClinicReconciliation(
                clinic_id=c.clinic_id,
                synthea_city=c.synthea_city,
                panel_size=1,
                direct_encounters_24m=1,
                direct_procedures_24m=1,
                direct_labs_24m=1,
                direct_imaging_24m=0,
                downstream_referrals_24m=1,
                downstream_procedures_24m=1,
                downstream_imaging_24m=1,
                rollup_sha256="b" * 64,
            )
            for c in registry.clinics
        ),
        tier2_countywide=Tier2CountywideConservation(
            total_staged_patients=16,
            empaneled_patients=15,
            unempaneled_patients=1,
            encounters_24m=DomainConservationRow(
                direct_c1_24m=15,
                downstream_empaneled_24m=15,
                unempaneled_non_c1_24m=1,
                staged_24m_grand_total=31,
            ),
            procedures_24m_raw=DomainConservationRow(
                direct_c1_24m=15,
                downstream_empaneled_24m=15,
                unempaneled_non_c1_24m=1,
                staged_24m_grand_total=31,
            ),
            procedures_24m_reconciled=DomainConservationRow(
                direct_c1_24m=15,
                downstream_empaneled_24m=15,
                unempaneled_non_c1_24m=1,
                staged_24m_grand_total=31,
            ),
            procedure_audit_direct=ProcedureReconciliationAudit(
                raw_24m_rows=15,
                collapsed_duplicate_rows=0,
                reconciled_24m_rows=15,
                routine_screening_or_counseling_24m=15,
                clinical_intervention_24m=0,
            ),
            procedure_audit_total=ProcedureReconciliationAudit(
                raw_24m_rows=31,
                collapsed_duplicate_rows=0,
                reconciled_24m_rows=31,
                routine_screening_or_counseling_24m=31,
                clinical_intervention_24m=0,
            ),
            labs_24m=DomainConservationRow(
                direct_c1_24m=15,
                downstream_empaneled_24m=15,
                unempaneled_non_c1_24m=1,
                staged_24m_grand_total=31,
            ),
            imaging_24m=DomainConservationRow(
                direct_c1_24m=0,
                downstream_empaneled_24m=15,
                unempaneled_non_c1_24m=0,
                staged_24m_grand_total=15,
            ),
            null_encounter_audit_counts={"procedures": 0},
            stripped_non_clinical_column_count=19,
            unexpected_csv_count=0,
        ),
    )
    (clin_dir / "reconciliation_baseline.json").write_text(
        json.dumps(m2_rec.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return c2_manifest, m2_rec


def test_stage3c_read_only_m2_zero_delta_and_manifest_ceilings(
    tmp_path: Path,
    cached_tiger: MainlandLaPolygon,
    mini_registry: ClinicRegistry,
) -> None:
    scratch = tmp_path / "scratch"
    registry = mini_registry
    _, m2_rec = _seed_fake_m2_scratch(scratch, registry)
    m2_db = scratch / "clinical" / "mini" / "clinical_staging.duckdb"
    m2_before = _sha256_file(m2_db)

    paths = CouplingPaths.resolve(
        _REPO_ROOT,
        scratch_override=scratch,
        primary_scratch_override=scratch,
    )
    tiger = cached_tiger
    zip_catalog = load_mainland_zip_catalog(paths.synthea_jar_path, tiger)
    client = _FakeFullCouplingValhallaClient()

    s3a = run_stage3a(m2_db, registry, tiger, zip_catalog, client)
    c6a, c6a_tel = build_c6a_peer_matrix(registry, client)
    peers = compute_nearest_peers_by_clinic(registry, c6a)
    c6b, c6b_tel = build_c6b_route_shards(registry, peers, client)
    isos = {
        c.clinic_id: fetch_and_clip_clinic_isochrones(c, tiger, client) for c in registry.clinics
    }

    res = run_stage3c(
        paths=paths,
        cohort="mini",
        registry=registry,
        c1_sha256=canonical_sha256(registry),
        c2_sha256=m2_rec.c2_manifest_sha256,
        pmtiles_sha256="c" * 64,
        pmtiles_bytes=paths.pmtiles_path.stat().st_size,
        valhalla_version="3.5.1",
        stage3a_result=s3a,
        c6a_matrix=c6a,
        c6a_telemetry=c6a_tel,
        c6b_shards=c6b,
        c6b_telemetry=c6b_tel,
        nearest_peers_by_clinic=peers,
        raw_isochrones_by_clinic=isos,
        m2_reconciliation=m2_rec,
    )

    assert _sha256_file(m2_db) == m2_before  # M2 DuckDB strictly read-only
    rec = res.reconciliation
    assert rec.empty_panel_count == 0
    assert rec.tier2_patients_coupled == 16
    assert rec.tier2_encounters.delta == 0
    assert rec.tier2_encounters.post_coupling_total_24m == 31
    assert rec.tier2_procedures.post_coupling_total_24m == 31
    assert rec.tier2_labs.post_coupling_total_24m == 31
    assert rec.tier2_imaging.post_coupling_total_24m == 15

    bm = res.build_manifest
    assert bm.c4_artifact.bytes < MAX_C4_BYTES
    assert bm.max_c5_shard_bytes < MAX_C5_SHARD_BYTES
    assert bm.c6a_artifact.bytes < MAX_C6A_BYTES
    assert bm.max_c6b_shard_bytes < MAX_C6B_SHARD_BYTES
    assert bm.total_static_release_bytes < MAX_STATIC_RELEASE_BYTES

    # Drift detection: tamper M2 ReconciliationBaseline total and expect failure.
    bad_rec = m2_rec.model_copy(
        update={
            "tier2_countywide": m2_rec.tier2_countywide.model_copy(
                update={
                    "imaging_24m": DomainConservationRow(
                        direct_c1_24m=0,
                        downstream_empaneled_24m=99,
                        unempaneled_non_c1_24m=0,
                        staged_24m_grand_total=99,
                    )
                }
            )
        }
    )
    with pytest.raises(CouplingReconciliationError, match="ReconciliationBaseline"):
        run_stage3c(
            paths=paths,
            cohort="mini",
            registry=registry,
            c1_sha256=canonical_sha256(registry),
            c2_sha256=m2_rec.c2_manifest_sha256,
            pmtiles_sha256="c" * 64,
            pmtiles_bytes=paths.pmtiles_path.stat().st_size,
            valhalla_version="3.5.1",
            stage3a_result=s3a,
            c6a_matrix=c6a,
            c6a_telemetry=c6a_tel,
            c6b_shards=c6b,
            c6b_telemetry=c6b_tel,
            nearest_peers_by_clinic=peers,
            raw_isochrones_by_clinic=isos,
            m2_reconciliation=bad_rec,
        )


def test_coupling_verify_determinism_and_cli_fail_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fast_tiger: MainlandLaPolygon,
    mini_registry: ClinicRegistry,
) -> None:
    def _load_cached(_path: Path) -> MainlandLaPolygon:
        return fast_tiger

    monkeypatch.setattr(
        "clinic_atlas.coupling.verify.load_mainland_la_polygon",
        _load_cached,
    )
    scratch = tmp_path / "scratch"
    registry = mini_registry
    _seed_fake_m2_scratch(scratch, registry)

    preflight = run_coupling_preflight(
        _REPO_ROOT,
        "mini",
        valhalla_client=_FakeFullCouplingValhallaClient(),
        scratch_override=scratch,
        primary_scratch_override=scratch,
        verify_asset_digests=False,
    )
    assert preflight.clinic_count == 15

    monkeypatch.setenv("CLINIC_ATLAS_SCRATCH_DIR", str(scratch))
    verify_ok = verify_coupling_determinism(
        _REPO_ROOT,
        "mini",
        valhalla_client_factory=_FakeFullCouplingValhallaClient,
        scratch_override=scratch,
        check_committed_mini=False,
        verify_asset_digests=False,
    )
    assert verify_ok.clinic_count == 15
    assert "build_manifest" in verify_ok.double_run_sha256s

    # Test CLI preflight failure path deterministically without opening a live socket.
    empty_scratch = tmp_path / "empty_scratch"
    empty_scratch.mkdir()
    monkeypatch.setenv("CLINIC_ATLAS_SCRATCH_DIR", str(empty_scratch))
    assert coupling_cli_main(["preflight", "--cohort", "mini"]) == 1


def test_coupling_verify_detects_run2_divergence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fast_tiger: MainlandLaPolygon,
    mini_registry: ClinicRegistry,
) -> None:
    def _load_cached(_path: Path) -> MainlandLaPolygon:
        return fast_tiger

    monkeypatch.setattr(
        "clinic_atlas.coupling.verify.load_mainland_la_polygon",
        _load_cached,
    )
    scratch = tmp_path / "scratch_div"
    registry = mini_registry
    _seed_fake_m2_scratch(scratch, registry)

    calls = 0

    def _diverging_factory() -> _FakeFullCouplingValhallaClient:
        nonlocal calls
        calls += 1
        return _FakeFullCouplingValhallaClient(shift_run2=(calls > 1))

    monkeypatch.setenv("CLINIC_ATLAS_SCRATCH_DIR", str(scratch))
    with pytest.raises(CouplingDeterminismError, match="diverged"):
        verify_coupling_determinism(
            _REPO_ROOT,
            "mini",
            valhalla_client_factory=_diverging_factory,
            scratch_override=scratch,
            check_committed_mini=False,
            verify_asset_digests=False,
        )
