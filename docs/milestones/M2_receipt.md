# Milestone M2 Receipt — Seeded Synthea Clinical Synthesis & DuckDB 24-Month Rollups

## 1. Execution Metadata & Frozen Baseline

| Field | Value |
|---|---|
| Milestone ID | `M2` |
| Git Worktree Branch | `wt/m2-clinical` |
| Base `main` Commit SHA | `c8814366831f65224f87f61741945ff1c336f047` |
| Host Platform | `Darwin arm64` |
| Python / DuckDB | `3.12.16` / `1.5.6` |
| Active Manifest Milestone | `M2` |
| Frozen Cutoff / Seed / Thread Pool | `2026-01-01` / `20260500` / `1` |
| Synthea Version | `4.0.0` (`-Duser.timezone=UTC -r 20260101 -e 20260101`) |
| Input `C1` Mini SHA-256 | `31a83ed95f24ac2980781863a6f7a189749f23eba454d1df6266a6c44f620670` |
| Cold-Start Adversarial Audit Verdict | `GO` (all 4 findings `HIGH-01`–`LOW-02` closed; `0` open defects) |
| Frozen Fences (`contracts/`, `spatial/`, `coupling/`, `gates/`, `web/.gitkeep`, `data/spatial/`, `ADR-0001`, `ADR-0002`, `M0_receipt`, `M1_receipt`) | `VERIFIED UNTOUCHED` |

## 2. Locked Input Manifest Digests (`manifests/input_lock.json`)

| Asset ID | Status | Required By | Digest Kind | Digest |
|---|---|---|---|---|
| `hcai_cdph_clinics_csv` | `LOCKED` | `M1` | `sha256` | `b9f0d471428181584e446f78f8bf5158f46e9c823b762546358fbe37bf9c41de` |
| `orbstack_valhalla_image` | `LOCKED` | `M1` | `oci_digest` | `sha256:77f4f2695b647892b493aa35af74edfba386fcf6a3cafd38b87f2f566639916c` |
| `protomaps_pmtiles_build` | `LOCKED` | `M1` | `sha256` | `6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69` |
| `socal_osm_pbf` | `LOCKED` | `M1` | `sha256` | `86a707c724048c0539df5c7614a678fcba7a3b92bbf20e46be3c3a819d61421b` |
| `synthea_ca_demographics_csv` | `LOCKED` | `M1` | `sha256` | `de0d5261541df6df28c2b748a953928daef87add10d852ad987bf7721a0327ee` |
| `synthea_jar` | `LOCKED` | `M1` | `sha256` | `ed43c20ad40ba5c3bc724503a5af032715fe3c491620b766148e7c2361e6ecc1` |
| `tiger_la_mainland_polygon` | `LOCKED` | `M1` | `sha256` | `66bef98b7d9054d7ee7dd5cb6c721ad4142e7da26afdc36a1d439edd9610c51f` |

## 3. Native Terminal Gate Execution Matrix

| Check | Result | Key Receipt |
|---|---|---|
| `uv sync --locked --offline` | `PASS` | `Checked 24 packages in 1ms` |
| `ruff check src tests` | `PASS` | `All checks passed!` |
| `ruff format --check src tests` | `PASS` | `59 files already formatted` |
| `basedpyright` | `PASS` | `0 errors, 0 warnings, 0 notes` |
| `lint-imports` | `PASS` | `Contracts: 4 kept, 0 broken.` |
| `pytest -v --no-header` | `PASS` | `============================= 149 passed in 6.30s ==============================` |
| `clinic-atlas-clinical preflight --cohort mini` | `PASS` | Java 17 + locked Synthea `v4.0.0` JAR + `15` clinics / `3` cities / `1,050` patients |
| `clinic-atlas-clinical verify --cohort mini` | `PASS` | 2x wiped clean-scratch bitwise SHA-256 parity across `8/8` `C2` tables, rollups, reconciliation & committed JSONs |
| `clinic-atlas-g1 --milestone M2` (pre-receipt) | `PASS` | See verbatim output below (`DEFERRED_UNTIL_M4` for `web/.gitkeep`) |
| Hygiene Scan (`grep -I --exclude-dir=__pycache__`) | `PASS` | `0` `file://` URIs, `0` hardcoded home paths |

## 4. Key M2 Clinical & Reconciliation Invariants (`mini` Cohort)

