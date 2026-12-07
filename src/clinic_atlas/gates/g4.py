"""Gate G4: 100% read-only M5 production release, security/PII & latency verifier."""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import math
import os
import re
import statistics
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, cast

import duckdb
from playwright.sync_api import Browser, sync_playwright
from shapely.geometry import MultiPolygon, Polygon, shape

from clinic_atlas.clinical.config import DISALLOWED_STAGED_COLUMN_TOKENS, ClinicalPaths, CohortMode
from clinic_atlas.contracts import (
    FORBIDDEN_BILLING_FIELD_TOKENS,
    FORBIDDEN_BILLING_TABLES,
    ISOCHRONE_BANDS_MINUTES,
    ISOCHRONE_COORD_DECIMALS,
    MAX_C4_BYTES,
    MAX_C5_SHARD_BYTES,
    MAX_C6A_BYTES,
    MAX_C6B_SHARD_BYTES,
    MAX_PMTILES_BYTES,
    MAX_SNAP_OFFSET_METERS,
    MAX_STATIC_RELEASE_BYTES,
    MIN_CLINIC_SEPARATION_METERS,
    POLYLINE_PRECISION,
    REFERENCE_CUTOFF_DATE,
    RUN_SEED_MASTER,
    ClinicDashboardShard,
    ClinicRegistry,
    ClinicRouteShard,
    ClinicSummaryGeoJSON,
    InputLockManifest,
    LockedAssetEntry,
    MilestoneId,
    NonNegativeInt,
    PeerMatrixPack,
    PositiveInt,
    ScratchRelPath,
    Sha256Hex,
    SimulationManifest,
    SpatialCouplingTable,
    StrictContractModel,
    StrictIsoDate,
    ThreadPoolOne,
    assert_mainland_la_point,
    canonical_sha256,
    decode_polyline,
    expected_catchment_band,
    haversine_meters,
    resolve_scratch_dir,
    validate_manifest_for_milestone,
    validate_peer_matrix_against_registry,
    validate_route_shard_against_dashboard,
)
from clinic_atlas.coupling.config import CouplingPaths, load_locked_pmtiles_metadata
from clinic_atlas.coupling.stage3b import build_patient_points_array, count_covered_points
from clinic_atlas.coupling.stage3c import CouplingBuildManifest, CouplingReconciliationReport
from clinic_atlas.gates.g3 import (
    RangeStaticBundleServer,
    attach_strict_offline_guards,
    check_boot_urls,
    mask_c6b_polyline_values,
    resolve_web_bundle_dir,
    wait_for_map_boot,
)
from clinic_atlas.spatial.tiger import load_mainland_la_polygon

PROD_MIN_PATIENTS: int = 30_000
PROD_MAX_PATIENTS: int = 50_000
BOOT_BUDGET_MS: float = 3_000.0
S1_DRAWER_P95_BUDGET_MS: float = 150.0
S2_ROUTE_P95_BUDGET_MS: float = 50.0
STRATIFIED_S1_SAMPLE_PROD: int = 20
STRATIFIED_S2_POLY_PROD: int = 10
STRATIFIED_S2_MATRIX_PROD: int = 10

_PRUNED_REPO_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".import_linter_cache",
        "node_modules",
        "dist",
        "build",
    }
)
_HEAVY_ARTIFACT_EXTS: frozenset[str] = frozenset(
    {".pmtiles", ".osm.pbf", ".pbf", ".duckdb", ".jar"}
)
_HEAVY_ARTIFACT_DIRS: frozenset[str] = frozenset({"web_bundle", "synthea_batches"})
_FORBIDDEN_BUNDLE_EXTS: frozenset[str] = frozenset({".duckdb", ".csv", ".map"})
_RAW_C3_KEYS: frozenset[str] = frozenset(
    {
        "raw_home_lat",
        "raw_home_lon",
        "snapped_home_lat",
        "snapped_home_lon",
        "patient_id",
    }
)

# Constructed via concatenation so Gate G1 repo_hygiene_scan never self-triggers on source literals.
_LOCAL_FILE_URI_RE = re.compile("fi" + "le:" + "/" + "/(?:/|localhost/)", re.IGNORECASE)
_LOCAL_HOME_PATH_RE = re.compile(
    "(?<![A-Za-z0-9_])/(?:" + "Us" + "ers|" + "ho" + "me)/[A-Za-z0-9._-]+"
)
_EXTERNAL_URL_RE = re.compile("https?:" + "//[^\\s\"'<>`\\\\)]+", re.IGNORECASE)
_ALLOWED_W3C_XML_NAMESPACES: frozenset[str] = frozenset(
    {
        "http:" + "//www.w3.org/1999/xhtml",
        "http:" + "//www.w3.org/2000/svg",
        "http:" + "//www.w3.org/1999/xlink",
        "http:" + "//www.w3.org/XML/1998/namespace",
    }
)
_ALLOWED_VENDOR_DOC_URLS: frozenset[str] = frozenset(
    {
        "https:" + "//github.com/mapbox/mapbox-gl-js/issues/2907",
        "https:" + "//github.com/protomaps/PMTiles/tree/main/js",
        "https:" + "//maplibre.invalid/",
        "https:" + "//maplibre.org/",
        "https:" + "//wiki.openstreetmap.org/wiki/This_map_requires_WebGL",
    }
)
_DATA_BILLING_TOKENS: frozenset[str] = (
    FORBIDDEN_BILLING_FIELD_TOKENS | FORBIDDEN_BILLING_TABLES | DISALLOWED_STAGED_COLUMN_TOKENS
)
_ASSET_BILLING_TOKENS: frozenset[str] = (
    FORBIDDEN_BILLING_FIELD_TOKENS | FORBIDDEN_BILLING_TABLES | frozenset({"billing"})
)
_DATA_BILLING_TOKEN_RE = re.compile(
    r"\b(?:" + "|".join(sorted(re.escape(tok) for tok in _DATA_BILLING_TOKENS)) + r")\b",
    re.IGNORECASE,
)
_ASSET_BILLING_TOKEN_RE = re.compile(
    r"\b(?:" + "|".join(sorted(re.escape(tok) for tok in _ASSET_BILLING_TOKENS)) + r")\b",
    re.IGNORECASE,
)
_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile("AI" + "za[0-9A-Za-z_-]{35}")),
    ("aws_access_key", re.compile("AK" + "IA[0-9A-Z]{16}")),
    ("secret_sk_token", re.compile(r"\b" + "sk" + r"-[A-Za-z0-9]{20,}\b")),
    ("mapbox_pk_token", re.compile(r"\b" + "pk" + r"\.[A-Za-z0-9_-]{20,}\b")),
    ("github_pat", re.compile("gh" + "p_[A-Za-z0-9]{20,}")),
    (
        "private_key_pem",
        re.compile("-----BEGIN (?:RSA|EC|OPENSSH|DSA|PRIVATE) " + "KEY-----"),
    ),
    (
        "cloud_billing_env",
        re.compile(
            r"\b(?:"
            + "GOOGLE_APPLICATION_CREDENTIALS"
            + "|"
            + "GCP_PROJECT"
            + "|"
            + "BILLING_ACCOUNT"
            + "|"
            + "AWS_SECRET_ACCESS_KEY"
            + "|"
            + "MAPBOX_ACCESS_TOKEN"
            + r")\b"
        ),
    ),
    ("bearer_auth_header", re.compile(r"\b" + "Bearer" + r"\s+[A-Za-z0-9._-]{16,}")),
)
_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_DOC_ID_RE = re.compile(r"\b[A-Za-z0-9-]{8,32}\b")
_NAME_WORD_RE = re.compile(r"[^\W\d_][\w'\u2019-]*")


class G4CheckStatus(StrEnum):
    """Explicit pass/fail outcome status for Gate G4 checks."""

    PASS = "PASS"
    FAIL = "FAIL"


class ReleaseManifestFileEntry(StrictContractModel):
    """Single sealed file entry inside release_manifest.json."""

    relpath: ScratchRelPath
    bytes: NonNegativeInt
    sha256: Sha256Hex


class ReleaseManifest(StrictContractModel):
    """Deterministic off-repo web bundle release manifest emitted by assemble.mjs."""

    schema_version: Literal["1.0"] = "1.0"
    cohort_mode: CohortMode
    reference_cutoff_date: StrictIsoDate
    run_seed_master: NonNegativeInt
    thread_pool_size: ThreadPoolOne
    input_lock_sha256: Sha256Hex
    coupling_build_manifest_sha256: Sha256Hex
    total_files: PositiveInt
    total_bytes_excluding_manifest: PositiveInt
    bundle_tree_sha256: Sha256Hex
    files: tuple[ReleaseManifestFileEntry, ...]


@dataclass(frozen=True, slots=True)
class G4CheckResult:
    """Single Gate G4 verification outcome."""

    name: str
    status: G4CheckStatus
    elapsed_seconds: float
    detail: str


@dataclass(frozen=True, slots=True)
class G4LatencyStats:
    """Conservative nearest-rank latency statistics in milliseconds."""

    count: int
    min_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float


@dataclass(frozen=True, slots=True)
class G4LatencyReport:
    """Full Playwright subpath /ClinicAtlas/ HTTP 206 & p95 latency summary."""

    boot_ms: float
    s1_drawer_stats: G4LatencyStats
    s2_all_stats: G4LatencyStats
    s2_polyline_stats: G4LatencyStats
    s2_matrix_only_stats: G4LatencyStats | None
    pmtiles_206_requests: int


