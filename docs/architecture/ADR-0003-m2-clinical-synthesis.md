# ADR-0003: Milestone M2 Clinical Synthesis & DuckDB 24-Month Rollups (`wt/m2-clinical`)

- **Status:** Accepted (Milestone M2 — Phase 2A + Phase 2B Live Verification)
- **Date:** 2026-12-06
- **Scope:** Layer 2 (`src/clinic_atlas/clinical/`), single-threaded multi-city Synthea `v4.0.0` orchestration, off-repo DuckDB staging, Contract `C2` (`SimulationManifest`), event-timestamp 24-month clinical rollups, and the Two-Tier Reconciliation Baseline.

## Context
Milestone M2 constructs the deterministic clinical simulation and utilization rollup layer on isolated worktree branch `wt/m2-clinical`, consuming M1's locked Mainland LA `C1` registries (`data/spatial/c1_clinics_{mini,prod}.json`) and dual Synthea facility CSVs (`data/spatial/synthea/{mini,prod}/{primary_care,urgent_care}_facilities.csv`) while preserving all frozen Layer 0 (`contracts/`), Layer 1 (`spatial/`), Layer 3 (`coupling/`), Layer 4 (`web/.gitkeep`), and Layer 5 (`gates/g1.py`) fences.

## Decisions

### 1. Synthea `v4.0.0` Bytecode Reconciliation Ruling (`DOC-01`/`DOC-04` Alignment)
Read-only inspection of the locked `synthea-with-dependencies.jar` (`v4.0.0`) via `javap` and `zipfile` established the exact runtime behaviors below:
- **Encounter Type Routing (`Provider.loadProviders`):**
  - `generate.providers.primarycare.default_file` (`ProviderType.PRIMARY`) registers `{WELLNESS}` only.
  - `generate.providers.urgentcare.default_file` (`ProviderType.URGENT`) registers `{URGENTCARE}` only.
  - `generate.providers.hospitals.default_file` (`ProviderType.HOSPITAL`) registers `{AMBULATORY, OUTPATIENT, INPATIENT}` (plus `EMERGENCY` when `emergency` is `Yes`/`true`).
  - Because M1's dual facility CSVs share identical `(npi, name)` per `C1` clinic, `Provider.insertIntoProviderMap` merges them by UUID into one `Provider` per `C1` clinic with `servicesProvided = {WELLNESS, URGENTCARE}`.
- **Deterministic `ORGANIZATION` → `C1.clinic_id` Mapping:**
  - `Provider.csvLineToProvider` sets `provider.uuid = UUID.nameUUIDFromBytes((npi + name).getBytes()).toString()` (MD5 UUIDv3 over `npi + name` with no separator), and `CSVExporter` writes `provider.uuid` to both `organizations.csv` (`Id`) and `encounters.csv` (`ORGANIZATION`). `CSVExporter.exportOrganizationsAndProviders` only writes organizations with `utilization > 0` to `organizations.csv`.
  - Layer 2 reproduces this exact digest (`synthea_provider_uuid(npi, name)`), cross-verifies 100% of `C1` clinic attributes (`name`, `city`, `state`, `zip`, snapped `lat`/`lon` within `1e-6` degrees) against both dual facility CSVs upfront (`build_c1_provider_mappings`), cross-verifies every emitted `C1` organization in DuckDB (`_assert_c1_organization_parity`: `NAME` normalized for Synthea `CSVExporter.clean` comma/newline stripping and `LAT`/`LON` within `1e-5` degrees), and enforces `15/15` (`100%`) complete `C1` organization coverage on `mini`.
- **VA & IHS `WELLNESS` Leakage Suppression:**
  - Bundled `providers/va_facilities.csv` (`optional = false`) registers `{AMBULATORY, OUTPATIENT, INPATIENT, WELLNESS}` for veteran patients, and `providers/ihs_centers.csv` (`optional = true`) registers `{WELLNESS}` for `race == "native"` patients.
  - To guarantee **100% of `WELLNESS` and `URGENTCARE` encounters route inside `C1`**, Layer 2 sets `generate.providers.ihs.primarycare.default_file =` (empty) and points `generate.providers.veterans.default_file` to a generated 22-column header-only empty CSV in off-repo scratch (`va_facilities_empty.csv`).
