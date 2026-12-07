# Milestone M5 Verification Receipt — ClinicAtlas

| Field | Value |
| :--- | :--- |
| **Milestone** | M5 (Full 500-Clinic Mainland LA Production Synthesis, Gate `G4` & Static Release) |
| **Worktree Branch / Base Commit** | `wt/m5-release` (parent `main` `4834ddb`) |
| **Verification Authority** | Native macOS Terminal Red-Gate (`bash -euo pipefail`) |
| **Generated (UTC)** | `2026-12-07T05:45:17Z` |
| **Toolchain** | `Python 3.12.16` / `uv 0.13.10 (Homebrew 2026-11-24 aarch64-apple-darwin)` / `node v26.13.1` / `npm 11.20.0` |
| **Frozen Determinism Constants** | `reference_cutoff_date = 2026-01-01`, `run_seed_master = 20260500`, `thread_pool_size = 1` |
| **Cold-Start Adversarial Audit** | `GO` (distinct-model `Gemini 4 Carbon — High Thinking` cold-start re-audit; 4/4 prior findings `CLOSED`, `0` open defects) |
| **Frozen Fences Verified** | `UNTOUCHED_FENCES_OK` (`contracts/` frozen except 2-line `MilestoneId.M5` in `manifest.py`; `spatial/`, `web/src/`, `data/`, `uv.lock`, `ADR-0001`–`ADR-0005`, `M0`–`M4` receipts untouched) |

## 1. Offline Static, Type, Import-Fence & Unit Verification

### `uv sync --locked --offline`
```text
Resolved 27 packages in 4ms
Checked 26 packages in 0.70ms
```

### `npm --prefix web run typecheck`
```text

> clinic-atlas-web@0.1.0 typecheck
> tsc --noEmit -p tsconfig.json

```

### `uv run --offline ruff check src tests`
```text
All checks passed!
```

### `uv run --offline ruff format --check src tests`
```text
73 files already formatted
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

Analyzed 46 files, 176 dependencies.
------------------------------------

Layer 0 contracts cannot import any higher layer KEPT
Layer 1 spatial may only depend on Layer 0 contracts KEPT
Layer 2 clinical may only depend on Layer 0 contracts KEPT
Layer 3 coupling cannot depend on Layer 5 gates KEPT

Contracts: 4 kept, 0 broken.
```

