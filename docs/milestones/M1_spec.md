# Milestone M1 Specification — Spatial Foundation (`wt/m1-spatial`)

## Objective
Deliver the deterministic Mainland Los Angeles County spatial substrate on `wt/m1-spatial`: a 500-clinic `prod` `C1` registry, a `5 + 5 + 5` Golden 15-clinic `mini` cohort, Valhalla-snapped dual Synthea provider CSVs, and a self-contained `< 90 MB` Protomaps `.pmtiles` basemap with zero-URL MapLibre styling—while keeping Layer 0 contracts, Layer 2–3 packages, and pre-M4 `web/.gitkeep` strictly frozen.

## Phased Execution Structure

### Phase 1A — Offline Layer 1 Implementation & Tests
1. `pyproject.toml` & `uv.lock`: Add `shapely>=2.0.0,<3.0.0`, `types-shapely>=2.0.0` (dev), and register `clinic-atlas-spatial`.
2. `src/clinic_atlas/spatial/`:
   - `config.py`: HCAI allowlist/exclusion rules, Valhalla `127.0.0.1:18002` env config, `SpatialOutputPaths`.
   - `tiger.py`: Shapely TIGER/Line Channel Island stripping (`Santa Catalina`, `San Clemente`) and `MainlandLaPolygon` PIP.
   - `hcai.py`: Order-invariant HCAI CSV ingestion, batch-collected fail-closed `UnmappedMunicipalityError` / `BoundaryDiscrepancyError`, and strict duplicate conflict detection (`DuplicateClinicIdError`).
   - `valhalla.py`: Pure-stdlib `http.client` Valhalla `/status` & `/locate` client with deterministic drivable automobile edge tie-breaking.
   - `curate.py`: Strict multi-pass tiered curation (`Tier 0` Primary Care -> `Tier 1` Psych/Rehab -> `Tier 2` ADHC residual fallback), supply-capped Hamilton proportional stratification, round-robin canonical `clinic_id` selection, `<= 150.0 m` snap & `>= 400.0 m` pairwise spacing enforcement, overflow reallocation, and `15/15` Primary Care `5 + 5 + 5` (`Los Angeles`, `Long Beach`, `Pasadena`) mini-cohort selection.
   - `synthea_export.py`: Adaptive dual Synthea `v4.0.0` CSV writer (`emergency=""`, `bed_count=""`, role-specific `category`/`provider_type_code`, unique 10-digit NPIs) + JAR provider header inspection + hardened parity verification.
   - `basemap.py`: Pure-stdlib 127-byte PMTiles v3 header/budget/bbox parser, zero-URL neutral light-mode `style.json` builder & validator, staged glyph/sprite check.
   - `verify.py` & `cli.py`: `clinic-atlas-spatial` (`lock-check`, `build`, `verify`) with uncached double-run SHA-256 determinism.
3. `data/spatial/basemap/style.json`: Deterministic zero-URL neutral light-mode MapLibre style template.
4. `docs/architecture/ADR-0002-m1-spatial-foundation.md` and `docs/milestones/M1_spec.md`.
5. `tests/fixtures/` & `tests/test_spatial_*.py`: Offline unit/fixture test suite (`< 1.5s`).

### Manual External Checkpoint (Between Phase 1A and Phase 1B)
Provision local macOS dependencies (`orbstack`, `pmtiles`, Homebrew `openjdk@17`), acquire all 7 external assets strictly off-repo in `CLINIC_ATLAS_SCRATCH_DIR`, build SoCal Valhalla tiles (`127.0.0.1:18002`), and lock `manifests/input_lock.json` (`active_milestone = "M1"`, all 7 `LOCKED`) plus `manifests/la_municipality_map.json` (`OFFICIAL_SYNTHEA_JAR`).

| Asset ID | Digest Type | Target Relative Path in `CLINIC_ATLAS_SCRATCH_DIR` |
|---|---|---|
| `hcai_cdph_clinics_csv` | `sha256` | `raw/hcai/cdph_licensed_clinics.csv` |
| `orbstack_valhalla_image` | `oci_digest` | `containers/valhalla_image_digest.txt` |
| `protomaps_pmtiles_build` | `sha256` | `basemap/la_mainland.pmtiles` |
| `socal_osm_pbf` | `sha256` | `raw/osm/socal-latest.osm.pbf` |
| `synthea_ca_demographics_csv` | `sha256` | `raw/synthea/ca_la_demographics.csv` |
| `synthea_jar` | `sha256` | `tools/synthea/synthea-with-dependencies.jar` |
| `tiger_la_mainland_polygon` | `sha256` | `raw/tiger/la_county_mainland_no_islands.geojson` |

### Phase 1B — Live Spatial Build & Verification
1. `uv run --offline clinic-atlas-spatial lock-check` exits `0` (all 7 locked files match SHA-256 / OCI digests).
2. `uv run --offline clinic-atlas-spatial build` emits real `data/spatial/{la_county_mainland_no_islands.geojson, c1_clinics_prod.json, c1_clinics_mini.json, synthea/{prod,mini}/{primary_care_facilities,urgent_care_facilities}.csv}`.
3. `uv run --offline clinic-atlas-spatial verify` exits `0` confirming uncached double-run clean-output SHA-256 bit-for-bit identity, Synthea JAR header parity, PMTiles v3 `< 90_000_000` SI bytes, and zero-URL `style.json` with complete staged glyphs/sprites.
4. `uv run --offline clinic-atlas-g1 --milestone M1` exits `0` within `15.0s` (`DEFERRED_UNTIL_M4` for `web/.gitkeep`).
5. Cold-Start Adversarial Audit (`Gemini 4 Carbon`) and Native Terminal Red-Gate emit `docs/milestones/M1_receipt.md`.

## Frozen Fences
- `src/clinic_atlas/clinical/`, `src/clinic_atlas/coupling/`, `src/clinic_atlas/gates/`, and `web/` (`web/.gitkeep` only) remain unmodified (`src/clinic_atlas/contracts/{geo,municipality}.py` received only the explicitly approved `ADR-0002` Claremont outer-envelope vertex—with `~400 m` clearance at `34.1100` while requiring exact Shapely `MainlandLaPolygon` PIP for M1/M2/M3 border checks—and Synthea `v4.0.0` header/blank-duplicate guards).
- Allowed CHHS `FAC_FDR` categories are strictly non-surgical outpatient/ambulatory clinics prioritized across strict tiers (`Tier 0`: `PRIMARY CARE CLINIC`; `Tier 1`: `PSYCHOLOGY CLINIC`, `REHABILITATION CLINIC`; `Tier 2` residual fallback only: `ADULT DAY HEALTH CARE`). Zero inpatient hospitals, SNFs, ICFs, home health, hospices, surgical, dialysis, or congregate living facilities.
- Zero billing/RCM tables or fields (`claims`, `payers`, etc.).
- Zero external runtime URLs, CDNs, local home paths, or commits directly to `main`.
