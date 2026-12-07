"""Tests for Gate G1 TypeScript DEFERRED_UNTIL_M4 guard, web fences, URI hygiene, & budget."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from clinic_atlas.contracts import MilestoneId
from clinic_atlas.gates.g1 import (
    CheckResult,
    CheckStatus,
    G1Report,
    check_repo_hygiene,
    check_web_fence_and_typescript,
    iter_hygiene_files,
    run_g1,
    run_tool_check,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _copy_minimal_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "manifests").mkdir(parents=True)
    (repo / "tests" / "fixtures").mkdir(parents=True)
    (repo / "src" / "clinic_atlas").mkdir(parents=True)
    (repo / "docs").mkdir(parents=True)
    (repo / "web").mkdir(parents=True)
    (repo / "web" / ".gitkeep").write_text("", encoding="utf-8")
    (repo / "AGENTS.md").write_text("# Charter\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname='clinic-atlas'\n", encoding="utf-8")
    (repo / ".python-version").write_text("3.12.16\n", encoding="utf-8")
    shutil.copy2(
        _REPO_ROOT / "manifests" / "input_lock.json",
        repo / "manifests" / "input_lock.json",
    )
    shutil.copy2(
        _REPO_ROOT / "manifests" / "la_municipality_map.json",
        repo / "manifests" / "la_municipality_map.json",
    )
    shutil.copy2(
        _REPO_ROOT / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv",
        repo / "tests" / "fixtures" / "synthea_demographics_m0_fixture.csv",
    )
    return repo


def _install_fake_tsc(repo: Path, *, exit_code: int) -> None:
    tsc_bin = repo / "web" / "node_modules" / ".bin" / "tsc"
    tsc_bin.parent.mkdir(parents=True, exist_ok=True)
    tsc_bin.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
    tsc_bin.chmod(0o755)


def test_real_repo_g1_non_subprocess_checks_and_ts_m5_pass() -> None:
    report = run_g1(repo_root=_REPO_ROOT, milestone=MilestoneId.M5, run_subprocess_tools=False)
    assert report.passed
    by_name = {res.name: res for res in report.results}
    assert by_name["input_lock_manifest"].status == CheckStatus.PASS
    assert by_name["municipality_normalization"].status == CheckStatus.PASS
    assert by_name["web_fence_and_ts_guard"].status == CheckStatus.PASS
    assert by_name["repo_hygiene_scan"].status == CheckStatus.PASS
    assert by_name["g1_runtime_budget"].status == CheckStatus.PASS


def test_pruned_os_walk_parity_and_concurrent_g1_canonical_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    repo = _copy_minimal_repo(tmp_path)
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    (repo / ".git").write_text("gitdir: /" + "Us" + "ers/dev/repo/.git/wt\n", encoding="utf-8")
    (repo / ".venv" / "lib" / "site.py").parent.mkdir(parents=True)
    (repo / ".venv" / "lib" / "site.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "web" / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "web" / "node_modules" / "pkg" / "index.js").write_text(
        "export {};\n", encoding="utf-8"
    )
    (repo / ".import_linter_cache" / "cache.json").parent.mkdir(parents=True)
    (repo / ".import_linter_cache" / "cache.json").write_text(
        '"/' + "Us" + 'ers/dev/cache"\n', encoding="utf-8"
    )
    (repo / "src" / "clinic_atlas" / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")

    # Exact parity against reference unpruned rglob filter
    excluded = {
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
    expected = sorted(
        p
        for p in repo.rglob("*")
        if p.is_file()
        and not p.is_symlink()
        and p.name != ".DS_Store"
        and not any(
            part in excluded or part.endswith(".egg-info") for part in p.relative_to(repo).parts
        )
    )
    assert iter_hygiene_files(repo) == expected
    assert (repo / ".gitignore") in expected
    assert (repo / ".import_linter_cache" / "cache.json") not in expected
    assert check_repo_hygiene(repo).status == CheckStatus.PASS

    # Concurrent run_g1 preserves exact canonical result order
    def _fake_tool_check(
        name: str,
        tool_name: str,
        extra_args: list[str],
        cwd: Path,
    ) -> CheckResult:
        _ = (tool_name, extra_args, cwd)
        return CheckResult(name=name, status=CheckStatus.PASS, elapsed_seconds=0.01, detail="ok")

    monkeypatch.setattr("clinic_atlas.gates.g1.run_tool_check", _fake_tool_check)
    rep = run_g1(repo_root=repo, milestone=MilestoneId.M0, run_subprocess_tools=True)
    assert [r.name for r in rep.results] == [
        "ruff_check",
        "ruff_format",
        "basedpyright",
        "lint_imports",
        "pytest",
        "input_lock_manifest",
        "municipality_normalization",
        "web_fence_and_ts_guard",
        "repo_hygiene_scan",
        "g1_runtime_budget",
    ]
    assert rep.passed


def test_web_fence_unconditionally_enforces_pre_m4_freeze_and_m4_tsc_and_w3c_exact_match(
    tmp_path: Path,
) -> None:
    repo = _copy_minimal_repo(tmp_path)

    # M0 with strictly web/.gitkeep reports DEFERRED_UNTIL_M4
    deferred = check_web_fence_and_typescript(repo, MilestoneId.M0)
    assert deferred.status == CheckStatus.DEFERRED_UNTIL_M4

    # Premature web/package.json at M0 must FAIL
    (repo / "web" / "package.json").write_text('{"name":"premature"}\n', encoding="utf-8")
    premature_pkg = check_web_fence_and_typescript(repo, MilestoneId.M0)
    assert premature_pkg.status == CheckStatus.FAIL
    assert "frozen to web/.gitkeep" in premature_pkg.detail
    (repo / "web" / "package.json").unlink()

    # Even with web/app.ts + web/tsconfig.json + a passing fake tsc binary,
    # M0 MUST FAIL unconditionally (frozen-fence violation, never PASS).
    (repo / "web" / "app.ts").write_text("export const x: number = 1;\n", encoding="utf-8")
    (repo / "web" / "tsconfig.json").write_text('{"compilerOptions":{"strict":true}}\n')
    _install_fake_tsc(repo, exit_code=0)
    m0_ts = check_web_fence_and_typescript(repo, MilestoneId.M0)
    assert m0_ts.status == CheckStatus.FAIL
    assert "frozen to web/.gitkeep" in m0_ts.detail

    # At M4, valid web/app.ts + web/tsconfig.json + passing fake tsc returns PASS
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.PASS

    # At M4, exact W3C SVG namespace URI is allowed, while any subpath payload is rejected
    svg_file = repo / "web" / "icon.svg"
    svg_ns = "http:" + "//www.w3.org/2000/svg"
    svg_file.write_text(f'<svg xmlns="{svg_ns}"></svg>\n', encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.PASS

    svg_file.write_text(f'<svg xmlns="{svg_ns}/payload.js"></svg>\n', encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    svg_file.unlink()

    # At M4, failing tsc returns FAIL, and missing tsconfig.json returns FAIL
    _install_fake_tsc(repo, exit_code=1)
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    (repo / "web" / "tsconfig.json").unlink()
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL

    # Cleanup web/ to test .py and external URLs
    (repo / "web" / "app.ts").unlink()
    shutil.rmtree(repo / "web" / "node_modules")

    (repo / "web" / "helper.py").write_text("x = 1\n", encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M0).status == CheckStatus.FAIL
    (repo / "web" / "helper.py").unlink()

    for url in ("https://esm.sh/maplibre-gl", "https://api.protomaps.com/tiles"):
        (repo / "web" / "index.html").write_text(
            f"<script src='{url}'></script>\n",
            encoding="utf-8",
        )
        assert check_web_fence_and_typescript(repo, MilestoneId.M0).status == CheckStatus.FAIL
        assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL


def test_repo_hygiene_catches_broad_local_uris_home_paths_and_dotfiles(tmp_path: Path) -> None:
    repo = _copy_minimal_repo(tmp_path)
    assert check_repo_hygiene(repo).status == CheckStatus.PASS

    # Build synthetic leaks via concatenation so this file never triggers the scanner
    leaks = [
        ("docs/leak_tmp.md", "fi" + "le:" + "///tmp/raw_clinics.csv"),
        ("docs/leak_linux.md", "/" + "ho" + "me/ubuntu/ClinicAtlas/data.csv"),
        ("docs/leak_mac.md", "/" + "Us" + "ers/alice/secret.csv"),
        (".gitignore", "fi" + "le:" + "///tmp/cache.db"),
        ("web/.gitkeep", "/" + "ho" + "me/ci/artifact"),
    ]
    for rel_path, leak_text in leaks:
        target = repo / rel_path
        prev = target.read_text(encoding="utf-8") if target.exists() else None
        target.write_text(f"# {leak_text}\n", encoding="utf-8")
        res = check_repo_hygiene(repo)
        assert res.status == CheckStatus.FAIL, f"Expected hygiene failure for {rel_path}"
        assert rel_path in res.detail
        if prev is None:
            target.unlink()
        else:
            target.write_text(prev, encoding="utf-8")


def test_g1_budget_fails_closed_and_missing_tool_returns_fail(tmp_path: Path) -> None:
    over_budget = G1Report(
        milestone=MilestoneId.M0,
        results=(
            CheckResult(
                name="mock",
                status=CheckStatus.PASS,
                elapsed_seconds=15.1,
                detail="ok",
            ),
        ),
        total_elapsed_seconds=15.1,
    )
    assert over_budget.passed is False

    missing = run_tool_check(
        "missing_tool",
        "clinic-atlas-nonexistent-binary-xyz",
        [],
        cwd=tmp_path,
    )
    assert missing.status == CheckStatus.FAIL
    assert "not found" in missing.detail


def test_web_package_lock_structural_hygiene_and_dist_exclusion(tmp_path: Path) -> None:
    import json

    repo = _copy_minimal_repo(tmp_path)
    (repo / "web" / "tsconfig.json").write_text('{"compilerOptions":{"strict":true}}\n')
    _install_fake_tsc(repo, exit_code=0)

    npm_url = "https:" + "//registry.npmjs.org/maplibre-gl/-/maplibre-gl-6.21.0.tgz"
    sponsor_url = "https:" + "//github.com/maplibre/maplibre-gl-js?sponsor=1"
    valid_lock = {
        "name": "clinic-atlas-web",
        "lockfileVersion": 3,
        "packages": {
            "node_modules/maplibre-gl": {
                "version": "6.21.0",
                "resolved": npm_url,
                "funding": {"type": "github", "url": sponsor_url},
            }
        },
    }
    lock_path = repo / "web" / "package-lock.json"
    lock_path.write_text(json.dumps(valid_lock), encoding="utf-8")

    # Built artifacts in web/dist/ are excluded from check_web_fence_and_typescript
    dist_dir = repo / "web" / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "bundle.js").write_text("// " + "https:" + "//example.invalid/doc\n")

    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.PASS
    assert check_repo_hygiene(repo).status == CheckStatus.PASS

    # Non-registry resolved URL must fail both web fence and hygiene scan
    bad_resolved = {
        "lockfileVersion": 3,
        "packages": {"node_modules/evil": {"resolved": "https:" + "//evil.example/pkg.tgz"}},
    }
    lock_path.write_text(json.dumps(bad_resolved), encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL

    # Arbitrary non-funding URL outside resolved must fail
    bad_arbitrary = {
        "lockfileVersion": 3,
        "packages": {
            "node_modules/maplibre-gl": {
                "resolved": npm_url,
                "homepage": "https:" + "//evil.example/",
            }
        },
    }
    lock_path.write_text(json.dumps(bad_arbitrary), encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL

    # Local file:// URI or home path inside lockfile must fail hygiene scan
    bad_local = {"lockfileVersion": 3, "note": "fi" + "le:" + "///tmp/pkg.tgz"}
    lock_path.write_text(json.dumps(bad_local), encoding="utf-8")
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL

    # Local home path leak must fail hygiene scan
    bad_home = {"lockfileVersion": 3, "note": "/" + "Us" + "ers/alice/pkg.tgz"}
    lock_path.write_text(json.dumps(bad_home), encoding="utf-8")
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL

    # URL hidden inside a JSON key must fail
    bad_key = {
        "lockfileVersion": 3,
        "packages": {("https:" + "//evil.example/pkg"): {"resolved": npm_url}},
    }
    lock_path.write_text(json.dumps(bad_key), encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL

    # Resolved string with whitespace + trailing payload must fail even if prefix matches
    bad_trailing = {
        "lockfileVersion": 3,
        "packages": {
            "node_modules/maplibre-gl": {"resolved": f"{npm_url} trailing-payload"},
        },
    }
    lock_path.write_text(json.dumps(bad_trailing), encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL

    # Funding URL outside 'packages' subtree must fail
    bad_top_funding = {
        "lockfileVersion": 3,
        "funding": {"url": sponsor_url},
        "packages": {},
    }
    lock_path.write_text(json.dumps(bad_top_funding), encoding="utf-8")
    assert check_web_fence_and_typescript(repo, MilestoneId.M4).status == CheckStatus.FAIL
    assert check_repo_hygiene(repo).status == CheckStatus.FAIL
