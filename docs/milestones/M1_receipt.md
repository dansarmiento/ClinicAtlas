# Milestone M1 Verification Receipt — Spatial Foundation

- **Milestone:** M1 (Spatial Foundation — DOC-03 v1.1 Stages 1A–1C)
- **Branch:** `wt/m1-spatial` (branched from M0 baseline `ce51476`)
- **Timestamp (UTC):** `2026-12-06T17:58:01Z`
- **Execution Surface:** Native macOS Terminal Red-Gate (`aarch64-apple-darwin`)
- **Pre-Freeze Cold-Start Adversarial Audit:** `GO` (Gemini 4 Carbon — High Thinking; all 5 prior findings `HIGH-01`–`LOW-02` verified `CLOSED`, `0` open defects)
- **Frozen Fences Verified:** `src/clinic_atlas/clinical/`, `src/clinic_atlas/coupling/`, `src/clinic_atlas/gates/`, `web/.gitkeep`, `ADR-0001`, and `M0_receipt.md` untouched; Layer 0 amendments strictly limited to approved `ADR-0002` changes (`contracts/geo.py` Claremont vertex + `contracts/municipality.py` Synthea v4 header & blank/duplicate guards).
- **Shell Hygiene Scans (`grep -I --exclude-dir=__pycache__`):** `PASS` (0 hardcoded home paths, 0 local file URIs, 0 external runtime URLs in `contracts/`/`spatial/`/`web/`/`style.json`, 0 forbidden billing/RCM tokens).

## Local Valhalla Loopback Status (`127.0.0.1:18002`)

```json
{"version":"3.5.1","tileset_last_modified":1796576489,"available_actions":["status","centroid","expansion","transit_available","trace_attributes","trace_route","isochrone","optimized_route","sources_to_targets","height","route","locate"]}
```

## Curated `C1` Spatial & Basemap Summary

```text
prod_count=500 mini_count=15
min_raw_separation_m=407.44 min_snapped_separation_m=402.96 max_snap_offset_m=119.54
prod_facility_types={"ADULT DAY HEALTH CARE": 9, "PRIMARY CARE CLINIC": 474, "PSYCHOLOGY CLINIC": 10, "REHABILITATION CLINIC": 7}
mini_facility_types={"PRIMARY CARE CLINIC": 15}
mini_cities={"Long Beach": 5, "Los Angeles": 5, "Pasadena": 5}
pmtiles_bytes=80082058 (SI ceiling < 90000000)
```

## Verbatim CLI Receipts

### `uv sync --locked --offline`

```text
Resolved 24 packages in 6ms
Checked 23 packages in 0.84ms
```

### `uv run --offline ruff check src tests`

```text
All checks passed!
```

### `uv run --offline ruff format --check src tests`

```text
47 files already formatted
```

### `uv run --offline basedpyright`

```text
0 errors, 0 warnings, 0 notes
```

### `uv run --offline lint-imports`

```text

╔══╗─────────▶╔╗ ╔╗      ╔╗◀───┐
╚╣╠╝◀─────┐  ╔╝╚╗║║────▶╔╝╚╗   │
 ║║   ╔══╦══╦╩╗╔╝║║  ╔╦═╩╗╔╝╔═╦══╗
 ║║╔══╣╔╗║╔╗║╔╣║ ║║ ╔╬╣╔╗║║ ║│║╔═╝
╔╣╠╣║║║╚╝║╚╝║║║╚╗║╚═╝║║║║║╚╗║═╣║
╚══╩╩╩╣╔═╩══╩╝╚═╝╚═══╩╩╝╚╩═╩╩═╩╝
  └──▶║║                    ▲ 
      ╚╝────────────────────┘


---------
Contracts
---------

Analyzed 31 files, 82 dependencies.
-----------------------------------

Layer 0 contracts cannot import any higher layer KEPT
Layer 1 spatial may only depend on Layer 0 contracts KEPT
Layer 2 clinical may only depend on Layer 0 contracts KEPT
Layer 3 coupling cannot depend on Layer 5 gates KEPT

Contracts: 4 kept, 0 broken.
```

### `uv run --offline pytest -v --no-header`