### `uv run --offline pytest -v --no-header`
```text
============================= test session starts ==============================
collecting ... collected 180 items

tests/test_ast_contracts_purity.py::test_layer0_contracts_import_only_stdlib_and_pydantic PASSED [  0%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from ..spatial import x\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from .. import gates\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import importlib\nimportlib.import_module("duckdb")\n] PASSED [  2%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[__import__("clinic_atlas.gates.g1")\n] PASSED [  2%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[getattr(__builtins__, "__import__")("duckdb")\n] PASSED [  3%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[exec("import duckdb")\n] PASSED [  3%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[eval("__import__('duckdb')")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[compile("import duckdb", "<x>", "exec")\n] PASSED [  5%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import runpy\nrunpy.run_module("duckdb")\n] PASSED [  5%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pydoc\npydoc.locate("duckdb.connect")\n] PASSED [  6%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pkgutil\n] PASSED [  6%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import zipimport\n] PASSED [  7%]
tests/test_c1_clinic_registry.py::test_c1_mini_and_prod_registries_pass PASSED [  7%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Downtown LA-34.0522--118.2437] PASSED [  8%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Long Beach harbor-33.767--118.1892] PASSED [  8%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Pedro-33.7361--118.2923] PASSED [  9%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Point Vicente-33.7412--118.4107] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palos Verdes Estates-33.7886--118.3965] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Malibu-34.0259--118.7798] PASSED [ 11%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lancaster-34.6868--118.1542] PASSED [ 11%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palmdale-34.5794--118.1165] PASSED [ 12%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Santa Clarita-34.3917--118.5426] PASSED [ 12%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont-34.0967--117.7198] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont HCAI 630012012-34.112223--117.699206] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Pomona-34.0551--117.75] PASSED [ 14%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Diamond Bar-34.0286--117.8103] PASSED [ 15%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Whittier-33.9792--118.0328] PASSED [ 15%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Cerritos-33.8583--118.0648] PASSED [ 16%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Agoura Hills-34.1364--118.7745] PASSED [ 16%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Westlake Village LA side-34.1458--118.8056] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Venice/Marina del Rey-33.9803--118.4517] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lakewood-33.8536--118.1339] PASSED [ 18%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Mirada-33.9172--118.012] PASSED [ 18%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Verne-34.1008--117.7678] PASSED [ 19%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Dimas-34.1067--117.8067] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Acton-34.47--118.1967] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Gorman-34.7936--118.852] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Hawaiian Gardens-33.8314--118.0728] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Lunada Bay-33.767--118.423] PASSED [ 22%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Avalon (Santa Catalina Island)-33.3428--118.3282] PASSED [ 22%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Two Harbors (Santa Catalina Island)-33.4436--118.4979] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Clemente Island-32.9--118.5] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Offshore Pacific-33.9--118.7] PASSED [ 24%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Diego (Out of LA County)-32.7157--117.1611] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Anaheim (Orange County)-33.8366--117.9143] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Thousand Oaks (Ventura County)-34.1706--118.8376] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Ontario (San Bernardino County)-34.0633--117.6509] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Montclair (San Bernardino County)-34.0775--117.6898] PASSED [ 27%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Upland (San Bernardino County)-34.0975--117.6484] PASSED [ 27%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino (San Bernardino County)-34.0122--117.6889] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino Hills (San Bernardino County)-33.9898--117.7326] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[La Habra (Orange County)-33.9319--117.9461] PASSED [ 29%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Los Alamitos (Orange County)-33.8031--118.0726] PASSED [ 30%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Seal Beach (Orange County)-33.7414--118.1048] PASSED [ 30%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Cypress (Orange County)-33.8169--118.0373] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Buena Park (Orange County)-33.8675--117.9981] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Brea (Orange County)-33.9167--117.9001] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rancho Cucamonga (San Bernardino County)-34.1064--117.5931] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley (Ventura County)-34.2694--118.7815] PASSED [ 33%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rosamond (Kern County)-34.8641--118.1634] PASSED [ 33%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Bell Canyon (Ventura County)-34.205--118.685] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley East / Rocky Peak (Ventura County)-34.265--118.68] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[East Simi Valley / Yosemite Ave (Ventura County)-34.27--118.695] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[West La Palma (Orange County)-33.8492--118.0439] PASSED [ 36%]
tests/test_c1_clinic_registry.py::test_c1_rejects_excessive_or_forged_snap_offset PASSED [ 36%]
tests/test_c1_clinic_registry.py::test_c1_rejects_close_pair_unsorted_duplicate_and_extra_fields PASSED [ 37%]
tests/test_c2_simulation_manifest.py::test_c2_valid_manifest_passes PASSED [ 37%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[0] PASSED [ 38%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[2] PASSED [ 38%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[4] PASSED [ 39%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[True] PASSED [ 40%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[1] PASSED [ 40%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims] PASSED [ 41%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims_transactions] PASSED [ 41%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payers] PASSED [ 42%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payer_transitions] PASSED [ 42%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims.csv] PASSED [ 43%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_key_mismatch_unsorted_batches_and_bad_sha PASSED [ 43%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_drifted_determinism_pins_and_non_iso_dates PASSED [ 44%]
tests/test_c3_spatial_coupling.py::test_c3_valid_coupling_table_passes PASSED [ 45%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_drive_seconds_band_mismatch_and_non_positive PASSED [ 45%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_non_strict_bool_channel_islands_7dec_and_unsorted PASSED [ 46%]
tests/test_c3_spatial_coupling.py::test_c3_raw_home_allows_socal_border_jitter_while_snapped_home_stays_strict_la PASSED [ 46%]
tests/test_c4_clinic_summary_geojson.py::test_c4_valid_geojson_and_byte_ceiling_pass PASSED [ 47%]
tests/test_c4_clinic_summary_geojson.py::test_c4_rejects_coord_mismatch_unsorted_7dec_and_oversized_payload PASSED [ 47%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_valid_shards_and_byte_ceiling_pass PASSED [ 48%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_kpi_reconciliation_and_imaging_drift PASSED [ 48%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_loinc_isochrone_peer_and_byte_ceiling_violations PASSED [ 49%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_valid_flat_matrix_and_cross_registry_check_pass PASSED [ 50%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_shape_diagonal_zero_and_speed_outliers PASSED [ 50%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_haversine_violation_index_drift_and_oversized_payload PASSED [ 51%]
tests/test_c6b_clinic_route_shard.py::test_c6b_valid_route_shard_and_c5_coverage_pass PASSED [ 51%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[4] PASSED [ 52%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[6] PASSED [ 52%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[True] PASSED [ 53%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_malformed_catalina_self_and_c5_mismatch PASSED [ 53%]
tests/test_clinical_cli_and_verify.py::test_verify_clinical_determinism_mocked_double_run_and_tamper PASSED [ 54%]
tests/test_clinical_cli_and_verify.py::test_clinical_cli_dispatch_and_exit_codes PASSED [ 55%]
tests/test_clinical_cli_and_verify.py::test_committed_data_clinical_mini_artifacts_pass_offline_validation PASSED [ 55%]
tests/test_clinical_cli_and_verify.py::test_verify_committed_mini_fail_closed_missing_and_byte_tamper PASSED [ 56%]
tests/test_clinical_config_and_synthea.py::test_parse_java_major_version_and_discovery_precedence PASSED [ 56%]
tests/test_clinical_config_and_synthea.py::test_city_batch_planning_seed_derivation_and_uuidv3 PASSED [ 57%]
tests/test_clinical_config_and_synthea.py::test_render_synthea_properties_and_thread_pool_guard PASSED [ 57%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[claims.csv] PASSED [ 58%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[claims_transactions.csv] PASSED [ 58%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[payers.csv] PASSED [ 59%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[payer_transitions.csv] PASSED [ 60%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[patient_expenses.csv] PASSED [ 60%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[unexpected_extra.csv] PASSED [ 61%]
tests/test_clinical_config_and_synthea.py::test_locked_synthea_metadata_and_scratch_boundary PASSED [ 61%]
tests/test_clinical_config_and_synthea.py::test_subprocess_synthea_runner_pins_reference_and_end_dates PASSED [ 62%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[name-WRONG CLINIC NAME-name mismatch] PASSED [ 62%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[city-Santa Monica-city mismatch] PASSED [ 63%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[state-NV-state mismatch] PASSED [ 63%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[zip-99999-zip mismatch] PASSED [ 64%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[lat-34.500000-coordinate mismatch] PASSED [ 65%]
tests/test_clinical_config_and_synthea.py::test_multi_city_parallel_lpt_parity_cancellation_and_streaming_hash PASSED [ 65%]
tests/test_clinical_rollups_and_reconciliation.py::test_event_timestamp_24m_window_anti_fanout_birthdays_and_conservation PASSED [ 66%]
tests/test_clinical_rollups_and_reconciliation.py::test_reconciliation_fails_on_empty_mini_clinic_panel PASSED [ 66%]
tests/test_clinical_staging_and_c2.py::test_staging_strips_billing_dedups_orgs_and_is_batch_order_invariant PASSED [ 67%]
tests/test_clinical_staging_and_c2.py::test_staging_rejects_uuid_collisions_org_conflicts_fk_and_outpatient_leakage PASSED [ 67%]
tests/test_clinical_staging_and_c2.py::test_staging_strips_wall_clock_gbd_observations_only_when_null_enc_and_category PASSED [ 68%]
tests/test_clinical_staging_and_c2.py::test_staging_rejects_missing_mini_c1_organization PASSED [ 68%]
tests/test_clinical_staging_and_c2.py::test_staging_normalizes_comma_without_space_to_space PASSED [ 69%]
tests/test_coupling_committed_mini.py::test_committed_m3_mini_manifest_and_reconciliation_zero_delta PASSED [ 70%]
tests/test_coupling_stage3a.py::test_zip_normalization_and_jar_catalog_filtering PASSED [ 70%]
tests/test_coupling_stage3a.py::test_residential_locate_edge_tiering_and_filtering PASSED [ 71%]
tests/test_coupling_stage3a.py::test_stage3a_zip_fallback_zero_clamp_tie_band_and_anti_starvation PASSED [ 71%]
tests/test_coupling_stage3a.py::test_stage3a_rejects_deceased_staged_patient PASSED [ 72%]
tests/test_coupling_stage3a.py::test_stage3a_promotes_unreachable_primary_snap_to_zip_fallback PASSED [ 72%]
tests/test_coupling_stage3a.py::test_keepalive_reconnect_spatial_presort_and_442_batch_split PASSED [ 73%]
tests/test_coupling_stage3a.py::test_stage3a_cascades_unreachable_zip_fallback_to_alt_city_zip_then_clinic_and_fails_closed PASSED [ 73%]
tests/test_coupling_stage3a.py::test_resolve_clinic_routing_coords_prefers_road_and_fails_closed PASSED [ 74%]
tests/test_coupling_stage3a.py::test_stage3a_normalizes_out_of_socal_homonym_raw_home_preserving_telemetry PASSED [ 75%]
tests/test_coupling_stage3a.py::test_stage3a_fails_closed_on_channel_islands_raw_home PASSED [ 75%]
tests/test_coupling_stage3b.py::test_c6a_matrix_validation_and_bad_ratio_rejection PASSED [ 76%]
tests/test_coupling_stage3b.py::test_c6b_border_reroute_simplification_and_failure_cap PASSED [ 76%]
tests/test_coupling_stage3b.py::test_isochrone_clipping_per_band_quantization_and_reloaded_pip PASSED [ 77%]
tests/test_coupling_stage3b.py::test_stage3b_parallel_max_workers_4_bitwise_parity PASSED [ 77%]
tests/test_coupling_stage3c_and_cli.py::test_stage3c_read_only_m2_zero_delta_and_manifest_ceilings PASSED [ 78%]
tests/test_coupling_stage3c_and_cli.py::test_coupling_verify_determinism_and_cli_fail_paths PASSED [ 78%]
tests/test_coupling_stage3c_and_cli.py::test_coupling_verify_detects_run2_divergence PASSED [ 79%]
tests/test_g1_hygiene_and_ts_guard.py::test_real_repo_g1_non_subprocess_checks_and_ts_m5_pass PASSED [ 80%]
tests/test_g1_hygiene_and_ts_guard.py::test_pruned_os_walk_parity_and_concurrent_g1_canonical_order PASSED [ 80%]
tests/test_g1_hygiene_and_ts_guard.py::test_web_fence_unconditionally_enforces_pre_m4_freeze_and_m4_tsc_and_w3c_exact_match PASSED [ 81%]
tests/test_g1_hygiene_and_ts_guard.py::test_repo_hygiene_catches_broad_local_uris_home_paths_and_dotfiles PASSED [ 81%]
tests/test_g1_hygiene_and_ts_guard.py::test_g1_budget_fails_closed_and_missing_tool_returns_fail PASSED [ 82%]
tests/test_g1_hygiene_and_ts_guard.py::test_web_package_lock_structural_hygiene_and_dist_exclusion PASSED [ 82%]
tests/test_g2_gate.py::test_g2_full_pass_and_failure_modes PASSED        [ 83%]
tests/test_g2_gate.py::test_g2_hygiene_and_4dec_coord_helpers PASSED     [ 83%]
tests/test_g3_gate.py::test_range_server_206_subpath_redirect_and_csp PASSED [ 84%]
tests/test_g3_gate.py::test_audit_static_bundle_enforces_ceilings_hygiene_and_budget PASSED [ 85%]
tests/test_g3_gate.py::test_range_server_suppresses_keepalive_tcp_rst_stderr PASSED [ 85%]
tests/test_g4_gate.py::test_nearest_rank_percentile_and_latency_summary PASSED [ 86%]
tests/test_g4_gate.py::test_g4_hermetic_all_checks_and_fail_closed_tamper_guards PASSED [ 86%]
tests/test_g4_gate.py::test_g4_pii_sweep_catches_unicode_multitoken_and_uppercase_names_redacted PASSED [ 87%]
tests/test_manifest_and_scratch.py::test_repo_manifest_is_locked_at_m1_and_pending_manifest_blocks_m1 PASSED [ 87%]
tests/test_manifest_and_scratch.py::test_manifest_passes_m1_when_all_assets_locked_and_rejects_bad_oci_digest PASSED [ 88%]
tests/test_manifest_and_scratch.py::test_resolve_scratch_dir_enforces_outside_repo_root PASSED [ 88%]
tests/test_manifest_and_scratch.py::test_manifest_rejects_drifted_pins_non_iso_dates_and_unsafe_relpaths PASSED [ 89%]
tests/test_municipality_normalization.py::test_repo_municipality_map_passes_against_official_synthea_and_m0_fixture PASSED [ 90%]
tests/test_municipality_normalization.py::test_municipality_map_rejects_avalon_and_unmatched_target PASSED [ 90%]
tests/test_spatial_basemap_and_verify.py::test_pmtiles_v3_header_budget_bbox_and_sha_validation PASSED [ 91%]
tests/test_spatial_basemap_and_verify.py::test_style_json_matches_committed_and_enforces_zero_urls_and_staged_assets PASSED [ 91%]
tests/test_spatial_basemap_and_verify.py::test_verify_locked_assets_and_double_run_determinism PASSED [ 92%]
tests/test_spatial_basemap_and_verify.py::test_committed_data_spatial_artifacts_pass_offline_validation PASSED [ 92%]
tests/test_spatial_curation_and_valhalla.py::test_hamilton_quotas_supply_capped_and_alphabetical_tie_break PASSED [ 93%]
tests/test_spatial_curation_and_valhalla.py::test_select_best_drivable_auto_edge_filters_non_auto_and_breaks_ties PASSED [ 93%]
tests/test_spatial_curation_and_valhalla.py::test_http_valhalla_client_request_response_and_close PASSED [ 94%]
tests/test_spatial_curation_and_valhalla.py::test_curation_rejects_bad_snap_spacing_and_reallocates_overflow PASSED [ 95%]
tests/test_spatial_curation_and_valhalla.py::test_full_500_prod_curation_order_invariance_and_5_5_5_mini_cohort PASSED [ 95%]
tests/test_spatial_curation_and_valhalla.py::test_tiered_curation_overrides_lexicographic_facid_and_prioritizes_mini_tier0 PASSED [ 96%]
tests/test_spatial_synthea_export.py::test_dual_synthea_export_and_adaptive_jar_header_parity PASSED [ 96%]
tests/test_spatial_synthea_export.py::test_synthea_export_rejects_unknown_or_billing_columns_and_coord_drift PASSED [ 97%]
tests/test_spatial_tiger_and_hcai.py::test_strip_channel_islands_and_shapely_hole_pip PASSED [ 97%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_filtering_exact_dedup_and_row_order_invariance PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_conflicting_duplicate_id_fails_closed PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_all_unmapped_municipalities PASSED [ 99%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_tiger_vs_layer0_boundary_discrepancies PASSED [100%]

============================= 180 passed in 12.02s =============================
```

