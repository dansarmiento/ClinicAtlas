"""Fast hermetic offline tests (<0.5s) for Gate G4 release, security/PII & latency checks."""

from __future__ import annotations

import csv as py_csv
import hashlib
import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

from tests.conftest import make_clinic_registry

from clinic_atlas.clinical.config import CohortMode
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.reconciliation import build_and_verify_reconciliation_baseline
from clinic_atlas.clinical.rollups import compute_clinical_rollups
from clinic_atlas.clinical.staging import EXPECTED_RAW_HEADERS, stage_synthea_batches_to_duckdb
from clinic_atlas.clinical.synthea import (
    C1ProviderMapping,
    SyntheaBatchResult,
    build_c1_provider_mappings,
    plan_city_batches,
    validate_batch_csv_quarantine,
)
from clinic_atlas.contracts import (
    CatchmentBand,
    ClinicSummaryGeoJSON,
    PeerMatrixPack,
    SpatialCouplingRow,
    SpatialCouplingTable,
    canonical_sha256,
    haversine_miles,
)
from clinic_atlas.coupling.config import CouplingPaths
from clinic_atlas.coupling.stage3a import Stage3AResult, Stage3ATelemetry
from clinic_atlas.coupling.stage3b import (
    build_c6a_peer_matrix,
    build_c6b_route_shards,
    compute_nearest_peers_by_clinic,
    fetch_and_clip_all_isochrones,
)
from clinic_atlas.coupling.stage3c import run_stage3c
from clinic_atlas.gates.g4 import (
    G4CheckStatus,
    G4LatencyReport,
    G4LatencyStats,
    format_js_fixed1,
    load_synthea_pii_sets,
    nearest_rank_percentile,
    run_g4,
    scan_text_for_pii_and_security,
    summarize_latencies,
)
from clinic_atlas.spatial.tiger import load_mainland_la_polygon

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _FakeHermeticValhalla:
    def check_status(self) -> dict[str, object]:
        return {
            "version": "3.5.1",
            "available_actions": ["locate", "sources_to_targets", "route", "isochrone"],
        }

    def locate_batch(self, locations: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        _ = locations
        raise NotImplementedError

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
                dist = haversine_miles(slat, slon, tlat, tlon) * 1.22
                row_cells.append({"time": (dist / 28.0) * 3600.0, "distance": dist})
            rows.append(row_cells)
        return rows

    def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        exclude_locations: Sequence[tuple[float, float]] = (),
    ) -> dict[str, object]:
        _ = exclude_locations
        from clinic_atlas.contracts import encode_polyline

        mid = ((origin[0] + destination[0]) / 2.0, (origin[1] + destination[1]) / 2.0)
        return {
            "trip": {"legs": [{"shape": encode_polyline([origin, mid, destination], precision=6)}]}
        }

    def isochrone(
        self,
        origin: tuple[float, float],
        *,
        contours_minutes: Sequence[int] = (10, 20, 30),
        generalize: int = 250,
        denoise: float = 1.0,
    ) -> dict[str, object]:
        _ = (generalize, denoise)
        lat, lon = origin
        features: list[dict[str, object]] = []
        for idx, mins in enumerate(contours_minutes):
            r = 0.015 * (idx + 1)
            ring = [
                [lon - r, lat - r],
                [lon + r, lat - r],
                [lon + r, lat + r],
                [lon - r, lat + r],
                [lon - r, lat - r],
            ]
            features.append(
                {
                    "type": "Feature",
                    "properties": {"contour": mins},
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                }
            )
        return {"type": "FeatureCollection", "features": features}


def test_nearest_rank_percentile_and_latency_summary() -> None:
    vals = [10.0 * i for i in range(1, 21)]
    assert nearest_rank_percentile(vals, 95.0) == 190.0
    assert nearest_rank_percentile(vals, 50.0) == 100.0
    stats = summarize_latencies(vals)
    assert stats.count == 20
    assert stats.p95_ms == 190.0
    assert format_js_fixed1(195 / 60.0) == "3.3"
    assert format_js_fixed1(141 / 60.0) == "2.4"