| Metric | Verified Value |
|---|---|
| Staged Patients (`total` / `empaneled` / `unempaneled`) | `1050` / `988` / `62` |
| Active `C1` Clinics (`panel_size > 0`) | `15/15` (`min=20`, `median=50`, `max=158`) |
| 24m Encounters (`direct_c1` / `downstream_empaneled` / `unempaneled_non_c1` / `grand_total`) | `2377` / `6010` / `264` / `8651` |
| 24m Procedures (`direct_c1` / `downstream_empaneled` / `unempaneled_non_c1` / `grand_total` / `collapsed`) | `10167` / `12005` / `689` / `22861` / `0` |
| 24m Direct Procedure Split (`routine_screening_or_counseling` / `clinical_intervention`) | `9113` / `1054` |
| 24m `laboratory` Labs (`direct_c1` / `downstream_empaneled` / `unempaneled_non_c1` / `grand_total`) | `25690` / `24469` / `35` / `50194` |
| 24m Imaging (`direct_c1` / `downstream_empaneled` / `unempaneled_non_c1` / `grand_total`) | `0` / `471` / `0` / `471` |
| Zero-Imaging Clinics (`zero_direct` / `zero_total`, explicit `0` never null) | `15` / `0` |
| Null-`ENCOUNTER` Audit Counts (`conditions`/`procedures`/`observations`/`imaging_studies`) | `0` / `0` / `0` / `0` |
| Unexpected Non-Core CSVs / Stripped Non-Clinical Columns | `0` / `19` |
| Non-`C1` `wellness` / `urgentcare` Leakage | `0` / `0` |
| Per-Clinic & Countywide Reconciliation Delta | `0` |

### 24-Month Encounter Class Breakdown

| `encounterclass` | `direct_c1_24m` | `downstream_empaneled_24m` | `unempaneled_non_c1_24m` | `total_24m` |
|---|---:|---:|---:|---:|
| `ambulatory` | `0` | `4275` | `150` | `4425` |
| `emergency` | `0` | `327` | `29` | `356` |
| `home` | `0` | `86` | `0` | `86` |
| `hospice` | `0` | `13` | `0` | `13` |
| `inpatient` | `0` | `94` | `2` | `96` |
| `outpatient` | `0` | `1138` | `81` | `1219` |
| `snf` | `0` | `26` | `2` | `28` |
| `urgentcare` | `426` | `0` | `0` | `426` |
| `virtual` | `0` | `51` | `0` | `51` |
| `wellness` | `1951` | `0` | `0` | `1951` |

## 5. Verbatim CLI Verification Receipts

### `clinic-atlas-clinical preflight --cohort mini`
```text
ClinicAtlas Clinical Preflight PASS (cohort=mini):
  - Java 17: /opt/homebrew/opt/openjdk@17/bin/java (openjdk version "17.0.21.1" 2026-11-17)
  - Synthea v4.0.0 JAR SHA-256: ed43c20ad40ba5c3bc724503a5af032715fe3c491620b766148e7c2361e6ecc1
  - Cohort: 15 clinics across 3 cities (1050 patients)
```

### `clinic-atlas-clinical verify --cohort mini` (2x Clean-Scratch Bitwise Determinism)
```text
ClinicAtlas Clinical Verify PASS (cohort=mini):
  - Clinics: 15, Empaneled Panel Size: 988
  - 2x SHA-256 verified [c2_manifest]: 9f9e950d71c3e15432054de5f5e7ede13430f4bdf1471ccc3bbe3a0dc27c4f8d
  - 2x SHA-256 verified [clinical_rollups]: 1f29cdc20a332509bc34fd38b731f00fb9dd999a71c866f61320de5ef5cc06d1
  - 2x SHA-256 verified [reconciliation_baseline]: 3a6758205bd73a2dd594c1b5d3e9aa30ee323e6ca74bff51fc5dee2d7df245a9
  - 2x Table SHA-256 [conditions]: 13d5b59755c7c291008dabb1e1a3d2643e688a82b97b2629768021c3aa9dafb0
  - 2x Table SHA-256 [encounters]: bfd7acae3d27cf692016d89adba8a139e48ede6f47c87ead062a4781baab16a7
  - 2x Table SHA-256 [imaging_studies]: 8123f2b104477080c34d54aa3a63a929f280bd81fd00dd54596d1f3b7adca13d
  - 2x Table SHA-256 [observations]: 2b1fb9e6ef280d767942eed512fefe53b0353041e3d1ce7430b59153b0ab2134
  - 2x Table SHA-256 [organizations]: 8bacea9d1e6a973e011c630d868f680d851706a87252f03d10a781296ed2c70d
  - 2x Table SHA-256 [patients]: 5f6c220f01e3ac546c52a7fc287456f74d8f9135e31cd32c2a134019b7a1f557
  - 2x Table SHA-256 [procedures]: e4650fac98fee2206049bf2cb89f0e90506b25bd7840cd8889130fbdbb532361
  - 2x Table SHA-256 [providers]: 23bfd103ca48720b7b627a9f81a24f3641bb7ba40d3b35da273825d46819dabe
```