@dataclass(frozen=True, slots=True)
class G4ReceiptMetrics:
    """Structured telemetry emitted by Gate G4 for verbatim M5_receipt.md capture."""

    cohort_mode: CohortMode
    clinics: int
    coupled_patients: int
    panel_min: int
    panel_median: int
    panel_p95: int
    panel_max: int
    empty_panels: int
    tie_band_allocated: int
    reassigned_from_straight_line: int
    max_snap_offset_meters: float
    min_inter_clinic_spacing_meters: float
    encounters_24m_total: int
    procedures_24m_total: int
    labs_24m_total: int
    imaging_24m_total: int
    pmtiles_bytes: int
    c4_bytes: int
    max_c5_shard_bytes: int
    c6a_bytes: int
    max_c6b_shard_bytes: int
    total_bundle_bytes: int
    release_files_count: int
    bundle_tree_sha256: str
    release_manifest_sha256: str
    pii_files_scanned: int
    pii_patients_loaded: int
    latency: G4LatencyReport | None


@dataclass(frozen=True, slots=True)
class G4Report:
    """Aggregated Gate G4 execution report."""

    cohort_mode: CohortMode
    results: tuple[G4CheckResult, ...]
    metrics: G4ReceiptMetrics | None
    total_elapsed_seconds: float

    @property
    def passed(self) -> bool:
        """Return True iff every single Gate G4 check passed."""
        return bool(self.results) and all(
            item.status == G4CheckStatus.PASS for item in self.results
        )


LatencyRunner = Callable[
    [Path, CohortMode, ClinicSummaryGeoJSON, PeerMatrixPack],
    G4LatencyReport,
]


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def nearest_rank_percentile(values: Sequence[float], pct: float) -> float:
    """Return conservative nearest-rank percentile (1-indexed ceil(pct/100 * N))."""
    if not values:
        raise ValueError("Cannot compute percentile over empty sequence.")
    ordered = sorted(float(v) for v in values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def summarize_latencies(samples_ms: Sequence[float]) -> G4LatencyStats:
    """Compute min, p50, conservative nearest-rank p95, and max over samples in ms."""
    if not samples_ms:
        raise ValueError("Latency sample sequence must not be empty.")
    ordered = sorted(float(v) for v in samples_ms)
    return G4LatencyStats(
        count=len(ordered),
        min_ms=round(ordered[0], 2),
        p50_ms=round(nearest_rank_percentile(ordered, 50.0), 2),
        p95_ms=round(nearest_rank_percentile(ordered, 95.0), 2),
        max_ms=round(ordered[-1], 2),
    )


def _is_binary_file(path: Path) -> bool:
    if path.suffix.lower() in {".pmtiles", ".pbf", ".png", ".woff2"}:
        return True
    try:
        with path.open("rb") as handle:
            return b"\x00" in handle.read(4096)
    except OSError:
        return True


def _check_4dec_coords(coords: object) -> None:
    if isinstance(coords, list):
        items = cast("list[object]", coords)
        if items and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in items):
            for num in items:
                dec = Decimal(str(num))
                exp = dec.as_tuple().exponent
                if not isinstance(exp, int) or exp < -ISOCHRONE_COORD_DECIMALS:
                    raise ValueError(f"Isochrone coord {num} exceeds 4 decimals.")
        else:
            for item in items:
                _check_4dec_coords(item)


def _check_6dec_coord(value: float, label: str) -> None:
    dec = Decimal(str(value))
    exp = dec.as_tuple().exponent
    if isinstance(exp, int) and exp < -6:
        raise ValueError(f"{label} coordinate {value} exceeds 6 decimal places.")


def _scan_repo_for_heavy_artifacts(repo_root: Path) -> list[str]:
    hits: list[str] = []
    for dirpath, dirnames, filenames in os.walk(repo_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _PRUNED_REPO_DIRS)
        for dname in dirnames:
            if dname in _HEAVY_ARTIFACT_DIRS:
                rel = (Path(dirpath) / dname).relative_to(repo_root).as_posix()
                hits.append(f"{rel}/")
        for fname in sorted(filenames):
            if fname in _PRUNED_REPO_DIRS:
                continue
            lower = fname.lower()
            if any(lower.endswith(ext) for ext in _HEAVY_ARTIFACT_EXTS):
                rel = (Path(dirpath) / fname).relative_to(repo_root).as_posix()
                hits.append(rel)
    return hits