## 2. Authoritative Sequential Same-Tree Four-Gate Chain (`G1 -> G2 -> G3 -> G4`)

### `uv run --offline clinic-atlas-g1 --milestone M5`
```text
ClinicAtlas Gate G1 (milestone=M5)
------------------------------------------------------------------------
[PASS             ] ruff_check                   ok (0.02s)
[PASS             ] ruff_format                  ok (0.02s)
[PASS             ] basedpyright                 ok (3.73s)
[PASS             ] lint_imports                 ok (0.10s)
[PASS             ] pytest                       ok (12.31s)
[PASS             ] input_lock_manifest          validated 7 assets at milestone=M5 (cutoff=2026-01-01, seed=20260500)
[PASS             ] municipality_normalization   110 aliases -> 72 verified LA cities via locked_synthea_csv (Catalina/Avalon excluded)
[PASS             ] web_fence_and_ts_guard       ok (0.25s)
[PASS             ] repo_hygiene_scan            0 local file:// URIs, 0 hardcoded user home paths, 0 external runtime URLs
[PASS             ] g1_runtime_budget            12.32s <= 15.0s budget
------------------------------------------------------------------------
Overall: PASS in 12.32s (within 15s budget)
```

### `uv run --offline clinic-atlas-g2 --cohort mini`
```text
ClinicAtlas Gate G2 (cohort=mini)
----------------------------------------------------------------------------
[PASS] preflight_and_pins           Valhalla 3.5.1, locked JAR/.pmtiles, seed=20260500, threads=1
[PASS] clean_scratch_run_1          M2=52.85s, M3=46.45s
[PASS] clean_scratch_run_2          M2=53.11s, M3=46.33s
[PASS] c3_snapping_and_panels       1050/1050 Mainland LA snaps; 0/15 empty panels
[PASS] two_tier_zero_delta          delta=0 (patients=1050, enc=8651, proc=22861, labs=50194, img=471)
[PASS] c6a_peer_matrix_sanity       15x15 matrix (>=0.98x Haversine & 5<mph<75)
[PASS] c5_c6b_route_parity          15/15 C6b shards match C5 1-to-1
[PASS] serialized_isochrones        15/3-band 4-dec polygons valid & PIP-verified
[PASS] si_ceilings_and_hygiene      C4=5879B, maxC5=39104B, C6a=2123B, maxC6b=24986B, total=80879342B (<250MB); 0 hygiene leaks
[PASS] double_run_determinism       36/36 files 2x SHA-256 identical
[PASS] g2_runtime_budget            200.79s <= 600.0s budget
----------------------------------------------------------------------------
Timings: preflight=0.43s m2_r1=52.85s m3_r1=46.45s m2_r2=53.11s m3_r2=46.33s verify=1.61s total=200.79s
Panels: clinics=15 patients=1050 (min=38, median=74, max=84, empty=0)
Stage3A: primary_snap=910 zip_fb=132 city_fb=8 zero_clamp=0 reassigned=293 tie_band=247 repairs=0
Totals (delta=0): enc=8651 proc=22861 labs=50194 img=471
Routing: ratio=[1.0360, 2.1671] mph=[19.13, 60.19] rerouted_c6b=11
SI Bytes: pmtiles=80082058 C4=5879 maxC5=39104 C6a=2123 maxC6b=24986 total=80879342
2x SHA-256 [build_manifest]: 74989f8081ed075e943fffc620c0d38bf0ed662a1ce9ff70305615332acb56e3
2x SHA-256 [c2]: 42673e44a7d8b4caa3948d2e7c1e790a65edd9a6f14496041c78f2768689fbb4
2x SHA-256 [c3]: 9dd1c30cf7781077ee7cda2aeefae58a561f48e9c605628e3c82f7dc792158f5
2x SHA-256 [c4]: c1d0697cee44eb3101c9884370bd1fdbb40dd60fc951e0c8f656a0f02f1cb342
2x SHA-256 [c6a]: aa992418372df8be7802708d91919c4b673d0395820d934fd320bcfbc2122bc7
2x SHA-256 [reconciliation_coupling]: 5068cf2c02f73412e345328a29e710c01c231b4570703291c4622a95a4a78203
Overall: PASS in 200.79s (budget 600.0s)
```

