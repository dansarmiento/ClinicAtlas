# Milestone M3 Verification Receipt — Valhalla Road Coupling, Static Artifact Sharding & Full Gate G2

- **Milestone:** M3 (`DOC-05` v1.1 + `DOC-01` v1.1 + `DOC-02` v1.1 Gate `G2`)
- **Worktree Branch:** `wt/m3-coupling` (branched from `main` commit `5b79359aa06ad09003b1b370143a554a36895a2a`)
- **Governance Records:** `docs/architecture/ADR-0004-m3-valhalla-coupling.md`, `docs/milestones/M3_spec.md`
- **Execution Surface:** Native macOS Terminal Red-Gate (human-executed, outside agent shells)
- **Toolchain:** Python `3.12.16`, `uv 0.13.10 (Homebrew 2026-11-24 aarch64-apple-darwin)`, `pydantic 2.14.4`, `shapely 2.2.0`, `duckdb 1.5.6`
- **Determinism Pins:** `reference_cutoff_date = "2026-01-01"`, `run_seed_master = 20260500`, `thread_pool_size = 1`
- **Cold-Start Adversarial Audit:** `GO` (`Gemini 4 Carbon — High Thinking`, `0 CRITICAL / 0 HIGH / 1 MEDIUM / 3 LOW`; non-blocking `LOW-01` parked for `M4`, `MEDIUM-01` parked for `M5` 500-clinic scale)
- **Frozen Fences Verified:** `0` unauthorized edits across Layer 0 (except approved `ADR-0004` `c3_spatial_coupling.py`), Layer 1 (`spatial/`), Layer 2 (`clinical/`), `gates/g1.py`, `web/.gitkeep`, `data/spatial/`, `data/clinical/`, `uv.lock`, `ADR-0001`–`ADR-0003`, and `M0_receipt.md`–`M2_receipt.md`
- **Shell Hygiene Scans:** `PASS` (`0` local file URIs, `0` hardcoded home paths, `0` billing/RCM tokens in `data/coupling/`)

---

## 1. Local Valhalla Loopback Status (`127.0.0.1:18002`)

```json
{"version": "3.5.1", "available_actions": ["centroid", "expansion", "height", "isochrone", "locate", "optimized_route", "route", "sources_to_targets", "status", "trace_attributes", "trace_route", "transit_available"]}
```

---

## 2. Offline Static, Type, Import-Fence & Pytest Suite

### `uv sync --locked --offline`
```text
Resolved 25 packages in 5ms
Checked 24 packages in 0.68ms
```

### `ruff check src tests` & `ruff format --check src tests`
```text
All checks passed!
71 files already formatted
```

### `basedpyright`
```text
0 errors, 0 warnings, 0 notes
```

### `lint-imports`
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

Analyzed 46 files, 165 dependencies.
------------------------------------

Layer 0 contracts cannot import any higher layer KEPT
Layer 1 spatial may only depend on Layer 0 contracts KEPT
Layer 2 clinical may only depend on Layer 0 contracts KEPT
Layer 3 coupling cannot depend on Layer 5 gates KEPT

Contracts: 4 kept, 0 broken.
```

### `pytest -v --no-header`
```text
============================= test session starts ==============================
collecting ... collected 164 items