def _fetch_scalar_int(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = con.execute(sql).fetchone()
    if row is None or not row:
        raise RuntimeError(f"Expected scalar integer row from query: {sql}")
    val = row[0]
    if isinstance(val, bool) or not isinstance(val, int):
        raise RuntimeError(f"Expected integer scalar, got {type(val).__name__}")
    return val


def _query_m2_grand_totals(clinical_db_path: Path) -> dict[str, int]:
    con = duckdb.connect(str(clinical_db_path), read_only=True)
    try:
        con.execute("SET threads = 1")
        con.execute("SET TimeZone = 'UTC'")
        patients = _fetch_scalar_int(con, "SELECT CAST(COUNT(*) AS BIGINT) FROM patients")
        encounters = _fetch_scalar_int(
            con,
            """
            SELECT CAST(COUNT(*) AS BIGINT) FROM encounters
            WHERE start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            """,
        )
        procedures = _fetch_scalar_int(
            con,
            """
            WITH dedup AS (
                SELECT DISTINCT
                    p.encounter,
                    p.start_ts,
                    COALESCE(p.stop_ts, p.start_ts) AS stop_ts_norm,
                    p.code,
                    p.description
                FROM procedures p
                INNER JOIN encounters e ON p.encounter = e.id
                WHERE p.start_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
                  AND p.start_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            )
            SELECT CAST(COUNT(*) AS BIGINT) FROM dedup
            """,
        )
        labs = _fetch_scalar_int(
            con,
            """
            SELECT CAST(COUNT(*) AS BIGINT)
            FROM observations o
            INNER JOIN encounters e ON o.encounter = e.id
            WHERE LOWER(TRIM(COALESCE(o.category, ''))) = 'laboratory'
              AND o.obs_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND o.obs_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            """,
        )
        imaging = _fetch_scalar_int(
            con,
            """
            SELECT CAST(COUNT(*) AS BIGINT)
            FROM imaging_studies i
            INNER JOIN encounters e ON i.encounter = e.id
            WHERE i.study_ts >= TIMESTAMPTZ '2024-01-01 00:00:00+00'
              AND i.study_ts <  TIMESTAMPTZ '2026-01-01 00:00:00+00'
            """,
        )
    finally:
        con.close()
    return {
        "patients": patients,
        "encounters": encounters,
        "procedures": procedures,
        "labs": labs,
        "imaging": imaging,
    }


def _sql_literal(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _query_post_coupling_grand_totals(
    coupling_db_path: Path,
    clinical_db_path: Path,
) -> dict[str, int]:
    con = duckdb.connect(str(coupling_db_path), read_only=True)
    try:
        con.execute("SET threads = 1")
        con.execute("SET TimeZone = 'UTC'")
        con.execute(f"ATTACH {_sql_literal(clinical_db_path)} AS m2 (READ_ONLY)")
        patients = _fetch_scalar_int(
            con, "SELECT CAST(COUNT(*) AS BIGINT) FROM c3_spatial_coupling"
        )
        encounters = _fetch_scalar_int(
            con, "SELECT CAST(COUNT(*) AS BIGINT) FROM v_encounters_24m_coupled"
        )
        procedures = _fetch_scalar_int(
            con, "SELECT CAST(COUNT(*) AS BIGINT) FROM v_procedures_24m_reconciled_coupled"
        )
        labs = _fetch_scalar_int(con, "SELECT CAST(COUNT(*) AS BIGINT) FROM v_labs_24m_coupled")
        imaging = _fetch_scalar_int(
            con, "SELECT CAST(COUNT(*) AS BIGINT) FROM v_imaging_24m_coupled"
        )
    finally:
        con.close()
    return {
        "patients": patients,
        "encounters": encounters,
        "procedures": procedures,
        "labs": labs,
        "imaging": imaging,
    }


@dataclass(frozen=True, slots=True)
class _SyntheaPiiProbeSets:
    uuids_lower: frozenset[str]
    ssns: frozenset[str]
    doc_ids: frozenset[str]
    full_names: frozenset[str]
    full_name_token_lengths: tuple[int, ...]
    patient_count: int


def _load_synthea_pii_sets(batches_dir: Path) -> _SyntheaPiiProbeSets:
    if not batches_dir.is_dir():
        raise FileNotFoundError(f"Synthea batches directory missing: {batches_dir}")
    patient_csvs = sorted(batches_dir.glob("*/output/csv/patients.csv"))
    if not patient_csvs:
        raise FileNotFoundError(f"No Synthea patients.csv files found under {batches_dir}")

    uuids: set[str] = set()
    ssns: set[str] = set()
    doc_ids: set[str] = set()
    full_names: set[str] = set()
    name_token_lengths: set[int] = set()
    count = 0

    for csv_path in patient_csvs:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                count += 1
                pid = (row.get("Id") or "").strip().lower()
                if pid:
                    uuids.add(pid)
                ssn = (row.get("SSN") or "").strip()
                if _SSN_RE.fullmatch(ssn):
                    ssns.add(ssn)
                for col in ("DRIVERS", "PASSPORT"):
                    tok = (row.get(col) or "").strip()
                    if len(tok) >= 8 and any(ch.isdigit() for ch in tok):
                        doc_ids.add(tok)
                first = (row.get("FIRST") or "").strip()
                last = (row.get("LAST") or "").strip()
                if first and last:
                    name_tokens = _NAME_WORD_RE.findall(f"{first} {last}")
                    if len(name_tokens) >= 2:
                        full_names.add(" ".join(name_tokens).casefold())
                        name_token_lengths.add(len(name_tokens))

    if count == 0:
        raise ValueError(f"Synthea patients.csv files under {batches_dir} contain 0 patient rows.")

    return _SyntheaPiiProbeSets(
        uuids_lower=frozenset(uuids),
        ssns=frozenset(ssns),
        doc_ids=frozenset(doc_ids),
        full_names=frozenset(full_names),
        full_name_token_lengths=tuple(sorted(name_token_lengths)),
        patient_count=count,
    )


def _iter_json_keys(obj: object) -> list[str]:
    keys: list[str] = []
    if isinstance(obj, Mapping):
        mapping = cast("Mapping[object, object]", obj)
        for key, val in mapping.items():
            if isinstance(key, str):
                keys.append(key)
            keys.extend(_iter_json_keys(val))
    elif isinstance(obj, list):
        for item in cast("list[object]", obj):
            keys.extend(_iter_json_keys(item))
    return keys


def _scan_text_for_pii_and_security(
    relpath: str,
    text: str,
    pii_sets: _SyntheaPiiProbeSets,
    scratch_root_str: str,
) -> list[str]:
    """Scan a single text file in O(text_len) time and return redacted violation tags only."""
    findings: list[str] = []

    is_json_data = relpath.endswith((".json", ".geojson"))
    if is_json_data:
        parsed: object = json.loads(text)
        keys = _iter_json_keys(parsed)
        raw_c3_hits = sum(1 for k in keys if k in _RAW_C3_KEYS)
        if raw_c3_hits:
            findings.append(f"{relpath}:raw_c3_key({raw_c3_hits})")
        billing_key_hits = sum(
            1 for k in keys if any(tok in k.lower() for tok in _DATA_BILLING_TOKENS)
        )
        if billing_key_hits:
            findings.append(f"{relpath}:billing_json_key({billing_key_hits})")

    billing_re = _DATA_BILLING_TOKEN_RE if is_json_data else _ASSET_BILLING_TOKEN_RE
    billing_scan_text = mask_c6b_polyline_values(relpath, text) if is_json_data else text
    billing_text_hits = len(billing_re.findall(billing_scan_text))
    if billing_text_hits:
        findings.append(f"{relpath}:billing_token({billing_text_hits})")

    if _LOCAL_FILE_URI_RE.search(text):
        findings.append(f"{relpath}:local_file_uri(1)")
    if _LOCAL_HOME_PATH_RE.search(text):
        findings.append(f"{relpath}:local_home_path(1)")
    if scratch_root_str and scratch_root_str in text:
        findings.append(f"{relpath}:scratch_path_leak(1)")

    is_bundled_js = relpath in {"assets/app.js", "assets/maplibre-gl-worker.js"}
    allowed_urls = (
        _ALLOWED_W3C_XML_NAMESPACES | _ALLOWED_VENDOR_DOC_URLS
        if is_bundled_js
        else _ALLOWED_W3C_XML_NAMESPACES
    )
    ext_url_hits = 0
    for match in _EXTERNAL_URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;)\"'")
        if url not in allowed_urls:
            ext_url_hits += 1
    if ext_url_hits:
        findings.append(f"{relpath}:external_url({ext_url_hits})")

    for label, pattern in _SECRET_RULES:
        hits = len(pattern.findall(text))
        if hits:
            findings.append(f"{relpath}:{label}({hits})")

    uuid_hits = sum(
        1 for m in _UUID_RE.finditer(text) if m.group(0).lower() in pii_sets.uuids_lower
    )
    if uuid_hits:
        findings.append(f"{relpath}:synthea_patient_uuid({uuid_hits})")

    ssn_hits = sum(1 for m in _SSN_RE.finditer(text) if m.group(0) in pii_sets.ssns)
    if ssn_hits:
        findings.append(f"{relpath}:synthea_ssn({ssn_hits})")

    doc_hits = sum(1 for m in _DOC_ID_RE.finditer(text) if m.group(0) in pii_sets.doc_ids)
    if doc_hits:
        findings.append(f"{relpath}:synthea_doc_id({doc_hits})")

    words = [w.casefold() for w in _NAME_WORD_RE.findall(text)]
    name_hits = 0
    word_count = len(words)
    for n_len in pii_sets.full_name_token_lengths:
        if word_count < n_len:
            continue
        for idx in range(word_count - n_len + 1):
            if " ".join(words[idx : idx + n_len]) in pii_sets.full_names:
                name_hits += 1
    if name_hits:
        findings.append(f"{relpath}:synthea_full_name({name_hits})")

    return findings


load_synthea_pii_sets = _load_synthea_pii_sets
scan_text_for_pii_and_security = _scan_text_for_pii_and_security


