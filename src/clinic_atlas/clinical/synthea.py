"""Deterministic multi-city Synthea v4.0.0 batch planner, config builder, and runner."""

from __future__ import annotations

import concurrent.futures
import csv
import hashlib
import re
import shutil
import subprocess
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from clinic_atlas.clinical.config import (
    CORE_CSV_FILES,
    CORE_TABLES,
    PATIENTS_PER_CLINIC,
    VA_FACILITIES_CSV_HEADER,
    BillingQuarantineError,
    ClinicalPreflightError,
)
from clinic_atlas.contracts import (
    RUN_SEED_MASTER,
    CityBatchSpec,
    ClinicRegistry,
    canonical_sort_city_batches,
)
from clinic_atlas.contracts.constants import REFERENCE_CUTOFF_DATE, REQUIRED_THREAD_POOL_SIZE

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
DEFAULT_SYNTHEA_MAX_WORKERS: int = 4
SYNTHEA_JVM_MAX_HEAP: str = "-Xmx4g"


def compute_city_timeout_seconds(population_size: int) -> int:
    """Compute per-city Synthea subprocess timeout (>= 3600s, scaled for large cities)."""
    if isinstance(population_size, bool) or population_size <= 0:
        raise ValueError(f"population_size must be positive, got {population_size!r}.")
    return max(3600, int(population_size))


@dataclass(frozen=True, slots=True)
class C1ProviderMapping:
    """Deterministic bridge between a curated C1 clinic and its Synthea UUIDv3 ID."""

    clinic_id: str
    npi: str
    facility_name: str
    synthea_org_uuid: str
    synthea_city: str
    snapped_lat: float
    snapped_lon: float


@dataclass(frozen=True, slots=True)
class SyntheaBatchResult:
    """Verified per-city Synthea CSV output paths following quarantine validation."""

    batch: CityBatchSpec
    csv_dir: Path
    csv_paths: dict[str, Path]


class SyntheaRunner(Protocol):
    """Execution interface for running a single-city Synthea simulation batch."""

    def run_city_batch(
        self,
        batch: CityBatchSpec,
        batch_dir: Path,
        properties_path: Path,
    ) -> Path:
        """Execute Synthea for `batch` and return the resulting `output/csv` directory."""
        ...


def slugify_city(synthea_city: str) -> str:
    """Convert a verified `synthea_city` name to a deterministic filesystem-safe slug."""
    slug = _NON_ALNUM_RE.sub("_", synthea_city.strip().lower()).strip("_")
    if not slug:
        raise ValueError(f"Unable to derive city slug from {synthea_city!r}.")
    return slug


def derive_city_seed(
    run_seed_master: int,
    synthea_city: str,
    role: Literal["population", "clinician"],
) -> int:
    """Derive a positive 31-bit deterministic Synthea seed keyed by master seed and city."""
    payload = f"{run_seed_master}:{synthea_city}:{role}".encode()
    digest = hashlib.sha256(payload).digest()
    seed = int.from_bytes(digest[:4], "big") & 0x7FFFFFFF
    return seed if seed > 0 else 1


def plan_city_batches(
    registry: ClinicRegistry,
    *,
    patients_per_clinic: int = PATIENTS_PER_CLINIC,
    run_seed_master: int = RUN_SEED_MASTER,
) -> tuple[CityBatchSpec, ...]:
    """Group C1 clinics by `synthea_city` and allocate proportional patient batches."""
    if isinstance(patients_per_clinic, bool) or patients_per_clinic <= 0:
        raise ValueError(f"patients_per_clinic must be positive, got {patients_per_clinic}.")
    if isinstance(run_seed_master, bool) or run_seed_master != RUN_SEED_MASTER:
        raise ValueError(f"run_seed_master must equal {RUN_SEED_MASTER}, got {run_seed_master}.")

    city_counts = Counter(clinic.synthea_city for clinic in registry.clinics)
    specs = [
        CityBatchSpec(
            synthea_city=city,
            population_size=count * patients_per_clinic,
            seed_s=derive_city_seed(run_seed_master, city, "population"),
            clinician_seed_cs=derive_city_seed(run_seed_master, city, "clinician"),
        )
        for city, count in city_counts.items()
    ]
    return canonical_sort_city_batches(specs)


