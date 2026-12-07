"""Offline tests for Layer 2 config, Java 17 discovery, Synthea seeds, properties & quarantine."""

from __future__ import annotations

import csv
import hashlib
import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest

from clinic_atlas.clinical.config import (
    CORE_CSV_FILES,
    JAVA_BIN_ENV_VAR,
    VA_FACILITIES_CSV_HEADER,
    BillingQuarantineError,
    ClinicalPaths,
    ClinicalPreflightError,
    JavaRuntimeError,
    discover_java17,
    load_locked_synthea_metadata,
    parse_java_major_version,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.staging import EXPECTED_RAW_HEADERS, stage_synthea_batches_to_duckdb
from clinic_atlas.clinical.synthea import (
    SYNTHEA_JVM_MAX_HEAP,
    C1ProviderMapping,
    SubprocessSyntheaRunner,
    build_c1_provider_mappings,
    compute_city_timeout_seconds,
    derive_city_seed,
    plan_city_batches,
    render_synthea_properties,
    run_multi_city_synthea,
    synthea_provider_uuid,
    validate_batch_csv_quarantine,
)
from clinic_atlas.contracts import (
    RUN_SEED_MASTER,
    CityBatchSpec,
    ClinicRecord,
    ClinicRegistry,
    haversine_meters,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_fake_java(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_two_city_registry() -> ClinicRegistry:
    clinics: list[ClinicRecord] = []
    specs = [
        ("CL-0001", "Clinic A", "Los Angeles", 34.052200, -118.243700),
        ("CL-0002", "Clinic B", "Los Angeles", 34.062200, -118.253700),
        ("CL-0003", "Clinic C", "Long Beach", 33.770100, -118.193700),
    ]
    # Pad to 15 clinics for valid mini ClinicRegistry
    for idx in range(12):
        cid = f"CL-{idx + 4:04d}"
        lat = round(34.100000 + (idx // 4) * 0.012000, 6)
        lon = round(-118.300000 + (idx % 4) * 0.015000, 6)
        specs.append((cid, f"Clinic {cid}", "Pasadena", lat, lon))

    for cid, name, city, raw_lat, raw_lon in specs:
        s_lat = round(raw_lat + 0.000100, 6)
        s_lon = round(raw_lon + 0.000100, 6)
        clinics.append(
            ClinicRecord(
                clinic_id=cid,
                facility_name=name,
                address="100 Main St",
                city=city,
                synthea_city=city,
                zip_code="90012",
                facility_type="PRIMARY CARE CLINIC",
                raw_lat=raw_lat,
                raw_lon=raw_lon,
                snapped_lat=s_lat,
                snapped_lon=s_lon,
                snap_offset_meters=round(haversine_meters(raw_lat, raw_lon, s_lat, s_lon), 2),
            )
        )
    return ClinicRegistry(cohort_mode="mini", clinics=tuple(clinics))


def _write_dual_csvs(base_dir: Path, registry: ClinicRegistry) -> tuple[Path, Path]:
    header = [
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
    pc_path = base_dir / "primary_care_facilities.csv"
    uc_path = base_dir / "urgent_care_facilities.csv"
    for target, ptype, cat in ((pc_path, "00-04", "21-01"), (uc_path, "12-70", "")):
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            for idx, clinic in enumerate(registry.clinics):
                npi = f"190000{idx:04d}"
                writer.writerow(
                    [
                        clinic.clinic_id,
                        npi,
                        clinic.facility_name,
                        clinic.address,
                        clinic.synthea_city,
                        "CA",
                        clinic.zip_code,
                        "037",
                        f"{clinic.snapped_lat:.6f}",
                        f"{clinic.snapped_lon:.6f}",
                        "000-000-0000",
                        ptype,
                        cat,
                        "",
                        "",
                        "",
                        "09",
                        "",
                        "",
                    ]
                )
    return pc_path, uc_path


def test_parse_java_major_version_and_discovery_precedence(tmp_path: Path) -> None:
    assert parse_java_major_version('openjdk version "17.0.21.1" 2026-11-17') == 17
    assert parse_java_major_version('java version "1.8.0_401"') == 8
    with pytest.raises(JavaRuntimeError):
        parse_java_major_version("no version here")

    explicit_java = _make_fake_java(tmp_path / "explicit" / "java")
    home_java = _make_fake_java(tmp_path / "javahome" / "bin" / "java")
    hb_java = _make_fake_java(tmp_path / "homebrew" / "java")
    path_java = _make_fake_java(tmp_path / "pathbin" / "java")

    def fake_runner(cmd: Sequence[str]) -> tuple[int, str, str]:
        exe = Path(cmd[0])
        if exe == explicit_java:
            return 0, "", 'openjdk version "17.0.21.1" 2026-11-17'
        if exe == home_java:
            return 0, "", 'openjdk version "21.0.5"'
        if exe == hb_java:
            return 0, "", 'openjdk version "17.0.15"'
        return 0, "", 'openjdk version "11.0.20"'

    # 1. Explicit env var takes strict priority
    found, banner = discover_java17(
        env={JAVA_BIN_ENV_VAR: str(explicit_java), "JAVA_HOME": str(tmp_path / "javahome")},
        homebrew_candidates=(hb_java,),
        which_fn=lambda _: str(path_java),
        runner=fake_runner,
    )
    assert found == explicit_java
    assert "17.0.21.1" in banner

    # 2. Explicit env var pointing to non-17 fails closed immediately (no silent fallback)
    with pytest.raises(JavaRuntimeError, match="Expected Java major version 17, found 21"):
        discover_java17(
            env={JAVA_BIN_ENV_VAR: str(home_java)},
            homebrew_candidates=(hb_java,),
            which_fn=lambda _: str(path_java),
            runner=fake_runner,
        )

    # 3. JAVA_HOME=21 skipped, falls through to Homebrew OpenJDK 17
    found_hb, _ = discover_java17(
        env={"JAVA_HOME": str(tmp_path / "javahome")},
        homebrew_candidates=(hb_java,),
        which_fn=lambda _: str(path_java),
        runner=fake_runner,
    )
    assert found_hb == hb_java

    # 4. PATH=11 rejected cleanly when no 17 candidate exists
    with pytest.raises(JavaRuntimeError, match="OpenJDK 17 not found"):
        discover_java17(
            env={},
            homebrew_candidates=(),
            which_fn=lambda _: str(path_java),
            runner=fake_runner,
        )


def test_city_batch_planning_seed_derivation_and_uuidv3(tmp_path: Path) -> None:
    registry = _make_two_city_registry()
    batches = plan_city_batches(registry)
    assert [b.synthea_city for b in batches] == ["Long Beach", "Los Angeles", "Pasadena"]
    assert {b.synthea_city: b.population_size for b in batches} == {
        "Long Beach": 70,
        "Los Angeles": 140,
        "Pasadena": 840,
    }
    assert sum(b.population_size for b in batches) == 15 * 70

    # City-keyed SHA-256 seeds are invariant and positive 31-bit ints
    s_la = derive_city_seed(RUN_SEED_MASTER, "Los Angeles", "population")
    cs_la = derive_city_seed(RUN_SEED_MASTER, "Los Angeles", "clinician")
    assert 0 < s_la <= 0x7FFFFFFF
    assert 0 < cs_la <= 0x7FFFFFFF
    assert s_la != cs_la
    assert s_la == derive_city_seed(RUN_SEED_MASTER, "Los Angeles", "population")

    # UUIDv3 exact byte-level formula check
    npi = "1781605925"
    name = "ALTAMED GENERAL PEDIATRICS @ CHILDREN'S HOSPITAL"
    expected_uuid = str(uuid.UUID(bytes=hashlib.md5(f"{npi}{name}".encode()).digest(), version=3))
    assert synthea_provider_uuid(npi, name) == expected_uuid

    pc_csv, uc_csv = _write_dual_csvs(tmp_path, registry)
    mappings = build_c1_provider_mappings(registry, pc_csv, uc_csv)
    assert len(mappings) == 15
    assert [m.clinic_id for m in mappings] == sorted(m.clinic_id for m in mappings)


def test_render_synthea_properties_and_thread_pool_guard(tmp_path: Path) -> None:
    va_csv = tmp_path / "va_facilities_empty.csv"
    va_csv.write_text(f"{VA_FACILITIES_CSV_HEADER}\n", encoding="utf-8")
    props_text = render_synthea_properties(
        output_dir=tmp_path / "output",
        primary_care_csv=tmp_path / "primary.csv",
        urgent_care_csv=tmp_path / "urgent.csv",
        empty_va_csv=va_csv,
    )
    kv = dict(
        (line.split("=", 1)[0].strip(), line.split("=", 1)[1].strip())
        for line in props_text.splitlines()
        if "=" in line
    )
    assert kv["generate.thread_pool_size"] == "1"
    assert kv["generate.only_alive_patients"] == "true"
    assert kv["exporter.csv.export"] == "true"
    assert kv["exporter.csv.excluded_files"] == ""
    assert set(kv["exporter.csv.included_files"].split(",")) == CORE_CSV_FILES
    assert kv["exporter.fhir.export"] == "false"
    assert kv["exporter.metadata.export"] == "false"
    assert kv["generate.providers.ihs.primarycare.default_file"] == ""
    assert kv["generate.providers.veterans.default_file"] == va_csv.as_posix()
    assert kv["generate.providers.default_to_hospital_on_failure"] == "true"

    for bad_pool in (0, 2, True):
        with pytest.raises(ValueError, match="thread_pool_size"):
            render_synthea_properties(
                output_dir=tmp_path / "output",
                primary_care_csv=tmp_path / "primary.csv",
                urgent_care_csv=tmp_path / "urgent.csv",
                empty_va_csv=va_csv,
                thread_pool_size=bad_pool,
            )


@pytest.mark.parametrize(
    "forbidden_csv",
    [
        "claims.csv",
        "claims_transactions.csv",
        "payers.csv",
        "payer_transitions.csv",
        "patient_expenses.csv",
        "unexpected_extra.csv",
    ],
)
def test_validate_batch_csv_quarantine_rejects_extra_or_missing_files(
    tmp_path: Path,
    forbidden_csv: str,
) -> None:
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    for fname in CORE_CSV_FILES:
        (csv_dir / fname).write_text("header\n", encoding="utf-8")

    # Clean directory passes
    assert set(validate_batch_csv_quarantine(csv_dir).keys()) == {
        f.removesuffix(".csv") for f in CORE_CSV_FILES
    }

    # Any forbidden or extra CSV fails closed
    (csv_dir / forbidden_csv).write_text("bad\n", encoding="utf-8")
    with pytest.raises(BillingQuarantineError, match="Forbidden or unexpected"):
        validate_batch_csv_quarantine(csv_dir)

    # Missing required core CSV fails closed
    (csv_dir / forbidden_csv).unlink()
    (csv_dir / "procedures.csv").unlink()
    with pytest.raises(BillingQuarantineError, match="Missing required"):
        validate_batch_csv_quarantine(csv_dir)


def test_locked_synthea_metadata_and_scratch_boundary(tmp_path: Path) -> None:
    sha, relpath, version = load_locked_synthea_metadata(_REPO_ROOT)
    assert len(sha) == 64
    assert relpath == "tools/synthea/synthea-with-dependencies.jar"
    assert version == "4.0.0"

    inside_repo = _REPO_ROOT / "bad_scratch"
    with pytest.raises(ValueError, match="strictly outside"):
        ClinicalPaths.resolve(_REPO_ROOT, scratch_override=inside_repo)

    outside = tmp_path / "scratch"
    paths = ClinicalPaths.resolve(_REPO_ROOT, env={"CLINIC_ATLAS_SCRATCH_DIR": str(outside)})
    assert (
        paths.duckdb_path("mini")
        == outside.resolve() / "clinical" / "mini" / "clinical_staging.duckdb"
    )


def test_subprocess_synthea_runner_pins_reference_and_end_dates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: list[list[str]] = []

    class _FakeCompleted:
        returncode = 0
        stdout = ""
        stderr = ""

    def _fake_run(
        cmd: Sequence[str],
        *,
        cwd: Path,
        capture_output: bool,
        text: bool,
        timeout: int,
        check: bool,
    ) -> _FakeCompleted:
        _ = (cwd, capture_output, text, check)
        assert timeout == compute_city_timeout_seconds(140)
        assert timeout >= 3600
        captured.append(list(cmd))
        return _FakeCompleted()

    monkeypatch.setattr("clinic_atlas.clinical.synthea.subprocess.run", _fake_run)
    runner = SubprocessSyntheaRunner(tmp_path / "java", tmp_path / "synthea.jar")
    batch = CityBatchSpec(
        synthea_city="Los Angeles",
        population_size=140,
        seed_s=12345,
        clinician_seed_cs=67890,
    )
    out_csv = runner.run_city_batch(batch, tmp_path / "batch", tmp_path / "synthea.properties")
    assert out_csv == tmp_path / "batch" / "output" / "csv"
    assert len(captured) == 1
    cmd = captured[0]
    assert SYNTHEA_JVM_MAX_HEAP in cmd
    assert compute_city_timeout_seconds(15_610) == 15_610
    tz_idx = cmd.index("-Duser.timezone=UTC")
    jar_idx = cmd.index("-jar")
    r_idx = cmd.index("-r")
    e_idx = cmd.index("-e")
    assert tz_idx + 1 == jar_idx
    assert cmd[r_idx + 1] == "20260101"
    assert cmd[e_idx + 1] == "20260101"


@pytest.mark.parametrize(
    ("column", "bad_value", "expected_msg"),
    [
        ("name", "WRONG CLINIC NAME", "name mismatch"),
        ("city", "Santa Monica", "city mismatch"),
        ("state", "NV", "state mismatch"),
        ("zip", "99999", "zip mismatch"),
        ("lat", "34.500000", "coordinate mismatch"),
    ],
)
def test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch(
    tmp_path: Path,
    column: str,
    bad_value: str,
    expected_msg: str,
) -> None:
    registry = _make_two_city_registry()
    pc_csv, uc_csv = _write_dual_csvs(tmp_path, registry)

    for csv_path in (pc_csv, uc_csv):
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
            fieldnames = list(rows[0].keys())
        rows[0][column] = bad_value
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    with pytest.raises(ClinicalPreflightError, match=expected_msg):
        build_c1_provider_mappings(registry, pc_csv, uc_csv)


def _write_mini_city_csv_dir(
    csv_dir: Path,
    *,
    city: str,
    mappings: Sequence[C1ProviderMapping],
    patient_prefix: str,
) -> None:
    csv_dir.mkdir(parents=True, exist_ok=True)
    city_mappings = [m for m in mappings if m.synthea_city == city]
    mapping = city_mappings[0]
    pat_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{patient_prefix}:{city}:pat"))
    enc_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{patient_prefix}:{city}:enc"))
    prov_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{patient_prefix}:{city}:prov"))
    rows_by_table: dict[str, list[list[str]]] = {
        "patients": [
            [
                pat_id,
                "1985-04-12",
                "",
                "999-99-9999",
                "D1234",
                "P1234",
                "Ms.",
                "Ana",
                "M",
                "Lopez",
                "",
                "",
                "S",
                "white",
                "hispanic",
                "F",
                "Los Angeles  California  US",
                "10 Oak St",
                city,
                "California",
                "Los Angeles County",
                "037",
                "90012",
                f"{mapping.snapped_lat:.6f}",
                f"{mapping.snapped_lon:.6f}",
                "100.00",
                "200.00",
                "50000",
            ]
        ],
        "organizations": [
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
                "1",
            ]
            for m in mappings
        ],
        "providers": [
            [
                prov_id,
                mapping.synthea_org_uuid,
                "Dr. Jordan Lee",
                "M",
                "GENERAL PRACTICE",
                "100 Main St",
                city,
                "CA",
                "90012",
                f"{mapping.snapped_lat:.6f}",
                f"{mapping.snapped_lon:.6f}",
                "1",
                "0",
            ]
        ],
        "encounters": [
            [
                enc_id,
                "2025-05-01T10:00:00Z",
                "2025-05-01T10:30:00Z",
                pat_id,
                mapping.synthea_org_uuid,
                prov_id,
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
        ],
        "procedures": [],
        "observations": [],
        "imaging_studies": [],
        "conditions": [],
    }
    for table, header in EXPECTED_RAW_HEADERS.items():
        with (csv_dir / f"{table}.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows_by_table[table])


def test_multi_city_parallel_lpt_parity_cancellation_and_streaming_hash(tmp_path: Path) -> None:
    registry = _make_two_city_registry()
    pc_csv, uc_csv = _write_dual_csvs(tmp_path, registry)
    mappings = build_c1_provider_mappings(registry, pc_csv, uc_csv)
    batches = plan_city_batches(registry)

    class _FakeMultiRunner:
        def __init__(self, *, fail_city: str | None = None) -> None:
            self._fail_city = fail_city

        def run_city_batch(
            self,
            batch: CityBatchSpec,
            batch_dir: Path,
            properties_path: Path,
        ) -> Path:
            _ = properties_path
            if self._fail_city is not None and batch.synthea_city == self._fail_city:
                raise RuntimeError(f"boom on {batch.synthea_city}")
            csv_dir = batch_dir / "output" / "csv"
            _write_mini_city_csv_dir(
                csv_dir,
                city=batch.synthea_city,
                mappings=mappings,
                patient_prefix="g4test",
            )
            return csv_dir

    seq_res = run_multi_city_synthea(
        batches=batches,
        batches_root=tmp_path / "seq",
        primary_care_csv=pc_csv,
        urgent_care_csv=uc_csv,
        runner=_FakeMultiRunner(),
        max_workers=1,
    )
    par_res = run_multi_city_synthea(
        batches=batches,
        batches_root=tmp_path / "par",
        primary_care_csv=pc_csv,
        urgent_care_csv=uc_csv,
        runner=_FakeMultiRunner(),
        max_workers=4,
    )
    assert [r.batch.synthea_city for r in par_res] == [r.batch.synthea_city for r in seq_res]

    c2_seq, _ = stage_synthea_batches_to_duckdb(
        db_path=tmp_path / "seq.duckdb",
        registry=registry,
        provider_mappings=mappings,
        batch_results=seq_res,
        synthea_version="4.0.0",
    )
    c2_par, _ = stage_synthea_batches_to_duckdb(
        db_path=tmp_path / "par.duckdb",
        registry=registry,
        provider_mappings=mappings,
        batch_results=par_res,
        synthea_version="4.0.0",
    )
    assert c2_seq.output_table_hashes == c2_par.output_table_hashes
    assert c2_seq.table_row_counts == c2_par.table_row_counts

    with DuckDbSession(tmp_path / "seq.duckdb") as session:
        all_rows = session.fetchall("SELECT id FROM patients ORDER BY id")
        streamed = [
            row
            for chunk in session.iter_batches("SELECT id FROM patients ORDER BY id", batch_size=1)
            for row in chunk
        ]
        assert streamed == all_rows

    with pytest.raises(RuntimeError, match="boom on Pasadena"):
        run_multi_city_synthea(
            batches=batches,
            batches_root=tmp_path / "fail",
            primary_care_csv=pc_csv,
            urgent_care_csv=uc_csv,
            runner=_FakeMultiRunner(fail_city="Pasadena"),
            max_workers=4,
        )