### `uv run --offline clinic-atlas-g3 --cohort prod`
```text
ClinicAtlas Gate G3 (cohort=prod)
----------------------------------------------------------------------------
[PASS] bundle_audit_and_si_ceilings               pmtiles=80082058B, C4=191732B, maxC5=39967B, C6a=2150519B, maxC6b=22631B, total=114178996B
[PASS] root_and_subpath_boot_206                  / [206_pmtiles=14, c4=200, glyphs=True, sprites=True, 0_lazy_leaks]; /ClinicAtlas/ [206_pmtiles=14, c4=200, glyphs=True, sprites=True, 0_lazy_leaks]
[PASS] s0_metrics_filter_and_search               5 metrics + legend + S0 hover tooltip + PASADENA 9/500 + search/reset
[PASS] s1_golden_clinics_cache_and_reconciliation 2 golden clinics (060001795, 060001804), 5 sections + 3 SVGs, catchment /35000, 0-imaging state & cache hit OK
[PASS] s2_polyline_and_matrix_only_fallback       C6b polyline (1.8 mi · 2.7 min) + native non-top-15 matrix_only (060001804) verified
[PASS] adversarial_state_bleed_teardown           A->X(S2)->B(S1)->Escape(S0) + rapid race guard: 0 bleed, metric & city preserved
[PASS] g3_runtime_budget                          4.67s <= 45.0s budget
----------------------------------------------------------------------------
Overall: PASS in 4.67s (budget 45.0s)
```

