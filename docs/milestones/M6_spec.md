# Milestone M6 Specification — Portfolio Publication & Zero-Billing Static Deployment (`v1.0.0`)

- **Milestone:** `M6` (`v1.0.0`)
- **Worktree Branch / Base Commit:** `portfolio_publication_zero_billing` (branched from `main` `5eace97`)
- **Target Repository & Live URL:** `https://github.com/dansarmiento/ClinicAtlas` → `https://dansarmiento.github.io/ClinicAtlas/`
- **Governing Docs:** `DOC-00`–`DOC-07` (v1.1), `ADR-0001`–`ADR-0007`, `docs/milestones/M5_receipt.md`

---

## 1. Frozen-Fence & Zero-Billing Invariants
1. **Strictly Frozen Directories/Files (Zero Edits in M6):**
   - `src/` (all layers `contracts/`, `spatial/`, `clinical/`, `coupling/`, `gates/` — including `g1.py`–`g4.py`)
   - `web/` (`src/`, `styles/`, `scripts/`, `index.html`, `package.json`, `package-lock.json`, `tsconfig.json`)
   - `data/`, `manifests/`, `tests/`, `pyproject.toml`, `uv.lock`, `.gitignore`, `.python-version`, `AGENTS.md`
   - `docs/architecture/ADR-0001`–`ADR-0006` and `docs/milestones/M0_{spec,receipt}.md`–`M5_{spec,receipt}.md`
2. **Permanent Exclusions:** Zero cloud billing, zero runtime API keys, zero external runtime tile/font/icon CDNs, zero US billing/RCM datasets or UI panels, zero Channel Islands clinics, and zero heavy scratch artifacts (`*.pmtiles`, `*.duckdb`, `*.osm.pbf`, `*.jar`, `web_bundle/`) committed onto `main`.
3. **Commit History Preservation:** Commits `ce51476..5eace97` remain untouched so every commit SHA referenced inside frozen `M0_receipt.md`–`M5_receipt.md` stays exact.

---

## 2. M6 Deliverables (14 New Tracked Files)

| # | File Path | Purpose |
| :--- | :--- | :--- |
| 1 | `LICENSE` | Standard MIT License (`Copyright (c) 2026 Daniel Sarmiento`) for original ClinicAtlas source code |
| 2 | `NOTICE` | Third-party software & open-data attribution ledger (8 upstream projects/datasets, ODbL 1.0 separation) + Synthetic/Zero-PHI/Zero-Billing disclaimers |
| 3 | `README.md` | Executive portfolio README grounded verbatim in `M5_receipt.md` telemetry, `S0`/`S1`/`S2` showcase visuals, Mermaid Layer 0–5 diagram, quickstart, and disclaimers |
| 4 | `scripts/capture_showcase.py` | Deterministic offline Playwright screenshot utility serving `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/prod/` on `127.0.0.1` (`HTTP 206`, outbound blocked) |
| 5 | `scripts/smoke_live_site.py` | Zero-dependency Python 3.12 stdlib read-only deployment verifier (CSP, `release_manifest.json` SHA-256, `HTTP 206` `.pmtiles` probe, sample `C4`/`C5`/`C6b` checks) |
| 6 | `docs/assets/s0_overview.png` | `1280x840` countywide 500-clinic Mainland LA overview (`< 600 KB`) |
| 7 | `docs/assets/s1_clinic_drawer.png` | `1280x840` flagship clinic utilization drawer + 10/20/30-min Valhalla isochrones (`< 600 KB`) |
| 8 | `docs/assets/s2_peer_routing.png` | `1280x840` pairwise Valhalla road polyline, unobstructed midpoint badge & comparison card (`< 600 KB`) |
| 9 | `docs/assets/social_preview.png` | `1280x640` GitHub repository social preview card (`< 600 KB`; all 4 PNGs `< 2 MB` total) |
| 10 | `.github/workflows/ci.yml` | Scratch-free `ubuntu-latest` CI workflow (`ruff`, `basedpyright src tests scripts`, `lint-imports`, `tsc`, `web` build, in-process `G1` checks, `py_compile`, hermetic `177`-test `pytest`) |
| 11 | `.github/workflows/deploy-pages.yml` | Manual `workflow_dispatch` GitHub Pages deployment from `v1.0.0` Release tarball (`release_tag` + `expected_manifest_sha256` inputs, pre-extraction traversal & `._*`/`.DS_Store` guards, 100% 1,525-file `release_manifest.json` SHA-256 check, `.nojekyll`, and `actions/deploy-pages`) |
| 12 | `docs/architecture/ADR-0007-m6-portfolio-publication.md` | Formal Architecture Decision Record for M6 publication seams |
| 13 | `docs/milestones/M6_spec.md` | This milestone specification & acceptance checklist |
| 14 | `docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md` | Zero-billing off-repo tarball sealing, GitHub repo/release/Pages publication, polish, and Red-Gate verification runbook |