def synthea_provider_uuid(npi: str, name: str) -> str:
    """Compute Synthea's exact MD5 UUIDv3 `UUID.nameUUIDFromBytes((npi + name).getBytes())`."""
    raw = f"{npi}{name}".encode()
    return str(uuid.UUID(bytes=hashlib.md5(raw).digest(), version=3))


def _read_facility_csv(path: Path) -> dict[str, dict[str, str]]:
    if not path.is_file():
        raise ClinicalPreflightError(f"Missing M1 Synthea facility override CSV: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows_by_id: dict[str, dict[str, str]] = {}
        for row in reader:
            provider_num = (row.get("provider_num") or "").strip()
            if not provider_num:
                raise ClinicalPreflightError(f"Blank provider_num in facility CSV: {path}")
            if provider_num in rows_by_id:
                raise ClinicalPreflightError(
                    f"Duplicate provider_num '{provider_num}' in facility CSV: {path}"
                )
            rows_by_id[provider_num] = {
                k: (v or "").strip() for k, v in row.items() if k is not None
            }
    return rows_by_id


def build_c1_provider_mappings(
    registry: ClinicRegistry,
    primary_care_csv: Path,
    urgent_care_csv: Path,
) -> tuple[C1ProviderMapping, ...]:
    """Cross-verify dual M1 facility CSVs against C1 and compute Synthea UUIDv3 IDs."""
    primary_rows = _read_facility_csv(primary_care_csv)
    urgent_rows = _read_facility_csv(urgent_care_csv)

    registry_ids = {clinic.clinic_id for clinic in registry.clinics}
    if set(primary_rows.keys()) != registry_ids:
        raise ClinicalPreflightError(
            "primary_care_facilities.csv provider_num set does not match C1 clinic_ids."
        )
    if set(urgent_rows.keys()) != registry_ids:
        raise ClinicalPreflightError(
            "urgent_care_facilities.csv provider_num set does not match C1 clinic_ids."
        )

    mappings: list[C1ProviderMapping] = []
    seen_npis: set[str] = set()
    seen_uuids: set[str] = set()

    for clinic in registry.clinics:
        p_row = primary_rows[clinic.clinic_id]
        u_row = urgent_rows[clinic.clinic_id]
        for field in ("npi", "name", "city", "state", "zip", "lat", "lon"):
            if p_row.get(field, "") != u_row.get(field, ""):
                raise ClinicalPreflightError(
                    f"Dual Synthea facility CSV mismatch on '{field}' for {clinic.clinic_id}."
                )
        if p_row.get("emergency", "") != "" or u_row.get("emergency", "") != "":
            raise ClinicalPreflightError(
                f"Outpatient C1 clinic {clinic.clinic_id} must have blank 'emergency' field."
            )

        if p_row.get("name", "") != clinic.facility_name:
            raise ClinicalPreflightError(
                f"Facility CSV name mismatch for {clinic.clinic_id}: "
                f"csv={p_row.get('name', '')!r}, c1={clinic.facility_name!r}."
            )
        if p_row.get("city", "") != clinic.synthea_city:
            raise ClinicalPreflightError(
                f"Facility CSV city mismatch for {clinic.clinic_id}: "
                f"csv={p_row.get('city', '')!r}, c1={clinic.synthea_city!r}."
            )
        if p_row.get("state", "") != "CA":
            raise ClinicalPreflightError(
                f"Facility CSV state mismatch for {clinic.clinic_id}: "
                f"csv={p_row.get('state', '')!r}, expected 'CA'."
            )
        if p_row.get("zip", "") != clinic.zip_code:
            raise ClinicalPreflightError(
                f"Facility CSV zip mismatch for {clinic.clinic_id}: "
                f"csv={p_row.get('zip', '')!r}, c1={clinic.zip_code!r}."
            )
        try:
            csv_lat = float(p_row.get("lat", ""))
            csv_lon = float(p_row.get("lon", ""))
        except ValueError as exc:
            raise ClinicalPreflightError(
                f"Invalid lat/lon in facility CSV for {clinic.clinic_id}: "
                f"lat={p_row.get('lat', '')!r}, lon={p_row.get('lon', '')!r}."
            ) from exc
        if abs(csv_lat - clinic.snapped_lat) > 1e-6 or abs(csv_lon - clinic.snapped_lon) > 1e-6:
            raise ClinicalPreflightError(
                f"Facility CSV coordinate mismatch for {clinic.clinic_id}: "
                f"csv=({csv_lat}, {csv_lon}), c1=({clinic.snapped_lat}, {clinic.snapped_lon})."
            )

        npi = p_row["npi"]
        csv_name = p_row["name"]
        if not npi:
            raise ClinicalPreflightError(f"Blank NPI for clinic {clinic.clinic_id}.")
        if npi in seen_npis:
            raise ClinicalPreflightError(f"Duplicate NPI '{npi}' across C1 facility CSVs.")
        seen_npis.add(npi)

        org_uuid = synthea_provider_uuid(npi, csv_name)
        if org_uuid in seen_uuids:
            raise ClinicalPreflightError(
                f"Duplicate Synthea provider UUID '{org_uuid}' for clinic {clinic.clinic_id}."
            )
        seen_uuids.add(org_uuid)

        mappings.append(
            C1ProviderMapping(
                clinic_id=clinic.clinic_id,
                npi=npi,
                facility_name=clinic.facility_name,
                synthea_org_uuid=org_uuid,
                synthea_city=clinic.synthea_city,
                snapped_lat=clinic.snapped_lat,
                snapped_lon=clinic.snapped_lon,
            )
        )

    mappings.sort(key=lambda item: item.clinic_id)
    return tuple(mappings)


def render_synthea_properties(
    *,
    output_dir: Path,
    primary_care_csv: Path,
    urgent_care_csv: Path,
    empty_va_csv: Path,
    thread_pool_size: int = REQUIRED_THREAD_POOL_SIZE,
) -> str:
    """Render deterministic per-batch Synthea v4.0.0 properties with strict 8-CSV export."""
    if isinstance(thread_pool_size, bool) or thread_pool_size != REQUIRED_THREAD_POOL_SIZE:
        raise ValueError(
            f"thread_pool_size must strictly equal {REQUIRED_THREAD_POOL_SIZE}, "
            f"got {thread_pool_size!r}."
        )

    included_csvs = ",".join(sorted(CORE_CSV_FILES))
    base_dir = output_dir.as_posix().rstrip("/") + "/"
    props: dict[str, str] = {
        "exporter.baseDirectory": base_dir,
        "exporter.bfd.export": "false",
        "exporter.ccda.export": "false",
        "exporter.cdw.export": "false",
        "exporter.clinical_note.export": "false",
        "exporter.cpcds.export": "false",
        "exporter.csv.append_mode": "false",
        "exporter.csv.excluded_files": "",
        "exporter.csv.export": "true",
        "exporter.csv.folder_per_run": "false",
        "exporter.csv.included_files": included_csvs,
        "exporter.fhir.export": "false",
        "exporter.fhir_dstu2.export": "false",
        "exporter.fhir_stu3.export": "false",
        "exporter.groups.fhir.export": "false",
        "exporter.hospital.fhir.export": "false",
        "exporter.hospital.fhir_dstu2.export": "false",
        "exporter.hospital.fhir_stu3.export": "false",
        "exporter.json.export": "false",
        "exporter.metadata.export": "false",
        "exporter.practitioner.fhir.export": "false",
        "exporter.practitioner.fhir_dstu2.export": "false",
        "exporter.practitioner.fhir_stu3.export": "false",
        "exporter.symptoms.csv.export": "false",
        "exporter.symptoms.text.export": "false",
        "exporter.text.export": "false",
        "exporter.years_of_history": "10",
        "generate.log_patients.detail": "none",
        "generate.only_alive_patients": "true",
        "generate.providers.default_to_hospital_on_failure": "true",
        "generate.providers.hospitals.default_file": "providers/hospitals.csv",
        "generate.providers.ihs.primarycare.default_file": "",
        "generate.providers.maximum_search_distance": "1000",
        "generate.providers.primarycare.default_file": primary_care_csv.as_posix(),
        "generate.providers.selection_behavior": "nearest",
        "generate.providers.urgentcare.default_file": urgent_care_csv.as_posix(),
        "generate.providers.veterans.default_file": empty_va_csv.as_posix(),
        "generate.thread_pool_size": str(REQUIRED_THREAD_POOL_SIZE),
    }
    lines = [
        f"{key} = {value}".rstrip() if value == "" else f"{key} = {value}"
        for key, value in sorted(props.items())
    ]
    return "\n".join(lines) + "\n"


def validate_batch_csv_quarantine(csv_dir: Path) -> dict[str, Path]:
    """Enforce strict 8-CSV quarantine on a Synthea output/csv directory."""
    if not csv_dir.is_dir():
        raise BillingQuarantineError(f"Synthea CSV output directory missing: {csv_dir}")

    entries = sorted(csv_dir.iterdir(), key=lambda p: p.name)
    unexpected_dirs = [p.name for p in entries if p.is_dir()]
    if unexpected_dirs:
        raise BillingQuarantineError(
            f"Unexpected subdirectories in Synthea CSV output {csv_dir}: {unexpected_dirs}"
        )

    actual_files = {p.name: p for p in entries if p.is_file()}
    unexpected_files = sorted(set(actual_files.keys()) - CORE_CSV_FILES)
    if unexpected_files:
        raise BillingQuarantineError(
            f"Forbidden or unexpected CSV files found in {csv_dir}: {unexpected_files}"
        )

    missing_files = sorted(CORE_CSV_FILES - set(actual_files.keys()))
    if missing_files:
        raise BillingQuarantineError(
            f"Missing required core Synthea CSV files in {csv_dir}: {missing_files}"
        )

    return {table: actual_files[f"{table}.csv"] for table in CORE_TABLES}


class SubprocessSyntheaRunner:
    """Concrete Synthea v4.0.0 JVM subprocess runner pinned to OpenJDK 17 and cutoff date."""

    def __init__(
        self,
        java17_bin: Path,
        synthea_jar: Path,
        *,
        reference_cutoff_date: str = REFERENCE_CUTOFF_DATE,
    ) -> None:
        self._java17_bin = java17_bin
        self._synthea_jar = synthea_jar
        self._reference_arg = reference_cutoff_date.replace("-", "")

    def run_city_batch(
        self,
        batch: CityBatchSpec,
        batch_dir: Path,
        properties_path: Path,
    ) -> Path:
        """Invoke Synthea v4.0.0 for a single city batch and return its `output/csv` path."""
        timeout_seconds = compute_city_timeout_seconds(batch.population_size)
        cmd: list[str] = [
            str(self._java17_bin),
            SYNTHEA_JVM_MAX_HEAP,
            "-Duser.timezone=UTC",
            "-jar",
            str(self._synthea_jar),
            "-c",
            str(properties_path),
            "-r",
            self._reference_arg,
            "-e",
            self._reference_arg,
            "-s",
            str(batch.seed_s),
            "-cs",
            str(batch.clinician_seed_cs),
            "-p",
            str(batch.population_size),
            "California",
            batch.synthea_city,
        ]
        try:
            completed = subprocess.run(
                cmd,
                cwd=batch_dir,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Synthea execution timed out for city '{batch.synthea_city}' "
                f"after {timeout_seconds}s."
            ) from exc
        if completed.returncode != 0:
            tail = "\n".join(
                part.strip()[-2000:]
                for part in (completed.stdout, completed.stderr)
                if part.strip()
            )
            raise RuntimeError(
                f"Synthea execution failed for city '{batch.synthea_city}' "
                f"(exit={completed.returncode}): {tail}"
            )
        return batch_dir / "output" / "csv"


def _execute_single_city_batch(
    batch: CityBatchSpec,
    batches_root: Path,
    primary_care_csv: Path,
    urgent_care_csv: Path,
    runner: SyntheaRunner,
    thread_pool_size: int,
) -> SyntheaBatchResult:
    city_dir = batches_root / slugify_city(batch.synthea_city)
    if city_dir.exists():
        shutil.rmtree(city_dir)
    city_dir.mkdir(parents=True, exist_ok=True)

    empty_va_csv = city_dir / "va_facilities_empty.csv"
    empty_va_csv.write_text(f"{VA_FACILITIES_CSV_HEADER}\n", encoding="utf-8")

    output_dir = city_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    props_path = city_dir / "synthea.properties"
    props_text = render_synthea_properties(
        output_dir=output_dir,
        primary_care_csv=primary_care_csv,
        urgent_care_csv=urgent_care_csv,
        empty_va_csv=empty_va_csv,
        thread_pool_size=thread_pool_size,
    )
    props_path.write_text(props_text, encoding="utf-8")

    csv_dir = runner.run_city_batch(batch, city_dir, props_path)
    csv_paths = validate_batch_csv_quarantine(csv_dir)
    return SyntheaBatchResult(batch=batch, csv_dir=csv_dir, csv_paths=csv_paths)


def run_multi_city_synthea(
    *,
    batches: Sequence[CityBatchSpec],
    batches_root: Path,
    primary_care_csv: Path,
    urgent_care_csv: Path,
    runner: SyntheaRunner,
    thread_pool_size: int = REQUIRED_THREAD_POOL_SIZE,
    max_workers: int = 1,
) -> tuple[SyntheaBatchResult, ...]:
    """Execute per-city Synthea batches (bounded LPT pool) and return in canonical city order."""
    if not batches:
        raise ValueError("batches must not be empty.")
    if isinstance(max_workers, bool) or max_workers < 1:
        raise ValueError(f"max_workers must be >= 1, got {max_workers!r}.")

    ordered_batches = canonical_sort_city_batches(batches)

    if max_workers == 1 or len(ordered_batches) == 1:
        results = [
            _execute_single_city_batch(
                batch,
                batches_root,
                primary_care_csv,
                urgent_care_csv,
                runner,
                thread_pool_size,
            )
            for batch in ordered_batches
        ]
        return tuple(results)

    # Schedule largest-population cities first (LPT) across bounded single-threaded JVMs.
    lpt_batches = sorted(
        ordered_batches,
        key=lambda item: (-item.population_size, item.synthea_city),
    )
    worker_count = min(max_workers, len(lpt_batches))
    results_list: list[SyntheaBatchResult] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [
            executor.submit(
                _execute_single_city_batch,
                batch,
                batches_root,
                primary_care_csv,
                urgent_care_csv,
                runner,
                thread_pool_size,
            )
            for batch in lpt_batches
        ]
        try:
            for future in concurrent.futures.as_completed(futures):
                results_list.append(future.result())
        except Exception:
            for pending in futures:
                pending.cancel()
            raise

    results_list.sort(key=lambda item: item.batch.synthea_city)
    return tuple(results_list)
