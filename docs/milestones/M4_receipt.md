# Milestone M4 Verification Receipt (`wt/m4-web-ui`)

| Field | Value |
|---|---|
| **Milestone** | `M4` (MapLibre GL JS Map, Clinic Mini Dashboard & Full Gate `G3`) |
| **Branch** | `wt/m4-web-ui` |
| **Base Commit (`main`)** | `8571991` |
| **Generated (UTC)** | `2026-12-07T00:18:34Z` |
| **Node / npm / tsc** | `v26.13.1` / `npm 11.20.0` / `Version 7.0.2` |
| **Cold-Start Audit** | `GO` (`0 CRITICAL`, `0 HIGH`; `MEDIUM-01`, `LOW-01`, `LOW-03`, `LOW-04` closed pre-Red-Gate) |
| **Frozen Fences** | `0` unauthorized edits (`contracts/`, `spatial/`, `clinical/`, `gates/g2.py`, `data/`, `ADR-0001`–`ADR-0004`, `M0`–`M3` receipts untouched; `coupling/config.py` limited to approved `LOW-01`) |
| **Shell Hygiene Scans** | `PASS` (`0` `file://` URIs, `0` user home paths, `0` external URLs in Layer 4 `web/` source) |

## 1. Offline Python Environment Sync

Command: `uv sync --locked --offline`

```text
Resolved 27 packages in 5ms
Checked 26 packages in 0.90ms
```

## 2. Layer 4 TypeScript Strict Check

Command: `npm --prefix web run typecheck`

```text

> clinic-atlas-web@0.1.0 typecheck
> tsc --noEmit -p tsconfig.json
```

## 3. Layer 4 Offline Static Bundle Build

Command: `npm --prefix web run build`

```text

> clinic-atlas-web@0.1.0 build
> node scripts/build.mjs


  dist/assets/app.js    1.1mb ⚠️
  dist/assets/app.css  79.0kb

⚡ Done in 80ms

  dist/assets/maplibre-gl-worker.js  511.4kb

⚡ Done in 43ms
Built web/dist/ offline bundle (app.js, app.css, maplibre-gl-worker.js, index.html).
```

## 4. Off-Repo Mini Web Bundle Assembly

Command: `npm --prefix web run assemble -- --cohort mini`

```text

> clinic-atlas-web@0.1.0 assemble
> node scripts/assemble.mjs --cohort mini

Assembled ClinicAtlas static bundle (cohort=mini): files=555, total_bytes=92544600 -> $CLINIC_ATLAS_SCRATCH_DIR/web_bundle/mini
```

## 5. Ruff Lint

Command: `uv run --offline ruff check src tests`

```text
All checks passed!
```

## 6. Ruff Format Check

Command: `uv run --offline ruff format --check src tests`

```text
72 files already formatted
```

## 7. BasedPyright Strict Type Check

Command: `uv run --offline basedpyright`

```text
0 errors, 0 warnings, 0 notes
```

## 8. Layer 0-5 Import-Linter Fences

Command: `uv run --offline lint-imports`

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

Analyzed 46 files, 167 dependencies.
------------------------------------

Layer 0 contracts cannot import any higher layer KEPT
Layer 1 spatial may only depend on Layer 0 contracts KEPT
Layer 2 clinical may only depend on Layer 0 contracts KEPT
Layer 3 coupling cannot depend on Layer 5 gates KEPT

Contracts: 4 kept, 0 broken.
```

## 9. Full Offline Pytest Suite

Command: `uv run --offline pytest -v --no-header`

```text
============================= test session starts ==============================
collecting ... collected 167 items