### `uv run --offline clinic-atlas-g4 --cohort prod`
```text
ClinicAtlas Gate G4 (cohort=prod)
----------------------------------------------------------------------------
[PASS] preflight_and_locked_inputs                  7/7 locked assets, basemap/style parity, 0 repo heavy files, bundle<->coupling parity verified (cohort=prod)
[PASS] c1_spatial_and_spacing                       500/500 Mainland LA (0 islands), max_snap=119.54m <= 150.0m, min_spacing=402.96m >= 400.0m
[PASS] c3_snapping_and_panels                       35000 Mainland LA snaps, 0/500 empty panels (min=4, med=65, p95=118, max=321)
[PASS] two_tier_zero_delta                          delta=0 (patients=35000, enc=318573, proc=798055, labs=1799250, img=148643)
[PASS] routing_and_isochrones                       C6a 500x500, 7500 C6b routes, 500x3 4-dec isochrones PIP-verified
[PASS] si_ceilings_and_release_manifest             C4=191732B, maxC5=39967B, C6a=2150519B, maxC6b=22631B, total=114178996B (<250MB), manifest=100% (1526 files, 0 untracked)
[PASS] doc07_security_privacy_zero_billing_sweep    scanned 1011 text files against 35000 Synthea patients: 0 PII, 0 secrets/billing, 0 C3/home/URL leaks
[PASS] playwright_subpath_206_and_latency_budgets   boot=350.1ms (<3000), S1(n=20) p95=26.50ms (<150), S2(n=20) p95=18.80ms (<50), 206_pmtiles=14
----------------------------------------------------------------------------
Spatial: clinics=500 max_snap=119.54m min_spacing=402.96m
Panels: patients=35000 (min=4, median=65, p95=118, max=321, empty=0) tie_band=16926 reassigned=17747
Totals (delta=0): enc=318573 proc=798055 labs=1799250 img=148643
SI Bytes: pmtiles=80082058 C4=191732 maxC5=39967 C6a=2150519 maxC6b=22631 total=114178996
Seal: files=1526 tree_sha256=d901d8b24f21df20ba93f4ef641108afdc3731fc3c739573e6c86fff820d2e0a manifest_sha256=5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83
Sweep: text_files=1011 synthea_patients=35000 violations=0
Latency: boot=350.15ms (<3000ms) 206_pmtiles=14
  S1 Drawer (<150ms p95): n=20 min=12.00ms p50=22.30ms p95=26.50ms max=35.80ms
  S2 All (<50ms p95)    : n=20 min=5.60ms p50=7.30ms p95=18.80ms max=19.50ms
  S2 Polyline           : n=10 min=6.30ms p50=7.10ms p95=19.50ms max=19.50ms
  S2 Matrix-Only        : n=10 min=5.60ms p50=7.30ms p95=9.40ms max=9.40ms
Overall: PASS in 33.90s
```