```text
============================= test session starts ==============================
collecting ... collected 123 items

tests/test_ast_contracts_purity.py::test_layer0_contracts_import_only_stdlib_and_pydantic PASSED [  0%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from ..spatial import x\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from .. import gates\n] PASSED [  2%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import importlib\nimportlib.import_module("duckdb")\n] PASSED [  3%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[__import__("clinic_atlas.gates.g1")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[getattr(__builtins__, "__import__")("duckdb")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[exec("import duckdb")\n] PASSED [  5%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[eval("__import__('duckdb')")\n] PASSED [  6%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[compile("import duckdb", "<x>", "exec")\n] PASSED [  7%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import runpy\nrunpy.run_module("duckdb")\n] PASSED [  8%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pydoc\npydoc.locate("duckdb.connect")\n] PASSED [  8%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pkgutil\n] PASSED [  9%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import zipimport\n] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_mini_and_prod_registries_pass PASSED [ 11%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Downtown LA-34.0522--118.2437] PASSED [ 12%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Long Beach harbor-33.767--118.1892] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Pedro-33.7361--118.2923] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Point Vicente-33.7412--118.4107] PASSED [ 14%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palos Verdes Estates-33.7886--118.3965] PASSED [ 15%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Malibu-34.0259--118.7798] PASSED [ 16%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lancaster-34.6868--118.1542] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palmdale-34.5794--118.1165] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Santa Clarita-34.3917--118.5426] PASSED [ 18%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont-34.0967--117.7198] PASSED [ 19%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont HCAI 630012012-34.112223--117.699206] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Pomona-34.0551--117.75] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Diamond Bar-34.0286--117.8103] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Whittier-33.9792--118.0328] PASSED [ 22%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Cerritos-33.8583--118.0648] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Agoura Hills-34.1364--118.7745] PASSED [ 24%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Westlake Village LA side-34.1458--118.8056] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Venice/Marina del Rey-33.9803--118.4517] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lakewood-33.8536--118.1339] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Mirada-33.9172--118.012] PASSED [ 27%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Verne-34.1008--117.7678] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Dimas-34.1067--117.8067] PASSED [ 29%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Acton-34.47--118.1967] PASSED [ 30%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Gorman-34.7936--118.852] PASSED [ 30%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Hawaiian Gardens-33.8314--118.0728] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Lunada Bay-33.767--118.423] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Avalon (Santa Catalina Island)-33.3428--118.3282] PASSED [ 33%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Two Harbors (Santa Catalina Island)-33.4436--118.4979] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Clemente Island-32.9--118.5] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Offshore Pacific-33.9--118.7] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Diego (Out of LA County)-32.7157--117.1611] PASSED [ 36%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Anaheim (Orange County)-33.8366--117.9143] PASSED [ 37%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Thousand Oaks (Ventura County)-34.1706--118.8376] PASSED [ 38%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Ontario (San Bernardino County)-34.0633--117.6509] PASSED [ 39%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Montclair (San Bernardino County)-34.0775--117.6898] PASSED [ 39%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Upland (San Bernardino County)-34.0975--117.6484] PASSED [ 40%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino (San Bernardino County)-34.0122--117.6889] PASSED [ 41%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino Hills (San Bernardino County)-33.9898--117.7326] PASSED [ 42%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[La Habra (Orange County)-33.9319--117.9461] PASSED [ 43%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Los Alamitos (Orange County)-33.8031--118.0726] PASSED [ 43%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Seal Beach (Orange County)-33.7414--118.1048] PASSED [ 44%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Cypress (Orange County)-33.8169--118.0373] PASSED [ 45%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Buena Park (Orange County)-33.8675--117.9981] PASSED [ 46%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Brea (Orange County)-33.9167--117.9001] PASSED [ 47%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rancho Cucamonga (San Bernardino County)-34.1064--117.5931] PASSED [ 47%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley (Ventura County)-34.2694--118.7815] PASSED [ 48%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rosamond (Kern County)-34.8641--118.1634] PASSED [ 49%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Bell Canyon (Ventura County)-34.205--118.685] PASSED [ 50%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley East / Rocky Peak (Ventura County)-34.265--118.68] PASSED [ 51%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[East Simi Valley / Yosemite Ave (Ventura County)-34.27--118.695] PASSED [ 52%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[West La Palma (Orange County)-33.8492--118.0439] PASSED [ 52%]
tests/test_c1_clinic_registry.py::test_c1_rejects_excessive_or_forged_snap_offset PASSED [ 53%]
tests/test_c1_clinic_registry.py::test_c1_rejects_close_pair_unsorted_duplicate_and_extra_fields PASSED [ 54%]
tests/test_c2_simulation_manifest.py::test_c2_valid_manifest_passes PASSED [ 55%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[0] PASSED [ 56%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[2] PASSED [ 56%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[4] PASSED [ 57%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[True] PASSED [ 58%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[1] PASSED [ 59%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims] PASSED [ 60%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims_transactions] PASSED [ 60%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payers] PASSED [ 61%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payer_transitions] PASSED [ 62%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims.csv] PASSED [ 63%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_key_mismatch_unsorted_batches_and_bad_sha PASSED [ 64%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_drifted_determinism_pins_and_non_iso_dates PASSED [ 65%]
tests/test_c3_spatial_coupling.py::test_c3_valid_coupling_table_passes PASSED [ 65%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_drive_seconds_band_mismatch_and_non_positive PASSED [ 66%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_non_strict_bool_channel_islands_7dec_and_unsorted PASSED [ 67%]
tests/test_c4_clinic_summary_geojson.py::test_c4_valid_geojson_and_byte_ceiling_pass PASSED [ 68%]
tests/test_c4_clinic_summary_geojson.py::test_c4_rejects_coord_mismatch_unsorted_7dec_and_oversized_payload PASSED [ 69%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_valid_shards_and_byte_ceiling_pass PASSED [ 69%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_kpi_reconciliation_and_imaging_drift PASSED [ 70%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_loinc_isochrone_peer_and_byte_ceiling_violations PASSED [ 71%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_valid_flat_matrix_and_cross_registry_check_pass PASSED [ 72%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_shape_diagonal_zero_and_speed_outliers PASSED [ 73%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_haversine_violation_index_drift_and_oversized_payload PASSED [ 73%]
tests/test_c6b_clinic_route_shard.py::test_c6b_valid_route_shard_and_c5_coverage_pass PASSED [ 74%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[4] PASSED [ 75%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[6] PASSED [ 76%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[True] PASSED [ 77%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_malformed_catalina_self_and_c5_mismatch PASSED [ 78%]
tests/test_g1_hygiene_and_ts_guard.py::test_real_repo_g1_non_subprocess_checks_and_ts_deferred_status PASSED [ 78%]
tests/test_g1_hygiene_and_ts_guard.py::test_web_fence_unconditionally_enforces_pre_m4_freeze_and_m4_tsc_and_w3c_exact_match PASSED [ 79%]
tests/test_g1_hygiene_and_ts_guard.py::test_repo_hygiene_catches_broad_local_uris_home_paths_and_dotfiles PASSED [ 80%]
tests/test_g1_hygiene_and_ts_guard.py::test_g1_budget_fails_closed_and_missing_tool_returns_fail PASSED [ 81%]
tests/test_manifest_and_scratch.py::test_repo_manifest_is_locked_at_m1_and_pending_manifest_blocks_m1 PASSED [ 82%]
tests/test_manifest_and_scratch.py::test_manifest_passes_m1_when_all_assets_locked_and_rejects_bad_oci_digest PASSED [ 82%]
tests/test_manifest_and_scratch.py::test_resolve_scratch_dir_enforces_outside_repo_root PASSED [ 83%]
tests/test_manifest_and_scratch.py::test_manifest_rejects_drifted_pins_non_iso_dates_and_unsafe_relpaths PASSED [ 84%]
tests/test_municipality_normalization.py::test_repo_municipality_map_passes_against_official_synthea_and_m0_fixture PASSED [ 85%]
tests/test_municipality_normalization.py::test_municipality_map_rejects_avalon_and_unmatched_target PASSED [ 86%]
tests/test_spatial_basemap_and_verify.py::test_pmtiles_v3_header_budget_bbox_and_sha_validation PASSED [ 86%]
tests/test_spatial_basemap_and_verify.py::test_style_json_matches_committed_and_enforces_zero_urls_and_staged_assets PASSED [ 87%]
tests/test_spatial_basemap_and_verify.py::test_verify_locked_assets_and_double_run_determinism PASSED [ 88%]
tests/test_spatial_basemap_and_verify.py::test_committed_data_spatial_artifacts_pass_offline_validation PASSED [ 89%]
tests/test_spatial_curation_and_valhalla.py::test_hamilton_quotas_supply_capped_and_alphabetical_tie_break PASSED [ 90%]
tests/test_spatial_curation_and_valhalla.py::test_select_best_drivable_auto_edge_filters_non_auto_and_breaks_ties PASSED [ 91%]
tests/test_spatial_curation_and_valhalla.py::test_http_valhalla_client_request_response_and_close PASSED [ 91%]
tests/test_spatial_curation_and_valhalla.py::test_curation_rejects_bad_snap_spacing_and_reallocates_overflow PASSED [ 92%]
tests/test_spatial_curation_and_valhalla.py::test_full_500_prod_curation_order_invariance_and_5_5_5_mini_cohort PASSED [ 93%]
tests/test_spatial_curation_and_valhalla.py::test_tiered_curation_overrides_lexicographic_facid_and_prioritizes_mini_tier0 PASSED [ 94%]
tests/test_spatial_synthea_export.py::test_dual_synthea_export_and_adaptive_jar_header_parity PASSED [ 95%]
tests/test_spatial_synthea_export.py::test_synthea_export_rejects_unknown_or_billing_columns_and_coord_drift PASSED [ 95%]
tests/test_spatial_tiger_and_hcai.py::test_strip_channel_islands_and_shapely_hole_pip PASSED [ 96%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_filtering_exact_dedup_and_row_order_invariance PASSED [ 97%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_conflicting_duplicate_id_fails_closed PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_all_unmapped_municipalities PASSED [ 99%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_tiger_vs_layer0_boundary_discrepancies PASSED [100%]

============================= 123 passed in 2.52s ==============================
```

