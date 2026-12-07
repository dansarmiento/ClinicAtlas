# Milestone M5 Specification — Full 500-Clinic Production Synthesis, Gate `G4` & Static Release

- **Milestone:** `M5` (`wt/m5-release`)
- **Governing Docs:** `DOC-01` v1.1, `DOC-02` v1.1 (Gate `G4`), `DOC-07` v1.1, `ADR-0006`
- **Target Cohort:** `prod` (`500` Mainland LA County clinics, `65` unique `synthea_city` batches, `35,000` active Synthea v4.0.0 patients via `PATIENTS_PER_CLINIC = 70`)

## 1. Frozen Determinism & Governance Pins
- `reference_cutoff_date = "2026-01-01"`
- `run_seed_master = 20260500`
- `thread_pool_size = 1` (enforced inside every Synthea JVM via `generate.thread_pool_size = 1`, `-Duser.timezone=UTC`, `-r 20260101 -e 20260101`, `-s`, `-cs`, `-Xmx4g`)
- `G1_BUDGET_SECONDS = 15.0` (target `< 13.0s`), `G2_BUDGET_SECONDS = 600.0`, `G3_BUDGET_SECONDS = 45.0`
- Zero external runtime URLs/CDNs, zero cloud billing, zero runtime API keys, zero US billing/RCM tables or tokens, zero Channel Islands clinics, zero raw `C3` or Synthea PII in `web_bundle/prod/`.

## 2. Hard SI Byte Ceilings & Latency Budgets
| Metric / Artifact | Hard Ceiling |
|---|---|
| `basemap/la_mainland.pmtiles` | `< 90,000,000 B` |
| `data/c4_clinic_summary.geojson` (`500` features) | `< 500,000 B` |
| Every `data/c5/<clinic_id>.json` (`500/500`) | `< 40,000 B` |
| `data/c6a_peer_matrix.json` (`500 x 500 = 250,000` pairs) | `< 4,000,000 B` |
| Every `data/c6b/<clinic_id>.json` (`500/500`, `7,500` polylines) | `< 25,000 B` |
| Total static release directory `web_bundle/prod/` (incl. `release_manifest.json`) | `< 250,000,000 B` |
| Cold `/ClinicAtlas/` initial map render (`HTTP 206` `.pmtiles`, offline) | `< 3,000 ms` (`< 3.0 s`) |
| Stratified uncached `S1` clinic selection -> drawer paint (`n = 20`, nearest-rank `p95`) | `< 150.0 ms` |
| Pairwise `S2` route lookup & render (`10` `C6b` polyline + `10` native `matrix_only`, nearest-rank `p95`) | `< 50.0 ms` |

## 3. Gate `G4` (`clinic-atlas-g4 --cohort prod`) Check Suite
1. `preflight_and_locked_inputs` — Manifest `M5`, `7/7` locked external assets, `0` heavy repo artifacts, basemap/style parity, `C1`->`C2`->`coupling`->`web_bundle` byte parity.
2. `c1_spatial_and_spacing` — `500/500` Mainland LA (`0` islands), `6`-decimal coords, `max_snap_offset_meters <= 150.0 m`, pairwise spacing `>= 400.0 m`.
3. `c3_snapping_and_panels` — `30,000–50,000` patients, `100%` Mainland LA snaps, `0/500` empty panels.
4. `two_tier_zero_delta` — Read-only DuckDB verification (`M2 == M3 == C4 == sum(500 C5)`, `delta = 0`).
5. `routing_and_isochrones` — `C6a` (`>= 0.98x` Haversine, `5–75 mph` for `>= 0.5 mi`), `7,500` `C6b` precision-5 Mainland LA routes, `500 x 3` 4-decimal monotonic isochrones PIP-verified.
6. `si_ceilings_and_release_manifest` — All 6 SI ceilings + 100%-coverage SHA-256 `release_manifest.json` (`0` untracked/missing files).
7. `doc07_security_privacy_zero_billing_sweep` — Linear-time redacted sweep against Synthea `patients.csv` (`Id`, `SSN`, `DRIVERS`/`PASSPORT`, `FIRST + LAST`), raw `C3` keys, secrets/cloud billing, URLs, home/scratch paths, and billing/RCM tokens.
8. `playwright_subpath_206_and_latency_budgets` — Subpath `/ClinicAtlas/` `HTTP 206` offline boot (`< 3.0 s`), `20` stratified uncached `S1` drawers (`p95 < 150 ms`), and `20` `S2` pairs (`10` polyline + `10` native `matrix_only`, `p95 < 50 ms`) with DOM/C5/C6a reconciliation.

## 4. Sequential Same-SHA Release Gate Chain
1. `uv run --offline clinic-atlas-g1 --milestone M5`
2. `uv run --offline clinic-atlas-g2 --cohort mini`
3. `uv run --offline clinic-atlas-g3 --cohort prod`
4. `uv run --offline clinic-atlas-g4 --cohort prod`
