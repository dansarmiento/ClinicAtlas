"""Layer 2 preflight, build orchestration, and 2x clean-scratch determinism verification."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from clinic_atlas.clinical.config import (
    ClinicalPaths,
    ClinicalPreflightError,
    CohortMode,
    DeterminismError,
    discover_java17,
    load_locked_synthea_metadata,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.reconciliation import (
    ReconciliationBaseline,
    assert_hygiene_clean_json,
    build_and_verify_reconciliation_baseline,
)
from clinic_atlas.clinical.rollups import ClinicalRollupBundle, compute_clinical_rollups
from clinic_atlas.clinical.staging import stage_synthea_batches_to_duckdb
from clinic_atlas.clinical.synthea import (
    DEFAULT_SYNTHEA_MAX_WORKERS,
    SubprocessSyntheaRunner,
    SyntheaRunner,
    build_c1_provider_mappings,
    plan_city_batches,
    run_multi_city_synthea,
)
from clinic_atlas.contracts import ClinicRegistry, SimulationManifest, canonical_sha256


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """Verified preconditions for running Layer 2 Synthea clinical synthesis."""

    cohort_mode: CohortMode
    java_bin: Path
    java_version_banner: str
    synthea_jar_sha256: str
    synthea_version: str
    clinic_count: int
    city_batch_count: int
    total_target_population: int


@dataclass(frozen=True, slots=True)
class ClinicalBuildReceipt:
    """Outputs and canonical digests from a single Layer 2 clinical build."""

    cohort_mode: CohortMode
    c2_manifest: SimulationManifest
    rollup_bundle: ClinicalRollupBundle
    reconciliation_baseline: ReconciliationBaseline
    c2_sha256: str
    rollups_sha256: str
    reconciliation_sha256: str


@dataclass(frozen=True, slots=True)
class ClinicalVerifyReport:
    """Double-run clean-scratch bitwise determinism report."""

    cohort_mode: CohortMode
    double_run_sha256s: dict[str, str]
    table_hashes: dict[str, str]
    clinic_count: int
    total_panel_size: int


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _write_pretty_canonical_json(
    model: SimulationManifest | ClinicalRollupBundle | ReconciliationBaseline, path: Path
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = model.model_dump(mode="json")
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")


def _load_c1_registry(paths: ClinicalPaths, cohort: CohortMode) -> ClinicRegistry:
    reg_path = paths.c1_registry_path(cohort)
    if not reg_path.is_file():
        raise ClinicalPreflightError(f"Missing C1 registry JSON: {reg_path}")
    registry = ClinicRegistry.model_validate(json.loads(reg_path.read_text(encoding="utf-8")))
    if registry.cohort_mode != cohort:
        raise ClinicalPreflightError(
            f"C1 registry cohort_mode mismatch: expected '{cohort}', got '{registry.cohort_mode}'."
        )
    return registry


def run_preflight(
    repo_root: Path,
    cohort: CohortMode = "mini",
    *,
    env: Mapping[str, str] | None = None,
    java_runner: Callable[[Sequence[str]], tuple[int, str, str]] | None = None,
    verify_jar_sha: bool = True,
) -> PreflightReport:
    """Verify OpenJDK 17, locked Synthea JAR digest, C1 registry, and dual CSV parity."""
    paths = ClinicalPaths.resolve(repo_root, env=env)
    expected_sha, _, synthea_version = load_locked_synthea_metadata(paths.repo_root)
    java_bin, banner = discover_java17(env=env, runner=java_runner)

    if not paths.synthea_jar_path.is_file():
        raise ClinicalPreflightError(
            f"Locked Synthea JAR not found at scratch path: {paths.synthea_jar_path}"
        )
    if verify_jar_sha:
        actual_sha = _sha256_file(paths.synthea_jar_path)
        if actual_sha != expected_sha:
            raise ClinicalPreflightError(
                f"Synthea JAR SHA-256 mismatch: expected {expected_sha}, got {actual_sha}."
            )

    registry = _load_c1_registry(paths, cohort)
    build_c1_provider_mappings(
        registry,
        paths.primary_care_csv_path(cohort),
        paths.urgent_care_csv_path(cohort),
    )
    batches = plan_city_batches(registry)
    return PreflightReport(
        cohort_mode=cohort,
        java_bin=java_bin,
        java_version_banner=banner,
        synthea_jar_sha256=expected_sha,
        synthea_version=synthea_version,
        clinic_count=len(registry.clinics),
        city_batch_count=len(batches),
        total_target_population=sum(b.population_size for b in batches),
    )


def run_clinical_build(
    repo_root: Path,
    cohort: CohortMode = "mini",
    *,
    scratch_override: Path | None = None,
    runner: SyntheaRunner | None = None,
    sync_committed_mini: bool = False,
    env: Mapping[str, str] | None = None,
    require_non_empty_mini_panels: bool = True,
    max_workers: int | None = None,
) -> ClinicalBuildReceipt:
    """Execute multi-city Synthea simulation, DuckDB staging, rollups, and reconciliation."""
    paths = ClinicalPaths.resolve(repo_root, env=env, scratch_override=scratch_override)
    expected_sha, _, synthea_version = load_locked_synthea_metadata(paths.repo_root)
    effective_workers = (
        max_workers
        if max_workers is not None
        else (DEFAULT_SYNTHEA_MAX_WORKERS if runner is None else 1)
    )
    if isinstance(effective_workers, bool) or effective_workers < 1:
        raise ValueError(f"max_workers must be >= 1, got {effective_workers!r}.")

    if runner is None:
        java_bin, _ = discover_java17(env=env)
        if not paths.synthea_jar_path.is_file():
            raise ClinicalPreflightError(
                f"Locked Synthea JAR not found at scratch path: {paths.synthea_jar_path}"
            )
        actual_sha = _sha256_file(paths.synthea_jar_path)
        if actual_sha != expected_sha:
            raise ClinicalPreflightError(
                f"Synthea JAR SHA-256 mismatch: expected {expected_sha}, got {actual_sha}."
            )
        active_runner: SyntheaRunner = SubprocessSyntheaRunner(java_bin, paths.synthea_jar_path)
    else:
        active_runner = runner

    registry = _load_c1_registry(paths, cohort)
    primary_csv = paths.primary_care_csv_path(cohort)
    urgent_csv = paths.urgent_care_csv_path(cohort)
    mappings = build_c1_provider_mappings(registry, primary_csv, urgent_csv)
    batches = plan_city_batches(registry)

    batch_results = run_multi_city_synthea(
        batches=batches,
        batches_root=paths.batches_dir(cohort),
        primary_care_csv=primary_csv,
        urgent_care_csv=urgent_csv,
        runner=active_runner,
        max_workers=effective_workers,
    )

    db_path = paths.duckdb_path(cohort)
    c2_manifest, staging_audit = stage_synthea_batches_to_duckdb(
        db_path=db_path,
        registry=registry,
        provider_mappings=mappings,
        batch_results=batch_results,
        synthea_version=synthea_version,
    )

    registry_sha = canonical_sha256(registry)
    with DuckDbSession(db_path) as session:
        rollup_bundle = compute_clinical_rollups(
            session,
            registry,
            registry_sha256=registry_sha,
        )
        reconciliation_baseline = build_and_verify_reconciliation_baseline(
            session,
            registry,
            c2_manifest,
            staging_audit,
            rollup_bundle,
            require_non_empty_mini_panels=require_non_empty_mini_panels,
        )

    _write_pretty_canonical_json(c2_manifest, paths.c2_manifest_path(cohort))
    _write_pretty_canonical_json(rollup_bundle, paths.rollups_path(cohort))
    _write_pretty_canonical_json(reconciliation_baseline, paths.reconciliation_path(cohort))

    if sync_committed_mini and cohort == "mini":
        assert_hygiene_clean_json(c2_manifest, "committed C2 SimulationManifest")
        assert_hygiene_clean_json(reconciliation_baseline, "committed ReconciliationBaseline")
        _write_pretty_canonical_json(c2_manifest, paths.committed_mini_c2_path)
        _write_pretty_canonical_json(
            reconciliation_baseline, paths.committed_mini_reconciliation_path
        )

    return ClinicalBuildReceipt(
        cohort_mode=cohort,
        c2_manifest=c2_manifest,
        rollup_bundle=rollup_bundle,
        reconciliation_baseline=reconciliation_baseline,
        c2_sha256=canonical_sha256(c2_manifest),
        rollups_sha256=canonical_sha256(rollup_bundle),
        reconciliation_sha256=canonical_sha256(reconciliation_baseline),
    )


def verify_clinical_determinism(
    repo_root: Path,
    cohort: CohortMode = "mini",
    *,
    runner: SyntheaRunner | None = None,
    env: Mapping[str, str] | None = None,
    check_committed_mini: bool = True,
    require_non_empty_mini_panels: bool = True,
) -> ClinicalVerifyReport:
    """Execute two clean-scratch builds and assert 100% SHA-256 bitwise determinism."""
    paths = ClinicalPaths.resolve(repo_root, env=env)
    run_1_root = paths.verify_run_root(cohort, 1)
    run_2_root = paths.verify_run_root(cohort, 2)
    for run_root in (run_1_root, run_2_root):
        if run_root.exists():
            shutil.rmtree(run_root)
        run_root.mkdir(parents=True, exist_ok=True)

    receipt_1 = run_clinical_build(
        paths.repo_root,
        cohort,
        scratch_override=run_1_root,
        runner=runner,
        sync_committed_mini=False,
        env=env,
        require_non_empty_mini_panels=require_non_empty_mini_panels,
    )
    receipt_2 = run_clinical_build(
        paths.repo_root,
        cohort,
        scratch_override=run_2_root,
        runner=runner,
        sync_committed_mini=False,
        env=env,
        require_non_empty_mini_panels=require_non_empty_mini_panels,
    )

    if receipt_1.c2_manifest.table_row_counts != receipt_2.c2_manifest.table_row_counts:
        raise DeterminismError(
            "C2 table_row_counts diverged between clean-scratch Run 1 and Run 2."
        )
    if receipt_1.c2_manifest.output_table_hashes != receipt_2.c2_manifest.output_table_hashes:
        raise DeterminismError(
            "C2 output_table_hashes diverged between clean-scratch Run 1 and Run 2."
        )
    if receipt_1.c2_sha256 != receipt_2.c2_sha256:
        raise DeterminismError(
            f"C2 manifest SHA-256 diverged: "
            f"run1={receipt_1.c2_sha256} vs run2={receipt_2.c2_sha256}"
        )
    if receipt_1.rollups_sha256 != receipt_2.rollups_sha256:
        raise DeterminismError(
            f"Clinical rollups SHA-256 diverged: run1={receipt_1.rollups_sha256} "
            f"vs run2={receipt_2.rollups_sha256}"
        )
    if receipt_1.reconciliation_sha256 != receipt_2.reconciliation_sha256:
        raise DeterminismError(
            f"Reconciliation baseline SHA-256 diverged: "
            f"run1={receipt_1.reconciliation_sha256} vs run2={receipt_2.reconciliation_sha256}"
        )

    if check_committed_mini and cohort == "mini":
        run_1_paths = ClinicalPaths.resolve(paths.repo_root, scratch_override=run_1_root)
        committed_c2_path = paths.committed_mini_c2_path
        committed_rec_path = paths.committed_mini_reconciliation_path

        if not committed_c2_path.is_file():
            raise DeterminismError(f"Committed verification artifact missing: {committed_c2_path}")
        if not committed_rec_path.is_file():
            raise DeterminismError(f"Committed verification artifact missing: {committed_rec_path}")

        committed_c2 = SimulationManifest.model_validate(
            json.loads(committed_c2_path.read_text(encoding="utf-8"))
        )
        assert_hygiene_clean_json(committed_c2, "committed mini C2", check_full_text_tokens=True)
        committed_c2_sha = canonical_sha256(committed_c2)
        if committed_c2_sha != receipt_1.c2_sha256:
            raise DeterminismError(
                "Committed data/clinical/c2_simulation_manifest_mini.json "
                f"({committed_c2_sha}) does not match clean-scratch Run 1 "
                f"({receipt_1.c2_sha256})."
            )
        committed_c2_file_sha = _sha256_file(committed_c2_path)
        run_1_c2_file_sha = _sha256_file(run_1_paths.c2_manifest_path("mini"))
        if committed_c2_file_sha != run_1_c2_file_sha:
            raise DeterminismError(
                "Committed data/clinical/c2_simulation_manifest_mini.json byte SHA-256 "
                f"({committed_c2_file_sha}) does not match clean-scratch Run 1 "
                f"({run_1_c2_file_sha})."
            )

        committed_rec = ReconciliationBaseline.model_validate(
            json.loads(committed_rec_path.read_text(encoding="utf-8"))
        )
        assert_hygiene_clean_json(
            committed_rec, "committed mini ReconciliationBaseline", check_full_text_tokens=True
        )
        committed_rec_sha = canonical_sha256(committed_rec)
        if committed_rec_sha != receipt_1.reconciliation_sha256:
            raise DeterminismError(
                "Committed data/clinical/reconciliation_baseline_mini.json "
                f"({committed_rec_sha}) does not match clean-scratch Run 1 "
                f"({receipt_1.reconciliation_sha256})."
            )
        committed_rec_file_sha = _sha256_file(committed_rec_path)
        run_1_rec_file_sha = _sha256_file(run_1_paths.reconciliation_path("mini"))
        if committed_rec_file_sha != run_1_rec_file_sha:
            raise DeterminismError(
                "Committed data/clinical/reconciliation_baseline_mini.json byte SHA-256 "
                f"({committed_rec_file_sha}) does not match clean-scratch Run 1 "
                f"({run_1_rec_file_sha})."
            )

    double_run_sha256s = {
        "c2_manifest": receipt_1.c2_sha256,
        "clinical_rollups": receipt_1.rollups_sha256,
        "reconciliation_baseline": receipt_1.reconciliation_sha256,
    }
    return ClinicalVerifyReport(
        cohort_mode=cohort,
        double_run_sha256s=double_run_sha256s,
        table_hashes=dict(receipt_1.c2_manifest.output_table_hashes),
        clinic_count=len(receipt_1.rollup_bundle.clinics),
        total_panel_size=receipt_1.reconciliation_baseline.tier2_countywide.empaneled_patients,
    )
