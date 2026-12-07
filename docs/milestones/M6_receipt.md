# Milestone M6 Receipt — Portfolio Publication & Zero-Billing Static Deployment (`v1.0.0`)

| Field | Verified Value |
| :--- | :--- |
| Milestone | `M6` (`v1.0.0` Portfolio Publication & Zero-Billing Static Deployment) |
| Primary Branch & Publication Commit | `main` @ `717df1f` (fast-forward from `portfolio_publication_zero_billing`, parent `5eace97`) |
| Release Tag | `v1.0.0` (`https://github.com/dansarmiento/ClinicAtlas/releases/tag/v1.0.0`) |
| Public Repository | `https://github.com/dansarmiento/ClinicAtlas` |
| Live Interactive Deployment | `https://dansarmiento.github.io/ClinicAtlas/` (`$0/month` GitHub Pages via `actions/deploy-pages`) |
| Signed (UTC) | `2026-12-07T16:02:40Z` |
| Cold-Start Adversarial Re-Audit | **GO** (`Gemini 4 Carbon — High Thinking`; `0 CRITICAL`, `0 HIGH`, `0 MEDIUM`, `0 LOW`, `0` frozen-fence edits) |

## 1. Gate & Workflow Verification Matrix

| Check / Gate | Target | Status | Key Metric / Evidence |
| :--- | :--- | :---: | :--- |
| Native Offline Lint & Format | `ruff check` + `ruff format --check` (`src tests scripts`) | **PASS** | `75` files clean |
| Native Strict Typecheck | `basedpyright src tests scripts` | **PASS** | `0 errors, 0 warnings, 0 notes` |
| Layer Import Fences | `lint-imports` | **PASS** | `4/4` contracts kept (`46` files, `176` dependencies) |
| Frontend Typecheck & Build | `tsc --noEmit` + `web/scripts/build.mjs` | **PASS** | `0` TS errors; offline `web/dist/` clean |
| Scratch-Free CI Pytest Matrix | `CLINIC_ATLAS_SCRATCH_DIR=/nonexistent_ci_scratch_dir` | **PASS** | `177 passed, 3 deselected` (`10.94s`) |
| Authoritative Gate `G1` | `clinic-atlas-g1 --milestone M5` | **PASS** | `10/10` checks in `12.46s <= 15.0s` (`180/180` pytest) |
| Authoritative Gate `G4` | `clinic-atlas-g4 --cohort prod` | **PASS** | `8/8` checks in `33.42s` (`boot=347.52ms`, `S1 p95=26.30ms`, `S2 p95=17.30ms`, `206_pmtiles=14`, `0` PII/billing leaks) |
| GitHub Actions `CI` | `ci.yml` (`run 47860962157`) | **PASS** | `https://github.com/dansarmiento/ClinicAtlas/actions/runs/47860962157` |
| GitHub Actions `Deploy Pages` | `deploy-pages.yml` (`run 47861039032`) | **PASS** | `https://github.com/dansarmiento/ClinicAtlas/actions/runs/47861039032` |
| Live Post-Deploy Smoke Check | `scripts/smoke_live_site.py --base-url https://dansarmiento.github.io/ClinicAtlas/` | **PASS** | `4/4` checks (`HTTP 200` CSP, `release_manifest.json` SHA-256 seal, `HTTP 206 Partial Content` on `.pmtiles`, `C4`/`C5`/`C6b` parity) |

## 2. Cryptographic Release Bundle Seal (`v1.0.0` Off-Repo USTAR Archive)

| Artifact / Seal | Verified Value |
| :--- | :--- |
| Release Tarball | `clinic-atlas-web-bundle-prod-v1.0.0.tar.gz` (`91,580,913 B`, deterministic USTAR, `uid=0/gid=0/mtime=0`, `0` PAX/xattr/AppleDouble) |
| Tarball SHA-256 | `569b259cea9388ed6db44f3496ac795186f5ba33a9aebd6b12054c2c978e0a31` |
| Extracted Production Bundle | `1,526` files (`114,178,996 B < 250,000,000 B` SI; `basemap/la_mainland.pmtiles` = `80,082,058 B < 90,000,000 B` SI) |
| `release_manifest.json` SHA-256 | `5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83` |
| `bundle_tree_sha256` | `d901d8b24f21df20ba93f4ef641108afdc3731fc3c739573e6c86fff820d2e0a` |
| Heavy Binaries Committed on `main` | `0` (`*.pmtiles`, `*.duckdb`, `*.osm.pbf`, `*.jar`, `web_bundle/` strictly off-repo) |