---

## 3. Verified Production Seal Baseline (from `M5_receipt.md`)
- **Bundle Location (Off-Repo):** `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/prod/`
- **File Count:** `1,525` tracked manifest files (`1,526` files including `release_manifest.json`)
- **Total Size:** `114,178,996 B` (`114.18 MB` SI, `< 250 MB` ceiling)
- **Basemap Size:** `basemap/la_mainland.pmtiles = 80,082,058 B` (`80.08 MB` SI, `< 90 MB` ceiling)
- **`bundle_tree_sha256`:** `d901d8b24f21df20ba93f4ef641108afdc3731fc3c739573e6c86fff820d2e0a`
- **`release_manifest.json` SHA-256:** `5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83`
- **Core Totals (`delta = 0`):** `500` clinics, `35,000` active patients (`0/500` empty panels, `min=4 / med=65 / p95=118 / max=321`), `318,573` encounters, `798,055` procedures, `1,799,250` LOINC labs, `148,643` imaging studies, `250,000` `C6a` pairs, `7,500` `C6b` routes, `1,500` isochrones.
- **Offline Subpath Latency:** Cold boot `350.15 ms` (`< 3,000 ms`, `14` HTTP `206` `.pmtiles` requests), `S1` drawer `p95 = 26.50 ms` (`< 150 ms`), `S2` route `p95 = 18.80 ms` (`< 50 ms`).

---

## 4. Offline Acceptance Criteria (Pre-Audit)
1. `uv sync --locked --offline` and `npm --prefix web ci --offline` succeed cleanly in the isolated worktree.
2. `uv run --offline python scripts/capture_showcase.py` outputs all 4 PNGs within `< 600 KB` each and `< 2 MB` total, visually verified with zero blank tiles and zero clipped overlays.
3. Offline dry-run of `scripts/smoke_live_site.py` against local `RangeStaticBundleServer` serving `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/prod/` at `/ClinicAtlas/` passes `4/4`.
4. `ruff check src tests scripts`, `ruff format --check src tests scripts`, `basedpyright src tests scripts`, `lint-imports`, `npm --prefix web run typecheck`, `npm --prefix web run build`, YAML validation on `.github/workflows/{ci,deploy-pages}.yml`, and the exact CI `pytest -k` command (`177 passed, 3 deselected`) all pass.
5. Full authoritative `uv run --offline clinic-atlas-g1 --milestone M5` (`<= 15.0 s`) and `uv run --offline clinic-atlas-g4 --cohort prod` (`8/8 PASS`) both pass with zero regressions.
6. `git status --short` and `git diff --stat` confirm strictly the 14 new M6 files and `0` modified tracked files.

---

## 5. Native Terminal Red-Gate Handoff (Strictly Post-Audit)
Reserved exclusively for human Native Terminal execution after Cold-Start Adversarial Audit sign-off:
1. Merge `portfolio_publication_zero_billing` into `main` and create annotated tag `v1.0.0`.
2. Seal `$CLINIC_ATLAS_SCRATCH_DIR/release_staging/clinic-atlas-web-bundle-prod-v1.0.0.tar.gz` + `.sha256` strictly off-repo.
3. Create public repository `dansarmiento/ClinicAtlas` via `gh`, push `main` + `v1.0.0`, publish GitHub Release `v1.0.0` with tarball + `.sha256`, enable GitHub Pages (`build_type: workflow`), and dispatch `deploy-pages.yml`.
4. Verify live `https://dansarmiento.github.io/ClinicAtlas/` with `scripts/smoke_live_site.py`, apply GitHub repository About/topics/social-preview polish, and capture verbatim receipts into `docs/milestones/M6_receipt.md`.
