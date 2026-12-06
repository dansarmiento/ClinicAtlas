# Milestone M0 Verification Receipt — ClinicAtlas

| Field | Value |
| :--- | :--- |
| **Milestone** | M0 (Governance-First Foundation, Layer 0 `C1`–`C6b` Contracts & Gate `G1`) |
| **Target Branch** | `main` (pre-initial commit; unlocks `git worktree` for `M1`–`M5`) |
| **Verification Authority** | Native macOS Terminal Red-Gate (`bash -euo pipefail`) |
| **Generated (UTC)** | `2026-12-06T16:05:02Z` |
| **Toolchain** | `Python 3.12.16` / `uv 0.13.10 (Homebrew 2026-11-24 aarch64-apple-darwin)` |
| **Frozen Determinism Constants** | `reference_cutoff_date = 2026-01-01`, `run_seed_master = 20260500`, `thread_pool_size = 1` |
| **Cold-Start Adversarial Audit** | `GO` (distinct-model fresh cold-start audit; all 7 prior findings closed, 0 open defects) |
| **Frozen Fences Verified** | `web/` frozen to `web/.gitkeep`; 7 external assets `PENDING_M1_CHECKPOINT`; 0 external downloads |

## 1. Gate Execution Matrix (Verbatim Offline CLI Outputs)

### `uv sync --locked --offline`
```text
Resolved 21 packages in 6ms
Checked 20 packages in 0.81ms
```

### `uv run --offline ruff check src tests`
```text
All checks passed!
```

### `uv run --offline ruff format --check src tests`
```text
34 files already formatted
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

Analyzed 22 files, 41 dependencies.
-----------------------------------

Layer 0 contracts cannot import any higher layer KEPT
Layer 1 spatial may only depend on Layer 0 contracts KEPT
Layer 2 clinical may only depend on Layer 0 contracts KEPT
Layer 3 coupling cannot depend on Layer 5 gates KEPT

Contracts: 4 kept, 0 broken.
```

### `uv run --offline pytest -q --no-header`
```text
........................................................................ [ 68%]
.................................                                        [100%]
105 passed in 1.21s
```

### `uv run --offline clinic-atlas-g1 --milestone M0`
```text
ClinicAtlas Gate G1 (milestone=M0)
------------------------------------------------------------------------
[PASS             ] ruff_check                   ok (0.02s)
[PASS             ] ruff_format                  ok (0.02s)
[PASS             ] basedpyright                 ok (1.38s)
[PASS             ] lint_imports                 ok (0.09s)
[PASS             ] pytest                       ok (1.26s)
[PASS             ] input_lock_manifest          validated 7 assets at milestone=M0 (cutoff=2026-01-01, seed=20260500)
[PASS             ] municipality_normalization   64 aliases -> 45 verified LA cities via m0_synthetic_fixture (Catalina/Avalon excluded)
[DEFERRED_UNTIL_M4] web_fence_and_ts_guard       DEFERRED_UNTIL_M4: web/ frozen to web/.gitkeep prior to M4; zero-.py and zero-external-URL fences passed
[PASS             ] repo_hygiene_scan            0 local file:// URIs, 0 hardcoded user home paths, 0 external runtime URLs
[PASS             ] g1_runtime_budget            3.58s <= 15.0s budget
------------------------------------------------------------------------
Overall: PASS in 3.58s (within 15s budget)
```

## 2. Sealed M0 Governance, Contract & Gate SHA-256 Digests