- **Mandatory `generate.providers.default_to_hospital_on_failure = true`:**
  - `HealthRecord$EncounterType` includes `VIRTUAL`, which no provider CSV loader registers; setting `default_to_hospital_on_failure = false` causes `Person.setProvider(VIRTUAL, null)` to throw `RuntimeException`. Keeping `true` routes `VIRTUAL` safely to hospitals while post-staging SQL gate `OutpatientClosureError` asserts **0 `WELLNESS`/`URGENTCARE` encounters** resolve outside `C1`.
- **Strict Cutoff, JVM Timezone & Wall-Clock GBD Determinism (`-Duser.timezone=UTC`, `-r 20260101`, `-e 20260101`):**
  - `Generator$GeneratorOptions` initializes both `referenceTime` and `endTime` to `System.currentTimeMillis()`, and Synthea date/calendar utilities (`Calendar.getInstance()`, GBD `QALY`/`DALY`/`QOLS` summary observation emission) read host JVM timezone and wall-clock time unless pinned. Layer 2 therefore invokes OpenJDK 17 with `-Duser.timezone=UTC` immediately before `-jar` and passes both `-r 20260101` and `-e 20260101`, pinning simulation termination deterministically to `2026-01-01T00:00:00Z`.
  - At DuckDB ingest, Layer 2 additionally strips Synthea's synthetic wall-clock-gated GBD summary observations strictly when all three conditions hold (`ENCOUNTER` is null/blank, `CATEGORY` is null/blank, and `UPPER(TRIM(CODE)) IN ('QALY', 'DALY', 'QOLS')`), leaving all encounter-linked or categorized observations untouched and all non-GBD null-encounter rows audited in `null_encounter_audit_counts`.
- **Strict 8-Table Exporter Config:**
  - Set `exporter.csv.export = true`, `exporter.csv.included_files` strictly to `conditions.csv,encounters.csv,imaging_studies.csv,observations.csv,organizations.csv,patients.csv,procedures.csv,providers.csv`, `exporter.csv.excluded_files =` (clearing default `patient_expenses.csv`), and disable all FHIR/CCDA/JSON/metadata/text/billing exporters (`false`).

### 2. Minimal Layer 2 Dependency & OpenJDK 17 Contract
- Add only **`duckdb>=1.2.0,<2.0.0`** (`duckdb==1.5.6`) to `pyproject.toml` / `uv.lock`; Layer 2 (`src/clinic_atlas/clinical/`) imports solely Python stdlib, `pydantic`, `duckdb`, and `clinic_atlas.contracts.*` (`lint-imports` `4/4` kept).
- Discover OpenJDK 17 deterministically via `CLINIC_ATLAS_JAVA_BIN` → `JAVA_HOME/bin/java` → Homebrew keg-only `openjdk@17` candidates → `PATH`, failing closed unless parsed JVM major version `== 17`.

### 3. Multi-City Batching, Seeds & Batch-Order-Invariant `organizations` Deduplication
- Group `C1` clinics by validated `synthea_city` and allocate **`70` active patients per clinic** (`1,050` across 3 cities for `mini`; `35,000` across 65 cities for `prod`) with `generate.only_alive_patients = true`, `generate.thread_pool_size = 1`, `exporter.years_of_history = 10`, and `-r 20260101 -e 20260101`.
- Derive distinct positive 31-bit per-city `-s` and `-cs` seeds from `SHA-256(f"{run_seed_master}:{synthea_city}:{role}")` (`run_seed_master = 20260500`), invariant to cohort subset or ordering.
- Fail closed (`UuidCollisionError`) on any cross-batch duplicate `patients.id`, `encounters.id`, or `providers.id`.
- Deduplicate shared `organizations.id` across batches in DuckDB by failing closed (`OrganizationConflictError`) on conflicting identity attributes `(name, address, city, state, zip, lat, lon, phone)` and aggregating `SUM(COALESCE(utilization, 0))` so staged `organizations` is 100% batch-order-invariant.