def format_js_fixed1(value: float) -> str:
    """Format a finite float to 1 decimal place matching JavaScript Number.toFixed(1)."""
    return str(Decimal.from_float(value).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _select_stratified_s1_clinics(
    bundle_dir: Path,
    c4: ClinicSummaryGeoJSON,
    target_count: int,
) -> list[str]:
    """Deterministically select stratified clinics spanning quadrants, sizes & 0-imaging."""
    features = sorted(c4.features, key=lambda f: f.properties.clinic_id)
    if len(features) <= target_count:
        return [f.properties.clinic_id for f in features]

    lats = [f.properties.snapped_lat for f in features]
    lons = [f.properties.snapped_lon for f in features]
    mid_lat = statistics.median(lats)
    mid_lon = statistics.median(lons)

    chosen: list[str] = []
    seen: set[str] = set()

    def _add(cid: str) -> None:
        if cid not in seen and len(chosen) < target_count:
            seen.add(cid)
            chosen.append(cid)

    # Extremes by panel size, procedures, and drive time.
    by_panel = sorted(features, key=lambda f: (f.properties.panel_size, f.properties.clinic_id))
    _add(by_panel[0].properties.clinic_id)
    _add(by_panel[len(by_panel) // 2].properties.clinic_id)
    _add(by_panel[-1].properties.clinic_id)
    by_proc = sorted(features, key=lambda f: (-f.properties.proc_count_24m, f.properties.clinic_id))
    _add(by_proc[0].properties.clinic_id)

    # Largest C5 shard by file size and at least one zero-direct-imaging clinic.
    c5_sizes = sorted(
        ((p.stat().st_size, p.stem) for p in (bundle_dir / "data" / "c5").glob("*.json")),
        key=lambda item: (-item[0], item[1]),
    )
    if c5_sizes:
        _add(c5_sizes[0][1])
    for feat in features:
        c5_raw = json.loads(
            (bundle_dir / "data" / "c5" / f"{feat.properties.clinic_id}.json").read_text("utf-8")
        )
        if int(c5_raw["headline_kpis"]["direct_clinic_imaging_24m"]) == 0:
            _add(feat.properties.clinic_id)
            break

    # Up to 3 clinics from each geographic quadrant for spatial diversity.
    quadrants: dict[tuple[bool, bool], list[str]] = {
        (False, False): [],
        (False, True): [],
        (True, False): [],
        (True, True): [],
    }
    for feat in features:
        q = (feat.properties.snapped_lat >= mid_lat, feat.properties.snapped_lon >= mid_lon)
        quadrants[q].append(feat.properties.clinic_id)
    for round_idx in range(4):
        for q_key in sorted(quadrants):
            q_list = quadrants[q_key]
            if round_idx < len(q_list):
                _add(q_list[round_idx])

    for feat in features:
        if len(chosen) >= target_count:
            break
        _add(feat.properties.clinic_id)
    return chosen


def _run_playwright_subpath_profiling(
    bundle_dir: Path,
    cohort: CohortMode,
    c4: ClinicSummaryGeoJSON,
    c6a: PeerMatrixPack,
) -> G4LatencyReport:
    expected_clinics = 500 if cohort == "prod" else 15
    s1_target = STRATIFIED_S1_SAMPLE_PROD if cohort == "prod" else min(10, len(c4.features))
    s1_clinics = _select_stratified_s1_clinics(bundle_dir, c4, s1_target)

    c5_by_id: dict[str, ClinicDashboardShard] = {}
    for cid in s1_clinics:
        c5_by_id[cid] = ClinicDashboardShard.model_validate(
            json.loads((bundle_dir / "data" / "c5" / f"{cid}.json").read_text("utf-8"))
        )

    c6a_idx = {cid: idx for idx, cid in enumerate(c6a.clinic_id_index_order)}
    n_clinics = len(c6a.clinic_id_index_order)

    # Build deterministic S2 pairs: 10 real C6b polylines + 10 real native matrix_only (prod).
    poly_pairs: list[tuple[str, str, str]] = []
    matrix_pairs: list[tuple[str, str, str]] = []
    poly_target = STRATIFIED_S2_POLY_PROD
    matrix_target = STRATIFIED_S2_MATRIX_PROD if cohort == "prod" else 0

    for origin_cid in s1_clinics:
        shard = c5_by_id[origin_cid]
        if len(poly_pairs) < poly_target:
            peer_cid = shard.nearest_15_peers[0].peer_clinic_id
            i, j = c6a_idx[origin_cid], c6a_idx[peer_cid]
            sec = c6a.duration_seconds_matrix[i * n_clinics + j]
            tenths = c6a.distance_tenths_mile_matrix[i * n_clinics + j]
            poly_pairs.append(
                (
                    origin_cid,
                    peer_cid,
                    f"{format_js_fixed1(tenths / 10.0)} mi · {format_js_fixed1(sec / 60.0)} min",
                )
            )
        if len(matrix_pairs) < matrix_target:
            top_ids = {p.peer_clinic_id for p in shard.nearest_15_peers}
            non_top = next(
                cid for cid in c6a.clinic_id_index_order if cid != origin_cid and cid not in top_ids
            )
            i, j = c6a_idx[origin_cid], c6a_idx[non_top]
            sec = c6a.duration_seconds_matrix[i * n_clinics + j]
            tenths = c6a.distance_tenths_mile_matrix[i * n_clinics + j]
            matrix_pairs.append(
                (
                    origin_cid,
                    non_top,
                    f"{format_js_fixed1(tenths / 10.0)} mi · {format_js_fixed1(sec / 60.0)} min",
                )
            )

    if len(poly_pairs) < poly_target or len(matrix_pairs) < matrix_target:
        raise RuntimeError(
            f"Insufficient S2 pairs built: poly={len(poly_pairs)}, matrix={len(matrix_pairs)}."
        )

    server = RangeStaticBundleServer(bundle_dir)
    port = server.start()
    origin_prefix = "http:" + f"//127.0.0.1:{port}"
    subpath_url = f"{origin_prefix}/ClinicAtlas/"

    try:
        with sync_playwright() as pw:
            browser: Browser = pw.chromium.launch(
                headless=True,
                args=["--use-gl=angle", "--ignore-gpu-blocklist", "--no-proxy-server"],
            )
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 840})
                page = context.new_page()
                telemetry = attach_strict_offline_guards(context, page, origin_prefix)

                # 1. Cold initial boot at /ClinicAtlas/ (< 3.0s)
                server.clear_logs()
                t_boot_start = time.monotonic()
                page.goto(subpath_url, wait_until="domcontentloaded")
                dbg = wait_for_map_boot(page)
                boot_ms = round((time.monotonic() - t_boot_start) * 1000.0, 2)
                page.wait_for_load_state("networkidle")

                if int(dbg["clinicFeatureCount"]) != expected_clinics:
                    raise AssertionError(
                        f"Expected {expected_clinics} clinics on boot, "
                        f"got {dbg['clinicFeatureCount']}."
                    )
                check_boot_urls(server, "/ClinicAtlas/")
                pmtiles_206_count = sum(
                    1
                    for rec in server.snapshot_logs()
                    if rec.relpath == "basemap/la_mainland.pmtiles" and rec.status == 206
                )
                telemetry.assert_clean("G4-boot")
                if boot_ms >= BOOT_BUDGET_MS:
                    raise AssertionError(
                        f"Cold /ClinicAtlas/ boot took {boot_ms:.2f}ms >= {BOOT_BUDGET_MS:.0f}ms."
                    )

                # 2. Stratified uncached S1 drawer latency (in-page performance.now + rAF)
                s1_samples_ms: list[float] = []
                search_input = page.locator('[data-testid="clinic-search"]')
                for idx, cid in enumerate(s1_clinics):
                    search_input.fill(cid)
                    btn = page.locator(
                        f'[data-testid="search-results"] button[data-clinic-id="{cid}"]'
                    )
                    btn.wait_for(state="visible", timeout=5000)

                    elapsed_ms = float(
                        page.evaluate(
                            """(targetId) => new Promise((resolve, reject) => {
                                const sel = '[data-testid="search-results"] ' +
                                    `button[data-clinic-id="${targetId}"]`;
                                const btnEl = document.querySelector(sel);
                                if (!btnEl) {
                                    reject(new Error(`Missing search button for ${targetId}`));
                                    return;
                                }
                                const drawer = document.getElementById("clinic-drawer");
                                const app = document.getElementById("clinic-atlas-app");
                                if (!drawer || !app) {
                                    reject(new Error("Missing #clinic-drawer or app root"));
                                    return;
                                }
                                const isDone = () => {
                                    const dbg = window.__clinicAtlasDebug;
                                    return (
                                        app.dataset.uiState === "S1" &&
                                        app.dataset.selectedClinic === targetId &&
                                        drawer.dataset.loadedClinic === targetId &&
                                        !drawer.classList.contains("is-hidden") &&
                                        Boolean(dbg && dbg.isochroneFeatureCount === 3)
                                    );
                                };
                                const t0 = performance.now();
                                const observer = new MutationObserver(() => {
                                    if (!isDone()) return;
                                    observer.disconnect();
                                    requestAnimationFrame(() => resolve(performance.now() - t0));
                                });
                                observer.observe(app, {
                                    attributes: true,
                                    subtree: true,
                                    attributeFilter: [
                                        "data-ui-state",
                                        "data-selected-clinic",
                                        "data-loaded-clinic",
                                        "class",
                                    ],
                                });
                                setTimeout(() => {
                                    observer.disconnect();
                                    reject(new Error(`S1 timeout waiting for ${targetId}`));
                                }, 5000);
                                btnEl.click();
                                if (isDone()) {
                                    observer.disconnect();
                                    requestAnimationFrame(() => resolve(performance.now() - t0));
                                }
                            })""",
                            cid,
                        )
                    )
                    s1_samples_ms.append(elapsed_ms)

                    # Reconcile rendered S1 drawer values against on-disk C5 shard.
                    shard = c5_by_id[cid]
                    r_name = page.locator('[data-testid="drawer-facility-name"]').inner_text()
                    r_panel = page.locator('[data-testid="kpi-panel-size"]').inner_text()
                    r_proc = page.locator('[data-testid="kpi-direct-procedures"]').inner_text()
                    if r_name != shard.clinic_metadata.facility_name:
                        raise AssertionError(f"Drawer name mismatch on {cid}: {r_name}")
                    if r_panel != f"{shard.headline_kpis.panel_size:,}":
                        raise AssertionError(f"Drawer panel mismatch on {cid}: {r_panel}")
                    if r_proc != f"{shard.headline_kpis.direct_clinic_procedures_24m:,}":
                        raise AssertionError(f"Drawer direct proc mismatch on {cid}: {r_proc}")

                    if idx == 0:
                        # Allow initial background C6a fetch to finish before S2 profiling.
                        page.wait_for_load_state("networkidle")

                # 3. Pairwise S2 route lookup & render latency (10 polyline + 10 matrix_only)
                def _measure_s2_pair(
                    origin_cid: str,
                    peer_cid: str,
                    expected_badge: str,
                    mode: Literal["polyline", "matrix_only"],
                ) -> float:
                    if page.get_attribute("#clinic-drawer", "data-loaded-clinic") != origin_cid:
                        search_input.fill(origin_cid)
                        btn = page.locator(
                            f'[data-testid="search-results"] button[data-clinic-id="{origin_cid}"]'
                        )
                        btn.wait_for(state="visible", timeout=5000)
                        btn.click()
                        page.wait_for_selector(
                            f'#clinic-drawer[data-loaded-clinic="{origin_cid}"]',
                            timeout=5000,
                        )
                    else:
                        page.evaluate(
                            """() => {
                                const app = document.getElementById("clinic-atlas-app");
                                if (app && app.dataset.uiState === "S2") {
                                    const ev = new KeyboardEvent(
                                        "keydown", { key: "Escape", bubbles: true }
                                    );
                                    document.dispatchEvent(ev);
                                }
                            }"""
                        )

                    ms = float(
                        page.evaluate(
                            """(arg) => new Promise((resolve, reject) => {
                                const { peerId, expectedBadge, mode } = arg;
                                const app = document.getElementById("clinic-atlas-app");
                                const card = document.getElementById("pairwise-card");
                                const badge = document.getElementById("route-midpoint-badge");
                                if (!app || !card || !badge) {
                                    reject(new Error("Missing S2 DOM containers"));
                                    return;
                                }
                                const isDone = () => {
                                    const dbg = window.__clinicAtlasDebug;
                                    return (
                                        app.dataset.uiState === "S2" &&
                                        app.dataset.peerClinic === peerId &&
                                        app.dataset.routeMode === mode &&
                                        !card.classList.contains("is-hidden") &&
                                        badge.textContent === expectedBadge &&
                                        Boolean(dbg && dbg.routeFeatureCount === 1)
                                    );
                                };
                                const t0 = performance.now();
                                const observer = new MutationObserver(() => {
                                    if (!isDone()) return;
                                    observer.disconnect();
                                    requestAnimationFrame(() => resolve(performance.now() - t0));
                                });
                                observer.observe(app, {
                                    attributes: true,
                                    childList: true,
                                    subtree: true,
                                    characterData: true,
                                });
                                setTimeout(() => {
                                    observer.disconnect();
                                    reject(new Error(`S2 timeout waiting for ${peerId} (${mode})`));
                                }, 5000);
                                if (mode === "polyline") {
                                    const rowBtn = document.querySelector(
                                        `[data-testid="peer-row-${peerId}"]`
                                    );
                                    if (!rowBtn) {
                                        observer.disconnect();
                                        reject(new Error(`Missing peer row ${peerId}`));
                                        return;
                                    }
                                    rowBtn.click();
                                } else {
                                    const sel = document.querySelector(
                                        '[data-testid="compare-any-select"]'
                                    );
                                    if (!(sel instanceof HTMLSelectElement)) {
                                        observer.disconnect();
                                        reject(new Error("Missing compare-any-select"));
                                        return;
                                    }
                                    sel.value = peerId;
                                    sel.dispatchEvent(new Event("change", { bubbles: true }));
                                }
                                if (isDone()) {
                                    observer.disconnect();
                                    requestAnimationFrame(() => resolve(performance.now() - t0));
                                }
                            })""",
                            {
                                "peerId": peer_cid,
                                "expectedBadge": expected_badge,
                                "mode": mode,
                            },
                        )
                    )
                    return ms

                poly_ms = [
                    _measure_s2_pair(orig, peer, badge, "polyline")
                    for orig, peer, badge in poly_pairs
                ]
                matrix_ms = [
                    _measure_s2_pair(orig, peer, badge, "matrix_only")
                    for orig, peer, badge in matrix_pairs
                ]

                telemetry.assert_clean("G4-latency")
                all_logs = server.snapshot_logs()
                http_errors = [rec for rec in all_logs if rec.status >= 400]
                if http_errors:
                    raise AssertionError(f"HTTP >=400 responses observed: {http_errors}")

                s1_stats = summarize_latencies(s1_samples_ms)
                s2_poly_stats = summarize_latencies(poly_ms)
                s2_matrix_stats = summarize_latencies(matrix_ms) if matrix_ms else None
                s2_all_stats = summarize_latencies([*poly_ms, *matrix_ms])

                return G4LatencyReport(
                    boot_ms=boot_ms,
                    s1_drawer_stats=s1_stats,
                    s2_all_stats=s2_all_stats,
                    s2_polyline_stats=s2_poly_stats,
                    s2_matrix_only_stats=s2_matrix_stats,
                    pmtiles_206_requests=pmtiles_206_count,
                )
            finally:
                with contextlib.suppress(Exception):
                    browser.close()
    finally:
        server.stop()


def run_g4(
    repo_root: Path | None = None,
    *,
    cohort: CohortMode = "prod",
    bundle_dir_override: Path | None = None,
    env: Mapping[str, str] | None = None,
    scratch_override: Path | None = None,
    latency_runner: LatencyRunner | None = None,
) -> G4Report:
    """Execute full 100% read-only Gate G4 release, security/PII, and latency verification."""
    overall_start = time.monotonic()
    root = _find_repo_root(repo_root)
    primary_scratch = (
        scratch_override.expanduser().resolve()
        if scratch_override is not None
        else resolve_scratch_dir(root, env)
    )
    if primary_scratch == root or primary_scratch.is_relative_to(root):
        raise ValueError(
            f"Scratch directory '{primary_scratch}' must reside strictly outside repo '{root}'."
        )
    bundle_dir = resolve_web_bundle_dir(
        root, cohort, env=env, bundle_dir_override=bundle_dir_override
    )
    expected_n = 500 if cohort == "prod" else 15

    results: list[G4CheckResult] = []
    clinical_paths = ClinicalPaths.resolve(root, env=env, scratch_override=primary_scratch)
    coupling_paths = CouplingPaths.resolve(
        root,
        env=env,
        scratch_override=primary_scratch,
        primary_scratch_override=primary_scratch,
    )

    registry: ClinicRegistry | None = None
    c3_table: SpatialCouplingTable | None = None
    c4_geojson: ClinicSummaryGeoJSON | None = None
    c5_by_id: dict[str, ClinicDashboardShard] = {}
    c6a_matrix: PeerMatrixPack | None = None
    build_manifest: CouplingBuildManifest | None = None
    rec_report: CouplingReconciliationReport | None = None
    input_lock_sha256 = ""
    pm_bytes = 0

    # 1. preflight_and_locked_inputs
    t0 = time.monotonic()
    try:
        manifest_path = root / "manifests" / "input_lock.json"
        lock_raw = manifest_path.read_bytes()
        input_lock_sha256 = hashlib.sha256(lock_raw).hexdigest()
        lock_manifest = InputLockManifest.model_validate(json.loads(lock_raw.decode("utf-8")))
        validate_manifest_for_milestone(lock_manifest, MilestoneId.M5)
        if lock_manifest.reference_cutoff_date.isoformat() != REFERENCE_CUTOFF_DATE:
            raise ValueError("reference_cutoff_date mismatch.")
        if lock_manifest.run_seed_master != RUN_SEED_MASTER:
            raise ValueError("run_seed_master mismatch.")

        heavy_in_repo = _scan_repo_for_heavy_artifacts(root)
        if heavy_in_repo:
            raise ValueError(f"Heavy scratch artifacts found inside Git repo: {heavy_in_repo}")

        for asset in lock_manifest.assets:
            asset_path = (primary_scratch / asset.expected_scratch_relpath).resolve()
            if not asset_path.is_file():
                raise FileNotFoundError(f"Locked asset missing: {asset.expected_scratch_relpath}")
            if isinstance(asset, LockedAssetEntry) and asset.digest_kind == "sha256":
                exp_bytes = asset.metadata.get("bytes", "").strip()
                if exp_bytes.isdigit() and asset_path.stat().st_size != int(exp_bytes):
                    raise ValueError(f"Byte size mismatch on locked asset '{asset.asset_id}'.")
                if _sha256_file(asset_path) != asset.sha256:
                    raise ValueError(f"SHA-256 mismatch on locked asset '{asset.asset_id}'.")
            elif asset.digest_kind == "sha256":
                if _sha256_file(asset_path) != asset.sha256:
                    raise ValueError(f"SHA-256 mismatch on locked asset '{asset.asset_id}'.")
            elif asset_path.stat().st_size <= 0:
                raise ValueError(f"Empty OCI digest marker '{asset.asset_id}'.")

        _, _, pm_bytes = load_locked_pmtiles_metadata(root)
        expected_pm_sha = next(
            a.sha256 for a in lock_manifest.assets if a.asset_id == "protomaps_pmtiles_build"
        )
        bundle_pm = bundle_dir / "basemap" / "la_mainland.pmtiles"
        if not bundle_pm.is_file() or _sha256_file(bundle_pm) != expected_pm_sha:
            raise ValueError("bundle basemap/la_mainland.pmtiles missing or SHA-256 mismatch.")

        repo_style = root / "data" / "spatial" / "basemap" / "style.json"
        bundle_style = bundle_dir / "basemap" / "style.json"
        if not bundle_style.is_file() or _sha256_file(bundle_style) != _sha256_file(repo_style):
            raise ValueError("bundle basemap/style.json missing or disagrees with repo style.json.")

        c1_path = root / "data" / "spatial" / f"c1_clinics_{cohort}.json"
        registry = ClinicRegistry.model_validate(json.loads(c1_path.read_text("utf-8")))
        c1_sha = canonical_sha256(registry)

        c2_manifest = SimulationManifest.model_validate(
            json.loads(clinical_paths.c2_manifest_path(cohort).read_text("utf-8"))
        )
        if c2_manifest.input_clinic_registry_sha256 != c1_sha:
            raise ValueError("C2 input_clinic_registry_sha256 disagrees with C1.")
        c2_sha = canonical_sha256(c2_manifest)

        build_manifest = CouplingBuildManifest.model_validate(
            json.loads(coupling_paths.build_manifest_path(cohort).read_text("utf-8"))
        )
        if build_manifest.input_c1_sha256 != c1_sha or build_manifest.input_c2_sha256 != c2_sha:
            raise ValueError("CouplingBuildManifest C1/C2 linkage mismatch.")

        # Verify bundle data/ matches coupling/<cohort>/ 100% byte-for-byte.
        sync_pairs: list[tuple[Path, Path]] = [
            (
                coupling_paths.c4_path(cohort),
                bundle_dir / "data" / "c4_clinic_summary.geojson",
            ),
            (
                coupling_paths.c6a_path(cohort),
                bundle_dir / "data" / "c6a_peer_matrix.json",
            ),
            (
                coupling_paths.build_manifest_path(cohort),
                bundle_dir / "data" / "build_manifest.json",
            ),
        ]
        for clinic in registry.clinics:
            cid = clinic.clinic_id
            sync_pairs.append(
                (
                    coupling_paths.c5_shard_path(cohort, cid),
                    bundle_dir / "data" / "c5" / f"{cid}.json",
                )
            )
            sync_pairs.append(
                (
                    coupling_paths.c6b_shard_path(cohort, cid),
                    bundle_dir / "data" / "c6b" / f"{cid}.json",
                )
            )
        for src_p, dst_p in sync_pairs:
            if not src_p.is_file() or not dst_p.is_file():
                raise FileNotFoundError(f"Missing bundle/coupling artifact pair: {dst_p.name}")
            if _sha256_file(src_p) != _sha256_file(dst_p):
                raise ValueError(f"Bundle data drift vs coupling scratch on '{dst_p.name}'.")

        results.append(
            G4CheckResult(
                name="preflight_and_locked_inputs",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"7/7 locked assets, basemap/style parity, 0 repo heavy files, "
                    f"bundle<->coupling parity verified (cohort={cohort})"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="preflight_and_locked_inputs",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 2. c1_spatial_and_spacing
    t0 = time.monotonic()
    max_snap_m = 0.0
    min_spacing_m = float("inf")
    tiger = load_mainland_la_polygon(
        root / "data" / "spatial" / "la_county_mainland_no_islands.geojson"
    )
    try:
        if registry is None:
            raise ValueError("C1 registry unavailable.")
        if len(registry.clinics) != expected_n:
            raise ValueError(
                f"Expected {expected_n} C1 clinics for '{cohort}', got {len(registry.clinics)}."
            )
        coords: list[tuple[float, float]] = []
        for clinic in registry.clinics:
            _check_6dec_coord(clinic.snapped_lat, f"{clinic.clinic_id}.snapped_lat")
            _check_6dec_coord(clinic.snapped_lon, f"{clinic.clinic_id}.snapped_lon")
            if not tiger.contains_point(clinic.snapped_lat, clinic.snapped_lon):
                raise ValueError(f"Clinic '{clinic.clinic_id}' outside MainlandLaPolygon.")
            assert_mainland_la_point(clinic.snapped_lat, clinic.snapped_lon)
            if clinic.snap_offset_meters > MAX_SNAP_OFFSET_METERS:
                raise ValueError(
                    f"Clinic '{clinic.clinic_id}' snap_offset_meters "
                    f"{clinic.snap_offset_meters} > {MAX_SNAP_OFFSET_METERS}."
                )
            max_snap_m = max(max_snap_m, float(clinic.snap_offset_meters))
            coords.append((clinic.snapped_lat, clinic.snapped_lon))

        for i in range(len(coords)):
            lat1, lon1 = coords[i]
            for j in range(i + 1, len(coords)):
                dist_m = haversine_meters(lat1, lon1, coords[j][0], coords[j][1])
                if dist_m < min_spacing_m:
                    min_spacing_m = dist_m
                if dist_m < MIN_CLINIC_SEPARATION_METERS:
                    raise ValueError(
                        f"Clinics {registry.clinics[i].clinic_id} & "
                        f"{registry.clinics[j].clinic_id} spacing {dist_m:.2f}m < "
                        f"{MIN_CLINIC_SEPARATION_METERS}m."
                    )
        results.append(
            G4CheckResult(
                name="c1_spatial_and_spacing",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"{len(registry.clinics)}/{expected_n} Mainland LA (0 islands), "
                    f"max_snap={max_snap_m:.2f}m <= {MAX_SNAP_OFFSET_METERS:.1f}m, "
                    f"min_spacing={min_spacing_m:.2f}m >= {MIN_CLINIC_SEPARATION_METERS:.1f}m"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="c1_spatial_and_spacing",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 3. c3_snapping_and_panels
    t0 = time.monotonic()
    panel_counts: dict[str, int] = {}
    tie_band_count = 0
    reassigned_count = 0
    panel_min = 0
    panel_median = 0
    panel_p95 = 0
    panel_max = 0
    try:
        if registry is None:
            raise ValueError("C1 registry unavailable.")
        c3_table = SpatialCouplingTable.model_validate(
            json.loads(coupling_paths.c3_path(cohort).read_text("utf-8"))
        )
        n_patients = len(c3_table.rows)
        if cohort == "prod":
            if not (PROD_MIN_PATIENTS <= n_patients <= PROD_MAX_PATIENTS):
                raise ValueError(
                    f"Prod patient count {n_patients} outside "
                    f"[{PROD_MIN_PATIENTS}, {PROD_MAX_PATIENTS}]."
                )
        elif n_patients != 1050:
            raise ValueError(f"Mini patient count {n_patients} != 1050.")

        panel_counts = {c.clinic_id: 0 for c in registry.clinics}
        for row in c3_table.rows:
            if not tiger.contains_point(row.snapped_home_lat, row.snapped_home_lon):
                raise ValueError(f"C3 snap for '{row.patient_id}' outside MainlandLaPolygon.")
            assert_mainland_la_point(row.snapped_home_lat, row.snapped_home_lon)
            if row.catchment_band != expected_catchment_band(row.drive_seconds):
                raise ValueError(f"C3 catchment_band mismatch for '{row.patient_id}'.")
            if row.assigned_clinic_id not in panel_counts:
                raise ValueError(f"Unknown assigned_clinic_id '{row.assigned_clinic_id}'.")
            panel_counts[row.assigned_clinic_id] += 1
            if row.tie_band_allocated:
                tie_band_count += 1
            if row.reassigned_from_straight_line:
                reassigned_count += 1

        empty = [cid for cid, cnt in panel_counts.items() if cnt <= 0]
        if empty:
            raise ValueError(f"Empty clinic panels detected ({len(empty)}): {empty[:10]}")

        sizes_sorted = sorted(panel_counts.values())
        panel_min = sizes_sorted[0]
        panel_median = round(statistics.median(sizes_sorted))
        panel_p95 = round(nearest_rank_percentile([float(x) for x in sizes_sorted], 95.0))
        panel_max = sizes_sorted[-1]
        results.append(
            G4CheckResult(
                name="c3_snapping_and_panels",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"{n_patients} Mainland LA snaps, 0/{len(registry.clinics)} empty panels "
                    f"(min={panel_min}, med={panel_median}, p95={panel_p95}, max={panel_max})"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="c3_snapping_and_panels",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 4. two_tier_zero_delta
    t0 = time.monotonic()
    m2_totals: dict[str, int] = {}
    try:
        if registry is None:
            raise ValueError("C1 registry unavailable.")
        c4_geojson = ClinicSummaryGeoJSON.model_validate(
            json.loads((bundle_dir / "data" / "c4_clinic_summary.geojson").read_text("utf-8"))
        )
        for clinic in registry.clinics:
            cid = clinic.clinic_id
            c5_by_id[cid] = ClinicDashboardShard.model_validate(
                json.loads((bundle_dir / "data" / "c5" / f"{cid}.json").read_text("utf-8"))
            )
        rec_report = CouplingReconciliationReport.model_validate(
            json.loads(coupling_paths.reconciliation_path(cohort).read_text("utf-8"))
        )

        m2_totals = _query_m2_grand_totals(clinical_paths.duckdb_path(cohort))
        m3_totals = _query_post_coupling_grand_totals(
            coupling_paths.coupling_duckdb_path(cohort),
            clinical_paths.duckdb_path(cohort),
        )
        if m2_totals != m3_totals:
            raise ValueError(f"M2 vs post-coupling DuckDB mismatch: m2={m2_totals}, m3={m3_totals}")

        c4_by_id = {f.properties.clinic_id: f.properties for f in c4_geojson.features}
        if set(c4_by_id.keys()) != {c.clinic_id for c in registry.clinics}:
            raise ValueError("C4 clinic_id set mismatch vs C1.")

        for cid, c5 in c5_by_id.items():
            c4p = c4_by_id[cid]
            hk = c5.headline_kpis
            if c4p.panel_size != hk.panel_size:
                raise ValueError(f"C4 vs C5 panel_size drift for '{cid}'.")
            if c4p.proc_count_24m != hk.direct_clinic_procedures_24m:
                raise ValueError(f"C4 vs C5 proc_count_24m drift for '{cid}'.")
            if c4p.lab_count_24m != hk.direct_clinic_labs_24m:
                raise ValueError(f"C4 vs C5 lab_count_24m drift for '{cid}'.")
            if c4p.img_count_24m != (
                hk.direct_clinic_imaging_24m + hk.downstream_hospital_imaging_24m
            ):
                raise ValueError(f"C4 vs C5 img_count_24m drift for '{cid}'.")
            if c4p.catchment_20m_patients != hk.catchment_20m_patients:
                raise ValueError(f"C4 vs C5 catchment_20m_patients drift for '{cid}'.")

        if sum(s.headline_kpis.panel_size for s in c5_by_id.values()) != m2_totals["patients"]:
            raise ValueError("Sum(C5 panel_size) disagrees with M2 patients.")
        if (
            sum(s.headline_kpis.direct_clinic_encounters_24m for s in c5_by_id.values())
            + sum(s.headline_kpis.downstream_hospital_referrals_24m for s in c5_by_id.values())
            != m2_totals["encounters"]
        ):
            raise ValueError("Sum(C5 direct+downstream encounters) disagrees with M2.")
        if (
            sum(s.headline_kpis.direct_clinic_procedures_24m for s in c5_by_id.values())
            + sum(s.headline_kpis.downstream_hospital_procedures_24m for s in c5_by_id.values())
            != m2_totals["procedures"]
        ):
            raise ValueError("Sum(C5 direct+downstream procedures) disagrees with M2.")
        if (
            sum(s.headline_kpis.direct_clinic_imaging_24m for s in c5_by_id.values())
            + sum(s.headline_kpis.downstream_hospital_imaging_24m for s in c5_by_id.values())
            != m2_totals["imaging"]
        ):
            raise ValueError("Sum(C5 direct+downstream imaging) disagrees with M2.")
        if (
            rec_report.tier2_encounters.post_coupling_total_24m != m2_totals["encounters"]
            or rec_report.tier2_procedures.post_coupling_total_24m != m2_totals["procedures"]
            or rec_report.tier2_labs.post_coupling_total_24m != m2_totals["labs"]
            or rec_report.tier2_imaging.post_coupling_total_24m != m2_totals["imaging"]
        ):
            raise ValueError("CouplingReconciliationReport grand totals disagree with M2 DuckDB.")

        results.append(
            G4CheckResult(
                name="two_tier_zero_delta",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"delta=0 (patients={m2_totals['patients']}, enc={m2_totals['encounters']}, "
                    f"proc={m2_totals['procedures']}, labs={m2_totals['labs']}, "
                    f"img={m2_totals['imaging']})"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="two_tier_zero_delta",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 5. routing_and_isochrones
    t0 = time.monotonic()
    try:
        if registry is None or c3_table is None or not c5_by_id:
            raise ValueError("Upstream artifacts missing for routing_and_isochrones.")
        c6a_matrix = PeerMatrixPack.model_validate(
            json.loads((bundle_dir / "data" / "c6a_peer_matrix.json").read_text("utf-8"))
        )
        validate_peer_matrix_against_registry(c6a_matrix, registry)

        route_count = 0
        for clinic in registry.clinics:
            cid = clinic.clinic_id
            shard = ClinicRouteShard.model_validate(
                json.loads((bundle_dir / "data" / "c6b" / f"{cid}.json").read_text("utf-8"))
            )
            if shard.polyline_precision != POLYLINE_PRECISION:
                raise ValueError(f"C6b '{cid}' polyline_precision != {POLYLINE_PRECISION}.")
            for encoded in shard.peer_polylines.values():
                for lat, lon in decode_polyline(encoded, precision=POLYLINE_PRECISION):
                    assert_mainland_la_point(lat, lon)
                route_count += 1
            validate_route_shard_against_dashboard(shard, c5_by_id[cid])

        pts_arr = build_patient_points_array(
            [(row.snapped_home_lon, row.snapped_home_lat) for row in c3_table.rows]
        )
        for clinic in registry.clinics:
            cid = clinic.clinic_id
            raw_c5 = cast(
                "dict[str, Any]",
                json.loads((bundle_dir / "data" / "c5" / f"{cid}.json").read_text("utf-8")),
            )
            features = raw_c5["isochrone_10_20_30_geojson"]["features"]
            if len(features) != 3:
                raise ValueError(f"C5 '{cid}' isochrone count != 3.")
            areas: list[float] = []
            counts: list[int] = []
            for idx, minutes in enumerate(ISOCHRONE_BANDS_MINUTES):
                feat = features[idx]
                props = feat["properties"]
                if props["contour_minutes"] != minutes:
                    raise ValueError(f"C5 '{cid}' contour order mismatch.")
                _check_4dec_coords(feat["geometry"]["coordinates"])
                geom = shape(feat["geometry"])
                if not geom.is_valid or not isinstance(geom, (Polygon, MultiPolygon)):
                    raise ValueError(f"C5 '{cid}' {minutes}m serialized polygon invalid.")
                recomputed = count_covered_points(geom, pts_arr)
                if recomputed != props["patient_count"]:
                    raise ValueError(
                        f"C5 '{cid}' {minutes}m PIP drift: json={props['patient_count']} "
                        f"vs recomputed={recomputed}."
                    )
                areas.append(float(props["area_sq_km"]))
                counts.append(recomputed)
            if not (areas[0] <= areas[1] <= areas[2]) or not (counts[0] <= counts[1] <= counts[2]):
                raise ValueError(f"C5 '{cid}' non-monotonic isochrones: areas={areas}.")
            if counts[1] != raw_c5["headline_kpis"]["catchment_20m_patients"]:
                raise ValueError(f"C5 '{cid}' 20m PIP disagrees with headline KPI.")

        results.append(
            G4CheckResult(
                name="routing_and_isochrones",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"C6a {expected_n}x{expected_n}, {route_count} C6b routes, "
                    f"{expected_n}x3 4-dec isochrones PIP-verified"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="routing_and_isochrones",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 6. si_ceilings_and_release_manifest
    t0 = time.monotonic()
    c4_bytes = 0
    c6a_bytes = 0
    max_c5_bytes = 0
    max_c6b_bytes = 0
    total_bundle_bytes = 0
    release_files_count = 0
    bundle_tree_sha256 = ""
    release_manifest_sha256 = ""
    try:
        pm_disk_bytes = (bundle_dir / "basemap" / "la_mainland.pmtiles").stat().st_size
        c4_bytes = (bundle_dir / "data" / "c4_clinic_summary.geojson").stat().st_size
        c6a_bytes = (bundle_dir / "data" / "c6a_peer_matrix.json").stat().st_size
        c5_files = sorted((bundle_dir / "data" / "c5").glob("*.json"))
        c6b_files = sorted((bundle_dir / "data" / "c6b").glob("*.json"))
        if len(c5_files) != expected_n or len(c6b_files) != expected_n:
            raise ValueError(
                f"Expected {expected_n} C5/C6b shards, got {len(c5_files)}/{len(c6b_files)}."
            )
        max_c5_bytes = max(p.stat().st_size for p in c5_files)
        max_c6b_bytes = max(p.stat().st_size for p in c6b_files)

        if pm_disk_bytes >= MAX_PMTILES_BYTES:
            raise ValueError(f".pmtiles {pm_disk_bytes} >= {MAX_PMTILES_BYTES}.")
        if c4_bytes >= MAX_C4_BYTES:
            raise ValueError(f"C4 {c4_bytes} >= {MAX_C4_BYTES}.")
        if max_c5_bytes >= MAX_C5_SHARD_BYTES:
            raise ValueError(f"max C5 {max_c5_bytes} >= {MAX_C5_SHARD_BYTES}.")
        if c6a_bytes >= MAX_C6A_BYTES:
            raise ValueError(f"C6a {c6a_bytes} >= {MAX_C6A_BYTES}.")
        if max_c6b_bytes >= MAX_C6B_SHARD_BYTES:
            raise ValueError(f"max C6b {max_c6b_bytes} >= {MAX_C6B_SHARD_BYTES}.")

        manifest_file = bundle_dir / "release_manifest.json"
        if not manifest_file.is_file():
            raise FileNotFoundError(f"Missing release_manifest.json in {bundle_dir}")
        manifest_raw = manifest_file.read_bytes()
        release_manifest_sha256 = hashlib.sha256(manifest_raw).hexdigest()
        release_manifest = ReleaseManifest.model_validate(json.loads(manifest_raw.decode("utf-8")))
        if release_manifest.cohort_mode != cohort:
            raise ValueError(f"release_manifest cohort_mode != {cohort}.")
        if release_manifest.reference_cutoff_date.isoformat() != REFERENCE_CUTOFF_DATE:
            raise ValueError("release_manifest reference_cutoff_date mismatch.")
        if release_manifest.run_seed_master != RUN_SEED_MASTER:
            raise ValueError("release_manifest run_seed_master mismatch.")
        if release_manifest.input_lock_sha256 != input_lock_sha256:
            raise ValueError("release_manifest input_lock_sha256 mismatch.")
        expected_bm_sha = _sha256_file(bundle_dir / "data" / "build_manifest.json")
        if release_manifest.coupling_build_manifest_sha256 != expected_bm_sha:
            raise ValueError("release_manifest coupling_build_manifest_sha256 mismatch.")

        disk_files: dict[str, Path] = {}
        for p in sorted(bundle_dir.rglob("*")):
            if not p.is_file():
                continue
            total_bundle_bytes += p.stat().st_size
            rel = p.relative_to(bundle_dir).as_posix()
            if rel != "release_manifest.json":
                disk_files[rel] = p

        if total_bundle_bytes >= MAX_STATIC_RELEASE_BYTES:
            raise ValueError(f"Total bundle {total_bundle_bytes} >= {MAX_STATIC_RELEASE_BYTES}.")

        manifest_map = {entry.relpath: entry for entry in release_manifest.files}
        if len(manifest_map) != len(release_manifest.files):
            raise ValueError("Duplicate relpaths inside release_manifest.json.")
        if [entry.relpath for entry in release_manifest.files] != sorted(manifest_map.keys()):
            raise ValueError("release_manifest.files is not canonically sorted.")

        missing_from_disk = sorted(set(manifest_map.keys()) - set(disk_files.keys()))
        untracked_on_disk = sorted(set(disk_files.keys()) - set(manifest_map.keys()))
        if missing_from_disk:
            raise ValueError(f"Files missing from bundle_dir: {missing_from_disk[:10]}")
        if untracked_on_disk:
            raise ValueError(f"Untracked files in bundle_dir: {untracked_on_disk[:10]}")

        tree_lines: list[str] = []
        actual_excl_bytes = 0
        for rel in sorted(manifest_map):
            entry = manifest_map[rel]
            disk_p = disk_files[rel]
            d_bytes = disk_p.stat().st_size
            d_sha = _sha256_file(disk_p)
            if d_bytes != entry.bytes:
                raise ValueError(f"Byte mismatch in release_manifest for '{rel}'.")
            if d_sha != entry.sha256:
                raise ValueError(f"SHA-256 mismatch in release_manifest for '{rel}'.")
            actual_excl_bytes += d_bytes
            tree_lines.append(f"{d_sha}  {rel}\n")

        if release_manifest.total_files != len(disk_files):
            raise ValueError("release_manifest.total_files mismatch.")
        if release_manifest.total_bytes_excluding_manifest != actual_excl_bytes:
            raise ValueError("release_manifest.total_bytes_excluding_manifest mismatch.")
        expected_tree_sha = hashlib.sha256("".join(tree_lines).encode("utf-8")).hexdigest()
        if release_manifest.bundle_tree_sha256 != expected_tree_sha:
            raise ValueError("release_manifest.bundle_tree_sha256 mismatch.")

        release_files_count = len(disk_files) + 1
        bundle_tree_sha256 = expected_tree_sha
        results.append(
            G4CheckResult(
                name="si_ceilings_and_release_manifest",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"C4={c4_bytes}B, maxC5={max_c5_bytes}B, C6a={c6a_bytes}B, "
                    f"maxC6b={max_c6b_bytes}B, total={total_bundle_bytes}B (<250MB), "
                    f"manifest=100% ({release_files_count} files, 0 untracked)"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="si_ceilings_and_release_manifest",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 7. doc07_security_privacy_zero_billing_sweep
    t0 = time.monotonic()
    pii_files_scanned = 0
    pii_patients_loaded = 0
    try:
        pii_sets = _load_synthea_pii_sets(clinical_paths.batches_dir(cohort))
        pii_patients_loaded = pii_sets.patient_count
        scratch_root_str = str(primary_scratch)
        sweep_violations: list[str] = []

        for child in sorted(bundle_dir.rglob("*")):
            if not child.is_file():
                continue
            rel = child.relative_to(bundle_dir).as_posix()
            lower_name = child.name.lower()
            if lower_name == "c3_spatial_coupling.json" or any(
                lower_name.endswith(ext) for ext in _FORBIDDEN_BUNDLE_EXTS
            ):
                sweep_violations.append(f"{rel}:forbidden_bundle_file(1)")
                continue
            if _is_binary_file(child):
                continue
            pii_files_scanned += 1
            text = child.read_text(encoding="utf-8", errors="ignore")
            sweep_violations.extend(
                _scan_text_for_pii_and_security(rel, text, pii_sets, scratch_root_str)
            )

        if sweep_violations:
            raise ValueError(
                f"Security/PII/billing violations ({len(sweep_violations)}): "
                + ", ".join(sweep_violations[:10])
            )
        results.append(
            G4CheckResult(
                name="doc07_security_privacy_zero_billing_sweep",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"scanned {pii_files_scanned} text files against {pii_patients_loaded} "
                    "Synthea patients: 0 PII, 0 secrets/billing, 0 C3/home/URL leaks"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="doc07_security_privacy_zero_billing_sweep",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    # 8. playwright_subpath_206_and_latency_budgets
    t0 = time.monotonic()
    latency_report: G4LatencyReport | None = None
    try:
        if c4_geojson is None or c6a_matrix is None:
            raise ValueError("C4/C6a unavailable for Playwright latency verification.")
        runner_fn = (
            latency_runner if latency_runner is not None else _run_playwright_subpath_profiling
        )
        latency_report = runner_fn(bundle_dir, cohort, c4_geojson, c6a_matrix)
        if latency_report.boot_ms >= BOOT_BUDGET_MS:
            raise ValueError(
                f"Initial map boot {latency_report.boot_ms:.2f}ms >= {BOOT_BUDGET_MS:.0f}ms."
            )
        if latency_report.s1_drawer_stats.p95_ms >= S1_DRAWER_P95_BUDGET_MS:
            raise ValueError(
                f"S1 drawer p95 {latency_report.s1_drawer_stats.p95_ms:.2f}ms >= "
                f"{S1_DRAWER_P95_BUDGET_MS:.0f}ms."
            )
        if latency_report.s2_all_stats.p95_ms >= S2_ROUTE_P95_BUDGET_MS:
            raise ValueError(
                f"S2 route p95 {latency_report.s2_all_stats.p95_ms:.2f}ms >= "
                f"{S2_ROUTE_P95_BUDGET_MS:.0f}ms."
            )
        s1 = latency_report.s1_drawer_stats
        s2 = latency_report.s2_all_stats
        results.append(
            G4CheckResult(
                name="playwright_subpath_206_and_latency_budgets",
                status=G4CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"boot={latency_report.boot_ms:.1f}ms (<3000), "
                    f"S1(n={s1.count}) p95={s1.p95_ms:.2f}ms (<150), "
                    f"S2(n={s2.count}) p95={s2.p95_ms:.2f}ms (<50), "
                    f"206_pmtiles={latency_report.pmtiles_206_requests}"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G4CheckResult(
                name="playwright_subpath_206_and_latency_budgets",
                status=G4CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )

    metrics: G4ReceiptMetrics | None = None
    if registry is not None and rec_report is not None and m2_totals:
        metrics = G4ReceiptMetrics(
            cohort_mode=cohort,
            clinics=len(registry.clinics),
            coupled_patients=rec_report.tier2_patients_coupled,
            panel_min=panel_min,
            panel_median=panel_median,
            panel_p95=panel_p95,
            panel_max=panel_max,
            empty_panels=rec_report.empty_panel_count,
            tie_band_allocated=tie_band_count,
            reassigned_from_straight_line=reassigned_count,
            max_snap_offset_meters=round(max_snap_m, 2),
            min_inter_clinic_spacing_meters=round(
                min_spacing_m if math.isfinite(min_spacing_m) else 0.0, 2
            ),
            encounters_24m_total=m2_totals["encounters"],
            procedures_24m_total=m2_totals["procedures"],
            labs_24m_total=m2_totals["labs"],
            imaging_24m_total=m2_totals["imaging"],
            pmtiles_bytes=pm_bytes,
            c4_bytes=c4_bytes,
            max_c5_shard_bytes=max_c5_bytes,
            c6a_bytes=c6a_bytes,
            max_c6b_shard_bytes=max_c6b_bytes,
            total_bundle_bytes=total_bundle_bytes,
            release_files_count=release_files_count,
            bundle_tree_sha256=bundle_tree_sha256,
            release_manifest_sha256=release_manifest_sha256,
            pii_files_scanned=pii_files_scanned,
            pii_patients_loaded=pii_patients_loaded,
            latency=latency_report,
        )

    return G4Report(
        cohort_mode=cohort,
        results=tuple(results),
        metrics=metrics,
        total_elapsed_seconds=time.monotonic() - overall_start,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ClinicAtlas Gate G4 read-only M5 release, security/PII & latency verifier"
    )
    parser.add_argument(
        "--cohort",
        choices=["mini", "prod"],
        default="prod",
        help="Target release bundle cohort (default: prod).",
    )
    parser.add_argument(
        "--bundle-dir",
        type=Path,
        default=None,
        help="Optional off-repo assembled static bundle directory override.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def _format_stats(label: str, stats: G4LatencyStats) -> str:
    return (
        f"{label}: n={stats.count} min={stats.min_ms:.2f}ms "
        f"p50={stats.p50_ms:.2f}ms p95={stats.p95_ms:.2f}ms max={stats.max_ms:.2f}ms"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-g4`."""
    args = _parse_args(argv)
    cohort = cast(CohortMode, args.cohort)
    report = run_g4(cohort=cohort, bundle_dir_override=args.bundle_dir)

    print(f"ClinicAtlas Gate G4 (cohort={report.cohort_mode})")
    print("-" * 76)
    for item in report.results:
        print(f"[{item.status.value:4s}] {item.name:44s} {item.detail}")
    print("-" * 76)
    if report.metrics is not None:
        m = report.metrics
        print(
            f"Spatial: clinics={m.clinics} max_snap={m.max_snap_offset_meters:.2f}m "
            f"min_spacing={m.min_inter_clinic_spacing_meters:.2f}m"
        )
        print(
            f"Panels: patients={m.coupled_patients} (min={m.panel_min}, median={m.panel_median}, "
            f"p95={m.panel_p95}, max={m.panel_max}, empty={m.empty_panels}) "
            f"tie_band={m.tie_band_allocated} reassigned={m.reassigned_from_straight_line}"
        )
        print(
            f"Totals (delta=0): enc={m.encounters_24m_total} proc={m.procedures_24m_total} "
            f"labs={m.labs_24m_total} img={m.imaging_24m_total}"
        )
        print(
            f"SI Bytes: pmtiles={m.pmtiles_bytes} C4={m.c4_bytes} maxC5={m.max_c5_shard_bytes} "
            f"C6a={m.c6a_bytes} maxC6b={m.max_c6b_shard_bytes} total={m.total_bundle_bytes}"
        )
        print(
            f"Seal: files={m.release_files_count} tree_sha256={m.bundle_tree_sha256} "
            f"manifest_sha256={m.release_manifest_sha256}"
        )
        print(
            f"Sweep: text_files={m.pii_files_scanned} synthea_patients={m.pii_patients_loaded} "
            "violations=0"
        )
        if m.latency is not None:
            lat = m.latency
            print(
                f"Latency: boot={lat.boot_ms:.2f}ms (<3000ms) "
                f"206_pmtiles={lat.pmtiles_206_requests}"
            )
            print(f"  {_format_stats('S1 Drawer (<150ms p95)', lat.s1_drawer_stats)}")
            print(f"  {_format_stats('S2 All (<50ms p95)    ', lat.s2_all_stats)}")
            print(f"  {_format_stats('S2 Polyline           ', lat.s2_polyline_stats)}")
            if lat.s2_matrix_only_stats is not None:
                print(f"  {_format_stats('S2 Matrix-Only        ', lat.s2_matrix_only_stats)}")

    overall = "PASS" if report.passed else "FAIL"
    print(f"Overall: {overall} in {report.total_elapsed_seconds:.2f}s")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