### `clinic-atlas-g1 --milestone M2`
```text
ClinicAtlas Gate G1 (milestone=M2)
------------------------------------------------------------------------
[PASS             ] ruff_check                   ok (0.04s)
[PASS             ] ruff_format                  ok (0.02s)
[PASS             ] basedpyright                 ok (2.54s)
[PASS             ] lint_imports                 ok (0.12s)
[PASS             ] pytest                       ok (6.27s)
[PASS             ] input_lock_manifest          validated 7 assets at milestone=M2 (cutoff=2026-01-01, seed=20260500)
[PASS             ] municipality_normalization   110 aliases -> 72 verified LA cities via locked_synthea_csv (Catalina/Avalon excluded)
[DEFERRED_UNTIL_M4] web_fence_and_ts_guard       DEFERRED_UNTIL_M4: web/ frozen to web/.gitkeep prior to M4; zero-.py and zero-external-URL fences passed
[PASS             ] repo_hygiene_scan            0 local file:// URIs, 0 hardcoded user home paths, 0 external runtime URLs
[PASS             ] g1_runtime_budget            10.21s <= 15.0s budget
------------------------------------------------------------------------
Overall: PASS in 10.21s (within 15s budget)
```

## 6. Committed M2 Artifact Manifest & SHA-256 Checksums

| Relative Path | Bytes | SHA-256 |
|---|---:|---|
| `data/clinical/c2_simulation_manifest_mini.json` | `1674` | `42673e44a7d8b4caa3948d2e7c1e790a65edd9a6f14496041c78f2768689fbb4` |
| `data/clinical/reconciliation_baseline_mini.json` | `10493` | `8eeb944eddd452edd014d87b56e8632b15e72987b4a5ef67cf6ab9ff927889d3` |
| `docs/architecture/ADR-0003-m2-clinical-synthesis.md` | `10581` | `5a5f8fa20c7ca8618878f58b8dda72e592f966c4231387d9b8bc15cedbaf3125` |
| `docs/milestones/M2_spec.md` | `5512` | `91254a414c9e865672c3dad6032d07f16cec0040f1149637ed02a0a752e14e56` |
| `manifests/input_lock.json` | `5161` | `7dbbadfae67ab04083d87cf67f007b25bde030f2c2f1728a61cf714938bea7e9` |
| `pyproject.toml` | `2258` | `d82ec9e6cb42f74dcadf2db0e2fe6008bd45c49568bb30299acf2dca47d4af29` |
| `src/clinic_atlas/clinical/__init__.py` | `3178` | `d2e017bab0b5efc171bc5b38d9036282ab0e069ec5d3064fc569fc735ce2eeb0` |
| `src/clinic_atlas/clinical/cli.py` | `4215` | `767eb9917cce454a20eea6439c866d6dc7db585684460e15de170885dbfec426` |
| `src/clinic_atlas/clinical/config.py` | `11917` | `55454e00f7189fcb0a13f51ac9c1a56dc61e30bb5205e0b1eae105d9efee3073` |
| `src/clinic_atlas/clinical/db.py` | `3279` | `644024847ec58cea3d1cbe6d9ee6fa653c30f3a6393dad73d6131f4fb6a7acee` |
| `src/clinic_atlas/clinical/reconciliation.py` | `23720` | `65f07c6574fa76fcaa91d617dc287da9dab2334905dbb845948e482a5b82bda7` |
| `src/clinic_atlas/clinical/rollups.py` | `26141` | `e2ef20535f563e144370ca89206f1275228f4bdea6d32afc5325c36a238053aa` |
| `src/clinic_atlas/clinical/staging.py` | `28279` | `a53df735363637c9dc99ed750b22df8133a456acba6b6c6762d58b51b6115539` |
| `src/clinic_atlas/clinical/synthea.py` | `16572` | `d6e5e064eee4208b612ec380915d624cacf751c6dc30f1a86ca4abaf6ce62efd` |
| `src/clinic_atlas/clinical/verify.py` | `14124` | `e457aef6a75a44a1f7efbed2841127c8a3f15604cba44af568256297d913d163` |
| `tests/test_clinical_cli_and_verify.py` | `16123` | `e5f4616b29f5b03788aab7915b18e688414fab53358bb15ae898d3503ffe896a` |
| `tests/test_clinical_config_and_synthea.py` | `14029` | `1b0205cefb89a361e080cce1b4197d485223b05865e144b5016c9aff1ce1403c` |
| `tests/test_clinical_rollups_and_reconciliation.py` | `24098` | `2ef77ca917539b0657baaf523afba3c643fc2af66c70b431cc9b1a55c116d4b1` |
| `tests/test_clinical_staging_and_c2.py` | `21616` | `84c6c00d2b580bdbbdae8360e4d5f90a75578c09edc60556d61f21a1ebd96e02` |
| `tests/test_manifest_and_scratch.py` | `4972` | `5245271b3b4e47b25445daa6f10e8293f3666c76729c0cde71abd7a5292cf247` |
| `uv.lock` | `44117` | `c04753aca368d081aba4af99e6c183d4831598c3ca007654d491e868a696c822` |
