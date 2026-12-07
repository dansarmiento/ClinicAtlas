"""Gate G1: Fast (< 15s), offline, hermetic governance & Layer 0-5 verification harness."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from clinic_atlas.contracts.manifest import (
    MILESTONE_ORDER,
    InputLockManifest,
    MilestoneId,
    resolve_scratch_asset_path,
    validate_manifest_for_milestone,
)
from clinic_atlas.contracts.municipality import (
    MunicipalityNormalizationMap,
    validate_municipality_map_against_demographics,
)

G1_BUDGET_SECONDS: float = 15.0

# Constructed via concatenation so the hygiene scanner never self-triggers on source literals.
_LOCAL_FILE_URI_RE = re.compile("fi" + "le:" + "/" + "/(?:/|localhost/)", re.IGNORECASE)
_LOCAL_HOME_PATH_RE = re.compile(
    "(?<![A-Za-z0-9_])/(?:" + "Us" + "ers|" + "ho" + "me)/[A-Za-z0-9._-]+"
)
_EXTERNAL_URL_RE = re.compile("https?:" + "//[^\\s\"'<>`]+", re.IGNORECASE)
_NPM_REGISTRY_PREFIX: str = "https:" + "//registry.npmjs.org/"
_NPM_LOCK_RELPATH: str = "web/package-lock.json"
_ALLOWED_W3C_XML_NAMESPACES: frozenset[str] = frozenset(
    {
        "http:" + "//www.w3.org/2000/svg",
        "http:" + "//www.w3.org/1999/xlink",
        "http:" + "//www.w3.org/XML/1998/namespace",
    }
)

_EXCLUDED_SCAN_DIRS: frozenset[str] = frozenset(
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
_EXCLUDED_SCAN_FILES: frozenset[str] = frozenset({".DS_Store"})


class CheckStatus(StrEnum):
    """Explicit outcome status for Gate G1 checks."""

    PASS = "PASS"
    DEFERRED_UNTIL_M4 = "DEFERRED_UNTIL_M4"
    FAIL = "FAIL"


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Single Gate G1 check outcome."""

    name: str
    status: CheckStatus
    elapsed_seconds: float
    detail: str


@dataclass(frozen=True, slots=True)
class G1Report:
    """Aggregated Gate G1 execution report."""

    milestone: MilestoneId
    results: tuple[CheckResult, ...]
    total_elapsed_seconds: float

    @property
    def passed(self) -> bool:
        """Return True iff no check failed and total runtime stayed within the 15s budget."""
        return (
            all(item.status != CheckStatus.FAIL for item in self.results)
            and self.total_elapsed_seconds <= G1_BUDGET_SECONDS
        )


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def _tool_executable(tool_name: str) -> str:
    venv_bin = Path(sys.executable).parent / tool_name
    if venv_bin.is_file():
        return str(venv_bin)
    found = shutil.which(tool_name)
    if found is not None:
        return found
    raise FileNotFoundError(f"Required offline tool '{tool_name}' not found in venv or PATH.")


def _run_subprocess_args(name: str, args: Sequence[str], cwd: Path) -> CheckResult:
    started = time.monotonic()
    env = os.environ.copy()
    venv_bin_dir = str(Path(sys.executable).parent)
    env["PATH"] = f"{venv_bin_dir}{os.pathsep}{env.get('PATH', '')}"
    try:
        completed = subprocess.run(
            list(args),
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return CheckResult(
            name=name,
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=f"Failed to invoke {args[0]}: {exc}",
        )

    elapsed = time.monotonic() - started
    if completed.returncode != 0:
        combined = "\n".join(
            part.strip() for part in (completed.stdout, completed.stderr) if part.strip()
        )
        return CheckResult(
            name=name,
            status=CheckStatus.FAIL,
            elapsed_seconds=elapsed,
            detail=combined or f"Exited with status {completed.returncode}",
        )
    return CheckResult(
        name=name,
        status=CheckStatus.PASS,
        elapsed_seconds=elapsed,
        detail=f"ok ({elapsed:.2f}s)",
    )


def run_tool_check(
    name: str,
    tool_name: str,
    extra_args: Sequence[str],
    cwd: Path,
) -> CheckResult:
    started = time.monotonic()
    try:
        exe = _tool_executable(tool_name)
    except (FileNotFoundError, OSError) as exc:
        return CheckResult(
            name=name,
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=str(exc),
        )
    return _run_subprocess_args(name, [exe, *extra_args], cwd=cwd)


def _find_disallowed_urls(text: str) -> list[str]:
    hits: list[str] = []
    for match in _EXTERNAL_URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;)\"'")
        if url in _ALLOWED_W3C_XML_NAMESPACES:
            continue
        hits.append(url)
    return hits


