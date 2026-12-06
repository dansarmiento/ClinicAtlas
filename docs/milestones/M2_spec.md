# Milestone M2 Specification — Seeded Multi-City Synthea Clinical Synthesis & DuckDB 24-Month Rollups (`wt/m2-clinical`)

## Objective
Deliver Layer 2 (`src/clinic_atlas/clinical/`) on `wt/m2-clinical`: a deterministic, single-threaded (`thread_pool_size = 1`), multi-city **Synthea `v4.0.0`** orchestrator anchored to M1's Mainland LA `C1` clinics, off-repo **DuckDB** staging across strictly the 8 core utilization-only tables, Contract `C2` (`SimulationManifest`), event-timestamp rolling 24-month domain rollups (`[2024-01-01T00:00:00Z, 2026-01-01T00:00:00Z)`), and the **Two-Tier Reconciliation Baseline**—while preserving all Layer 0, Layer 1, Layer 3, Layer 4 (`web/.gitkeep`), and Layer 5 (`g1.py`) fences.

## Phased Execution Structure

### Phase 2A — Offline Layer 2 Implementation & Hermetic Tests
1. `pyproject.toml` & `uv.lock`: Add `duckdb>=1.2.0,<2.0.0` (`duckdb==1.5.6`) and register `clinic-atlas-clinical = "clinic_atlas.clinical.cli:main"`.
2. `src/clinic_atlas/clinical/`:
   - `config.py`: `PATIENTS_PER_CLINIC = 70`, half-open UTC 24-month window constants, disallowed column tokens, screening/counseling keyword rule, `ClinicalPaths`, and OpenJDK 17 discovery (`CLINIC_ATLAS_JAVA_BIN` -> `JAVA_HOME` -> Homebrew `openjdk@17` -> `PATH`, major `== 17`).
   - `db.py`: Typed single-threaded UTC `DuckDbSession` wrapper.
   - `synthea.py`: Proportional city batch planner, 31-bit SHA-256 `-s`/`-cs` seed derivation, exact `UUIDv3(npi + name)` `C1` mapper with full `C1`-to-dual-CSV attribute verification, deterministic `synthea.properties` + empty VA CSV generator (suppressing VA/IHS `WELLNESS` leakage), strict 8-CSV quarantine, and `SubprocessSyntheaRunner` (`-Duser.timezone=UTC`, `-r 20260101`, `-e 20260101`).
   - `staging.py`: Utilization-only DuckDB DDL stripping all billing/financial/unused-PII columns plus synthetic wall-clock GBD summary observations (`QALY`/`DALY`/`QOLS` when `ENCOUNTER` and `CATEGORY` are both null/blank) at ingest, batch-order-invariant `SUM(utilization)` `organizations` deduplication, cross-batch `patients`/`encounters`/`providers` UUID uniqueness checks, `C1` organization parity (`15/15` complete coverage on `mini`), 100% FK closure + null-`ENCOUNTER` audit, 100% `WELLNESS`/`URGENTCARE` closure into `C1`, and streaming `ORDER BY ... NULLS LAST` SHA-256 `C2` hashing over strictly the 8 `CORE_TABLES`.
   - `rollups.py`: Event-timestamp 24-month SQL views joined to `v_encounters_all`, active 24-month `C1` panel attribution (`v_patient_home_clinic_m2`), anti-fan-out CTEs (zero `conditions` joins), strict `CATEGORY = 'laboratory'` LOINC rollups, explicit `0` imaging handling, exact birthday arithmetic as of `2026-01-01`, and routine screening/counseling vs. clinical intervention split.
   - `reconciliation.py`: `ReconciliationBaseline` with per-`ENCOUNTERCLASS` breakdown, Tier 1 per-clinic staging parity checks, Tier 2 countywide conservation checks, `panel_size > 0` check on `mini`, and JSON hygiene validation.
   - `verify.py` & `cli.py`: `clinic-atlas-clinical` (`preflight`, `build`, `verify`) with fail-closed 2x clean-scratch SHA-256 determinism and byte-level committed `mini` verification.
3. `docs/architecture/ADR-0003-m2-clinical-synthesis.md` & `docs/milestones/M2_spec.md`.
4. `tests/test_clinical_*.py`: Fast hermetic offline tests (zero JVM calls, `< 5s`).
5. **Halt Checkpoint #1:** Verify `uv sync --locked --offline`, `ruff`, `basedpyright`, `lint-imports`, `pytest`, and `clinic-atlas-g1 --milestone M1`, then halt before Phase 2B.

### Phase 2B — Live 15-Clinic Mini-Cohort Execution & Verification
1. `uv run --offline clinic-atlas-clinical preflight --cohort mini` confirms Java 17, locked `synthea-with-dependencies.jar` (`v4.0.0`) SHA-256, `C1` mini registry, and dual CSVs.
2. `uv run --offline clinic-atlas-clinical build --cohort mini --sync-committed` executes single-threaded Synthea `v4.0.0` across `Long Beach`, `Los Angeles`, and `Pasadena` (`1,050` active patients), stages off-repo DuckDB, verifies Tier 1 & Tier 2 reconciliation (`15/15` clinics `panel_size > 0`), and writes deterministic `data/clinical/{c2_simulation_manifest_mini,reconciliation_baseline_mini}.json`.
3. `uv run --offline clinic-atlas-clinical verify --cohort mini` runs two wiped clean-scratch builds (`verify_mini/run_1` vs. `verify_mini/run_2`) and asserts 100% SHA-256 bitwise equality across all 8 `C2` table hashes, `c2_simulation_manifest_mini.json`, `clinical_rollups.json`, and `reconciliation_baseline_mini.json`, plus fail-closed canonical and byte-level parity against committed `data/clinical/*_mini.json`.
4. Advance `manifests/input_lock.json` `active_milestone` to `"M2"`, update `tests/test_manifest_and_scratch.py`, and add committed `data/clinical/*_mini.json` offline validation tests.
5. Verify `uv run --offline clinic-atlas-g1 --milestone M2` (`PASS` `< 15.0s`, zero edits to `g1.py`) and halt with zero Git commits for Cold-Start Adversarial Audit + Native Terminal Red-Gate (`docs/milestones/M2_receipt.md`).

## Frozen Fences
- `src/clinic_atlas/contracts/`, `src/clinic_atlas/spatial/`, `src/clinic_atlas/coupling/`, `src/clinic_atlas/gates/`, `web/` (`web/.gitkeep` only), `data/spatial/`, `ADR-0001`, `ADR-0002`, `M0_receipt.md`, and `M1_receipt.md` remain unmodified.
- Heavy Synthea CSVs and `clinical_staging.duckdb` remain strictly off-repo in `CLINIC_ATLAS_SCRATCH_DIR`.
- Zero billing/RCM tables or tokens, zero external URLs/CDNs, zero local home paths, and zero direct commits to `main`.
