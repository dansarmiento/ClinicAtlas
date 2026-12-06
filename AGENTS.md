# ClinicAtlas Governance Charter (`AGENTS.md`)

## 1. Repository Identity & Scope
**ClinicAtlas** is a Mainland Los Angeles County 500-clinic geospatial healthcare utilization analytics platform (`MapLibre GL JS` + `Protomaps .pmtiles` static frontend; `Synthea` + `DuckDB` + `Valhalla` build-time pipeline).
- **Utilization-Only Clinical Scope:** Only encounter, procedure (SNOMED), laboratory (`CATEGORY='laboratory'` LOINC), imaging modality, and panel demographic rollups are permitted.
- **Permanent RCM/Billing Exclusion:** US healthcare billing/RCM tables (`claims.csv`, `claims_transactions.csv`, `payers.csv`, `payer_transitions.csv`) and billing fields (`claim`, `payer`, `copay`, `coinsurance`, `deductible`, `reimbursement`, `billed_amount`, `allowed_amount`) are **permanently excluded**.

---

## 2. Non-Negotiable Directives (DOC-02)
1. **D1 — No Unverified Claims:** Never cite file contents, checksums, test results, or upstream dataset values without direct tool verification. Never fabricate upstream CSV, GeoJSON, or clinical rows.
2. **D2 — No Silent `C1`–`C6b` Drift:** Layer 0 schemas, coordinate precisions (`6` decimals for points, `4` decimals for `C5` isochrones, `polyline_precision=5` for `C6b` routes), and SI static byte ceilings (`< 90 MB` `.pmtiles`, `< 500 KB` `C4`, `< 40 KB` `C5`, `< 4 MB` `C6a`, `< 25 KB` `C6b`, `< 250 MB` total static release) are immutable. Any schema change requires an explicit ADR and synchronized test updates.
3. **D3 — No Test Weakening:** Never skip, `xfail`, relax, or narrow Gate `G1`–`G4` checks or Pydantic validators to make failing checks pass.
4. **D4 — Zero External Runtime URLs or CDNs:** Static release artifacts and `web/` must remain 100% self-hosted/offline with zero third-party CDNs, external font hosts, or runtime API calls.
5. **D5 — Zero Cloud Billing, Secrets, or Local Home-Directory Paths:** Never introduce cloud SDKs, billing dependencies, API keys, credentials, `file://` local URIs, or hardcoded macOS home-directory user paths in tracked files.
6. **D6 — Strict Determinism:** Freeze `thread_pool_size = 1`, `reference_cutoff_date = "2026-01-01"`, `run_seed_master = 20260500`, canonical deterministic sorting on all contract outputs, and SHA-256 / OCI lock digests on all upstream assets.
7. **D7 — Layer 0–5 Fence Preservation:** Unidirectional package boundaries are machine-enforced via `import-linter` and AST purity tests.

---

## 3. Layer 0–5 Prohibited Coupling Matrix

| Layer | Package / Directory | Allowed Dependencies | Strictly Forbidden |
|---|---|---|---|
| **Layer 0** | `src/clinic_atlas/contracts/` | Python stdlib, `pydantic>=2`, `clinic_atlas.contracts.*` | `spatial`, `clinical`, `coupling`, `gates`, `web`, DuckDB, HTTP clients, geospatial C-extensions |
| **Layer 1** | `src/clinic_atlas/spatial/` | `clinic_atlas.contracts`, spatial build-time tools (M1+) | `clinical`, `coupling`, `gates`, `web` |
| **Layer 2** | `src/clinic_atlas/clinical/` | `clinic_atlas.contracts`, clinical rollup tools (M2+) | `spatial`, `coupling`, `gates`, `web`, Valhalla HTTP client |
| **Layer 3** | `src/clinic_atlas/coupling/` | `clinic_atlas.contracts`, `spatial`, `clinical` (M3+) | `gates`, `web` |
| **Layer 4** | `web/` | Static frontend assets only (M4+, zero external CDNs) | Any `.py` files, backend coupling, external runtime URLs |
| **Layer 5** | `src/clinic_atlas/gates/` | Read-only verification across layers (`G1`–`G4`) | Mutating production artifacts or weakening assertions |

---

## 4. HITL Playbook Operational Guardrails
- **Plan-Before-Edit:** Present an explicit file-by-file plan and obtain user approval before creating or editing code.
- **Single-Milestone Scope Lock:** Never pull forward `M(n+1)` work into `M(n)`. Respect frozen fences (`web/` remains frozen to `web/.gitkeep` until `M4`).
- **Cross-Repo Non-Interference:** Verify `pwd`, `git rev-parse --show-toplevel`, and branch state before editing. Never read, write, or mutate sibling repositories or paths outside the active workspace and `CLINIC_ATLAS_SCRATCH_DIR`.
- **Commit & Audit Discipline:** Agents must **NOT** run `git add` or `git commit` directly to `main` on milestone completion. Emit verbatim CLI verification receipts and halt for Cold-Start Adversarial Audit + Native Terminal Red-Gate sign-off.

---

## 5. Toolchain & Verification Commands
- Manage dependencies strictly via `uv` (`pyproject.toml` + `uv.lock`, Python `3.12.16`, `uv >= 0.13.10`). Never install packages into system Python.
- Run all checks offline via `uv run --offline`:
  - `uv sync --locked --offline`
  - `uv run --offline ruff check src tests`
  - `uv run --offline ruff format --check src tests`
  - `uv run --offline basedpyright`
  - `uv run --offline lint-imports`
  - `uv run --offline pytest -v`
  - `uv run --offline clinic-atlas-g1 --milestone M0`

---

## 6. Off-Repo Scratch Directory & Hygiene Policy
- All multi-GB external inputs and build artifacts (`.osm.pbf`, Valhalla tiles, `.pmtiles`, Synthea outputs, DuckDB scratch) live strictly outside the Git repository under `CLINIC_ATLAS_SCRATCH_DIR`, defaulting to `Path.home() / "Developer/ClinicAtlas-scratch"`.
- Runtime resolution (`resolve_scratch_dir`) fails fast if the resolved scratch directory equals or resides inside the Git repository root.
