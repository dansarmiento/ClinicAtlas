# Milestone M3 Specification — Valhalla Road Coupling, Sharding & Full Gate `G2` (`wt/m3-coupling`)

## Objective
Deliver Layer 3 (`src/clinic_atlas/coupling/`) and Layer 5 Gate `G2` (`src/clinic_atlas/gates/g2.py`) on isolated worktree branch `wt/m3-coupling`: deterministic Valhalla `3.5.1` residential snapping + ZIP fallback (`C3`), dense `N × N` peer travel matrix (`C6a`), Mainland-LA-contained precision-5 peer routes (`C6b`), clipped 4-decimal topology-preserving 10/20/30-min isochrones, read-only M2 DuckDB post-coupling re-aggregation with Two-Tier Zero-Delta Reconciliation, `C4` GeoJSON + `C5` per-clinic dashboard shards under SI byte ceilings, cryptographic `build_manifest.json`, and full `< 600.0s` 2× clean-scratch Gate `G2` verification.

## Phased Execution Structure

### Phase 3A — Offline Implementation, Governance Docs & Hermetic Tests
1. `pyproject.toml`: Register `clinic-atlas-coupling` and `clinic-atlas-g2` CLI scripts (zero new runtime or dev dependencies; `uv.lock` dependency sets unchanged).
2. `src/clinic_atlas/contracts/c3_spatial_coupling.py` & `tests/test_c3_spatial_coupling.py`: Minimal `ADR-0004` Layer 0 amendment validating verbatim Synthea `raw_home_*` coordinates against Channel Islands and a bounded SoCal envelope while keeping `snapped_home_*` strictly inside Mainland LA.
3. `src/clinic_atlas/coupling/`:
   - `config.py`: Threshold constants, custom exceptions, `CouplingPaths` (strictly off-repo), and locked `.pmtiles` / `synthea_jar` / Valhalla version helpers.
   - `valhalla_client.py`: Pure-stdlib `http.client.HTTPConnection` client (`CouplingValhallaClient` protocol + uncached `HttpCouplingValhallaClient`, zero external URL literals in `src/`).
   - `stage3a.py`: Locked-JAR `geography/zipcodes.csv` Mainland LA ZIP catalog, defense-in-depth residential `/locate` filtering (preferring standard street edges), ZIP/city fallback, top-10 straight-line pruning, batched `<= 25 × 25` `/sources_to_targets`, deterministic `>= 1s` clamping, and seeded 90s tie-band anti-starvation balancing (`0` empty panels).
   - `stage3b.py`: Tiled `C6a` builder (`>= 0.98x Haversine`, `5.0 < mph < 75.0`), `C6b` precision-6→5 builder with `exclude_locations` border rerouting & adaptive endpoint-preserving simplification (`< 25,000` SI bytes), and Mainland-LA-clipped 4-decimal isochrone quantizer (`set_precision(0.0001)` per band → monotonic nested `unary_union` → reloaded-JSON geodesic area & PIP `patient_count`).
   - `stage3c.py`: Read-only `ATTACH` of M2 `clinical_staging.duckdb` into off-repo `coupling_staging.duckdb`, post-coupling 24m Direct + Downstream re-attribution (`C4` ↔ `C5` alignment, Two-Tier Zero-Delta Reconciliation), adaptive `C5` assembly (`< 40,000` SI bytes), and cryptographic `CouplingBuildManifest` (`< 250,000,000` total static release SI bytes).
   - `verify.py` & `cli.py`: `clinic-atlas-coupling {preflight, build, verify}` with 2× clean-scratch bitwise SHA-256 verification.
4. `src/clinic_atlas/gates/g2.py`: Full Gate `G2` (`clinic-atlas-g2`) running 2× wiped clean-scratch M2 + M3 builds inside `600.0s` (measured `~421s`), reloading all on-disk artifacts to verify Mainland LA snaps, `0` empty panels, Two-Tier zero delta, `C6a` sanity, `C5`↔`C6b` parity, serialized 4-decimal isochrone PIP monotonicity, SI byte ceilings, hygiene, and 2× SHA-256 parity.
5. `docs/architecture/ADR-0004-m3-valhalla-coupling.md` & `docs/milestones/M3_spec.md`.
6. Hermetic offline tests (`tests/test_coupling_*.py`, `tests/test_g2_gate.py`) with zero live Valhalla or JVM calls.
7. **Halt Checkpoint #1:** Verify `uv sync --locked --offline`, `ruff`, `basedpyright`, `lint-imports`, `pytest`, and `clinic-atlas-g1 --milestone M2`, then halt before Phase 3B.

### Phase 3B — Live Mini-Cohort Build, Gate `G2` & Milestone Advancement
1. `uv run --offline clinic-atlas-coupling preflight --cohort mini`
2. `uv run --offline clinic-atlas-coupling build --cohort mini --sync-committed`
3. `uv run --offline clinic-atlas-coupling verify --cohort mini`
4. `uv run --offline clinic-atlas-g2 --cohort mini` (`PASS` `< 600.0s`)
5. Advance `manifests/input_lock.json` `active_milestone` to `"M3"`, update `tests/test_manifest_and_scratch.py`, add `tests/test_coupling_committed_mini.py`, verify `clinic-atlas-g1 --milestone M3` (`PASS` `< 15.0s`), and halt (zero Git commits; `M3_receipt.md` reserved for Native Terminal Red-Gate).

## Frozen Fences
- `src/clinic_atlas/contracts/` (except `c3_spatial_coupling.py`), `src/clinic_atlas/spatial/`, `src/clinic_atlas/clinical/`, `src/clinic_atlas/gates/g1.py`, `web/` (`web/.gitkeep` only), `data/spatial/`, `data/clinical/`, `ADR-0001`–`ADR-0003`, and `M0_receipt.md`–`M2_receipt.md` remain unmodified.
- Heavy shards (`C3`, `C4`, `C5/*`, `C6a`, `C6b/*`) and DuckDBs live strictly off-repo in `CLINIC_ATLAS_SCRATCH_DIR`.
- Zero billing/RCM tables or tokens, zero external URLs/CDNs, zero local home paths, and zero direct commits to `main`.
