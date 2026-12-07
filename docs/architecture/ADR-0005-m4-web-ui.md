# ADR-0005: Milestone M4 MapLibre GL JS Map, Mini Dashboard & Gate `G3` (`wt/m4-web-ui`)

- **Status:** Accepted (Milestone M4 — Phase 4.0 Checkpoint + Phase 4A/4B Offline Implementation)
- **Date:** 2026-12-06
- **Scope:** Layer 4 (`web/`), Layer 5 Gate `G3` (`src/clinic_atlas/gates/g3.py`), scoped Gate `G1` M4 lockfile hygiene (`src/clinic_atlas/gates/g1.py`), parked M3 `LOW-01` fix (`src/clinic_atlas/coupling/config.py`), and off-repo static release assembly (`$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/<cohort>/`).

## Context
Milestone M4 delivers ClinicAtlas's 100% self-hosted static geospatial analytics interface over the M3 mini-cohort (`15` Mainland LA County clinics, `1,050` coupled patients) and verifies it inside an automated offline Playwright + RFC 7233 HTTP `206` Gate `G3` harness (`<= 45.0s`), with zero runtime CDNs, zero external network requests, zero billing/RCM content, and identical behavior under both root `/` and subpath `/ClinicAtlas/`.

All frozen fences remain untouched: Layer 0 (`src/clinic_atlas/contracts/`), Layer 1 (`spatial/`), Layer 2 (`clinical/`), Layer 3 (`coupling/` except the 5-line `LOW-01` scratch-override fix in `config.py`), `gates/g2.py`, `data/spatial/`, `data/clinical/`, `data/coupling/`, `ADR-0001`–`ADR-0004`, and `M0_receipt.md`–`M3_receipt.md`.

## Pinned Phase 4.0 Toolchain Versions
- **Frontend (`web/package.json` & `web/package-lock.json`):** `maplibre-gl@6.21.0`, `pmtiles@4.5.0`, `esbuild@0.28.2`, `typescript@7.0.2` (`0` npm audit vulnerabilities).
- **Playwright (`pyproject.toml` & `uv.lock` `[dependency-groups] dev`):** `pyproject.toml` specifies `playwright>=1.65.3` pinned to `1.65.3` in `uv.lock`, paired with pre-cached headless Chromium `159.0.8154.6` (`--use-gl=angle --ignore-gpu-blocklist`).

## Decisions

### 1. Zero-Framework Strict TypeScript, `esbuild` & `maplibre-gl@6.21.0` Worker CSP
- **Frontend Stack:** Strict TypeScript (`web/src/*.ts` with `"strict": true`, `"noUncheckedIndexedAccess": true`, `"exactOptionalPropertyTypes": true`), `maplibre-gl@6.21.0`, `pmtiles@4.5.0`, and zero-dependency inline SVG charts (`document.createElementNS("http://www.w3.org/2000/svg", ...)`).
- **Separate Worker Build for Hardened Offline CSP:** `maplibre-gl@6.21.0` ships `dist/maplibre-gl.mjs` alongside `dist/maplibre-gl-worker.mjs` and `dist/maplibre-gl.css`. `web/scripts/build.mjs` bundles `web/src/main.ts` -> `web/dist/assets/app.js` + `web/dist/assets/app.css` (`legalComments: "none"`) and `maplibre-gl-worker.mjs` -> `web/dist/assets/maplibre-gl-worker.js`, and `web/src/map_controller.ts` calls `maplibregl.setWorkerUrl(resolveAssetUrl("./assets/maplibre-gl-worker.js"))` before constructing the map.
- **Zero `'unsafe-inline'` / Zero `'unsafe-eval'` CSP:** Enforced identically in `web/index.html` `<meta http-equiv="Content-Security-Policy">` and `RangeStaticBundleServer` HTTP headers:
  `default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; worker-src 'self' blob:; child-src 'self' blob:; img-src 'self' data: blob:; object-src 'none'; base-uri 'self'` (plus HTTP `frame-ancestors 'none'`).

