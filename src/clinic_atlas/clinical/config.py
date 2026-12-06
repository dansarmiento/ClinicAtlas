"""Layer 2 clinical synthesis configuration, paths, constants, and Java 17 discovery."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from clinic_atlas.contracts.constants import (
    FORBIDDEN_BILLING_FIELD_TOKENS,
    REFERENCE_CUTOFF_DATE,
)
from clinic_atlas.contracts.manifest import (
    InputLockManifest,
    resolve_scratch_asset_path,
    resolve_scratch_dir,
)

CohortMode = Literal["mini", "prod"]

PATIENTS_PER_CLINIC: int = 70
WINDOW_START_DATE: date = date(2024, 1, 1)
WINDOW_END_DATE: date = date.fromisoformat(REFERENCE_CUTOFF_DATE)
WINDOW_START_UTC_ISO: str = "2024-01-01T00:00:00Z"
WINDOW_END_UTC_ISO: str = "2026-01-01T00:00:00Z"

TOP_PROCEDURES_LIMIT: int = 25
TOP_LABS_LIMIT: int = 25

CORE_TABLES: tuple[str, ...] = (
    "conditions",
    "encounters",
    "imaging_studies",
    "observations",
    "organizations",
    "patients",
    "procedures",
    "providers",
)
CORE_CSV_FILES: frozenset[str] = frozenset(f"{table}.csv" for table in CORE_TABLES)
NULLABLE_ENCOUNTER_CHILD_TABLES: tuple[str, ...] = (
    "conditions",
    "imaging_studies",
    "observations",
    "procedures",
)

VA_FACILITIES_CSV_HEADER: str = (
    "id,name,address,city,state,zip,phone,type,ownership,emergency,quality,"
    "LAT,LON,EBTPU,PCT,PRRP,SIPU,PTSD_DOM,DH,WSDTT,SUPT,WTRP"
)

JAVA_BIN_ENV_VAR: str = "CLINIC_ATLAS_JAVA_BIN"
REQUIRED_JAVA_MAJOR_VERSION: int = 17
HOMEBREW_OPENJDK17_CANDIDATES: tuple[Path, ...] = (
    Path("/opt/homebrew/opt/openjdk@17/bin/java"),
    Path("/usr/local/opt/openjdk@17/bin/java"),
)

# Tokens prohibited in staged DuckDB utilization schemas and serialized M2 baseline outputs.
DISALLOWED_STAGED_COLUMN_TOKENS: frozenset[str] = FORBIDDEN_BILLING_FIELD_TOKENS | frozenset(
    {
        "base_cost",
        "base_encounter_cost",
        "billing",
        "cost",
        "coverage",
        "expenses",
        "healthcare_coverage",
        "healthcare_expenses",
        "income",
        "payer_coverage",
        "revenue",
        "total_claim_cost",
    }
)

# Deterministic case-insensitive substring rules separating routine screening/counseling
# from clinical interventions in M2 ProcedureReconciliationAudit (Tightening 5).
ROUTINE_SCREENING_COUNSELING_KEYWORDS: tuple[str, ...] = (
    "screening",
    "assessment",
    "questionnaire",
    "counseling",
    "counselling",
    "education",
    "medication reconciliation",
    "depression",
    "anxiety",
    "alcohol",
    "substance",
    "tobacco",
    "smoking",
    "audit-c",
    "phq-",
    "gad-",
    "dast-",
    "review of systems",
    "patient health questionnaire",
    "social",
    "anticipatory guidance",
    "health risk",
)

_JAVA_VERSION_RE = re.compile(r'version\s+"(?P<ver>[^"]+)"')


class JavaRuntimeError(RuntimeError):
    """Raised when OpenJDK 17 cannot be discovered or fails version validation."""


class ClinicalPreflightError(RuntimeError):
    """Raised when locked M1/Synthea preconditions fail prior to clinical execution."""


class BillingQuarantineError(ValueError):
    """Raised when forbidden billing/RCM CSV files or columns are detected."""


class UuidCollisionError(ValueError):
    """Raised when duplicate patient, encounter, or provider UUIDs occur across batches."""


class OrganizationConflictError(ValueError):
    """Raised when the same organization UUID has conflicting attributes across batches."""


class ForeignKeyClosureError(ValueError):
    """Raised when staged Synthea tables violate foreign-key referential integrity."""


class OutpatientClosureError(ValueError):
    """Raised when WELLNESS or URGENTCARE encounters resolve outside C1 clinics."""


class ReconciliationError(ValueError):
    """Raised when Tier 1 or Tier 2 clinical reconciliation invariants fail."""


class DeterminismError(RuntimeError):
    """Raised when clean-scratch double-run verification produces divergent digests."""


@dataclass(frozen=True, slots=True)
class ClinicalPaths:
    """Resolved repository input paths and off-repo scratch locations for Layer 2."""

    repo_root: Path
    scratch_root: Path
    synthea_jar_path: Path

    @classmethod
    def resolve(
        cls,
        repo_root: Path,
        *,
        env: Mapping[str, str] | None = None,
        scratch_override: Path | None = None,
    ) -> ClinicalPaths:
        """Resolve all clinical repo inputs and strictly off-repo scratch paths."""
        resolved_repo = repo_root.expanduser().resolve()
        if scratch_override is not None:
            resolved_scratch = scratch_override.expanduser().resolve()
            if resolved_scratch == resolved_repo or resolved_scratch.is_relative_to(resolved_repo):
                raise ValueError(
                    f"Scratch directory '{resolved_scratch}' must reside strictly outside "
                    f"Git repository root '{resolved_repo}'."
                )
        else:
            resolved_scratch = resolve_scratch_dir(resolved_repo, env)

        _, jar_relpath, _ = load_locked_synthea_metadata(resolved_repo)
        jar_path = resolve_scratch_asset_path(resolved_repo, jar_relpath, env)
        return cls(
            repo_root=resolved_repo,
            scratch_root=resolved_scratch,
            synthea_jar_path=jar_path,
        )

    @property
    def input_lock_path(self) -> Path:
        return self.repo_root / "manifests" / "input_lock.json"

    def c1_registry_path(self, cohort: CohortMode) -> Path:
        return self.repo_root / "data" / "spatial" / f"c1_clinics_{cohort}.json"

    def primary_care_csv_path(self, cohort: CohortMode) -> Path:
        return (
            self.repo_root / "data" / "spatial" / "synthea" / cohort / "primary_care_facilities.csv"
        )

    def urgent_care_csv_path(self, cohort: CohortMode) -> Path:
        return (
            self.repo_root / "data" / "spatial" / "synthea" / cohort / "urgent_care_facilities.csv"
        )

    def clinical_root(self, cohort: CohortMode) -> Path:
        return self.scratch_root / "clinical" / cohort

    def batches_dir(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "synthea_batches"

    def duckdb_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "clinical_staging.duckdb"

    def c2_manifest_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "c2_simulation_manifest.json"

    def rollups_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "clinical_rollups.json"

    def reconciliation_path(self, cohort: CohortMode) -> Path:
        return self.clinical_root(cohort) / "reconciliation_baseline.json"

    def verify_run_root(self, cohort: CohortMode, run_index: int) -> Path:
        return self.scratch_root / "clinical" / f"verify_{cohort}" / f"run_{run_index}"

    @property
    def committed_mini_c2_path(self) -> Path:
        return self.repo_root / "data" / "clinical" / "c2_simulation_manifest_mini.json"

    @property
    def committed_mini_reconciliation_path(self) -> Path:
        return self.repo_root / "data" / "clinical" / "reconciliation_baseline_mini.json"


def load_locked_synthea_metadata(repo_root: Path) -> tuple[str, str, str]:
    """Return (sha256, scratch_relpath, normalized_version) for locked synthea_jar."""
    manifest_path = repo_root / "manifests" / "input_lock.json"
    manifest = InputLockManifest.model_validate(json.loads(manifest_path.read_text("utf-8")))
    jar_entry = next((item for item in manifest.assets if item.asset_id == "synthea_jar"), None)
    if jar_entry is None or jar_entry.status != "LOCKED":
        raise ClinicalPreflightError(
            "Asset 'synthea_jar' must be LOCKED in manifests/input_lock.json."
        )
    raw_version = jar_entry.metadata.get("synthea_version", "").strip()
    if not raw_version:
        raise ClinicalPreflightError(
            "Missing metadata.synthea_version on locked 'synthea_jar' asset."
        )
    normalized_version = raw_version.removeprefix("v")
    return jar_entry.sha256, jar_entry.expected_scratch_relpath, normalized_version


def parse_java_major_version(version_output: str) -> int:
    """Parse major JVM version from `java -version` output, failing closed if invalid."""
    match = _JAVA_VERSION_RE.search(version_output)
    if match is None:
        raise JavaRuntimeError(f"Unable to parse Java version from output: {version_output!r}")
    raw_ver = match.group("ver").strip()
    parts = re.split(r"[._+-]", raw_ver)
    if not parts or not parts[0].isdigit():
        raise JavaRuntimeError(f"Unrecognized Java version token: {raw_ver!r}")
    major = int(parts[0])
    if major == 1 and len(parts) > 1 and parts[1].isdigit():
        return int(parts[1])
    return major


def _default_java_version_runner(cmd: Sequence[str]) -> tuple[int, str, str]:
    completed = subprocess.run(list(cmd), capture_output=True, text=True, check=False)
    return completed.returncode, completed.stdout, completed.stderr


def _check_java17_candidate(
    candidate: Path,
    runner: Callable[[Sequence[str]], tuple[int, str, str]],
) -> tuple[Path, str]:
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise JavaRuntimeError(f"Java binary candidate is missing or not executable: {candidate}")
    try:
        rc, stdout, stderr = runner([str(candidate), "-version"])
    except OSError as exc:
        raise JavaRuntimeError(f"Failed to execute Java candidate {candidate}: {exc}") from exc
    combined = "\n".join(part.strip() for part in (stdout, stderr) if part.strip())
    if rc != 0:
        raise JavaRuntimeError(f"Java candidate {candidate} exited with code {rc}: {combined}")
    major = parse_java_major_version(combined)
    if major != REQUIRED_JAVA_MAJOR_VERSION:
        raise JavaRuntimeError(
            f"Expected Java major version {REQUIRED_JAVA_MAJOR_VERSION}, "
            f"found {major} at {candidate}: {combined}"
        )
    first_line = combined.splitlines()[0] if combined else f"Java {major}"
    return candidate, first_line


def discover_java17(
    env: Mapping[str, str] | None = None,
    *,
    homebrew_candidates: Sequence[Path] = HOMEBREW_OPENJDK17_CANDIDATES,
    which_fn: Callable[[str], str | None] = shutil.which,
    runner: Callable[[Sequence[str]], tuple[int, str, str]] | None = None,
) -> tuple[Path, str]:
    """Discover OpenJDK 17 deterministically and fail closed if unavailable."""
    environ = os.environ if env is None else env
    exec_runner = _default_java_version_runner if runner is None else runner

    explicit_bin = environ.get(JAVA_BIN_ENV_VAR, "").strip()
    if explicit_bin:
        return _check_java17_candidate(Path(explicit_bin).expanduser(), exec_runner)

    candidates: list[Path] = []
    java_home = environ.get("JAVA_HOME", "").strip()
    if java_home:
        candidates.append(Path(java_home).expanduser() / "bin" / "java")
    candidates.extend(homebrew_candidates)
    which_java = which_fn("java")
    if which_java:
        candidates.append(Path(which_java))

    errors: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if not candidate.exists():
            continue
        try:
            return _check_java17_candidate(candidate, exec_runner)
        except JavaRuntimeError as exc:
            errors.append(str(exc))

    detail = "; ".join(errors) if errors else "no Java candidates found"
    raise JavaRuntimeError(
        f"OpenJDK {REQUIRED_JAVA_MAJOR_VERSION} not found "
        f"(checked {JAVA_BIN_ENV_VAR}, JAVA_HOME, Homebrew OpenJDK 17, PATH): {detail}"
    )