tests/test_ast_contracts_purity.py::test_layer0_contracts_import_only_stdlib_and_pydantic PASSED [  0%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from ..spatial import x\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from .. import gates\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import importlib\nimportlib.import_module("duckdb")\n] PASSED [  2%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[__import__("clinic_atlas.gates.g1")\n] PASSED [  2%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[getattr(__builtins__, "__import__")("duckdb")\n] PASSED [  3%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[exec("import duckdb")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[eval("__import__('duckdb')")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[compile("import duckdb", "<x>", "exec")\n] PASSED [  5%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import runpy\nrunpy.run_module("duckdb")\n] PASSED [  5%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pydoc\npydoc.locate("duckdb.connect")\n] PASSED [  6%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pkgutil\n] PASSED [  7%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import zipimport\n] PASSED [  7%]
tests/test_c1_clinic_registry.py::test_c1_mini_and_prod_registries_pass PASSED [  8%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Downtown LA-34.0522--118.2437] PASSED [  8%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Long Beach harbor-33.767--118.1892] PASSED [  9%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Pedro-33.7361--118.2923] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Point Vicente-33.7412--118.4107] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palos Verdes Estates-33.7886--118.3965] PASSED [ 11%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Malibu-34.0259--118.7798] PASSED [ 11%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lancaster-34.6868--118.1542] PASSED [ 12%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palmdale-34.5794--118.1165] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Santa Clarita-34.3917--118.5426] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont-34.0967--117.7198] PASSED [ 14%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont HCAI 630012012-34.112223--117.699206] PASSED [ 14%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Pomona-34.0551--117.75] PASSED [ 15%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Diamond Bar-34.0286--117.8103] PASSED [ 16%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Whittier-33.9792--118.0328] PASSED [ 16%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Cerritos-33.8583--118.0648] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Agoura Hills-34.1364--118.7745] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Westlake Village LA side-34.1458--118.8056] PASSED [ 18%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Venice/Marina del Rey-33.9803--118.4517] PASSED [ 19%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lakewood-33.8536--118.1339] PASSED [ 19%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Mirada-33.9172--118.012] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Verne-34.1008--117.7678] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Dimas-34.1067--117.8067] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Acton-34.47--118.1967] PASSED [ 22%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Gorman-34.7936--118.852] PASSED [ 22%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Hawaiian Gardens-33.8314--118.0728] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Lunada Bay-33.767--118.423] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Avalon (Santa Catalina Island)-33.3428--118.3282] PASSED [ 24%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Two Harbors (Santa Catalina Island)-33.4436--118.4979] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Clemente Island-32.9--118.5] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Offshore Pacific-33.9--118.7] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Diego (Out of LA County)-32.7157--117.1611] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Anaheim (Orange County)-33.8366--117.9143] PASSED [ 27%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Thousand Oaks (Ventura County)-34.1706--118.8376] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Ontario (San Bernardino County)-34.0633--117.6509] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Montclair (San Bernardino County)-34.0775--117.6898] PASSED [ 29%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Upland (San Bernardino County)-34.0975--117.6484] PASSED [ 29%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino (San Bernardino County)-34.0122--117.6889] PASSED [ 30%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino Hills (San Bernardino County)-33.9898--117.7326] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[La Habra (Orange County)-33.9319--117.9461] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Los Alamitos (Orange County)-33.8031--118.0726] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Seal Beach (Orange County)-33.7414--118.1048] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Cypress (Orange County)-33.8169--118.0373] PASSED [ 33%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Buena Park (Orange County)-33.8675--117.9981] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Brea (Orange County)-33.9167--117.9001] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rancho Cucamonga (San Bernardino County)-34.1064--117.5931] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley (Ventura County)-34.2694--118.7815] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rosamond (Kern County)-34.8641--118.1634] PASSED [ 36%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Bell Canyon (Ventura County)-34.205--118.685] PASSED [ 37%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley East / Rocky Peak (Ventura County)-34.265--118.68] PASSED [ 37%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[East Simi Valley / Yosemite Ave (Ventura County)-34.27--118.695] PASSED [ 38%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[West La Palma (Orange County)-33.8492--118.0439] PASSED [ 38%]
tests/test_c1_clinic_registry.py::test_c1_rejects_excessive_or_forged_snap_offset PASSED [ 39%]
tests/test_c1_clinic_registry.py::test_c1_rejects_close_pair_unsorted_duplicate_and_extra_fields PASSED [ 40%]
tests/test_c2_simulation_manifest.py::test_c2_valid_manifest_passes PASSED [ 40%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[0] PASSED [ 41%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[2] PASSED [ 41%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[4] PASSED [ 42%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[True] PASSED [ 43%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[1] PASSED [ 43%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims] PASSED [ 44%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims_transactions] PASSED [ 44%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payers] PASSED [ 45%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payer_transitions] PASSED [ 46%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims.csv] PASSED [ 46%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_key_mismatch_unsorted_batches_and_bad_sha PASSED [ 47%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_drifted_determinism_pins_and_non_iso_dates PASSED [ 47%]
tests/test_c3_spatial_coupling.py::test_c3_valid_coupling_table_passes PASSED [ 48%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_drive_seconds_band_mismatch_and_non_positive PASSED [ 49%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_non_strict_bool_channel_islands_7dec_and_unsorted PASSED [ 49%]
tests/test_c3_spatial_coupling.py::test_c3_raw_home_allows_socal_border_jitter_while_snapped_home_stays_strict_la PASSED [ 50%]
tests/test_c4_clinic_summary_geojson.py::test_c4_valid_geojson_and_byte_ceiling_pass PASSED [ 50%]
tests/test_c4_clinic_summary_geojson.py::test_c4_rejects_coord_mismatch_unsorted_7dec_and_oversized_payload PASSED [ 51%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_valid_shards_and_byte_ceiling_pass PASSED [ 52%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_kpi_reconciliation_and_imaging_drift PASSED [ 52%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_loinc_isochrone_peer_and_byte_ceiling_violations PASSED [ 53%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_valid_flat_matrix_and_cross_registry_check_pass PASSED [ 53%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_shape_diagonal_zero_and_speed_outliers PASSED [ 54%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_haversine_violation_index_drift_and_oversized_payload PASSED [ 55%]
tests/test_c6b_clinic_route_shard.py::test_c6b_valid_route_shard_and_c5_coverage_pass PASSED [ 55%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[4] PASSED [ 56%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[6] PASSED [ 56%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[True] PASSED [ 57%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_malformed_catalina_self_and_c5_mismatch PASSED [ 58%]
tests/test_clinical_cli_and_verify.py::test_verify_clinical_determinism_mocked_double_run_and_tamper PASSED [ 58%]
tests/test_clinical_cli_and_verify.py::test_clinical_cli_dispatch_and_exit_codes PASSED [ 59%]
tests/test_clinical_cli_and_verify.py::test_committed_data_clinical_mini_artifacts_pass_offline_validation PASSED [ 59%]
tests/test_clinical_cli_and_verify.py::test_verify_committed_mini_fail_closed_missing_and_byte_tamper PASSED [ 60%]
tests/test_clinical_config_and_synthea.py::test_parse_java_major_version_and_discovery_precedence PASSED [ 61%]
tests/test_clinical_config_and_synthea.py::test_city_batch_planning_seed_derivation_and_uuidv3 PASSED [ 61%]
tests/test_clinical_config_and_synthea.py::test_render_synthea_properties_and_thread_pool_guard PASSED [ 62%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[claims.csv] PASSED [ 62%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[claims_transactions.csv] PASSED [ 63%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[payers.csv] PASSED [ 64%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[payer_transitions.csv] PASSED [ 64%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[patient_expenses.csv] PASSED [ 65%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[unexpected_extra.csv] PASSED [ 65%]
tests/test_clinical_config_and_synthea.py::test_locked_synthea_metadata_and_scratch_boundary PASSED [ 66%]
tests/test_clinical_config_and_synthea.py::test_subprocess_synthea_runner_pins_reference_and_end_dates PASSED [ 67%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[name-WRONG CLINIC NAME-name mismatch] PASSED [ 67%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[city-Santa Monica-city mismatch] PASSED [ 68%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[state-NV-state mismatch] PASSED [ 68%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[zip-99999-zip mismatch] PASSED [ 69%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[lat-34.500000-coordinate mismatch] PASSED [ 70%]
tests/test_clinical_rollups_and_reconciliation.py::test_event_timestamp_24m_window_anti_fanout_birthdays_and_conservation PASSED [ 70%]
tests/test_clinical_rollups_and_reconciliation.py::test_reconciliation_fails_on_empty_mini_clinic_panel PASSED [ 71%]
tests/test_clinical_staging_and_c2.py::test_staging_strips_billing_dedups_orgs_and_is_batch_order_invariant PASSED [ 71%]
tests/test_clinical_staging_and_c2.py::test_staging_rejects_uuid_collisions_org_conflicts_fk_and_outpatient_leakage PASSED [ 72%]
tests/test_clinical_staging_and_c2.py::test_staging_strips_wall_clock_gbd_observations_only_when_null_enc_and_category PASSED [ 73%]
tests/test_clinical_staging_and_c2.py::test_staging_rejects_missing_mini_c1_organization PASSED [ 73%]
tests/test_coupling_committed_mini.py::test_committed_m3_mini_manifest_and_reconciliation_zero_delta PASSED [ 74%]
tests/test_coupling_stage3a.py::test_zip_normalization_and_jar_catalog_filtering PASSED [ 74%]
tests/test_coupling_stage3a.py::test_residential_locate_edge_tiering_and_filtering PASSED [ 75%]
tests/test_coupling_stage3a.py::test_stage3a_zip_fallback_zero_clamp_tie_band_and_anti_starvation PASSED [ 76%]
tests/test_coupling_stage3a.py::test_stage3a_rejects_deceased_staged_patient PASSED [ 76%]
tests/test_coupling_stage3a.py::test_stage3a_promotes_unreachable_primary_snap_to_zip_fallback PASSED [ 77%]
tests/test_coupling_stage3b.py::test_c6a_matrix_validation_and_bad_ratio_rejection PASSED [ 77%]
tests/test_coupling_stage3b.py::test_c6b_border_reroute_simplification_and_failure_cap PASSED [ 78%]
tests/test_coupling_stage3b.py::test_isochrone_clipping_per_band_quantization_and_reloaded_pip PASSED [ 79%]
tests/test_coupling_stage3c_and_cli.py::test_stage3c_read_only_m2_zero_delta_and_manifest_ceilings PASSED [ 79%]
tests/test_coupling_stage3c_and_cli.py::test_coupling_verify_determinism_and_cli_fail_paths PASSED [ 80%]
tests/test_coupling_stage3c_and_cli.py::test_coupling_verify_detects_run2_divergence PASSED [ 80%]
tests/test_g1_hygiene_and_ts_guard.py::test_real_repo_g1_non_subprocess_checks_and_ts_m4_pass PASSED [ 81%]
tests/test_g1_hygiene_and_ts_guard.py::test_web_fence_unconditionally_enforces_pre_m4_freeze_and_m4_tsc_and_w3c_exact_match PASSED [ 82%]
tests/test_g1_hygiene_and_ts_guard.py::test_repo_hygiene_catches_broad_local_uris_home_paths_and_dotfiles PASSED [ 82%]
tests/test_g1_hygiene_and_ts_guard.py::test_g1_budget_fails_closed_and_missing_tool_returns_fail PASSED [ 83%]
tests/test_g1_hygiene_and_ts_guard.py::test_web_package_lock_structural_hygiene_and_dist_exclusion PASSED [ 83%]
tests/test_g2_gate.py::test_g2_full_pass_and_failure_modes PASSED        [ 84%]
tests/test_g2_gate.py::test_g2_hygiene_and_4dec_coord_helpers PASSED     [ 85%]
tests/test_g3_gate.py::test_range_server_206_subpath_redirect_and_csp PASSED [ 85%]
tests/test_g3_gate.py::test_audit_static_bundle_enforces_ceilings_hygiene_and_budget PASSED [ 86%]
tests/test_manifest_and_scratch.py::test_repo_manifest_is_locked_at_m1_and_pending_manifest_blocks_m1 PASSED [ 86%]
tests/test_manifest_and_scratch.py::test_manifest_passes_m1_when_all_assets_locked_and_rejects_bad_oci_digest PASSED [ 87%]
tests/test_manifest_and_scratch.py::test_resolve_scratch_dir_enforces_outside_repo_root PASSED [ 88%]
tests/test_manifest_and_scratch.py::test_manifest_rejects_drifted_pins_non_iso_dates_and_unsafe_relpaths PASSED [ 88%]
tests/test_municipality_normalization.py::test_repo_municipality_map_passes_against_official_synthea_and_m0_fixture PASSED [ 89%]
tests/test_municipality_normalization.py::test_municipality_map_rejects_avalon_and_unmatched_target PASSED [ 89%]
tests/test_spatial_basemap_and_verify.py::test_pmtiles_v3_header_budget_bbox_and_sha_validation PASSED [ 90%]
tests/test_spatial_basemap_and_verify.py::test_style_json_matches_committed_and_enforces_zero_urls_and_staged_assets PASSED [ 91%]
tests/test_spatial_basemap_and_verify.py::test_verify_locked_assets_and_double_run_determinism PASSED [ 91%]
tests/test_spatial_basemap_and_verify.py::test_committed_data_spatial_artifacts_pass_offline_validation PASSED [ 92%]
tests/test_spatial_curation_and_valhalla.py::test_hamilton_quotas_supply_capped_and_alphabetical_tie_break PASSED [ 92%]
tests/test_spatial_curation_and_valhalla.py::test_select_best_drivable_auto_edge_filters_non_auto_and_breaks_ties PASSED [ 93%]
tests/test_spatial_curation_and_valhalla.py::test_http_valhalla_client_request_response_and_close PASSED [ 94%]
tests/test_spatial_curation_and_valhalla.py::test_curation_rejects_bad_snap_spacing_and_reallocates_overflow PASSED [ 94%]
tests/test_spatial_curation_and_valhalla.py::test_full_500_prod_curation_order_invariance_and_5_5_5_mini_cohort PASSED [ 95%]
tests/test_spatial_curation_and_valhalla.py::test_tiered_curation_overrides_lexicographic_facid_and_prioritizes_mini_tier0 PASSED [ 95%]
tests/test_spatial_synthea_export.py::test_dual_synthea_export_and_adaptive_jar_header_parity PASSED [ 96%]
tests/test_spatial_synthea_export.py::test_synthea_export_rejects_unknown_or_billing_columns_and_coord_drift PASSED [ 97%]
tests/test_spatial_tiger_and_hcai.py::test_strip_channel_islands_and_shapely_hole_pip PASSED [ 97%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_filtering_exact_dedup_and_row_order_invariance PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_conflicting_duplicate_id_fails_closed PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_all_unmapped_municipalities PASSED [ 99%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_tiger_vs_layer0_boundary_discrepancies PASSED [100%]

============================= 167 passed in 9.27s ==============================
```

## 10. Authoritative Gate G1 (Milestone M4)

Command: `uv run --offline clinic-atlas-g1 --milestone M4`

```text
ClinicAtlas Gate G1 (milestone=M4)
------------------------------------------------------------------------
[PASS             ] ruff_check                   ok (0.01s)
[PASS             ] ruff_format                  ok (0.02s)
[PASS             ] basedpyright                 ok (3.22s)
[PASS             ] lint_imports                 ok (0.09s)
[PASS             ] pytest                       ok (9.27s)
[PASS             ] input_lock_manifest          validated 7 assets at milestone=M4 (cutoff=2026-01-01, seed=20260500)
[PASS             ] municipality_normalization   110 aliases -> 72 verified LA cities via locked_synthea_csv (Catalina/Avalon excluded)
[PASS             ] web_fence_and_ts_guard       ok (0.25s)
[PASS             ] repo_hygiene_scan            0 local file:// URIs, 0 hardcoded user home paths, 0 external runtime URLs
[PASS             ] g1_runtime_budget            14.29s <= 15.0s budget
------------------------------------------------------------------------
Overall: PASS in 14.29s (within 15s budget)
```

## 11. Authoritative Gate G3 (Mini Cohort, Root & /ClinicAtlas/)

Command: `uv run --offline clinic-atlas-g3 --cohort mini`

```text
ClinicAtlas Gate G3 (cohort=mini)
----------------------------------------------------------------------------
[PASS] bundle_audit_and_si_ceilings               pmtiles=80082058B, C4=5879B, maxC5=39104B, C6a=2123B, maxC6b=24986B, total=92544600B
[PASS] root_and_subpath_boot_206                  / [206_pmtiles=10, c4=200, glyphs=True, sprites=True, 0_lazy_leaks]; /ClinicAtlas/ [206_pmtiles=10, c4=200, glyphs=True, sprites=True, 0_lazy_leaks]
[PASS] s0_metrics_filter_and_search               5 metrics + legend + S0 hover tooltip + PASADENA 5/15 + search/reset
[PASS] s1_golden_clinics_cache_and_reconciliation 2 golden clinics (630001181, 630011773), 5 sections + 3 SVGs, catchment /1050, 0-imaging state & cache hit OK
[PASS] s2_polyline_and_matrix_only_fallback       C6b polyline (3.3 mi · 7.3 min) + zero-mutation matrix_only fallback verified
[PASS] adversarial_state_bleed_teardown           A->X(S2)->B(S1)->Escape(S0) + rapid race guard: 0 bleed, metric & city preserved
[PASS] g3_runtime_budget                          4.29s <= 45.0s budget
----------------------------------------------------------------------------
Overall: PASS in 4.29s (budget 45.0s)
```

## 12. Assembled Static Bundle SHA-256 Digest Summary

Command: `off-repo $CLINIC_ATLAS_SCRATCH_DIR/web_bundle/mini`

```text
bundle_files=555
bundle_total_bytes=92544600
bundle_tree_sha256=53ee1c0baae9fedfc2a5038d06a6ca8c22e77c1197fc957682b5bec770c89202
  index.html: bytes=4117 sha256=dd99a30172d3a081558904512afcbdc583c70057624c0f8a635b682bd7a40d24
  assets/app.js: bytes=1139991 sha256=8bd6e788563bc98192ebfcde03c62c86d5dad26d3048af5db6e5dc43e39176a4
  assets/app.css: bytes=80853 sha256=43e60e0cd516d60f5d442e2bde43e425779bea2eba4a5618788ab485e69bb43d
  assets/maplibre-gl-worker.js: bytes=523680 sha256=c86c0dc4167754e90b4499ddea767669d46f098005e52f55d799f7a0ad0766e4
  basemap/style.json: bytes=4115 sha256=8bb21519ab2a3ea793d42fc260f7db76e0fac2d406a004dff2566f22881dbe1d
  basemap/la_mainland.pmtiles: bytes=80082058 sha256=6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69
  data/c4_clinic_summary.geojson: bytes=5879 sha256=c1d0697cee44eb3101c9884370bd1fdbb40dd60fc951e0c8f656a0f02f1cb342
  data/c6a_peer_matrix.json: bytes=2123 sha256=aa992418372df8be7802708d91919c4b673d0395820d934fd320bcfbc2122bc7
  data/build_manifest.json: bytes=6008 sha256=74989f8081ed075e943fffc620c0d38bf0ed662a1ce9ff70305615332acb56e3
```