```text
36a06eee89b775ec71ef69be44caddac22ba9494eaa7e9b35dc247c6b0316368  .gitignore
a05e0074505ce29f25abf3aebe4f7218d28e98411822f199e3272740be4e363c  .python-version
036c549211baf3ae2b20c6a332a82aeec61e084aa20661845c6abf9277b6f330  AGENTS.md
e7b9914eef1c946f331740467bc672b9477f4dda2525ab40c72b58b22927e043  docs/architecture/ADR-0001-m0-governance-contracts.md
4bb3642efde9cb70c591fac2d11c20a2264a1817f77f36971fae3b35f692dee7  docs/milestones/M0_spec.md
066ecf613cf4e3de360d2826f4d061be4739a6951c255667f748adb6ce56c7ac  manifests/input_lock.json
9fcda3e87891dcd46059f12e7735f0d6cd7ff94a2d236baf5210ec7e0aedf229  manifests/la_municipality_map.json
0ad96eeae280238dcbfb14c955ecc3a45f4c6827be7acda0fbe1bb2b3dc219fd  pyproject.toml
ca32cb56d3f8db1cf37162f136be978089281fef90b8c3c0e0a40c6510b5520e  src/clinic_atlas/contracts/__init__.py
70f50981a8b6d42ca4c5cd5460fc65acfb2e9c2aa53bd1f4a5127073319adbdb  src/clinic_atlas/contracts/__pycache__/__init__.cpython-312.pyc
dd5d4b3dc50423a8787a7d6810472bf0fa52bfd35e576fc6ff1d69148d64f1ec  src/clinic_atlas/contracts/__pycache__/c1_clinic_registry.cpython-312.pyc
398264a62307f13005581ee26bbd917c7f2e3354f239892232856223f9d4713d  src/clinic_atlas/contracts/__pycache__/c2_simulation_manifest.cpython-312.pyc
a5ba2612b7134895279805526fa28e217f22a1ac23cf3da34cb131c3f84177ea  src/clinic_atlas/contracts/__pycache__/c3_spatial_coupling.cpython-312.pyc
ba5e1aa0f9bf388a72075d7d285a401596b51c0ea817a4564baca5fc87714ab2  src/clinic_atlas/contracts/__pycache__/c4_clinic_summary_geojson.cpython-312.pyc
783c6f549706a570c1b9468f4a56edbedae3f593a8903b3274335175ca1f1727  src/clinic_atlas/contracts/__pycache__/c5_clinic_dashboard_shard.cpython-312.pyc
c9fa1ecc2d9ec78057b6056450b28392e8396e40a6e16695bd9e470067f94ffc  src/clinic_atlas/contracts/__pycache__/c6a_peer_matrix_pack.cpython-312.pyc
5cbf8fcd296774b1f68f60f53b0c7f80f979a2fc94eba41fddc20d3a0b71e889  src/clinic_atlas/contracts/__pycache__/c6b_clinic_route_shard.cpython-312.pyc
bf0f886ba70a4d2c9b2a7c9e369aac576ed0aaf70b6aa613b932ad876fae55c6  src/clinic_atlas/contracts/__pycache__/common.cpython-312.pyc
15dc52b7e2ed623fbfca594d401ebd27abdea31f3459e86ac5d675cef110af35  src/clinic_atlas/contracts/__pycache__/constants.cpython-312.pyc
d5679db5bbd5b3ab9e462dcd7b2c6928546d63f1a366eda5043b507b3fd4b4b5  src/clinic_atlas/contracts/__pycache__/geo.cpython-312.pyc
6010f7ae93e9d83479e77a3078bc7cd249ab5f17970c5b38fedd9644e1323e78  src/clinic_atlas/contracts/__pycache__/manifest.cpython-312.pyc
59800817b7497d8c328671d5c51f87470dfd7d379e34f7b3a4162d72f9f71d64  src/clinic_atlas/contracts/__pycache__/municipality.cpython-312.pyc
d1b73972666329d1720484af98ee8a207aff5a9b8a9801388ad7940f74faa0b7  src/clinic_atlas/contracts/c1_clinic_registry.py
2e4e57b53fc501bfc68498804b041043006bca73e89454fd504b5c13bc88735a  src/clinic_atlas/contracts/c2_simulation_manifest.py
73ff47af587f8ac33cb331f2f0b1ddadca16dba0798e12ee499ad725543648ec  src/clinic_atlas/contracts/c3_spatial_coupling.py
4caa2b5204c2d7799fe23e918643c8a7e0acbab06ee6689e24eb57cc3d8b3b1c  src/clinic_atlas/contracts/c4_clinic_summary_geojson.py
903b5687be963f4258bf40e745a5e4bdd8eee22183aec7123e215432dfe5ab8d  src/clinic_atlas/contracts/c5_clinic_dashboard_shard.py
024ad22cc13771c8146d67917c2beb060c7d1158873f3c179c930290a1af8bb4  src/clinic_atlas/contracts/c6a_peer_matrix_pack.py
90d7415830e77b25ce97605717bd674529ae9de08e8c733f776978b3dc991e6a  src/clinic_atlas/contracts/c6b_clinic_route_shard.py
32fec1d316acce17cb72d58eb929e06af07daff7af4c220e2277d3c86cd95863  src/clinic_atlas/contracts/common.py
5066e1868018c76766bda4af8d119b15511493f1105d017341218e6c35e06e0c  src/clinic_atlas/contracts/constants.py
82f29afa1ad5c1d1fbe22a9865a643cda994be14dc78595b2a55caec20bdf895  src/clinic_atlas/contracts/geo.py
cd073eb45c7d73b6250ccbc736952c8cc36d5db1b817f16969544d4d751a2b66  src/clinic_atlas/contracts/manifest.py
90b3415f128bfe058f617eae1a7a2d3805ccffa711d4fb90bf13277cb39fcb8a  src/clinic_atlas/contracts/municipality.py
e1b19f9b64169f9e3cac8046cd7c908cc54509324c11863c9d5c24352721591c  src/clinic_atlas/gates/__init__.py
b05083367e0d627cb99ddf9809cf10394e3f8cd82aba25290177f2ed2e36e88a  src/clinic_atlas/gates/__pycache__/__init__.cpython-312.pyc
8bf96c750a287a5a7538e4c91b5d03d615720c2a96fee9501bc4e23879e3d508  src/clinic_atlas/gates/__pycache__/g1.cpython-312.pyc
42a53a5c42a2331ea8ecba335b987eca8f9d584335ffe08a2ff3efb905768ec0  src/clinic_atlas/gates/g1.py
7cac6fcb583564d86a3741449bff9cf0e93eac28fa627ae6618589a46787ce40  src/clinic_atlas/gates/g2.py
76cd306f3073819da5425e54b8d678dce6c880c6c7f76af2d0ed6e339fb96842  src/clinic_atlas/gates/g3.py
f489e3261af0476a450010947764af601d6e753082169c4eb404688183743597  src/clinic_atlas/gates/g4.py
cbd2c042fe778d62de78987d78758356cef97c0635b2df4e0abf8651ee19539b  uv.lock
```