def test_g4_hermetic_all_checks_and_fail_closed_tamper_guards(tmp_path: Path) -> None:
    """Verify Gate G4 pass + fail-closed invariants across manifest, PII, security & latency."""
    repo = tmp_path / "repo"
    scratch = tmp_path / "scratch"
    (repo / "src" / "clinic_atlas").mkdir(parents=True)
    (repo / "manifests").mkdir(parents=True)
    (repo / "data" / "spatial" / "synthea" / "mini").mkdir(parents=True)
    (repo / "data" / "spatial" / "basemap").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname='clinic-atlas'\n", encoding="utf-8")

    tiger_src = _REPO_ROOT / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
    tiger_dst = repo / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
    shutil.copy2(tiger_src, tiger_dst)
    tiger = load_mainland_la_polygon(tiger_dst)
    style_bytes = b'{"version":8,"sources":{},"layers":[]}\n'
    (repo / "data" / "spatial" / "basemap" / "style.json").write_bytes(style_bytes)

    registry = make_clinic_registry("mini")
    (repo / "data" / "spatial" / "c1_clinics_mini.json").write_text(
        json.dumps(registry.model_dump(mode="json")), encoding="utf-8"
    )

    fac_dir = repo / "data" / "spatial" / "synthea" / "mini"
    fac_header = [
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
    pc_csv = fac_dir / "primary_care_facilities.csv"
    uc_csv = fac_dir / "urgent_care_facilities.csv"
    for target, ptype, cat in ((pc_csv, "00-04", "21-01"), (uc_csv, "12-70", "")):
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = py_csv.writer(handle)
            writer.writerow(fac_header)
            for idx, clinic in enumerate(registry.clinics):
                writer.writerow(
                    [
                        clinic.clinic_id,
                        f"190000{idx:04d}",
                        clinic.facility_name,
                        clinic.address,
                        clinic.synthea_city,
                        "CA",
                        clinic.zip_code,
                        "037",
                        f"{clinic.snapped_lat:.6f}",
                        f"{clinic.snapped_lon:.6f}",
                        "213-555-0100",
                        ptype,
                        cat,
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                    ]
                )
    mappings: tuple[C1ProviderMapping, ...] = build_c1_provider_mappings(registry, pc_csv, uc_csv)

    jar_path = scratch / "tools" / "synthea" / "synthea-with-dependencies.jar"
    jar_path.parent.mkdir(parents=True, exist_ok=True)
    jar_bytes = b"SYNTHEA_HERMETIC_JAR"
    jar_path.write_bytes(jar_bytes)
    pm_path = scratch / "basemap" / "la_mainland.pmtiles"
    pm_path.parent.mkdir(parents=True, exist_ok=True)
    pm_bytes = b"PMTILES_HERMETIC_TEST_DATA"
    pm_path.write_bytes(pm_bytes)

    assets_spec: list[tuple[str, str, str, bytes]] = [
        ("hcai_cdph_clinics_csv", "raw/hcai/cdph_licensed_clinics.csv", "sha256", b"hcai\n"),
        (
            "orbstack_valhalla_image",
            "containers/valhalla_image_digest.txt",
            "oci_digest",
            b"sha256:abc\n",
        ),
        ("protomaps_pmtiles_build", "basemap/la_mainland.pmtiles", "sha256", pm_bytes),
        ("socal_osm_pbf", "raw/osm/socal-latest.osm.pbf", "sha256", b"osm\n"),
        ("synthea_ca_demographics_csv", "raw/synthea/ca_la_demographics.csv", "sha256", b"demo\n"),
        ("synthea_jar", "tools/synthea/synthea-with-dependencies.jar", "sha256", jar_bytes),
        (
            "tiger_la_mainland_polygon",
            "raw/tiger/la_county_mainland_no_islands.geojson",
            "sha256",
            tiger_src.read_bytes(),
        ),
    ]
    manifest_assets: list[dict[str, object]] = []
    for aid, rel, kind, content in assets_spec:
        p = scratch / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        digest = (
            f"sha256:{_sha256_bytes(content)}" if kind == "oci_digest" else _sha256_bytes(content)
        )
        meta: dict[str, str] = {"bytes": str(len(content))}
        if aid == "synthea_jar":
            meta["synthea_version"] = "v4.0.0"
        elif aid == "orbstack_valhalla_image":
            meta = {"valhalla_version": "3.5.1"}
        manifest_assets.append(
            {
                "asset_id": aid,
                "status": "LOCKED",
                "required_by_milestone": "M1",
                "digest_kind": kind,
                "sha256": digest,
                "source_url": "https:" + "//example.invalid/asset",
                "acquired_date": "2026-12-06",
                "expected_scratch_relpath": rel,
                "description": aid,
                "metadata": meta,
            }
        )
    manifest_assets.sort(key=lambda item: str(item["asset_id"]))
    lock_bytes = json.dumps(
        {
            "schema_version": "1.0",
            "active_milestone": "M5",
            "reference_cutoff_date": "2026-01-01",
            "run_seed_master": 20260500,
            "thread_pool_size": 1,
            "python_version": "3.12.16",
            "uv_min_version": ">=0.13.10",
            "scratch_dir_env_var": "CLINIC_ATLAS_SCRATCH_DIR",
            "assets": manifest_assets,
        },
        indent=2,
    ).encode("utf-8")
    (repo / "manifests" / "input_lock.json").write_bytes(lock_bytes)
    lock_sha = _sha256_bytes(lock_bytes)

    batches = plan_city_batches(registry, patients_per_clinic=70)
    assert sum(b.population_size for b in batches) == 1050
    batch = batches[0]
    csv_dir = scratch / "clinical" / "mini" / "synthea_batches" / "los_angeles" / "output" / "csv"
    csv_dir.mkdir(parents=True, exist_ok=True)

    sample_pat_uuid = "11111111-2222-3333-4444-555555555555"
    sample_ssn = "987-65-4321"
    sample_full_name = "Zelda999 Testpatient888"

    p_rows: list[list[str]] = []
    e_rows: list[list[str]] = []
    prov_rows: list[list[str]] = [
        [
            "33333333-2222-3333-4444-000000000001",
            mappings[0].synthea_org_uuid,
            "Dr. Jordan Lee",
            "M",
            "GENERAL PRACTICE",
            "100 Main St",
            batch.synthea_city,
            "CA",
            "90012",
            f"{mappings[0].snapped_lat:.6f}",
            f"{mappings[0].snapped_lon:.6f}",
            "1050",
            "0",
        ]
    ]
    org_rows: list[list[str]] = [
        [
            m.synthea_org_uuid,
            m.facility_name,
            "100 Main St",
            m.synthea_city,
            "CA",
            "90012",
            f"{m.snapped_lat:.6f}",
            f"{m.snapped_lon:.6f}",
            "000-000-0000",
            "1000.00",
            "70",
        ]
        for m in mappings
    ]

    for idx in range(1050):
        m = mappings[idx % 15]
        pid = sample_pat_uuid if idx == 0 else f"11111111-2222-3333-4444-{idx:012d}"
        ssn = sample_ssn if idx == 0 else f"900-{idx // 100:02d}-{idx % 10000:04d}"
        first = "Zelda999" if idx == 0 else f"Pat{idx}"
        last = "Testpatient888" if idx == 0 else f"User{idx}"
        p_rows.append(
            [
                pid,
                "1985-04-12",
                "",
                ssn,
                f"CA99{idx:06d}",
                f"P{idx:07d}",
                "Ms.",
                first,
                "M",
                last,
                "",
                "",
                "S",
                "white",
                "hispanic",
                "F",
                "Los Angeles  California  US",
                "10 Oak St",
                batch.synthea_city,
                "California",
                "Los Angeles County",
                "037",
                "90012",
                f"{m.snapped_lat:.6f}",
                f"{m.snapped_lon:.6f}",
                "100.00",
                "200.00",
                "50000",
            ]
        )
        e_rows.append(
            [
                f"22222222-2222-3333-4444-{idx:012d}",
                "2025-05-01T10:00:00Z",
                "2025-05-01T10:30:00Z",
                pid,
                m.synthea_org_uuid,
                "33333333-2222-3333-4444-000000000001",
                "payer-0001",
                "wellness",
                "162673000",
                "General exam",
                "0.00",
                "0.00",
                "0.00",
                "",
                "",
            ]
        )

    table_data: dict[str, list[list[str]]] = {
        "patients": p_rows,
        "organizations": org_rows,
        "providers": prov_rows,
        "encounters": e_rows,
        "procedures": [],
        "observations": [],
        "imaging_studies": [],
        "conditions": [],
    }
    for table, header in EXPECTED_RAW_HEADERS.items():
        with (csv_dir / f"{table}.csv").open("w", encoding="utf-8", newline="") as fh:
            w = py_csv.writer(fh)
            w.writerow(header)
            w.writerows(table_data[table])

    batch_results = (
        SyntheaBatchResult(
            batch=batch,
            csv_dir=csv_dir,
            csv_paths=validate_batch_csv_quarantine(csv_dir),
        ),
    )
    clinical_db = scratch / "clinical" / "mini" / "clinical_staging.duckdb"
    c2_manifest, staging_audit = stage_synthea_batches_to_duckdb(
        db_path=clinical_db,
        registry=registry,
        provider_mappings=mappings,
        batch_results=batch_results,
        synthea_version="4.0.0",
    )
    c1_sha = canonical_sha256(registry)
    with DuckDbSession(clinical_db) as sess:
        rollups = compute_clinical_rollups(sess, registry, registry_sha256=c1_sha)
        m2_rec = build_and_verify_reconciliation_baseline(
            sess, registry, c2_manifest, staging_audit, rollups
        )
    (scratch / "clinical" / "mini" / "c2_simulation_manifest.json").write_text(
        json.dumps(c2_manifest.model_dump(mode="json")), encoding="utf-8"
    )

    coupling_paths = CouplingPaths.resolve(
        repo, scratch_override=scratch, primary_scratch_override=scratch
    )
    fake_v = _FakeHermeticValhalla()
    c6a, c6a_tel = build_c6a_peer_matrix(registry, fake_v)
    peers = compute_nearest_peers_by_clinic(registry, c6a)
    c6b_shards, c6b_tel = build_c6b_route_shards(registry, peers, fake_v)
    raw_isos = fetch_and_clip_all_isochrones(registry.clinics, tiger, fake_v)

    c3_rows: list[SpatialCouplingRow] = []
    for idx in range(1050):
        clinic = registry.clinics[idx % 15]
        c3_rows.append(
            SpatialCouplingRow(
                patient_id=p_rows[idx][0],
                raw_home_lat=clinic.snapped_lat,
                raw_home_lon=clinic.snapped_lon,
                snapped_home_lat=clinic.snapped_lat,
                snapped_home_lon=clinic.snapped_lon,
                assigned_clinic_id=clinic.clinic_id,
                drive_seconds=300,
                drive_tenths_mile=25,
                catchment_band=CatchmentBand.BAND_0_10,
                reassigned_from_straight_line=False,
                tie_band_allocated=False,
            )
        )
    c3_table = SpatialCouplingTable(rows=tuple(sorted(c3_rows, key=lambda r: r.patient_id)))
    s3a_res = Stage3AResult(
        coupling_table=c3_table,
        telemetry=Stage3ATelemetry(
            total_patients=1050,
            primary_snapped_count=1050,
            zip_fallback_count=0,
            city_fallback_count=0,
            raw_outside_tiger_count=0,
            raw_outside_guard_ring_count=0,
            zero_drive_seconds_clamped_count=0,
            reassigned_from_straight_line_count=0,
            tie_band_allocated_count=0,
            anti_starvation_repair_count=0,
        ),
    )
    stage3c_res = run_stage3c(
        paths=coupling_paths,
        cohort="mini",
        registry=registry,
        c1_sha256=c1_sha,
        c2_sha256=canonical_sha256(c2_manifest),
        pmtiles_sha256=_sha256_bytes(pm_bytes),
        pmtiles_bytes=len(pm_bytes),
        valhalla_version="3.5.1",
        stage3a_result=s3a_res,
        c6a_matrix=c6a,
        c6a_telemetry=c6a_tel,
        c6b_shards=c6b_shards,
        c6b_telemetry=c6b_tel,
        nearest_peers_by_clinic=peers,
        raw_isochrones_by_clinic=raw_isos,
        m2_reconciliation=m2_rec,
    )

    bundle = scratch / "web_bundle" / "mini"
    (bundle / "assets").mkdir(parents=True)
    (bundle / "basemap" / "sprites").mkdir(parents=True)
    (bundle / "basemap" / "glyphs").mkdir(parents=True)
    (bundle / "index.html").write_text("<!doctype html><html></html>\n", encoding="utf-8")
    (bundle / "assets" / "app.js").write_text("console.log('ok');\n", encoding="utf-8")
    (bundle / "assets" / "app.css").write_text("body{margin:0}\n", encoding="utf-8")
    (bundle / "assets" / "maplibre-gl-worker.js").write_text("self;\n", encoding="utf-8")
    (bundle / "basemap" / "style.json").write_bytes(style_bytes)
    (bundle / "basemap" / "la_mainland.pmtiles").write_bytes(pm_bytes)
    (bundle / "basemap" / "sprites" / "light.json").write_text("{}\n", encoding="utf-8")
    shutil.copytree(scratch / "coupling" / "mini", bundle / "data")
    for extra in (
        "c3_spatial_coupling.json",
        "coupling_staging.duckdb",
        "reconciliation_coupling.json",
    ):
        p_ext = bundle / "data" / extra
        if p_ext.exists():
            p_ext.unlink()

    def _seal_manifest() -> Path:
        entries: list[dict[str, object]] = []
        for f in sorted(bundle.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(bundle).as_posix()
            if rel == "release_manifest.json":
                continue
            raw = f.read_bytes()
            entries.append({"relpath": rel, "bytes": len(raw), "sha256": _sha256_bytes(raw)})
        entries.sort(key=lambda entry: str(entry["relpath"]))
        tree_str = "".join(f"{entry['sha256']}  {entry['relpath']}\n" for entry in entries)
        rm_payload: dict[str, object] = {
            "schema_version": "1.0",
            "cohort_mode": "mini",
            "reference_cutoff_date": "2026-01-01",
            "run_seed_master": 20260500,
            "thread_pool_size": 1,
            "input_lock_sha256": lock_sha,
            "coupling_build_manifest_sha256": _sha256_bytes(
                (bundle / "data" / "build_manifest.json").read_bytes()
            ),
            "total_files": len(entries),
            "total_bytes_excluding_manifest": sum(int(str(entry["bytes"])) for entry in entries),
            "bundle_tree_sha256": _sha256_bytes(tree_str.encode("utf-8")),
            "files": entries,
        }
        rm_p = bundle / "release_manifest.json"
        rm_p.write_text(json.dumps(rm_payload, indent=2) + "\n", encoding="utf-8")
        return rm_p

    rm_path = _seal_manifest()

    def _passing_latency(
        _b: Path,
        _c: CohortMode,
        _c4: ClinicSummaryGeoJSON,
        _c6a: PeerMatrixPack,
    ) -> G4LatencyReport:
        return G4LatencyReport(
            boot_ms=420.0,
            s1_drawer_stats=G4LatencyStats(
                count=10, min_ms=12.0, p50_ms=25.0, p95_ms=45.0, max_ms=50.0
            ),
            s2_all_stats=G4LatencyStats(
                count=10, min_ms=5.0, p50_ms=10.0, p95_ms=22.0, max_ms=25.0
            ),
            s2_polyline_stats=G4LatencyStats(
                count=10, min_ms=5.0, p50_ms=10.0, p95_ms=22.0, max_ms=25.0
            ),
            s2_matrix_only_stats=None,
            pmtiles_206_requests=6,
        )

    ok_report = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_passing_latency,
    )
    assert ok_report.passed, [r for r in ok_report.results if r.status == G4CheckStatus.FAIL]
    assert ok_report.metrics is not None
    assert ok_report.metrics.pii_patients_loaded == 1050
    assert stage3c_res.build_manifest.total_static_release_bytes > 0

    # Fail-closed 1: Untracked file inside bundle triggers si_ceilings_and_release_manifest
    untracked = bundle / "assets" / "extra.txt"
    untracked.write_text("stray\n", encoding="utf-8")
    rep_untracked = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_passing_latency,
    )
    assert not rep_untracked.passed
    assert any(
        r.name == "si_ceilings_and_release_manifest" and r.status == G4CheckStatus.FAIL
        for r in rep_untracked.results
    )
    untracked.unlink()

    # Fail-closed 2: Real Synthea SSN / UUID / full-name leak is caught & strictly redacted
    orig_css = (bundle / "assets" / "app.css").read_text("utf-8")
    (bundle / "assets" / "app.css").write_text(
        f"/* {sample_ssn} {sample_pat_uuid} {sample_full_name} */\n",
        encoding="utf-8",
    )
    _seal_manifest()
    rep_pii = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_passing_latency,
    )
    pii_res = next(
        r for r in rep_pii.results if r.name == "doc07_security_privacy_zero_billing_sweep"
    )
    assert pii_res.status == G4CheckStatus.FAIL
    assert "synthea_ssn(1)" in pii_res.detail
    assert "synthea_patient_uuid(1)" in pii_res.detail
    assert "synthea_full_name(1)" in pii_res.detail
    assert sample_ssn not in pii_res.detail
    assert sample_pat_uuid not in pii_res.detail
    assert sample_full_name not in pii_res.detail

    # Fail-closed 3: Secret / billing / home leak
    (bundle / "assets" / "app.css").write_text(
        "/* " + "AI" + "za" + "0" * 35 + " /" + "Us" + "ers/alice/x copay */\n",
        encoding="utf-8",
    )
    _seal_manifest()
    rep_sec = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_passing_latency,
    )
    sec_res = next(
        r for r in rep_sec.results if r.name == "doc07_security_privacy_zero_billing_sweep"
    )
    assert sec_res.status == G4CheckStatus.FAIL
    assert "google_api_key(1)" in sec_res.detail
    assert "local_home_path(1)" in sec_res.detail
    assert "billing_token(1)" in sec_res.detail
    (bundle / "assets" / "app.css").write_text(orig_css, encoding="utf-8")
    _seal_manifest()

    # Fail-closed 4: Repo-root heavy artifact fails preflight_and_locked_inputs
    stray_pm = repo / "stray.pmtiles"
    stray_pm.write_bytes(b"bad")
    rep_repo = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_passing_latency,
    )
    assert any(
        r.name == "preflight_and_locked_inputs" and r.status == G4CheckStatus.FAIL
        for r in rep_repo.results
    )
    stray_pm.unlink()

    # Fail-closed 5: Tampered release_manifest.json SHA fails si_ceilings_and_release_manifest
    rm_obj = json.loads(rm_path.read_text("utf-8"))
    rm_obj["bundle_tree_sha256"] = "f" * 64
    rm_path.write_text(json.dumps(rm_obj), encoding="utf-8")
    rep_tamper = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_passing_latency,
    )
    assert any(
        r.name == "si_ceilings_and_release_manifest" and r.status == G4CheckStatus.FAIL
        for r in rep_tamper.results
    )
    _seal_manifest()

    # Fail-closed 6: S2 p95 latency >= 50 ms fails playwright_subpath_206_and_latency_budgets
    def _slow_s2(
        _b: Path,
        _c: CohortMode,
        _c4: ClinicSummaryGeoJSON,
        _c6a: PeerMatrixPack,
    ) -> G4LatencyReport:
        return G4LatencyReport(
            boot_ms=500.0,
            s1_drawer_stats=G4LatencyStats(
                count=10, min_ms=10.0, p50_ms=20.0, p95_ms=40.0, max_ms=45.0
            ),
            s2_all_stats=G4LatencyStats(
                count=10, min_ms=5.0, p50_ms=10.0, p95_ms=52.0, max_ms=55.0
            ),
            s2_polyline_stats=G4LatencyStats(
                count=10, min_ms=5.0, p50_ms=10.0, p95_ms=52.0, max_ms=55.0
            ),
            s2_matrix_only_stats=None,
            pmtiles_206_requests=6,
        )

    rep_slow = run_g4(
        repo_root=repo,
        cohort="mini",
        bundle_dir_override=bundle,
        scratch_override=scratch,
        latency_runner=_slow_s2,
    )
    assert any(
        r.name == "playwright_subpath_206_and_latency_budgets" and r.status == G4CheckStatus.FAIL
        for r in rep_slow.results
    )

    # C6b opaque encoded polyline @rCM` passes while non-polyline metadata still fails closed.
    pii_sets = load_synthea_pii_sets(scratch / "clinical" / "mini" / "synthea_batches")
    c6b_payload: dict[str, object] = {
        "cohort_mode": "mini",
        "origin_clinic_id": "CL-0001",
        "polyline_precision": 5,
        "peer_polylines": {"CL-0002": "Un@CFELGVi@rBe@rCM`BIrB"},
    }
    assert (
        scan_text_for_pii_and_security(
            "data/c6b/CL-0001.json",
            json.dumps(c6b_payload),
            pii_sets,
            str(scratch),
        )
        == []
    )
    c6b_payload["note"] = "copay"
    bad_c6b_hits = scan_text_for_pii_and_security(
        "data/c6b/CL-0001.json",
        json.dumps(c6b_payload),
        pii_sets,
        str(scratch),
    )
    assert "data/c6b/CL-0001.json:billing_token(1)" in bad_c6b_hits


