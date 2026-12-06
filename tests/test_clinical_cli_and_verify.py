"""Offline tests for Layer 2 CLI (`clinic-atlas-clinical`) and 2x clean-scratch verify."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import pytest

from clinic_atlas.clinical.cli import main as clinical_cli_main
from clinic_atlas.clinical.config import CORE_TABLES, CohortMode, DeterminismError
from clinic_atlas.clinical.reconciliation import (
    ReconciliationBaseline,
    assert_hygiene_clean_json,
)
from clinic_atlas.clinical.staging import EXPECTED_RAW_HEADERS
from clinic_atlas.clinical.synthea import build_c1_provider_mappings, synthea_provider_uuid
from clinic_atlas.clinical.verify import (
    ClinicalBuildReceipt,
    ClinicalVerifyReport,
    PreflightReport,
    run_clinical_build,
    verify_clinical_determinism,
)
from clinic_atlas.contracts import (
    RUN_SEED_MASTER,
    CityBatchSpec,
    ClinicRegistry,
    SimulationManifest,
    canonical_sha256,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


class _FakeDeterministicSyntheaRunner:
    """Hermetic fake SyntheaRunner writing deterministic 8-table CSVs without a JVM."""

    def __init__(self, registry: ClinicRegistry, mutate_on_run2: bool = False) -> None:
        self._registry = registry
        self._mutate_on_run2 = mutate_on_run2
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
            if self._mutate_on_run2 and self._calls > 3 and idx == 0:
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
                    "2024-09-01T10:00:00Z",
                    "2024-09-01T10:30:00Z",
                    pat_id,
                    org_uuid,
                    prov_id,
                    "payer-x",
                    "wellness",
                    "162673000",
                    "Well visit",
                    "50.0",
                    "100.0",
                    "50.0",
                    "",
                    "",
                ]
            )
            proc_rows.append(
                [
                    "2024-09-01T10:10:00Z",
                    "2024-09-01T10:20:00Z",
                    pat_id,
                    enc_id,
                    "SNOMED-CT",
                    "430193006",
                    "Medication reconciliation",
                    "50.0",
                    "",
                    "",
                ]
            )
            obs_rows.append(
                [
                    "2024-09-01T10:15:00Z",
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
            cond_rows.append(
                ["2024-09-01", "", pat_id, enc_id, "SNOMED-CT", "44054006", "Diabetes"]
            )

        table_data = {
            "patients": pat_rows,
            "organizations": orgs_rows,
            "providers": prov_rows,
            "encounters": enc_rows,
            "procedures": proc_rows,
            "observations": obs_rows,
            "imaging_studies": img_rows,
            "conditions": cond_rows,
        }
        for table, rows in table_data.items():
            with (csv_dir / f"{table}.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(EXPECTED_RAW_HEADERS[table])
                writer.writerows(rows)
        return csv_dir


def test_verify_clinical_determinism_mocked_double_run_and_tamper(tmp_path: Path) -> None:
    reg_path = _REPO_ROOT / "data" / "spatial" / "c1_clinics_mini.json"
    registry = ClinicRegistry.model_validate(json.loads(reg_path.read_text(encoding="utf-8")))
    scratch = tmp_path / "scratch"
    env = {"CLINIC_ATLAS_SCRATCH_DIR": str(scratch)}

    runner_ok = _FakeDeterministicSyntheaRunner(registry, mutate_on_run2=False)
    report = verify_clinical_determinism(
        _REPO_ROOT,
        "mini",
        runner=runner_ok,
        env=env,
        check_committed_mini=False,
    )
    assert report.clinic_count == 15
    assert report.total_panel_size == 15
    assert set(report.double_run_sha256s.keys()) == {
        "c2_manifest",
        "clinical_rollups",
        "reconciliation_baseline",
    }

    build_receipt = run_clinical_build(
        _REPO_ROOT,
        "mini",
        runner=_FakeDeterministicSyntheaRunner(registry),
        env=env,
        sync_committed_mini=False,
    )
    assert build_receipt.c2_sha256 == report.double_run_sha256s["c2_manifest"]

    runner_bad = _FakeDeterministicSyntheaRunner(registry, mutate_on_run2=True)
    with pytest.raises(DeterminismError, match="diverged"):
        verify_clinical_determinism(
            _REPO_ROOT,
            "mini",
            runner=runner_bad,
            env=env,
            check_committed_mini=False,
        )


def test_clinical_cli_dispatch_and_exit_codes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reg_path = _REPO_ROOT / "data" / "spatial" / "c1_clinics_mini.json"
    registry = ClinicRegistry.model_validate(json.loads(reg_path.read_text(encoding="utf-8")))
    fake_runner = _FakeDeterministicSyntheaRunner(registry)

    monkeypatch.setenv("CLINIC_ATLAS_SCRATCH_DIR", str(tmp_path / "scratch"))

    def _fake_preflight(repo_root: Path, cohort: CohortMode = "mini") -> PreflightReport:
        _ = (repo_root, cohort)
        return PreflightReport(
            cohort_mode="mini",
            java_bin=tmp_path / "java",
            java_version_banner='openjdk version "17.0.21.1"',
            synthea_jar_sha256="a" * 64,
            synthea_version="4.0.0",
            clinic_count=15,
            city_batch_count=3,
            total_target_population=1050,
        )

    def _fake_build(
        repo_root: Path,
        cohort: CohortMode = "mini",
        *,
        sync_committed_mini: bool = False,
    ) -> ClinicalBuildReceipt:
        _ = sync_committed_mini
        return run_clinical_build(
            repo_root,
            cohort,
            runner=fake_runner,
            sync_committed_mini=False,
        )

    def _fake_verify(
        repo_root: Path,
        cohort: CohortMode = "mini",
    ) -> ClinicalVerifyReport:
        return verify_clinical_determinism(
            repo_root,
            cohort,
            runner=fake_runner,
            check_committed_mini=False,
        )

    def _fail_preflight(repo_root: Path, cohort: CohortMode = "mini") -> PreflightReport:
        _ = (repo_root, cohort)
        raise RuntimeError("boom")

    monkeypatch.setattr("clinic_atlas.clinical.cli.run_preflight", _fake_preflight)
    assert clinical_cli_main(["preflight", "--cohort", "mini"]) == 0
    assert "Preflight PASS" in capsys.readouterr().out

    monkeypatch.setattr("clinic_atlas.clinical.cli.run_clinical_build", _fake_build)
    assert clinical_cli_main(["build", "--cohort", "mini"]) == 0
    assert "Build PASS" in capsys.readouterr().out

    monkeypatch.setattr("clinic_atlas.clinical.cli.verify_clinical_determinism", _fake_verify)
    assert clinical_cli_main(["verify", "--cohort", "mini"]) == 0
    assert "Verify PASS" in capsys.readouterr().out

    monkeypatch.setattr("clinic_atlas.clinical.cli.run_preflight", _fail_preflight)
    assert clinical_cli_main(["preflight", "--cohort", "mini"]) == 1
    assert "preflight FAIL: boom" in capsys.readouterr().out


def test_committed_data_clinical_mini_artifacts_pass_offline_validation() -> None:
    c1_path = _REPO_ROOT / "data" / "spatial" / "c1_clinics_mini.json"
    c2_path = _REPO_ROOT / "data" / "clinical" / "c2_simulation_manifest_mini.json"
    rec_path = _REPO_ROOT / "data" / "clinical" / "reconciliation_baseline_mini.json"

    c1_registry = ClinicRegistry.model_validate(json.loads(c1_path.read_text(encoding="utf-8")))
    c2_manifest = SimulationManifest.model_validate(json.loads(c2_path.read_text(encoding="utf-8")))
    baseline = ReconciliationBaseline.model_validate(
        json.loads(rec_path.read_text(encoding="utf-8"))
    )

    assert c2_manifest.thread_pool_size == 1
    assert c2_manifest.reference_cutoff_date == date(2026, 1, 1)
    assert c2_manifest.run_seed_master == RUN_SEED_MASTER
    assert c2_manifest.synthea_version == "4.0.0"
    assert tuple(c2_manifest.table_row_counts.keys()) == CORE_TABLES
    assert c2_manifest.input_clinic_registry_sha256 == canonical_sha256(c1_registry)

    assert baseline.cohort_mode == "mini"
    assert baseline.input_clinic_registry_sha256 == canonical_sha256(c1_registry)
    assert baseline.c2_manifest_sha256 == canonical_sha256(c2_manifest)
    assert len(baseline.tier1_clinics) == 15
    assert all(clinic.panel_size > 0 for clinic in baseline.tier1_clinics)

    for item in baseline.encounter_class_breakdown:
        if item.encounterclass in {"wellness", "urgentcare"}:
            assert item.downstream_empaneled_24m == 0
            assert item.unempaneled_non_c1_24m == 0

    t2 = baseline.tier2_countywide
    assert t2.unexpected_csv_count == 0
    assert sum(c.panel_size for c in baseline.tier1_clinics) == t2.empaneled_patients
    assert (
        t2.encounters_24m.direct_c1_24m
        + t2.encounters_24m.downstream_empaneled_24m
        + t2.encounters_24m.unempaneled_non_c1_24m
        == t2.encounters_24m.staged_24m_grand_total
    )

    assert_hygiene_clean_json(c2_manifest, "committed C2", check_full_text_tokens=True)
    assert_hygiene_clean_json(
        baseline, "committed ReconciliationBaseline", check_full_text_tokens=True
    )


def test_verify_committed_mini_fail_closed_missing_and_byte_tamper(tmp_path: Path) -> None:
    fake_repo = tmp_path / "repo"
    (fake_repo / "data" / "spatial" / "synthea" / "mini").mkdir(parents=True, exist_ok=True)
    (fake_repo / "manifests").mkdir(parents=True, exist_ok=True)
    for rel in (
        Path("manifests/input_lock.json"),
        Path("data/spatial/c1_clinics_mini.json"),
        Path("data/spatial/synthea/mini/primary_care_facilities.csv"),
        Path("data/spatial/synthea/mini/urgent_care_facilities.csv"),
    ):
        text = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        (fake_repo / rel).write_text(text, encoding="utf-8")

    reg_path = fake_repo / "data" / "spatial" / "c1_clinics_mini.json"
    registry = ClinicRegistry.model_validate(json.loads(reg_path.read_text(encoding="utf-8")))
    scratch = tmp_path / "scratch"
    env = {"CLINIC_ATLAS_SCRATCH_DIR": str(scratch)}

    # Populate committed mini JSONs cleanly inside the isolated fake_repo
    run_clinical_build(
        fake_repo,
        "mini",
        runner=_FakeDeterministicSyntheaRunner(registry),
        env=env,
        sync_committed_mini=True,
    )

    c2_committed = fake_repo / "data" / "clinical" / "c2_simulation_manifest_mini.json"
    rec_committed = fake_repo / "data" / "clinical" / "reconciliation_baseline_mini.json"
    c2_bytes = c2_committed.read_bytes()
    rec_bytes = rec_committed.read_bytes()

    report = verify_clinical_determinism(
        fake_repo,
        "mini",
        runner=_FakeDeterministicSyntheaRunner(registry),
        env=env,
        check_committed_mini=True,
    )
    assert report.clinic_count == 15

    # Missing committed C2 manifest fails closed
    c2_committed.unlink()
    with pytest.raises(DeterminismError, match="artifact missing"):
        verify_clinical_determinism(
            fake_repo,
            "mini",
            runner=_FakeDeterministicSyntheaRunner(registry),
            env=env,
            check_committed_mini=True,
        )
    c2_committed.write_bytes(c2_bytes)

    # Missing committed reconciliation baseline fails closed
    rec_committed.unlink()
    with pytest.raises(DeterminismError, match="artifact missing"):
        verify_clinical_determinism(
            fake_repo,
            "mini",
            runner=_FakeDeterministicSyntheaRunner(registry),
            env=env,
            check_committed_mini=True,
        )
    rec_committed.write_bytes(rec_bytes)

    # 1-byte tamper (identical canonical JSON SHA-256, different bytes) fails closed
    c2_committed.write_bytes(c2_bytes + b"\n")
    with pytest.raises(DeterminismError, match="byte SHA-256"):
        verify_clinical_determinism(
            fake_repo,
            "mini",
            runner=_FakeDeterministicSyntheaRunner(registry),
            env=env,
            check_committed_mini=True,
        )
    c2_committed.write_bytes(c2_bytes)

    rec_committed.write_bytes(rec_bytes + b"\n")
    with pytest.raises(DeterminismError, match="byte SHA-256"):
        verify_clinical_determinism(
            fake_repo,
            "mini",
            runner=_FakeDeterministicSyntheaRunner(registry),
            env=env,
            check_committed_mini=True,
        )