### 4. Off-Repo Staging, Billing Stripping, FK Closure & Canonical `C2` Hashing
- Stage all batches and DuckDB (`SET threads = 1`, `SET TimeZone = 'UTC'`) strictly off-repo under `CLINIC_ATLAS_SCRATCH_DIR/clinical/<cohort>/`.
- Enforce strict 8-CSV batch output quarantine (`BillingQuarantineError` if any extra/billing CSV appears) and strip all billing/financial/unused-PII columns (`PAYER`, `BASE_ENCOUNTER_COST`, `TOTAL_CLAIM_COST`, `PAYER_COVERAGE`, `HEALTHCARE_EXPENSES`, `HEALTHCARE_COVERAGE`, `INCOME`, `BASE_COST`, `REVENUE`, `SSN`, `DRIVERS`, `PASSPORT`, etc.) during DuckDB `SELECT` projection.
- Enforce 100% `PATIENT`, non-null `ENCOUNTER`, `ORGANIZATION`, and `PROVIDER` FK closure, auditing any null-`ENCOUNTER` rows separately while excluding them from encounter-scoped rollups.
- Hash strictly the 8 `CORE_TABLES` (never `c1_clinics`) into `SimulationManifest` (`C2`) via streaming SHA-256 over `SELECT <cols> FROM <table> ORDER BY <col ASC NULLS LAST, ...>` serialized as deterministic UTF-8 CSV.

### 5. Event-Timestamp 24-Month Windowing, Active Panel Scope & Reconciliation Baseline
- **Event-Timestamp 24-Month Windowing:** Filter `encounters` (`start_ts`), `procedures` (`start_ts`), `observations` (`obs_ts`), and `imaging_studies` (`study_ts`) strictly on each record's own UTC timestamp in `[2024-01-01T00:00:00Z, 2026-01-01T00:00:00Z)`, joining clinical child tables against all staged `encounters` (`v_encounters_all`) and deriving each domain's `YYYY-MM` bucket (`2024-01`..`2025-12`) from that event's own UTC timestamp.
- **Active 24-Month Panel Scope (`v_patient_home_clinic_m2`):** Attribute patients strictly if they have `>= 1` Direct `C1` encounter within `[2024-01-01T00:00:00Z, 2026-01-01T00:00:00Z)`, ranked by 24-month `wellness_cnt DESC, urgent_cnt DESC, last_visit_ts DESC, clinic_id ASC`. Patients lacking a 24-month Direct `C1` encounter are excluded from `panel_size` and transparently tracked under `unempaneled_patients` and `unempaneled_non_c1_24m`.
- **Anti-Fan-Out & Domain Rules:** Independent per-domain CTEs (never joining `conditions`), strict `CATEGORY = 'laboratory'` filter for `top_labs_by_loinc` (top 25), exact calendar birthday arithmetic as of `2026-01-01` (`0-17`, `18-34`, `35-49`, `50-64`, `65+`), explicit `0` (never null or omitted clinics) for zero-imaging clinics, and exact procedure deduplication accounting (`raw_24m_rows = reconciled_24m_rows + collapsed_duplicate_rows`).
- **Deterministic Routine Screening/Counseling vs. Clinical Intervention Rule:** Without altering frozen Layer 0 `C5` `SnomedProcedureCount`, `ProcedureReconciliationAudit` and `ClinicClinicalRollup` classify each reconciled procedure description case-insensitively as `routine_screening_or_counseling` if it contains any keyword in `ROUTINE_SCREENING_COUNSELING_KEYWORDS` (`screening`, `assessment`, `questionnaire`, `counseling`, `counselling`, `education`, `medication reconciliation`, `depression`, `anxiety`, `alcohol`, `substance`, `tobacco`, `smoking`, `audit-c`, `phq-`, `gad-`, `dast-`, `review of systems`, `patient health questionnaire`, `social`, `anticipatory guidance`, `health risk`), and otherwise as `clinical_intervention`.
- **Two-Tier Reconciliation Baseline:** Tier 1 reconciles every clinic directly against `encounters.organization` (`0` drift); Tier 2 enforces countywide conservation (`direct_c1_24m + downstream_empaneled_24m + unempaneled_non_c1_24m == staged_24m_grand_total`) and emits per-`encounterclass` counts proving `0` `WELLNESS`/`URGENTCARE` leakage outside `C1`. All serialized JSONs use hygiene-safe field names with zero billing tokens, local home paths, or external URLs.