tests/test_ast_contracts_purity.py::test_layer0_contracts_import_only_stdlib_and_pydantic PASSED [  0%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from ..spatial import x\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[from .. import gates\n] PASSED [  1%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import importlib\nimportlib.import_module("duckdb")\n] PASSED [  2%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[__import__("clinic_atlas.gates.g1")\n] PASSED [  3%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[getattr(__builtins__, "__import__")("duckdb")\n] PASSED [  3%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[exec("import duckdb")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[eval("__import__('duckdb')")\n] PASSED [  4%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[compile("import duckdb", "<x>", "exec")\n] PASSED [  5%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import runpy\nrunpy.run_module("duckdb")\n] PASSED [  6%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pydoc\npydoc.locate("duckdb.connect")\n] PASSED [  6%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import pkgutil\n] PASSED [  7%]
tests/test_ast_contracts_purity.py::test_layer0_purity_scanner_catches_hostile_import_bypasses[import zipimport\n] PASSED [  7%]
tests/test_c1_clinic_registry.py::test_c1_mini_and_prod_registries_pass PASSED [  8%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Downtown LA-34.0522--118.2437] PASSED [  9%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Long Beach harbor-33.767--118.1892] PASSED [  9%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Pedro-33.7361--118.2923] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Point Vicente-33.7412--118.4107] PASSED [ 10%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palos Verdes Estates-33.7886--118.3965] PASSED [ 11%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Malibu-34.0259--118.7798] PASSED [ 12%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lancaster-34.6868--118.1542] PASSED [ 12%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Palmdale-34.5794--118.1165] PASSED [ 13%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Santa Clarita-34.3917--118.5426] PASSED [ 14%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont-34.0967--117.7198] PASSED [ 14%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Claremont HCAI 630012012-34.112223--117.699206] PASSED [ 15%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Pomona-34.0551--117.75] PASSED [ 15%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Diamond Bar-34.0286--117.8103] PASSED [ 16%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Whittier-33.9792--118.0328] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Cerritos-33.8583--118.0648] PASSED [ 17%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Agoura Hills-34.1364--118.7745] PASSED [ 18%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Westlake Village LA side-34.1458--118.8056] PASSED [ 18%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Venice/Marina del Rey-33.9803--118.4517] PASSED [ 19%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Lakewood-33.8536--118.1339] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Mirada-33.9172--118.012] PASSED [ 20%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[La Verne-34.1008--117.7678] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[San Dimas-34.1067--117.8067] PASSED [ 21%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Acton-34.47--118.1967] PASSED [ 22%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Gorman-34.7936--118.852] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Hawaiian Gardens-33.8314--118.0728] PASSED [ 23%]
tests/test_c1_clinic_registry.py::test_c1_accepts_mainland_la_points[Rancho Palos Verdes Lunada Bay-33.767--118.423] PASSED [ 24%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Avalon (Santa Catalina Island)-33.3428--118.3282] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Two Harbors (Santa Catalina Island)-33.4436--118.4979] PASSED [ 25%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Clemente Island-32.9--118.5] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Offshore Pacific-33.9--118.7] PASSED [ 26%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[San Diego (Out of LA County)-32.7157--117.1611] PASSED [ 27%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Anaheim (Orange County)-33.8366--117.9143] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Thousand Oaks (Ventura County)-34.1706--118.8376] PASSED [ 28%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Ontario (San Bernardino County)-34.0633--117.6509] PASSED [ 29%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Montclair (San Bernardino County)-34.0775--117.6898] PASSED [ 29%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Upland (San Bernardino County)-34.0975--117.6484] PASSED [ 30%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino (San Bernardino County)-34.0122--117.6889] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Chino Hills (San Bernardino County)-33.9898--117.7326] PASSED [ 31%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[La Habra (Orange County)-33.9319--117.9461] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Los Alamitos (Orange County)-33.8031--118.0726] PASSED [ 32%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Seal Beach (Orange County)-33.7414--118.1048] PASSED [ 33%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Cypress (Orange County)-33.8169--118.0373] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Buena Park (Orange County)-33.8675--117.9981] PASSED [ 34%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Brea (Orange County)-33.9167--117.9001] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rancho Cucamonga (San Bernardino County)-34.1064--117.5931] PASSED [ 35%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley (Ventura County)-34.2694--118.7815] PASSED [ 36%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Rosamond (Kern County)-34.8641--118.1634] PASSED [ 37%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Bell Canyon (Ventura County)-34.205--118.685] PASSED [ 37%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[Simi Valley East / Rocky Peak (Ventura County)-34.265--118.68] PASSED [ 38%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[East Simi Valley / Yosemite Ave (Ventura County)-34.27--118.695] PASSED [ 39%]
tests/test_c1_clinic_registry.py::test_c1_rejects_channel_islands_and_out_of_county[West La Palma (Orange County)-33.8492--118.0439] PASSED [ 39%]
tests/test_c1_clinic_registry.py::test_c1_rejects_excessive_or_forged_snap_offset PASSED [ 40%]
tests/test_c1_clinic_registry.py::test_c1_rejects_close_pair_unsorted_duplicate_and_extra_fields PASSED [ 40%]
tests/test_c2_simulation_manifest.py::test_c2_valid_manifest_passes PASSED [ 41%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[0] PASSED [ 42%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[2] PASSED [ 42%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[4] PASSED [ 43%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[True] PASSED [ 43%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_thread_pool_size_not_one[1] PASSED [ 44%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims] PASSED [ 45%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims_transactions] PASSED [ 45%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payers] PASSED [ 46%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[payer_transitions] PASSED [ 46%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_excluded_billing_tables[claims.csv] PASSED [ 47%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_key_mismatch_unsorted_batches_and_bad_sha PASSED [ 48%]
tests/test_c2_simulation_manifest.py::test_c2_rejects_drifted_determinism_pins_and_non_iso_dates PASSED [ 48%]
tests/test_c3_spatial_coupling.py::test_c3_valid_coupling_table_passes PASSED [ 49%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_drive_seconds_band_mismatch_and_non_positive PASSED [ 50%]
tests/test_c3_spatial_coupling.py::test_c3_rejects_non_strict_bool_channel_islands_7dec_and_unsorted PASSED [ 50%]
tests/test_c3_spatial_coupling.py::test_c3_raw_home_allows_socal_border_jitter_while_snapped_home_stays_strict_la PASSED [ 51%]
tests/test_c4_clinic_summary_geojson.py::test_c4_valid_geojson_and_byte_ceiling_pass PASSED [ 51%]
tests/test_c4_clinic_summary_geojson.py::test_c4_rejects_coord_mismatch_unsorted_7dec_and_oversized_payload PASSED [ 52%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_valid_shards_and_byte_ceiling_pass PASSED [ 53%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_kpi_reconciliation_and_imaging_drift PASSED [ 53%]
tests/test_c5_clinic_dashboard_shard.py::test_c5_rejects_loinc_isochrone_peer_and_byte_ceiling_violations PASSED [ 54%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_valid_flat_matrix_and_cross_registry_check_pass PASSED [ 54%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_shape_diagonal_zero_and_speed_outliers PASSED [ 55%]
tests/test_c6a_peer_matrix_pack.py::test_c6a_rejects_haversine_violation_index_drift_and_oversized_payload PASSED [ 56%]
tests/test_c6b_clinic_route_shard.py::test_c6b_valid_route_shard_and_c5_coverage_pass PASSED [ 56%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[4] PASSED [ 57%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[6] PASSED [ 57%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_wrong_polyline_precision[True] PASSED [ 58%]
tests/test_c6b_clinic_route_shard.py::test_c6b_rejects_malformed_catalina_self_and_c5_mismatch PASSED [ 59%]
tests/test_clinical_cli_and_verify.py::test_verify_clinical_determinism_mocked_double_run_and_tamper PASSED [ 59%]
tests/test_clinical_cli_and_verify.py::test_clinical_cli_dispatch_and_exit_codes PASSED [ 60%]
tests/test_clinical_cli_and_verify.py::test_committed_data_clinical_mini_artifacts_pass_offline_validation PASSED [ 60%]
tests/test_clinical_cli_and_verify.py::test_verify_committed_mini_fail_closed_missing_and_byte_tamper PASSED [ 61%]
tests/test_clinical_config_and_synthea.py::test_parse_java_major_version_and_discovery_precedence PASSED [ 62%]
tests/test_clinical_config_and_synthea.py::test_city_batch_planning_seed_derivation_and_uuidv3 PASSED [ 62%]
tests/test_clinical_config_and_synthea.py::test_render_synthea_properties_and_thread_pool_guard PASSED [ 63%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[claims.csv] PASSED [ 64%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[claims_transactions.csv] PASSED [ 64%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[payers.csv] PASSED [ 65%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[payer_transitions.csv] PASSED [ 65%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[patient_expenses.csv] PASSED [ 66%]
tests/test_clinical_config_and_synthea.py::test_validate_batch_csv_quarantine_rejects_extra_or_missing_files[unexpected_extra.csv] PASSED [ 67%]
tests/test_clinical_config_and_synthea.py::test_locked_synthea_metadata_and_scratch_boundary PASSED [ 67%]
tests/test_clinical_config_and_synthea.py::test_subprocess_synthea_runner_pins_reference_and_end_dates PASSED [ 68%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[name-WRONG CLINIC NAME-name mismatch] PASSED [ 68%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[city-Santa Monica-city mismatch] PASSED [ 69%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[state-NV-state mismatch] PASSED [ 70%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[zip-99999-zip mismatch] PASSED [ 70%]
tests/test_clinical_config_and_synthea.py::test_build_c1_provider_mappings_rejects_csv_to_c1_mismatch[lat-34.500000-coordinate mismatch] PASSED [ 71%]
tests/test_clinical_rollups_and_reconciliation.py::test_event_timestamp_24m_window_anti_fanout_birthdays_and_conservation PASSED [ 71%]
tests/test_clinical_rollups_and_reconciliation.py::test_reconciliation_fails_on_empty_mini_clinic_panel PASSED [ 72%]
tests/test_clinical_staging_and_c2.py::test_staging_strips_billing_dedups_orgs_and_is_batch_order_invariant PASSED [ 73%]
tests/test_clinical_staging_and_c2.py::test_staging_rejects_uuid_collisions_org_conflicts_fk_and_outpatient_leakage PASSED [ 73%]
tests/test_clinical_staging_and_c2.py::test_staging_strips_wall_clock_gbd_observations_only_when_null_enc_and_category PASSED [ 74%]
tests/test_clinical_staging_and_c2.py::test_staging_rejects_missing_mini_c1_organization PASSED [ 75%]
tests/test_coupling_committed_mini.py::test_committed_m3_mini_manifest_and_reconciliation_zero_delta PASSED [ 75%]
tests/test_coupling_stage3a.py::test_zip_normalization_and_jar_catalog_filtering PASSED [ 76%]
tests/test_coupling_stage3a.py::test_residential_locate_edge_tiering_and_filtering PASSED [ 76%]
tests/test_coupling_stage3a.py::test_stage3a_zip_fallback_zero_clamp_tie_band_and_anti_starvation PASSED [ 77%]
tests/test_coupling_stage3a.py::test_stage3a_rejects_deceased_staged_patient PASSED [ 78%]
tests/test_coupling_stage3a.py::test_stage3a_promotes_unreachable_primary_snap_to_zip_fallback PASSED [ 78%]
tests/test_coupling_stage3b.py::test_c6a_matrix_validation_and_bad_ratio_rejection PASSED [ 79%]
tests/test_coupling_stage3b.py::test_c6b_border_reroute_simplification_and_failure_cap PASSED [ 79%]
tests/test_coupling_stage3b.py::test_isochrone_clipping_per_band_quantization_and_reloaded_pip PASSED [ 80%]
tests/test_coupling_stage3c_and_cli.py::test_stage3c_read_only_m2_zero_delta_and_manifest_ceilings PASSED [ 81%]
tests/test_coupling_stage3c_and_cli.py::test_coupling_verify_determinism_and_cli_fail_paths PASSED [ 81%]
tests/test_coupling_stage3c_and_cli.py::test_coupling_verify_detects_run2_divergence PASSED [ 82%]
tests/test_g1_hygiene_and_ts_guard.py::test_real_repo_g1_non_subprocess_checks_and_ts_deferred_status PASSED [ 82%]
tests/test_g1_hygiene_and_ts_guard.py::test_web_fence_unconditionally_enforces_pre_m4_freeze_and_m4_tsc_and_w3c_exact_match PASSED [ 83%]
tests/test_g1_hygiene_and_ts_guard.py::test_repo_hygiene_catches_broad_local_uris_home_paths_and_dotfiles PASSED [ 84%]
tests/test_g1_hygiene_and_ts_guard.py::test_g1_budget_fails_closed_and_missing_tool_returns_fail PASSED [ 84%]
tests/test_g2_gate.py::test_g2_full_pass_and_failure_modes PASSED        [ 85%]
tests/test_g2_gate.py::test_g2_hygiene_and_4dec_coord_helpers PASSED     [ 85%]
tests/test_manifest_and_scratch.py::test_repo_manifest_is_locked_at_m1_and_pending_manifest_blocks_m1 PASSED [ 86%]
tests/test_manifest_and_scratch.py::test_manifest_passes_m1_when_all_assets_locked_and_rejects_bad_oci_digest PASSED [ 87%]
tests/test_manifest_and_scratch.py::test_resolve_scratch_dir_enforces_outside_repo_root PASSED [ 87%]
tests/test_manifest_and_scratch.py::test_manifest_rejects_drifted_pins_non_iso_dates_and_unsafe_relpaths PASSED [ 88%]
tests/test_municipality_normalization.py::test_repo_municipality_map_passes_against_official_synthea_and_m0_fixture PASSED [ 89%]
tests/test_municipality_normalization.py::test_municipality_map_rejects_avalon_and_unmatched_target PASSED [ 89%]
tests/test_spatial_basemap_and_verify.py::test_pmtiles_v3_header_budget_bbox_and_sha_validation PASSED [ 90%]
tests/test_spatial_basemap_and_verify.py::test_style_json_matches_committed_and_enforces_zero_urls_and_staged_assets PASSED [ 90%]
tests/test_spatial_basemap_and_verify.py::test_verify_locked_assets_and_double_run_determinism PASSED [ 91%]
tests/test_spatial_basemap_and_verify.py::test_committed_data_spatial_artifacts_pass_offline_validation PASSED [ 92%]
tests/test_spatial_curation_and_valhalla.py::test_hamilton_quotas_supply_capped_and_alphabetical_tie_break PASSED [ 92%]
tests/test_spatial_curation_and_valhalla.py::test_select_best_drivable_auto_edge_filters_non_auto_and_breaks_ties PASSED [ 93%]
tests/test_spatial_curation_and_valhalla.py::test_http_valhalla_client_request_response_and_close PASSED [ 93%]
tests/test_spatial_curation_and_valhalla.py::test_curation_rejects_bad_snap_spacing_and_reallocates_overflow PASSED [ 94%]
tests/test_spatial_curation_and_valhalla.py::test_full_500_prod_curation_order_invariance_and_5_5_5_mini_cohort PASSED [ 95%]
tests/test_spatial_curation_and_valhalla.py::test_tiered_curation_overrides_lexicographic_facid_and_prioritizes_mini_tier0 PASSED [ 95%]
tests/test_spatial_synthea_export.py::test_dual_synthea_export_and_adaptive_jar_header_parity PASSED [ 96%]
tests/test_spatial_synthea_export.py::test_synthea_export_rejects_unknown_or_billing_columns_and_coord_drift PASSED [ 96%]
tests/test_spatial_tiger_and_hcai.py::test_strip_channel_islands_and_shapely_hole_pip PASSED [ 97%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_filtering_exact_dedup_and_row_order_invariance PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_conflicting_duplicate_id_fails_closed PASSED [ 98%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_all_unmapped_municipalities PASSED [ 99%]
tests/test_spatial_tiger_and_hcai.py::test_hcai_batch_collects_tiger_vs_layer0_boundary_discrepancies PASSED [100%]

============================= 164 passed in 9.57s ==============================
```

---

## 3. Live Mini-Cohort Preflight & Full Gate `G2` (2x Wiped Clean-Scratch M2+M3)

### `uv run --offline clinic-atlas-coupling preflight --cohort mini`
```text
ClinicAtlas Coupling Preflight PASS (cohort=mini):
  - Valhalla Version: 3.5.1
  - C1 Clinics: 15 (sha256=31a83ed95f24ac2980781863a6f7a189749f23eba454d1df6266a6c44f620670)
  - C2 Manifest SHA-256: 9f9e950d71c3e15432054de5f5e7ede13430f4bdf1471ccc3bbe3a0dc27c4f8d
  - Basemap .pmtiles: 80082058 bytes (sha256=6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69)
```

### `uv run --offline clinic-atlas-g2 --cohort mini`
```text
ClinicAtlas Gate G2 (cohort=mini)
----------------------------------------------------------------------------
[PASS] preflight_and_pins           Valhalla 3.5.1, locked JAR/.pmtiles, seed=20260500, threads=1
[PASS] clean_scratch_run_1          M2=129.98s, M3=72.05s
[PASS] clean_scratch_run_2          M2=129.84s, M3=74.86s
[PASS] c3_snapping_and_panels       1050/1050 Mainland LA snaps; 0/15 empty panels
[PASS] two_tier_zero_delta          delta=0 (patients=1050, enc=8651, proc=22861, labs=50194, img=471)
[PASS] c6a_peer_matrix_sanity       15x15 matrix (>=0.98x Haversine & 5<mph<75)
[PASS] c5_c6b_route_parity          15/15 C6b shards match C5 1-to-1
[PASS] serialized_isochrones        15/3-band 4-dec polygons valid & PIP-verified
[PASS] si_ceilings_and_hygiene      C4=5879B, maxC5=39104B, C6a=2123B, maxC6b=24986B, total=80879342B (<250MB); 0 hygiene leaks
[PASS] double_run_determinism       36/36 files 2x SHA-256 identical
[PASS] g2_runtime_budget            408.89s <= 600.0s budget
----------------------------------------------------------------------------
Timings: preflight=0.45s m2_r1=129.98s m3_r1=72.05s m2_r2=129.84s m3_r2=74.86s verify=1.69s total=408.89s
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
Overall: PASS in 408.89s (budget 600.0s)
```

---

## 4. Dual Cryptographic Digests (Canonical JSON vs. On-Disk File Bytes)

| Artifact | Bytes (SI) | Canonical JSON SHA-256 | On-Disk File Bytes SHA-256 |
| --- | ---: | --- | --- |
| `data/spatial/c1_clinics_mini.json` | 6848 | `31a83ed95f24ac2980781863a6f7a189749f23eba454d1df6266a6c44f620670` | `688fe03d495f85786a44a82acda21c68116bdb72a0848641d372825b92b6ea08` |
| `data/clinical/c2_simulation_manifest_mini.json` | 1674 | `9f9e950d71c3e15432054de5f5e7ede13430f4bdf1471ccc3bbe3a0dc27c4f8d` | `42673e44a7d8b4caa3948d2e7c1e790a65edd9a6f14496041c78f2768689fbb4` |
| `data/clinical/reconciliation_baseline_mini.json` | 10493 | `3a6758205bd73a2dd594c1b5d3e9aa30ee323e6ca74bff51fc5dee2d7df245a9` | `8eeb944eddd452edd014d87b56e8632b15e72987b4a5ef67cf6ab9ff927889d3` |
| `scratch:coupling/mini/c3_spatial_coupling.json` | 449980 | `a1b7ad0f9942473fd9a31542787b9bd212e099ce57b391648c07aee3625f03b8` | `9dd1c30cf7781077ee7cda2aeefae58a561f48e9c605628e3c82f7dc792158f5` |
| `scratch:coupling/mini/c4_clinic_summary.geojson` | 5879 | `c1d0697cee44eb3101c9884370bd1fdbb40dd60fc951e0c8f656a0f02f1cb342` | `c1d0697cee44eb3101c9884370bd1fdbb40dd60fc951e0c8f656a0f02f1cb342` |
| `scratch:coupling/mini/c6a_peer_matrix.json` | 2123 | `aa992418372df8be7802708d91919c4b673d0395820d934fd320bcfbc2122bc7` | `aa992418372df8be7802708d91919c4b673d0395820d934fd320bcfbc2122bc7` |
| `data/coupling/reconciliation_coupling_mini.json` | 9426 | `904c6f180a98d625ddcd2ef7a3d3e3e8399e9ca26ad069cdd38ec59324422b57` | `5068cf2c02f73412e345328a29e710c01c231b4570703291c4622a95a4a78203` |
| `data/coupling/build_manifest_mini.json` | 6008 | `f03e4d343a13034a42323a37cb1a2b6bb3dee4ba40793cd9756c7acecefc890f` | `74989f8081ed075e943fffc620c0d38bf0ed662a1ce9ff70305615332acb56e3` |
| `scratch:basemap/la_mainland.pmtiles` | 80082058 | N/A (binary) | `6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69` |

Committed `data/coupling/{build_manifest_mini,reconciliation_coupling_mini}.json` vs. Gate `G2` Run 1 & Run 2 exact byte parity: **PASS**

---

## 5. Parked Non-Blocking Cold-Start Audit Notes

- **`LOW-01` (Parked for `M4`):** Default `CouplingPaths.resolve` `primary_scratch_root` to `scratch_override` when set and set `CLINIC_ATLAS_SCRATCH_DIR` before `verify_coupling_determinism` in `tests/test_coupling_stage3c_and_cli.py` to reclaim `~0.53s` of Gate `G1` headroom ahead of `M4` `tsc --noEmit`.
- **`MEDIUM-01` (Parked for `M5` 500-clinic scale):** Pre-sort patients spatially before Stage 3A `<= 25x25` batching (`16,583 -> 1,461` batches), reuse an HTTP/1.1 keep-alive `HTTPConnection` on `HttpCouplingValhallaClient`, retry multi-patient HTTP 400 `442` batches per-patient, and vectorize `shapely.covers` PIP checks.
- **`LOW-03` (Documented Invariant):** Sub-grid `0.0001°` intersection snap slivers (`<= 8.71 m` Hausdorff width) in 4-decimal `C5` isochrones have `0` PIP impact (`100%` strict patient-set inclusion `P_10 <= P_20 <= P_30` across all `15/15` clinics).