## 3. Verbatim Live Deployment Smoke Output

```text
ClinicAtlas Static Deployment Smoke Check (https://dansarmiento.github.io/ClinicAtlas/)
------------------------------------------------------------------------------
[PASS] index_html_and_csp         HTTP 200 (4117 B), CSP default-src 'self', 0 external CDN tags (189.7ms)
[PASS] release_manifest_seal      HTTP 200, total_files=1525, manifest_sha256=5fb5abea98ae..., tree_sha256=d901d8b24f21... (166.9ms)
[PASS] pmtiles_http_206_range     HTTP 206, Content-Range='bytes 0-16383/80082058', 16384 B, magic=PMTiles (1332.8ms)
[PASS] sample_assets_and_shards   app.js=1139991 B, C4=500 features, C5/060001795 (3 isochrones) + C6b/060001795 (15 routes) HTTP 200 (847.6ms)
------------------------------------------------------------------------------
Overall: PASS (4/4) in 2537.7ms
```

## 4. Committed M6 Deliverables & SHA-256 Checksums (`717df1f`)

| Path | Bytes | SHA-256 |
| :--- | ---: | :--- |
| `.github/workflows/ci.yml` | `3133` | `1e817fc10c16009e6366d40468f40d0253a494c55b8b9b64d5706aa442dfe506` |
| `.github/workflows/deploy-pages.yml` | `9273` | `47a96daf42805c726641ad8f238c3769ddeab4f733aa467eced3c9b7b5ce439a` |
| `LICENSE` | `1073` | `22d3c514ab4a16ef5c65861f31cc72ae3d0606fefdbd389e67728eb71f92d5b3` |
| `NOTICE` | `4771` | `b6705ed2e6c1acc541dddb30f4289fc22654d2d1e28d632b508b0b2898480bf8` |
| `README.md` | `11349` | `93b69f03c03cd20532df1d1fc8e7c5a849509881cbfc6babd85835f1f2416bd2` |
| `docs/architecture/ADR-0007-m6-portfolio-publication.md` | `7202` | `535d31c52da6345dc526eac355d30bc123e40c0ec54a50662060a7f45549dca1` |
| `docs/assets/s0_overview.png` | `365988` | `749fa2b8ad09e6902be32ec0aeca3b78f18b2a8416c83f4aae394ea7b6877cac` |
| `docs/assets/s1_clinic_drawer.png` | `542071` | `bd132f83627b9763a28afd76c38eced93af3fcf16bb15ac2f755f9ad21acfb80` |
| `docs/assets/s2_peer_routing.png` | `442700` | `a73de4153c9b8f6c8cb3b19f90b99550bcd1effdc2eae61e91cfa11841cf0feb` |
| `docs/assets/social_preview.png` | `422138` | `0cbc26b87e5885065bf5057e9469397cbf44ff5ce5d0a4f86423207043a8be5a` |
| `docs/deployment/STATIC_DEPLOYMENT_RUNBOOK.md` | `10926` | `fefb88012cec445a40403f392658c0655a2f0e007486c34cc8bd5700db5baf72` |
| `docs/milestones/M6_spec.md` | `7073` | `4e4a2f2b2346de902a74fbe07a4bc228bfe4a2452f7d77adfed5bb85aedd99ff` |
| `scripts/capture_showcase.py` | `18581` | `e854fdd9600c720ceac905ba5c16c503d8b6be28abe016de252ae5d28eae1d3b` |
| `scripts/smoke_live_site.py` | `16730` | `75999a5e5bdf96e022301fdba2d5c35faeb6103fbe08bd2d72b3819fde301bad` |