def _find_disallowed_npm_lock_urls(text: str) -> list[str]:
    """Validate web/package-lock.json URLs: only npm registry 'resolved' and 'funding' URLs."""
    try:
        parsed: object = json.loads(text)
    except json.JSONDecodeError:
        return ["invalid JSON in web/package-lock.json"]

    hits: list[str] = []

    def _walk(node: object, *, in_packages: bool, in_funding: bool) -> None:
        if isinstance(node, dict):
            mapping = cast("dict[object, object]", node)
            for raw_key, value in mapping.items():
                key = str(raw_key)
                hits.extend(_find_disallowed_urls(key))
                if key == "resolved":
                    if not isinstance(value, str):
                        hits.append(f"non-string resolved entry: {value!r}")
                        continue
                    urls = _find_disallowed_urls(value)
                    if (
                        any(ch.isspace() for ch in value)
                        or not value.startswith(_NPM_REGISTRY_PREFIX)
                        or len(urls) != 1
                    ):
                        hits.append(value)
                elif key == "packages":
                    _walk(value, in_packages=True, in_funding=False)
                elif key == "funding" and in_packages:
                    _walk(value, in_packages=True, in_funding=True)
                else:
                    _walk(
                        value,
                        in_packages=in_packages,
                        in_funding=(in_funding and key == "url"),
                    )
        elif isinstance(node, list):
            for item in cast("list[object]", node):
                _walk(item, in_packages=in_packages, in_funding=in_funding)
        elif isinstance(node, str) and not in_funding:
            hits.extend(_find_disallowed_urls(node))

    _walk(parsed, in_packages=False, in_funding=False)
    return hits


def _is_binary_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            chunk = handle.read(8192)
    except OSError:
        return True
    return b"\x00" in chunk


def check_input_lock_manifest(repo_root: Path, milestone: MilestoneId) -> CheckResult:
    """Validate manifests/input_lock.json and milestone asset lock requirements."""
    started = time.monotonic()
    manifest_path = repo_root / "manifests" / "input_lock.json"
    try:
        raw_obj: object = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest = InputLockManifest.model_validate(raw_obj)
        validate_manifest_for_milestone(manifest, milestone)
    except Exception as exc:
        return CheckResult(
            name="input_lock_manifest",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=str(exc),
        )
    return CheckResult(
        name="input_lock_manifest",
        status=CheckStatus.PASS,
        elapsed_seconds=time.monotonic() - started,
        detail=(
            f"validated {len(manifest.assets)} assets at milestone={milestone.value} "
            f"(cutoff={manifest.reference_cutoff_date.isoformat()}, "
            f"seed={manifest.run_seed_master})"
        ),
    )


def check_municipality_map(repo_root: Path) -> CheckResult:
    """Validate manifests/la_municipality_map.json against fixture or locked Synthea CSV."""
    started = time.monotonic()
    map_path = repo_root / "manifests" / "la_municipality_map.json"
    manifest_path = repo_root / "manifests" / "input_lock.json"
    try:
        norm_map = MunicipalityNormalizationMap.model_validate(
            json.loads(map_path.read_text(encoding="utf-8"))
        )
        manifest = InputLockManifest.model_validate(
            json.loads(manifest_path.read_text(encoding="utf-8"))
        )
        demographics_entry = next(
            (entry for entry in manifest.assets if entry.asset_id == "synthea_ca_demographics_csv"),
            None,
        )
        if demographics_entry is not None and demographics_entry.status == "LOCKED":
            if norm_map.validation_mode != "OFFICIAL_SYNTHEA_JAR":
                raise ValueError(
                    "la_municipality_map.json must use OFFICIAL_SYNTHEA_JAR mode once "
                    "synthea_ca_demographics_csv is LOCKED."
                )
            csv_path = resolve_scratch_asset_path(
                repo_root,
                demographics_entry.expected_scratch_relpath,
            )
            source_label = "locked_synthea_csv"
        else:
            csv_path = repo_root / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv"
            source_label = "m0_synthetic_fixture"

        matched_targets = validate_municipality_map_against_demographics(norm_map, csv_path)
    except Exception as exc:
        return CheckResult(
            name="municipality_normalization",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=str(exc),
        )

    return CheckResult(
        name="municipality_normalization",
        status=CheckStatus.PASS,
        elapsed_seconds=time.monotonic() - started,
        detail=(
            f"{len(norm_map.mappings)} aliases -> {len(matched_targets)} verified LA cities "
            f"via {source_label} (Catalina/Avalon excluded)"
        ),
    )