## 3. Sealed Milestone M5 Repository File SHA-256 Digests

```text
910c038e0e9f28dd667a9a19748ee6c735a83c501f0822fff326cb8f73c8fb77  docs/architecture/ADR-0006-m5-prod-release.md
8b48aec35e9d2686dbdb56cb578183d7fbed461c9f934d64df190d8d6c31afab  docs/milestones/M5_spec.md
85afdc87f8f7d2c5e39496bfb94f0544749068288ee129431eea95f664787f4c  manifests/input_lock.json
a5c4c1beb6026653beff4473bc49305c90145c6152fa97505be90093d6438aeb  pyproject.toml
291adf1040a2960e943db03855cb19647092bd001ce21923b26ecb9f776e0d1b  src/clinic_atlas/clinical/cli.py
6d25eafcc439b2111e60bb84843fd8e2f33d6df02a9f09788dccf24e0c82cfb8  src/clinic_atlas/clinical/db.py
84334acf97001097006c7378128b27fb6ebc246e091182efbb94a8c826433da4  src/clinic_atlas/clinical/staging.py
4f0fa9baf4da63d151de599511075c255b0d7eed7395baade77c33c69ba0e561  src/clinic_atlas/clinical/synthea.py
f3682dd329cc2a08650348c45b8734bb4f31184c221b41104fa5306baa1770cc  src/clinic_atlas/clinical/verify.py
3b3f96b954ca073c58500062a8dac8dd721e5e3fa8e7a8a10a91d97922f7b01f  src/clinic_atlas/contracts/manifest.py
acfc90ef866336efdf9b40a4366e6e2513a9774ca1647e00d418681bd25e553a  src/clinic_atlas/coupling/cli.py
fb6d907844e10374445e95f9c8ed3472142aba291b7e6014429352511046af7b  src/clinic_atlas/coupling/config.py
1f26db7edaeb0560b9297599e6479d109d2f476112861d15109b854295c63d35  src/clinic_atlas/coupling/stage3a.py
9bb70bf76664c184896b5cc4cad026a7b7f180f03094f5c09221a4960225ddc4  src/clinic_atlas/coupling/stage3b.py
a8452ce8216ad2f2688eb27db0b74a3c3810d06fccace4b2b8cacf961941287e  src/clinic_atlas/coupling/stage3c.py
c95478b9b3dfae39e55167a914b2690d4efa890715f07c8177b6c37a0546c75d  src/clinic_atlas/coupling/valhalla_client.py
290ab733472f55456cee500922a8ab8beea2f126fe407e43f0c798be678936a1  src/clinic_atlas/coupling/verify.py
1cb134fa8913ad60b84a51ea906de2483be146017e59000416fe5a0c116b743c  src/clinic_atlas/gates/g1.py
6a3b3636eb68f21b9b83cf82522eb9c53f533dbfb35392c117a6402d22144324  src/clinic_atlas/gates/g2.py
aa20da951d1ff4807503e7e0a9dcc9a4f72a6f761f6e2049d66d05095d855a53  src/clinic_atlas/gates/g3.py
d9ffe4dd8ce43b53adca5c54b1f4f4b64f35007009d356df3d546bea0db8241d  src/clinic_atlas/gates/g4.py
3ff30e3676b9d837590da26d2762a653166eb72ddd4896bfde099e168fd15a51  tests/test_clinical_config_and_synthea.py
2b7fb0f77a27490217c3fd20f5102843adc4b1db0319c67f62f89cc14a394b13  tests/test_clinical_staging_and_c2.py
09e4118a4f2469d2d2e3e914466fc81fa0c186507c2c9d85f19844bd1775247a  tests/test_coupling_stage3a.py
f9d2ce4cc251a9cbd4d231241085dfd0b782a5269092d10d22a765f68a008a4b  tests/test_coupling_stage3b.py
1d30279a611987598b4479b463ef867bf37d0b22ac21e0e32c92267a593228d4  tests/test_g1_hygiene_and_ts_guard.py
ae60299c4755c5fa3b0bdb531096e0916c9245064dea663f7ac193d1d4145260  tests/test_g3_gate.py
c0e900fcfb66707ffe8b7701824af386ba8e6b9749ac94a5b9ee9183f51a2d02  tests/test_g4_gate.py
0667117c5e725d86e8040771b791cfc744cc3e6ea1a9ecd988e820bf2ad10357  tests/test_manifest_and_scratch.py
0e7fdf0adad286eaaf2432819aa76c45e78f5512d76eb177ca9a7ea84a1976eb  web/scripts/assemble.mjs
```