### 2. Subpath-Safe Relative Asset Resolution & Off-Repo Bundle Assembly
- `data/spatial/basemap/style.json` remains frozen with relative `./basemap/...` and `pmtiles://./basemap/...` paths. At runtime, `web/src/assets.ts` resolves URLs via `new URL("./", document.baseURI)` and rewrites `style.glyphs` (preserving unencoded `{fontstack}/{range}.pbf`), `style.sprite`, and `pmtiles://` sources in memory so both `/` and `/ClinicAtlas/` resolve identically with zero `http://`/`https://` literals in `web/src/`.
- `web/scripts/assemble.mjs` stages a complete self-contained static bundle at `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/<cohort>/` (hardlinking `la_mainland.pmtiles` with copy fallback) strictly outside the Git repository.

### 3. Exact `DOC-06` Three-Tier Lazy Loading, Catchment Share & Pairwise Routing
- **Tiered Network Discipline:** `S0` startup fetches only `basemap/style.json`, `basemap/la_mainland.pmtiles` (HTTP `206 Partial Content`), local glyphs/sprites, and `C4` (`< 500 KB`) — zero `C5`, `C6a`, or `C6b` requests occur prior to user interaction. Entering `S1` fetches `C5` (`< 40 KB`) + `C6b` (`< 25 KB`) in parallel with `AbortController` cancellation + session caching, and initiates background `C6a` (`< 4 MB`) loading lazily.
- **Domain & Geometry Precision:** 10/20/30-minute catchment share percentages divide `patient_count` strictly by `sum(C4.panel_size)` (`1,050` in `mini`), never `clinic.panel_size`. `C6b` precision-5 polylines (`[lat, lon]`) decode strictly to GeoJSON `[lon, lat]` `LineString` coordinates. Non-top-15 peers (or missing `C6b` polylines) fall back cleanly to `C6a` driving metrics with a dashed connector and explicit `"Matrix-Only Drive Metrics (C6a)"` banner.
- **Clinical-Only Scope:** Direct clinic utilization vs. downstream hospital referrals are visually separated, zero-imaging states render explicit copy, and zero billing/RCM terms appear anywhere in source or rendered DOM.

### 4. Scoped Gate `G1` M4 Hygiene Wiring & Parked `LOW-01` Fix
- **`src/clinic_atlas/gates/g1.py`:** Preserves `G1_BUDGET_SECONDS = 15.0` unchanged, excludes `web/dist/` alongside `web/node_modules/` in `check_web_fence_and_typescript`, and validates `web/package-lock.json` structurally so `http(s)://` URLs are accepted **only** in `"resolved"` (`https://registry.npmjs.org/...`) and npm `"funding"` metadata fields while continuing to reject any `file://` URI, `/Users|/home` path, or arbitrary external URL across all `web/` files.
- **Parked M3 `LOW-01` (`src/clinic_atlas/coupling/config.py` & `tests/test_coupling_stage3c_and_cli.py`):** Defaults `primary_scratch_root` to `scratch_override` when set and isolates `CLINIC_ATLAS_SCRATCH_DIR` in `test_coupling_verify_determinism_and_cli_fail_paths`, reclaiming `~0.53s` of Gate `G1` budget.

### 5. Full Gate `G3` (`clinic-atlas-g3`)
- `src/clinic_atlas/gates/g3.py` enforces `G3_BUDGET_SECONDS = 45.0`: audits SI ceilings and bundle hygiene, boots a read-only RFC 7233 HTTP `206` server mounted at both `/` and `/ClinicAtlas/`, drives a single shared headless Chromium instance with strict outbound request blocking and zero `console.error`/`pageerror`/`securitypolicyviolation` tolerances, verifies all 5 `C4` metrics, `S0` tooltip, `Pasadena` filter, search/reset, 2 golden `S1` clinics with cache-hit & on-disk `C5` reconciliation, real `C6b` polyline + zero-mutation Playwright `page.route` `matrix_only` fallback, and adversarial `Clinic A -> Peer X -> Clinic B -> Escape` teardown.