### `uv run --offline clinic-atlas-spatial lock-check`

```text
ClinicAtlas Spatial Lock-Check PASS (7 assets verified):
  - hcai_cdph_clinics_csv: b9f0d471428181584e446f78f8bf5158f46e9c823b762546358fbe37bf9c41de
  - orbstack_valhalla_image: sha256:77f4f2695b647892b493aa35af74edfba386fcf6a3cafd38b87f2f566639916c
  - protomaps_pmtiles_build: 6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69
  - socal_osm_pbf: 86a707c724048c0539df5c7614a678fcba7a3b92bbf20e46be3c3a819d61421b
  - synthea_ca_demographics_csv: de0d5261541df6df28c2b748a953928daef87add10d852ad987bf7721a0327ee
  - synthea_jar: ed43c20ad40ba5c3bc724503a5af032715fe3c491620b766148e7c2361e6ecc1
  - tiger_la_mainland_polygon: 66bef98b7d9054d7ee7dd5cb6c721ad4142e7da26afdc36a1d439edd9610c51f
```

### `uv run --offline clinic-atlas-spatial verify`

```text
ClinicAtlas Spatial Verify PASS:
  - Locked assets verified: 7
  - C1 counts: prod=500, mini=15
  - PMTiles v3: 80082058 bytes (< 90,000,000 SI)
  - 2x SHA-256 verified [c1_mini]: 688fe03d495f85786a44a82acda21c68116bdb72a0848641d372825b92b6ea08
  - 2x SHA-256 verified [c1_prod]: 880b88436bd0a938bcbbc78d32c5ec2e5de1c570998f448ffa52814c765c576c
  - 2x SHA-256 verified [style_json]: 8bb21519ab2a3ea793d42fc260f7db76e0fac2d406a004dff2566f22881dbe1d
  - 2x SHA-256 verified [synthea_mini_primary_care]: 5f37b9d1a865665b1b3c67f0232adb9c285c1eaa52b2b21dcbbf66369fe992a8
  - 2x SHA-256 verified [synthea_mini_urgent_care]: 5e45998dc91e991d25f1850f32acc0dec94223f65347157f06a36cad3d961335
  - 2x SHA-256 verified [synthea_prod_primary_care]: ff65d8222ba0d703f899eeb7a1a06c3560f1f6abaab71bba55123ed636505051
  - 2x SHA-256 verified [synthea_prod_urgent_care]: 3fd5f087736377b2eb0222d4f67869eee48730f5ed0ff54c8cac02ff30f404da
  - 2x SHA-256 verified [tiger_geojson]: 66bef98b7d9054d7ee7dd5cb6c721ad4142e7da26afdc36a1d439edd9610c51f
```

### `uv run --offline clinic-atlas-g1 --milestone M1`

```text
ClinicAtlas Gate G1 (milestone=M1)
------------------------------------------------------------------------
[PASS             ] ruff_check                   ok (0.04s)
[PASS             ] ruff_format                  ok (0.02s)
[PASS             ] basedpyright                 ok (2.17s)
[PASS             ] lint_imports                 ok (0.13s)
[PASS             ] pytest                       ok (2.68s)
[PASS             ] input_lock_manifest          validated 7 assets at milestone=M1 (cutoff=2026-01-01, seed=20260500)
[PASS             ] municipality_normalization   110 aliases -> 72 verified LA cities via locked_synthea_csv (Catalina/Avalon excluded)
[DEFERRED_UNTIL_M4] web_fence_and_ts_guard       DEFERRED_UNTIL_M4: web/ frozen to web/.gitkeep prior to M4; zero-.py and zero-external-URL fences passed
[PASS             ] repo_hygiene_scan            0 local file:// URIs, 0 hardcoded user home paths, 0 external runtime URLs
[PASS             ] g1_runtime_budget            6.25s <= 15.0s budget
------------------------------------------------------------------------
Overall: PASS in 6.25s (within 15s budget)
```
