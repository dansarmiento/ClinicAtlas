# Milestone M0 Specification — Governance-First Foundation

## Objective
Deliver a clean, commit-ready Governance & Contracts baseline on `main` so downstream milestones (`M1`–`M4`) execute inside isolated Git worktrees (`wt/m1-spatial`, etc.) under machine-enforced contracts and layer fences.

## Deliverables
1. `AGENTS.md`: Merged governance charter (DOC-02 directives + HITL Playbook + Prohibited Coupling Matrix).
2. `pyproject.toml`, `.python-version`, `.gitignore`, `uv.lock`: Pinned Python `3.12.16` + `uv >= 0.13.10` + `hatchling` + `import-linter` Layer 0–5 fences.
3. `src/clinic_atlas/contracts/`: Pure stdlib + Pydantic v2 Layer 0 contracts (`C1`–`C6b`), spatial Mainland LA & anti-Channel-Islands guard, compact canonical JSON & SI byte-ceiling validators, scratch resolver, input lock manifest model, and LA municipality normalization validator.
4. `manifests/input_lock.json` & `manifests/la_municipality_map.json` + synthetic M0 fixture (`tests/fixtures/synthea_demographics_m0_fixture.csv`).
5. `src/clinic_atlas/gates/g1.py` (plus `g2`–`g4` stubs): Offline hermetic Gate `G1` (`< 15s`).
6. `tests/`: Positive/negative unit & contract suite + AST Layer 0 purity check.
7. `docs/architecture/ADR-0001-m0-governance-contracts.md` and `docs/milestones/M0_spec.md`.

## Frozen Fences (Out of Scope for M0)
- Zero external downloads or multi-GB processing (`HCAI`, `TIGER/Line`, `.osm.pbf`, `Valhalla`, `Synthea`, `Protomaps`).
- `web/` remains frozen to `web/.gitkeep` only.
- Zero billing/RCM tables or fields.
- `docs/milestones/M0_receipt.md` is emitted strictly during Native Terminal Red-Gate verification.

## Gate `G1` Acceptance Criteria (`uv run --offline clinic-atlas-g1 --milestone M0`)
1. `ruff check src tests` exits `0`.
2. `ruff format --check src tests` exits `0`.
3. `basedpyright` exits `0` under `strict` mode.
4. `lint-imports` exits `0` confirming all 4 Layer 0–5 fences.
5. `pytest` exits `0` covering AST purity, `C1`–`C6b` positive/negative suites, manifest milestone state machine, scratch outside-repo assertion, municipality normalization, and `G1` hygiene/TS guards.
6. `manifests/input_lock.json` validates cleanly at `M0` (and blocks `M1` until all `M1` assets are `LOCKED`).
7. `manifests/la_municipality_map.json` passes 100% validation with zero Channel Islands leakage.
8. `web/` fence & repo hygiene scan reports `DEFERRED_UNTIL_M4` for TypeScript, zero `.py` or CDN URLs in `web/`, and zero local home-directory paths / `file://` URIs in tracked files.

## M0 → M1 Manual External Checkpoint Checklist
Before branching `wt/m1-spatial` and running `G1` with `--milestone M1`, acquire and SHA-256/OCI-lock all 7 entries in `manifests/input_lock.json` inside `CLINIC_ATLAS_SCRATCH_DIR`:

| Asset ID | Digest Type | Target Relative Path in `CLINIC_ATLAS_SCRATCH_DIR` |
|---|---|---|
| `hcai_cdph_clinics_csv` | `sha256` | `raw/hcai/cdph_licensed_clinics.csv` |
| `orbstack_valhalla_image` | `oci_digest` | `containers/valhalla_image_digest.txt` |
| `protomaps_pmtiles_build` | `sha256` | `basemap/la_mainland.pmtiles` |
| `socal_osm_pbf` | `sha256` | `raw/osm/socal-latest.osm.pbf` |
| `synthea_ca_demographics_csv` | `sha256` | `raw/synthea/ca_la_demographics.csv` |
| `synthea_jar` | `sha256` | `tools/synthea/synthea-with-dependencies.jar` |
| `tiger_la_mainland_polygon` | `sha256` | `raw/tiger/la_county_mainland_no_islands.geojson` |
