# ClinicAtlas — Mainland Los Angeles County 500-Clinic Utilization Explorer

[![CI](https://github.com/dansarmiento/ClinicAtlas/actions/workflows/ci.yml/badge.svg)](https://github.com/dansarmiento/ClinicAtlas/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0284c7.svg)](LICENSE)
[![Hosting: $0/mo Static](https://img.shields.io/badge/Hosting-%240%2Fmo%20Static%20GitHub%20Pages-0f766e.svg)](docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md)
[![Data: 100% Synthetic · Zero PHI](https://img.shields.io/badge/Data-100%25%20Synthetic%20%C2%B7%20Zero%20PHI-334155.svg)](NOTICE)
[![Scope: Utilization Only · Zero Billing](https://img.shields.io/badge/Scope-Utilization%20Only%20%C2%B7%20Zero%20RCM%20Billing-1e3a8a.svg)](NOTICE)

**ClinicAtlas** is a deterministic, zero-billing geospatial healthcare utilization analytics platform mapping **500 Mainland Los Angeles County primary care and community clinics**, **35,000 road-coupled synthetic patients**, **1,500 Valhalla drive-time isochrones**, and **250,000 pairwise clinic travel routes** inside a **114.18 MB** self-hosted static web bundle (`MapLibre GL JS` + `Protomaps .pmtiles`, zero backend servers, zero runtime API keys, zero third-party CDNs).

- **Target Static Deployment URL (published via `v1.0.0` Release workflow):** https://dansarmiento.github.io/ClinicAtlas/
- **Deployment & Verification Runbook:** [docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md](docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md)
- **Architecture Decision Records:** [ADR-0001](docs/architecture/ADR-0001-m0-governance-contracts.md) – [ADR-0007](docs/architecture/ADR-0007-m6-portfolio-publication.md)

![ClinicAtlas — Mainland Los Angeles County 500-Clinic Utilization Overview](docs/assets/s0_overview.png)

---

## Verified Production Telemetry (`M5` Sealed Release)

All figures below are verified verbatim by the sequential offline four-gate chain (`G1 -> G2 -> G3 -> G4`) recorded in [docs/milestones/M5_receipt.md](docs/milestones/M5_receipt.md):

| Dimension | Verified Production Metric | Hard Budget / Invariant |
| :--- | :--- | :--- |
| **Mainland LA Clinics (`C1`)** | `500` licensed HCAI/CDPH facilities (`0` Channel Islands; `max_snap = 119.54 m`, `min_spacing = 402.96 m`) | `<= 150.0 m` snap, `>= 400.0 m` spacing |
| **Road-Coupled Cohort (`C2`–`C3`)** | `35,000` active synthetic patients across `65` cities (`min = 4`, `median = 65`, `p95 = 118`, `max = 321`, `0/500` empty panels) | `30,000–50,000` patients, `0` empty panels |
| **Two-Tier Reconciliation (`24m`)** | `318,573` encounters · `798,055` SNOMED procedures · `1,799,250` LOINC labs · `148,643` imaging studies | `delta = 0` (`M2 == M3 == C4 == sum(500 C5)`) |
| **Valhalla Routing & Catchments** | `250,000` `C6a` matrix pairs · `7,500` `C6b` precision-5 polylines · `1,500` (`500 x 3`) 4-decimal isochrones | 100% Mainland LA & PIP-verified |
| **Static Bundle Footprint** | `1,526` files · `114,178,996 B` (`114.18 MB` SI); `la_mainland.pmtiles = 80,082,058 B` (`80.08 MB`) | `< 250 MB` total, `< 90 MB` `.pmtiles` |
| **Per-Contract SI Ceilings** | `C4 = 191,732 B` · `max C5 = 39,967 B` · `C6a = 2,150,519 B` · `max C6b = 22,631 B` | `< 500 KB` / `< 40 KB` / `< 4 MB` / `< 25 KB` |
| **Offline `/ClinicAtlas/` Latency** | Cold boot `350.15 ms` (`14` HTTP `206` `.pmtiles` ranges) · `S1` drawer `p95 = 26.50 ms` · `S2` route `p95 = 18.80 ms` | `< 3,000 ms` boot · `< 150 ms` `S1` · `< 50 ms` `S2` |
| **Security, PII & Zero-Billing Sweep** | `1,011` bundle text files scanned vs. `35,000` Synthea patients: `0` PII, `0` secrets, `0` billing tokens, `0` external URLs | Zero leaks (strict CSP `default-src 'self'`) |
| **Hosting & Runtime Cost** | `$0/mo` static GitHub Pages (`workflow` artifact from `v1.0.0` Release tarball) | Zero cloud billing, zero API keys |

---

## Interactive Walkthrough (`S0` → `S1` → `S2`)

### 1. Countywide Utilization Overview (`S0`)
Explore all **500 Mainland Los Angeles County clinics** on a self-hosted Protomaps vector basemap streamed via RFC 7233 `HTTP 206 Partial Content` byte ranges. Switch regional choropleth metrics (`24m Procedures`, `24m LOINC Labs`, `24m Imaging Studies`, `Empaneled Patients`, `Median Drive Time`), filter by municipality, or search by facility name or HCAI ID.

### 2. Per-Clinic Utilization Drawer & Valhalla Drive-Time Isochrones (`S1`)
Selecting any clinic lazy-loads its compact `< 40 KB` `C5` shard to render concentric **10 / 20 / 30-minute Valhalla drive-time isochrones**, **Direct Clinic vs. Downstream Hospital Referral KPIs**, top SNOMED procedures, LOINC laboratory panels (`CATEGORY='laboratory'`), imaging modalities, monthly trends, and panel demographics.

![ClinicAtlas — S1 Clinic Utilization Drawer and 10/20/30-min Isochrones](docs/assets/s1_clinic_drawer.png)

### 3. Pairwise Road-Network Peer Routing (`S2`)
Comparing any clinic against its top-15 nearest peers decodes its precomputed `C6b` precision-5 Valhalla road polyline with an unobstructed distance/duration midpoint badge and side-by-side utilization delta card; comparing against any of the remaining 484 peers falls back cleanly to the `500 x 500` `C6a` drive-time matrix (`p95 = 9.40 ms`).

![ClinicAtlas — S2 Pairwise Valhalla Peer Route and Comparison Card](docs/assets/s2_peer_routing.png)

---

## Architecture & Layer 0–5 Pipeline

ClinicAtlas enforces strict unidirectional package boundaries (`import-linter` + AST purity tests) separating immutable Layer 0 Pydantic contracts from offline build-time synthesis and the zero-backend static frontend:

```mermaid
flowchart LR
    subgraph Build["Offline Build-Time Synthesis (Off-Repo $CLINIC_ATLAS_SCRATCH_DIR)"]
        L0["Layer 0: Contracts<br/>Pydantic v2 C1-C6b<br/>Deterministic Pins"]
        L1["Layer 1: Spatial<br/>HCAI + TIGER Mainland LA<br/>Valhalla 3.5.1 + PMTiles"]
        L2["Layer 2: Clinical<br/>Synthea v4.0.0 (seed=20260500)<br/>DuckDB 24m Rollups (Zero RCM)"]
        L3["Layer 3: Coupling<br/>Road-Network Empanelment<br/>C4 / 500x C5 / C6a / 500x C6b"]
        L0 --> L1
        L0 --> L2
        L1 --> L3
        L2 --> L3
    end

    subgraph Release["SHA-256 Sealed Static Bundle (114.18 MB, 1,526 Files)"]
        L4["Layer 4: Static Web (web/)<br/>TypeScript + esbuild<br/>MapLibre GL JS 6.21 + PMTiles 4.5"]
        L5["Layer 5: Verification Gates<br/>G1 Hygiene · G2 Determinism<br/>G3 Offline UI · G4 PII & Latency"]
        L3 --> L4
        L4 --> L5
    end

    subgraph Runtime["Zero-Billing Static Delivery ($0/mo)"]
        GH["GitHub Release v1.0.0 Tarball<br/>+ deploy-pages.yml SHA-256 Gate"]
        PAGES["GitHub Pages (/ClinicAtlas/)<br/>RFC 7233 HTTP 206 Byte-Ranges<br/>Strict CSP · Zero External CDNs"]
        L5 --> GH --> PAGES
    end
```

### Verification & Assurance Gates (`G1`–`G4`)
- **Gate `G1` (`clinic-atlas-g1 --milestone M5`):** `< 15.0 s` offline governance harness (`ruff`, `basedpyright --strict`, `import-linter`, `pytest`, `tsc --noEmit`, manifest pin validation, zero local `file://` / home-path / external runtime URL scan). Passed in `12.32 s` (`180/180` tests).
- **Gate `G2` (`clinic-atlas-g2 --cohort mini`):** Clean dual-run determinism gate proving `36/36` output files are bit-for-bit SHA-256 identical across independent Synthea + DuckDB + Valhalla runs (`200.79 s <= 600 s`).
- **Gate `G3` (`clinic-atlas-g3 --cohort prod`):** Offline Playwright UI verification at both `/` and `/ClinicAtlas/` with all outbound internet blocked (`4.67 s <= 45 s`).
- **Gate `G4` (`clinic-atlas-g4 --cohort prod`):** Read-only 8-check release auditor verifying all 7 locked upstream digests, Two-Tier `delta = 0` DuckDB conservation, `1,526`-file `release_manifest.json` parity, `1,011`-file Synthea PII/billing/secret sweep (`0` violations), and `/ClinicAtlas/` `HTTP 206` latency budgets (`33.90 s`, `8/8 PASS`).

---

## Local Verification & Quickstart

### 1. Fast Hermetic Local Checks (No Multi-GB Scratch Inputs Required)
Clone the repository and verify code quality, Layer 0–5 fences, TypeScript strictness, static web bundling, and the hermetic test suite (`177` tests; excludes only the `3` tests that validate against the off-repo 25.8 MB Synthea demographics CSV):

```bash
uv sync --locked
npm --prefix web ci

uv run --offline ruff check src tests scripts
uv run --offline ruff format --check src tests scripts
uv run --offline basedpyright src tests scripts
uv run --offline lint-imports
npm --prefix web run typecheck
npm --prefix web run build

uv run --offline pytest -v --no-header -k "not (test_repo_municipality_map_passes_against_official_synthea_and_m0_fixture or test_real_repo_g1_non_subprocess_checks_and_ts_m5_pass or test_pruned_os_walk_parity_and_concurrent_g1_canonical_order)"
```

### 2. Full Off-Repo Pipeline & Zero-Billing Static Publication
All multi-GB upstream inputs (`.osm.pbf`, Valhalla tiles, `.pmtiles`, Synthea JAR, DuckDB databases, and assembled `web_bundle/prod/`) reside strictly outside the Git repository under `$CLINIC_ATLAS_SCRATCH_DIR` (default `~/Developer/ClinicAtlas-scratch`) and are pinned by SHA-256 / OCI digest in [manifests/input_lock.json](manifests/input_lock.json).

- See [docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md](docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md) for off-repo bundle sealing, GitHub Release `v1.0.0` upload, `deploy-pages.yml` dispatch, and `scripts/smoke_live_site.py` `HTTP 206` post-deploy verification.
- Local full-scratch gates:
  ```bash
  uv run --offline clinic-atlas-g1 --milestone M5
  uv run --offline clinic-atlas-g4 --cohort prod
  ```

---

## Synthetic-Data, Zero-PHI & Zero-Billing Disclaimer

- **100% Synthetic Clinical Data (Zero PHI):** All `35,000` patient panels and 24-month utilization counts are deterministically generated with **Synthea v4.0.0** (`seed = 20260500`, `cutoff = 2026-01-01`). No real Protected Health Information (PHI) or real clinic utilization records exist anywhere in this repository or published bundle. Patient-level coordinates (`C3`) are never shipped.
- **Utilization-Only Scope (Zero Billing / RCM):** US healthcare billing tables (`claims`, `payers`, `copay`, `coinsurance`, `deductible`, `reimbursement`, etc.) are permanently excluded from every pipeline stage and UI surface.
- **Analytical Demonstration Only:** Clinic locations come from publicly licensed California HCAI / CDPH Mainland LA records snapped to OpenStreetMap roads for geospatial demonstration and do not represent official facility reporting or clinical guidance.

---

## License & Upstream Attributions

- **Source Code License:** Original ClinicAtlas code is licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 Daniel Sarmiento`).
- **Third-Party Software & Open-Data Licenses:** See [NOTICE](NOTICE) for full license terms and ODbL 1.0 separation covering:
  - **Synthea v4.0.0** (MITRE, Apache-2.0)
  - **CA HCAI / CDPH Licensed Health Facility Locations** (California Open Data)
  - **US Census TIGER/Line LA County Boundary** (`GEOID=06037`, Public Domain)
  - **OpenStreetMap & Geofabrik Southern California Extract** (`© OpenStreetMap contributors`, **ODbL 1.0**)
  - **Protomaps / PMTiles** (BSD-3-Clause; vector tile data `© OpenStreetMap contributors`, ODbL 1.0)
  - **Valhalla 3.5.1** (MIT) · **MapLibre GL JS 6.21.0** (BSD-3-Clause) · **DuckDB** (MIT)