## 4. Off-Repo 500-Clinic Production Release Artifact SHA-256 Digests (`$CLINIC_ATLAS_SCRATCH_DIR`)

```text
6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69  basemap/la_mainland.pmtiles
b874b689f275151679ab5318239971ff7a327b3bc27c6ccb4503bf2a04b51f63  clinical/prod/c2_simulation_manifest.json
cb3fa5680d0eb087c1ef09a48ed86760a1ab1c5eada015930d6a8c4669a79d01  clinical/prod/clinical_rollups.json
67c1f9a7a0ef7c6a3b5956bdf4505ad5dbe0397d87479234de8f221ad43302d1  clinical/prod/reconciliation_baseline.json
9d8acbb282a235f6a3dbd4318f365d75c18bf31ea2d72aa8f2fc06dae3455e92  coupling/prod/build_manifest.json
b6eaa4a4a247cc3b1b014f7f81adc4a0e9a62e7708ed6f9225b60cfd939c8394  coupling/prod/c3_spatial_coupling.json
319aeee85ef0ad975b7896d6efe6b3a59fa3029cc8c66a8a7efdba7caf786eec  coupling/prod/c4_clinic_summary.geojson
6ed5049985ddcb54a5940f49ea00874c7eeb2cb26ebbcee3afe6efc8a127e17f  coupling/prod/c6a_peer_matrix.json
13125ed11d648c3c4e52d74c4539cdb037894e949cf1163ec48013aa07adcb44  coupling/prod/reconciliation_coupling.json
5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83  web_bundle/prod/release_manifest.json
```
