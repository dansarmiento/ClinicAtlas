# Milestone M4 Specification — MapLibre GL JS Map, Mini Dashboard & Full Gate `G3` (`wt/m4-web-ui`)

## Objective
Deliver Layer 4 (`web/` — 100% self-hosted, zero-CDN, strict TypeScript `MapLibre GL JS 6.21.0` + `Protomaps pmtiles 4.5.0` static frontend) and Layer 5 Gate `G3` (`src/clinic_atlas/gates/g3.py` / `clinic-atlas-g3`) on worktree branch `wt/m4-web-ui`: subpath-safe `document.baseURI` asset loading, hardened offline CSP (zero `'unsafe-inline'` / `'unsafe-eval'`), `S0` regional overview with 5 `C4` metrics + clustering + municipality filter + search, `S1` 5-section clinic mini dashboard (`C5`) with Direct Clinic vs. Downstream Hospital split + inline SVG charts + 10/20/30-min isochrones, `S2` pairwise route inspector (`C6a` + precision-5 `C6b` polylines + matrix-only fallback), and full `<= 45.0s` Gate `G3` verification.

## Phased Execution Structure

### Phase 4.0 — One-Time Manual External Checkpoint (Completed)
- Pinned `web/package.json` & `web/package-lock.json`: `maplibre-gl@6.21.0`, `pmtiles@4.5.0`, `esbuild@0.28.2`, `typescript@7.0.2`.
- Pinned `pyproject.toml` `[dependency-groups] dev` (`playwright>=1.65.3`) & `uv.lock`: pinned `playwright==1.65.3` with pre-cached Chromium `159.0.8154.6`.

### Phase 4A — Offline Implementation, Governance & Gate `G1`
1. **Parked M3 `LOW-01` Fix (`src/clinic_atlas/coupling/config.py`, `tests/test_coupling_stage3c_and_cli.py`):** Default `primary_scratch_root` to `scratch_override` when set and set `CLINIC_ATLAS_SCRATCH_DIR` in `test_coupling_verify_determinism_and_cli_fail_paths`.
2. **Gate `G1` M4 Hygiene Wiring (`src/clinic_atlas/gates/g1.py`, `tests/test_g1_hygiene_and_ts_guard.py`):** Keep `G1_BUDGET_SECONDS = 15.0`, exclude `web/dist/` in `check_web_fence_and_typescript`, validate `web/package-lock.json` structurally (`https://registry.npmjs.org/` in `"resolved"` + `"funding"` metadata only), and update live-repo test to `MilestoneId.M4`.
3. **Layer 4 Static Frontend (`web/`):**
   - `web/tsconfig.json`, `web/index.html`, `web/styles/main.css`, `web/scripts/{build,assemble}.mjs`.
   - `web/src/{contracts,polyline,assets,state,charts,map_controller,hud,dashboard,main,css.d}.ts`.
   - `npm --prefix web run typecheck`, `npm --prefix web run build`, and `npm --prefix web run assemble -- --cohort mini` staging `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/mini/`.
4. **Gate `G3` & Fast Offline Unit Tests (`pyproject.toml`, `src/clinic_atlas/gates/g3.py`, `tests/test_g3_gate.py`):** Register `clinic-atlas-g3`, implement RFC 7233 HTTP `206` dual-mount server (`/` & `/ClinicAtlas/`), static bundle audit, and Playwright browser checks (`<= 45.0s`), plus `< 0.5s` hermetic unit tests.
5. **Governance & Manifest:** Advance `manifests/input_lock.json` `active_milestone` to `"M4"`, update `tests/test_manifest_and_scratch.py`, and author `docs/architecture/ADR-0005-m4-web-ui.md` + `docs/milestones/M4_spec.md`.

### Phase 4B — Offline Verification & Halt
- Run full offline verification suite (`uv sync --locked --offline`, `npm --prefix web run typecheck`, `build`, `assemble -- --cohort mini`, `ruff check`, `ruff format --check`, `basedpyright`, `lint-imports`, `pytest -v`, `clinic-atlas-g1 --milestone M4`, `clinic-atlas-g3 --cohort mini`).
- Halt cleanly with zero commits and emit verbatim receipts; `docs/milestones/M4_receipt.md` remains strictly reserved for human Native Terminal Red-Gate.

## Frozen Fences
- `src/clinic_atlas/contracts/`, `src/clinic_atlas/spatial/`, `src/clinic_atlas/clinical/`, `src/clinic_atlas/coupling/` (except the `LOW-01` fix in `config.py`), `src/clinic_atlas/gates/g2.py`, `data/spatial/`, `data/clinical/`, `data/coupling/`, `docs/architecture/ADR-0001`–`ADR-0004`, and `docs/milestones/M0_receipt.md`–`M3_receipt.md` remain unmodified.
- Heavy assembled bundles live strictly off-repo in `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/<cohort>/`.
- Zero billing/RCM tokens, zero external runtime URLs/CDNs, zero local home paths, and zero direct Git commits.