def check_web_fence_and_typescript(repo_root: Path, milestone: MilestoneId) -> CheckResult:
    """Enforce Layer 4 web/ fences and milestone-aware TypeScript strict-check guard."""
    started = time.monotonic()
    web_dir = repo_root / "web"
    if not web_dir.is_dir():
        return CheckResult(
            name="web_fence_and_ts_guard",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail="Missing required Layer 4 directory 'web/'.",
        )

    all_web_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(web_dir, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in {"node_modules", "dist"} and d not in _EXCLUDED_SCAN_DIRS
        )
        cur_dir = Path(dirpath)
        for fname in sorted(filenames):
            if fname in _EXCLUDED_SCAN_FILES:
                continue
            candidate = cur_dir / fname
            if candidate.is_symlink() or not candidate.is_file():
                continue
            all_web_files.append(candidate)
    all_web_files.sort()

    py_files = [
        p.relative_to(repo_root).as_posix() for p in all_web_files if p.suffix.lower() == ".py"
    ]
    if py_files:
        return CheckResult(
            name="web_fence_and_ts_guard",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=f"Layer 4 web/ must contain zero Python files, found: {py_files}",
        )

    url_hits: list[str] = []
    for candidate in all_web_files:
        if _is_binary_file(candidate):
            continue
        text = candidate.read_text(encoding="utf-8", errors="ignore")
        rel = candidate.relative_to(repo_root).as_posix()
        disallowed = (
            _find_disallowed_npm_lock_urls(text)
            if rel == _NPM_LOCK_RELPATH
            else _find_disallowed_urls(text)
        )
        if disallowed:
            url_hits.append(rel)
    if url_hits:
        return CheckResult(
            name="web_fence_and_ts_guard",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=f"External runtime URLs forbidden in web/: {url_hits}",
        )

    if MILESTONE_ORDER[milestone] < MILESTONE_ORDER[MilestoneId.M4]:
        unexpected = [
            p.relative_to(repo_root).as_posix()
            for p in all_web_files
            if p.relative_to(repo_root).as_posix() != "web/.gitkeep"
        ]
        if unexpected:
            return CheckResult(
                name="web_fence_and_ts_guard",
                status=CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - started,
                detail=(
                    "Layer 4 web/ is frozen to web/.gitkeep prior to M4; "
                    f"unexpected files: {unexpected}"
                ),
            )
        if not (web_dir / ".gitkeep").is_file():
            return CheckResult(
                name="web_fence_and_ts_guard",
                status=CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - started,
                detail="Layer 4 web/ must contain web/.gitkeep prior to M4.",
            )
        return CheckResult(
            name="web_fence_and_ts_guard",
            status=CheckStatus.DEFERRED_UNTIL_M4,
            elapsed_seconds=time.monotonic() - started,
            detail=(
                "DEFERRED_UNTIL_M4: web/ frozen to web/.gitkeep prior to M4; "
                "zero-.py and zero-external-URL fences passed"
            ),
        )

    tsconfig = web_dir / "tsconfig.json"
    if not tsconfig.is_file():
        return CheckResult(
            name="web_fence_and_ts_guard",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail=(
                "TypeScript check triggered (.ts/.tsx present or milestone >= M4) but "
                "web/tsconfig.json is missing."
            ),
        )

    local_tsc = web_dir / "node_modules" / ".bin" / "tsc"
    tsc_cmd = str(local_tsc) if local_tsc.is_file() else shutil.which("tsc")
    if tsc_cmd is None:
        return CheckResult(
            name="web_fence_and_ts_guard",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail="TypeScript compiler 'tsc' not found for strict type checking.",
        )
    return _run_subprocess_args(
        "web_fence_and_ts_guard",
        [tsc_cmd, "--noEmit", "-p", str(tsconfig)],
        cwd=repo_root,
    )


def _iter_hygiene_files(repo_root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo_root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _EXCLUDED_SCAN_DIRS and not d.endswith(".egg-info")
        )
        cur_dir = Path(dirpath)
        for fname in sorted(filenames):
            if fname in _EXCLUDED_SCAN_FILES or fname in _EXCLUDED_SCAN_DIRS:
                continue
            child = cur_dir / fname
            if child.is_symlink() or not child.is_file():
                continue
            if _is_binary_file(child):
                continue
            files.append(child)
    files.sort()
    return files


iter_hygiene_files = _iter_hygiene_files