def test_g4_pii_sweep_catches_unicode_multitoken_and_uppercase_names_redacted(
    tmp_path: Path,
) -> None:
    batches_dir = tmp_path / "synthea_batches"
    csv_dir = batches_dir / "la" / "output" / "csv"
    csv_dir.mkdir(parents=True)

    sample_patients = (
        ("José123", "García456"),
        ("Maria789", "De La Cruz012"),
        ("John123", "Doe456"),
    )
    with (csv_dir / "patients.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = py_csv.writer(fh)
        writer.writerow(["Id", "SSN", "DRIVERS", "PASSPORT", "FIRST", "LAST"])
        for idx, (first, last) in enumerate(sample_patients):
            writer.writerow(
                [
                    f"11111111-2222-3333-4444-{idx:012d}",
                    f"900-00-{idx:04d}",
                    "",
                    "",
                    first,
                    last,
                ]
            )

    pii_sets = load_synthea_pii_sets(batches_dir)
    assert pii_sets.full_name_token_lengths == (2, 4)

    for probe_text, forbidden_fragments in (
        ("notes José123 García456 ok", ("José123", "García456")),
        ("notes JOSÉ123 GARCÍA456 ok", ("JOSÉ123", "GARCÍA456")),
        ("notes Maria789 De La Cruz012 ok", ("Maria789", "Cruz012")),
        ("notes JOHN123 DOE456 ok", ("JOHN123", "DOE456")),
    ):
        hits = scan_text_for_pii_and_security("assets/app.js", probe_text, pii_sets, "")
        assert hits == ["assets/app.js:synthea_full_name(1)"]
        joined = "\n".join(hits)
        for fragment in forbidden_fragments:
            assert fragment not in joined
