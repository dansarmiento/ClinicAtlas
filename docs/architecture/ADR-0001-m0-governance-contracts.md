# ADR-0001: Milestone M0 Governance, Layer 0–5 Fences & Immutable Contracts (`C1`–`C6b`)

- **Status:** Accepted (Milestone M0)
- **Date:** 2026-12-06
- **Scope:** Governance charter, package architecture, immutable Layer 0 schemas, input lock manifest, and offline hermetic Gate `G1`.

## Context
ClinicAtlas builds a 100% static, zero-cloud-billing geospatial utilization explorer for 500 Mainland Los Angeles County clinics. Splitting foundation work into **Milestone M0** on `main` guarantees that downstream feature worktrees (`wt/m1-spatial`, `wt/m2-clinical`, `wt/m3-coupling`, `wt/m4-web`) inherit machine-enforced architecture boundaries, immutable output contracts, and reproducible determinism constants before any multi-GB dataset acquisition or pipeline execution begins.

## Decisions

### 1. Package Layout & Toolchain
- Use `src`-layout (`src/clinic_atlas/{contracts,spatial,clinical,coupling,gates}`) with `hatchling` as the PEP 517 build backend and root `web/` reserved for Layer 4 static assets (frozen to `web/.gitkeep` until `M4`).
- Pin Python `3.12.16` in `.python-version`, `requires-python = ">=3.12,<3.13"`, and `[tool.uv] required-version = ">=0.13.10"`.
- Enforce strict static analysis via `ruff`, `basedpyright` (`typeCheckingMode = "strict"`), `import-linter`, and `pytest`.

### 2. Unidirectional Layer 0–5 Fences & AST Purity
- `import-linter` enforces unidirectional dependencies across `contracts` (Layer 0), `spatial` (Layer 1), `clinical` (Layer 2), `coupling` (Layer 3), and `gates` (Layer 5).
- `tests/test_ast_contracts_purity.py` parses every `.py` file in `src/clinic_atlas/contracts/` and verifies it imports **only** Python standard library modules, `pydantic`, and `clinic_atlas.contracts.*`.

### 3. Determinism & Permanent Exclusions
- Frozen constants: `reference_cutoff_date = "2026-01-01"`, `run_seed_master = 20260500`, `thread_pool_size = 1`.
- Permanent exclusion of billing/RCM tables (`claims`, `claims_transactions`, `payers`, `payer_transitions`) and billing field tokens.

### 4. Immutable Layer 0 Contracts (`C1`–`C6b`)
All contract models enforce `extra="forbid"`, `frozen=True`, `allow_inf_nan=False`, strict non-coercive primitive types (`StrictBool`, `StrictInt`, `StrictStr`, `StrictIsoDate`, `FiniteFloat`), canonical sorting helpers, and deterministic compact JSON serialization via `canonical_json_bytes`. Note: `FiniteFloat` intentionally accepts `int` (strictly excluding `bool`) alongside `float` so JSON numeric literals without decimal points (such as `0` or `-118`) deserialize cleanly without weakening boolean or NaN/Inf rejection.
- **Precision Split:**
  - `6` decimal places for point coordinates (`C1`, `C3`, `C4`).
  - `4` decimal places for simplified `C5` isochrones (`[10, 20, 30]` min, topology-preserving, monotonic area and patient counts).
  - `polyline_precision = 5` for `C6b` road polylines.
- **SI Decimal Byte Ceilings:**
  - Mainland LA `.pmtiles < 90_000_000` bytes (`< 90 MB`)
  - `C4` GeoJSON `< 500_000` bytes (`< 500 KB`)
  - Every `C5` dashboard shard `< 40_000` bytes (`< 40 KB`)
  - `C6a` peer matrix pack `< 4_000_000` bytes (`< 4 MB`)
  - Every `C6b` route shard `< 25_000` bytes (`< 25 KB`)
  - Total static release `< 250_000_000` bytes (`< 250 MB`)
- **Per-Contract Invariants:**
  - **`C1` (`ClinicRegistry`):** `500` prod or `15` mini-cohort clinics; unique canonically sorted `clinic_id`; Mainland LA geometry guard explicitly rejecting Santa Catalina Island (`Avalon`, `Two Harbors`) and San Clemente Island; `snap_offset_meters <= 150.0` reconciled within `5.0 m` of Haversine `(raw, snapped)`; pairwise separation `>= 400.0 m`.
  - **`C2` (`SimulationManifest`):** `thread_pool_size == 1`; sorted `city_batch_specs`; 1-to-1 sorted keys between `table_row_counts` and `output_table_hashes`; zero billing/RCM tables.
  - **`C3` (`SpatialCouplingTable`):** `drive_seconds > 0`; exact `drive_seconds` ↔ `catchment_band` (`0_10`, `10_20`, `20_30`, `over_30`) correspondence; Mainland LA coords; canonically sorted `patient_id`.
  - **`C4` (`ClinicSummaryGeoJSON`):** Sorted GeoJSON `FeatureCollection` matching `C1` cohort sizes with exact `geometry.coordinates == (snapped_lon, snapped_lat)` parity.
  - **`C5` (`ClinicDashboardShard`):** Separates Direct Clinic Volume vs. Downstream Hospital Referral Volume; explicit `0` (never `None`) for imaging; `reassigned_from_straight_line_pct` in `[0, 100]`; `imaging_by_modality` tracks `body_site`, `direct_count_24m`, `referral_count_24m`, and `total_count_24m == direct + referral`; `panel_demographics` sums to `headline_kpis.panel_size`; `isochrone_20m_patients == headline_kpis.catchment_20m_patients`; exact `15` (prod) or `14` (mini) `nearest_15_peers`.
  - **`C6a` (`PeerMatrixPack`):** Dense `N × N` matrix stored as flat row-major 1D integer tuples (`N * N` length, indexed `i * N + j`); `0` diagonal; positive off-diagonal durations/distances; `road_distance >= 0.98 * haversine_distance`; implied average speed strictly between `5 mph` and `75 mph` for every pair with road distance `>= 0.5 miles` (`>= 5` tenths).
  - **`C6b` (`ClinicRouteShard`):** `polyline_precision == 5`; exact 1-to-1 key coverage against `C5.nearest_15_peers`; every decoded polyline has `>= 2` Mainland LA points.

### 5. Off-Repo Scratch, Input Lock Manifest & Offline M0 Municipality Guard
- `resolve_scratch_dir` resolves `CLINIC_ATLAS_SCRATCH_DIR` (defaulting to `Path.home() / "Developer/ClinicAtlas-scratch"`) and asserts it is strictly outside the Git repository root.
- `manifests/input_lock.json` uses a Pydantic v2 discriminated union (`PendingAssetEntry` vs. `LockedAssetEntry`). In `M0`, all 7 external assets begin as `PENDING_M1_CHECKPOINT` with `required_by_milestone = "M1"` (including `synthea_jar` and `synthea_ca_demographics_csv` so `C1.synthea_city` and `manifests/la_municipality_map.json` are verified against the real Synthea JAR before curating the 500 clinics).
- During `M0`, Gate `G1` verifies `manifests/la_municipality_map.json` offline against an explicitly labeled synthetic M0 fixture (`tests/fixtures/synthea_demographics_m0_fixture.csv`), plus an explicit anti-Channel-Islands guard (`AVALON`, `TWO HARBORS`).
- Gate `G1` enforces a milestone-aware TypeScript guard (`DEFERRED_UNTIL_M4` when `milestone < M4` and `web/` contains no `.ts`/`.tsx` files; immediate `tsc --noEmit` failure if `.ts`/`.tsx` files appear or `milestone >= M4`).