def check_repo_hygiene(repo_root: Path) -> CheckResult:
    """Verify zero local file:// URIs, home paths, or runtime external URLs in tracked files."""
    started = time.monotonic()
    violations: list[str] = []
    for file_path in _iter_hygiene_files(repo_root):
        rel = file_path.relative_to(repo_root).as_posix()
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        if _LOCAL_FILE_URI_RE.search(text):
            violations.append(f"{rel}: local file:// URI detected")
        if _LOCAL_HOME_PATH_RE.search(text):
            violations.append(f"{rel}: hardcoded user home path detected")
        if rel.startswith("src/") or rel.startswith("web/"):
            disallowed = (
                _find_disallowed_npm_lock_urls(text)
                if rel == _NPM_LOCK_RELPATH
                else _find_disallowed_urls(text)
            )
            if disallowed:
                violations.append(f"{rel}: external runtime URL detected")

    if violations:
        return CheckResult(
            name="repo_hygiene_scan",
            status=CheckStatus.FAIL,
            elapsed_seconds=time.monotonic() - started,
            detail="; ".join(violations),
        )
    return CheckResult(
        name="repo_hygiene_scan",
        status=CheckStatus.PASS,
        elapsed_seconds=time.monotonic() - started,
        detail="0 local file:// URIs, 0 hardcoded user home paths, 0 external runtime URLs",
    )


def run_g1(
    repo_root: Path | None = None,
    milestone: MilestoneId = MilestoneId.M0,
    *,
    run_subprocess_tools: bool = True,
) -> G1Report:
    """Execute all Gate G1 offline checks and return a structured G1Report."""
    overall_start = time.monotonic()
    root = _find_repo_root(repo_root)
    results_by_name: dict[str, CheckResult] = {}

    def _run_ruff_pair() -> tuple[CheckResult, CheckResult]:
        return (
            run_tool_check("ruff_check", "ruff", ["check", "src", "tests"], cwd=root),
            run_tool_check("ruff_format", "ruff", ["format", "--check", "src", "tests"], cwd=root),
        )

    def _run_in_process_checks() -> list[CheckResult]:
        return [
            check_input_lock_manifest(root, milestone),
            check_municipality_map(root),
            check_web_fence_and_typescript(root, milestone),
            check_repo_hygiene(root),
        ]

    if run_subprocess_tools:
        canonical_order = (
            "ruff_check",
            "ruff_format",
            "basedpyright",
            "lint_imports",
            "pytest",
            "input_lock_manifest",
            "municipality_normalization",
            "web_fence_and_ts_guard",
            "repo_hygiene_scan",
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            ruff_fut = executor.submit(_run_ruff_pair)
            basedpyright_fut = executor.submit(
                run_tool_check, "basedpyright", "basedpyright", [], root
            )
            lint_imports_fut = executor.submit(
                run_tool_check, "lint_imports", "lint-imports", [], root
            )
            pytest_fut = executor.submit(run_tool_check, "pytest", "pytest", ["-q"], root)
            in_proc_fut = executor.submit(_run_in_process_checks)

            ruff_check_res, ruff_format_res = ruff_fut.result()
            results_by_name[ruff_check_res.name] = ruff_check_res
            results_by_name[ruff_format_res.name] = ruff_format_res
            for single_res in (
                basedpyright_fut.result(),
                lint_imports_fut.result(),
                pytest_fut.result(),
            ):
                results_by_name[single_res.name] = single_res
            for in_proc_res in in_proc_fut.result():
                results_by_name[in_proc_res.name] = in_proc_res

        results = [results_by_name[name] for name in canonical_order]
    else:
        results = _run_in_process_checks()

    total_elapsed = time.monotonic() - overall_start
    budget_ok = total_elapsed <= G1_BUDGET_SECONDS
    results.append(
        CheckResult(
            name="g1_runtime_budget",
            status=CheckStatus.PASS if budget_ok else CheckStatus.FAIL,
            elapsed_seconds=0.0,
            detail=(
                f"{total_elapsed:.2f}s <= {G1_BUDGET_SECONDS:.1f}s budget"
                if budget_ok
                else f"{total_elapsed:.2f}s exceeds {G1_BUDGET_SECONDS:.1f}s budget"
            ),
        )
    )

    return G1Report(
        milestone=milestone,
        results=tuple(results),
        total_elapsed_seconds=total_elapsed,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ClinicAtlas Gate G1 offline verification")
    parser.add_argument(
        "--milestone",
        type=MilestoneId,
        choices=list(MilestoneId),
        default=MilestoneId.M0,
        help="Target milestone for asset lock & TS fence verification (default: M0).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-g1`."""
    args = _parse_args(argv)
    report = run_g1(milestone=args.milestone)

    print(f"ClinicAtlas Gate G1 (milestone={report.milestone.value})")
    print("-" * 72)
    for item in report.results:
        print(f"[{item.status.value:17s}] {item.name:28s} {item.detail}")
    print("-" * 72)
    budget_note = (
        "within 15s budget"
        if report.total_elapsed_seconds <= G1_BUDGET_SECONDS
        else f"EXCEEDS {G1_BUDGET_SECONDS:.1f}s budget"
    )
    overall = "PASS" if report.passed else "FAIL"
    print(f"Overall: {overall} in {report.total_elapsed_seconds:.2f}s ({budget_note})")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
