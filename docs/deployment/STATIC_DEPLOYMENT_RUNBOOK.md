# ClinicAtlas Zero-Billing Static Deployment Runbook (`v1.0.0`)

This runbook documents the end-to-end, `$0/mo` publication of the sealed 500-clinic Mainland Los Angeles County production bundle (`$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/prod/`) to **GitHub Pages** at `https://dansarmiento.github.io/ClinicAtlas/` while keeping `main` 100% free of multi-MB binary artifacts.

---

## 1. Hosting Architecture & Why GitHub Release + `actions/deploy-pages`

The production static bundle consists of **1,526 files (`114,178,996 B` / `114.18 MB` SI)** anchored by `basemap/la_mainland.pmtiles` (**`80,082,058 B` / `80.08 MB` SI**), which MapLibre GL JS + Protomaps streams on demand using **RFC 7233 `HTTP 206 Partial Content`** byte-range requests.

| Hosting Path | `80.08 MB` `.pmtiles` Support | `HTTP 206` Ranges | Git Repo Bloat | Monthly Cost | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **GitHub Release `v1.0.0` Tarball + `actions/deploy-pages`** | Yes (`2 GB` per Release asset; `1 GB` Pages site ceiling) | Yes (Fastly CDN) | **Zero** (`main` stays `< 5 MB`) | `$0/mo` | **Selected** |
| Orphan `gh-pages` branch | Under `100 MiB` hard limit, triggers `> 50 MiB` push warning | Yes (Fastly CDN) | `+114 MB` on default `git clone` | `$0/mo` | Rejected (unnecessary Git bloat) |
| Cloudflare Pages (Direct Upload) | **Incompatible** (`25 MiB` hard per-file ceiling; moving `.pmtiles` to R2 requires card-backed cloud billing) | N/A | Zero | Requires billing account for R2 | **Ruled out** (violates zero-billing & 25 MiB cap) |

---

## 2. Pre-Flight Requirements (Native Terminal Red-Gate)

Before publishing:
1. Cold-Start Adversarial Audit on branch `portfolio_publication_zero_billing` returns `GO`.
2. Confirm sealed off-repo bundle digests match [docs/milestones/M5_receipt.md](../milestones/M5_receipt.md):
   - `total_files` in `release_manifest.json`: `1525` (`1,526` files on disk including `release_manifest.json`)
   - `total_bytes` (including `release_manifest.json`): `114,178,996 B` (`114.18 MB` SI)
   - `basemap/la_mainland.pmtiles`: `80,082,058 B`, SHA-256 `6bed1d0e164a81c35e5a2a9ac8c3405aec6ccebd6a0b22ef4b750a8466fcae69`
   - `bundle_tree_sha256`: `d901d8b24f21df20ba93f4ef641108afdc3731fc3c739573e6c86fff820d2e0a`
   - `release_manifest.json` SHA-256: `5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83`
3. Confirm GitHub CLI authentication (`gh auth status` logged into `dansarmiento` with `repo` and `workflow` scopes).

---

## 3. Step-by-Step Native Terminal Publication Procedure

### Step 3.1 — Final Offline Gate Chain on Merged `main`
After merging `portfolio_publication_zero_billing` into `main` locally (never leaving heavy files in the repo):

```bash
uv sync --locked --offline
npm --prefix web ci --offline
uv run --offline clinic-atlas-g1 --milestone M5
uv run --offline clinic-atlas-g4 --cohort prod
git status --short
```

### Step 3.2 — Create Sealed Off-Repo Production Tarball (`$CLINIC_ATLAS_SCRATCH_DIR/release_staging/`)
Package the tarball strictly **outside** the Git repository inside `$CLINIC_ATLAS_SCRATCH_DIR/release_staging/` using a bit-for-bit deterministic stdlib Python `USTAR_FORMAT` + `gzip(mtime=0)` archiver that reads `release_manifest.json` directly (zero directory walk, zero `.DS_Store` / `._*` / xattrs / PAX headers, `uid=0`/`gid=0`/`uname=""`/`gname=""`/`mtime=0`/`mode=0o644`):

```bash
export SCRATCH_DIR="${CLINIC_ATLAS_SCRATCH_DIR:-$HOME/Developer/ClinicAtlas-scratch}"
export RELEASE_TAG="v1.0.0"
export STAGE_DIR="${SCRATCH_DIR}/release_staging"
export TARBALL="clinic-atlas-web-bundle-prod-${RELEASE_TAG}.tar.gz"

mkdir -p "${STAGE_DIR}"
rm -f "${STAGE_DIR}/${TARBALL}" "${STAGE_DIR}/${TARBALL}.sha256"

uv run --offline python - <<'PY'
import gzip
import hashlib
import json
import os
import stat
import tarfile
from pathlib import Path, PurePosixPath

scratch_dir = Path(os.environ["SCRATCH_DIR"]).expanduser().resolve()
bundle_dir = (scratch_dir / "web_bundle" / "prod").resolve()
stage_dir = Path(os.environ["STAGE_DIR"]).expanduser().resolve()
tarball_name = os.environ["TARBALL"]
tarball_path = stage_dir / tarball_name
sha_path = stage_dir / f"{tarball_name}.sha256"

manifest_path = bundle_dir / "release_manifest.json"
manifest_raw = manifest_path.read_bytes()
manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
manifest = json.loads(manifest_raw.decode("utf-8"))

members = sorted([entry["relpath"] for entry in manifest["files"]] + ["release_manifest.json"])
if len(members) != 1526:
    raise SystemExit(f"Expected 1526 sealed bundle files, got {len(members)}")

with tarball_path.open("wb") as raw_out:
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw_out, mtime=0) as gz_out:
        with tarfile.open(fileobj=gz_out, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            for rel in members:
                if rel.startswith("/") or "\\" in rel:
                    raise SystemExit(f"Unsafe path in manifest: {rel!r}")
                posix = PurePosixPath(rel)
                if any(part == ".." or part.startswith("._") or part == ".DS_Store" for part in posix.parts):
                    raise SystemExit(f"Forbidden path component: {rel!r}")
                if len(rel.encode("utf-8")) > 100:
                    raise SystemExit(f"Path exceeds 100-byte USTAR limit: {rel!r}")

                src_path = (bundle_dir / posix).resolve()
                if not src_path.is_relative_to(bundle_dir) or src_path.is_symlink():
                    raise SystemExit(f"Unsafe or symlink source file: {rel!r}")
                st = src_path.lstat()
                if not stat.S_ISREG(st.st_mode):
                    raise SystemExit(f"Non-regular file in bundle: {rel!r}")

                info = tarfile.TarInfo(name=rel)
                info.size = st.st_size
                info.mtime = 0
                info.mode = 0o644
                info.type = tarfile.REGTYPE
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                with src_path.open("rb") as src_handle:
                    tf.addfile(info, src_handle)

tar_sha = hashlib.sha256(tarball_path.read_bytes()).hexdigest()
sha_path.write_text(f"{tar_sha}  {tarball_name}\n", encoding="utf-8")
print(f"tarball={tarball_path.name} sha256={tar_sha} manifest_sha256={manifest_sha} files={len(members)}")
PY
cat "${STAGE_DIR}/${TARBALL}.sha256"
```

### Step 3.3 — Create Public GitHub Repository & Push `main` + Tag `v1.0.0`
Create `dansarmiento/ClinicAtlas` (public), push `main`, and push an annotated `v1.0.0` tag:

```bash
gh repo create dansarmiento/ClinicAtlas \
  --public \
  --description "Mainland Los Angeles County 500-clinic geospatial healthcare utilization analytics — zero-billing static MapLibre GL JS + PMTiles, Synthea v4.0.0, DuckDB & Valhalla" \
  --homepage "https://dansarmiento.github.io/ClinicAtlas/" \
  --source . \
  --remote origin \
  --push

git tag -a v1.0.0 -m "ClinicAtlas v1.0.0 — 500-clinic Mainland LA zero-billing static release"
git push origin v1.0.0
```

### Step 3.4 — Apply GitHub Repository Polish (Topics & Social Preview)
1. **Topics (CLI):**
   ```bash
   gh repo edit dansarmiento/ClinicAtlas \
     --add-topic geospatial \
     --add-topic healthcare-analytics \
     --add-topic maplibre-gl \
     --add-topic pmtiles \
     --add-topic protomaps \
     --add-topic valhalla \
     --add-topic duckdb \
     --add-topic synthea \
     --add-topic los-angeles \
     --add-topic static-site
   ```
2. **Social Preview Image (1-Click GitHub Web UI Step):**
   GitHub does not expose a REST/CLI endpoint for uploading repository social cards. Open `https://github.com/dansarmiento/ClinicAtlas/settings` → **Social preview** → **Edit → Upload an image** and select `docs/assets/social_preview.png` (`1280x640` PNG).

### Step 3.5 — Publish GitHub Release `v1.0.0` with Sealed Bundle Assets
Upload the off-repo tarball and `.sha256` file to GitHub Release `v1.0.0`:

```bash
gh release create "${RELEASE_TAG}" \
  "${STAGE_DIR}/${TARBALL}" \
  "${STAGE_DIR}/${TARBALL}.sha256" \
  --repo dansarmiento/ClinicAtlas \
  --title "ClinicAtlas v1.0.0 — Mainland LA 500-Clinic Static Release" \
  --notes "Zero-billing static release of ClinicAtlas (500 Mainland LA clinics, 35,000 road-coupled synthetic Synthea v4.0.0 patients, 1,526 files / 114.18 MB SI, bundle_tree_sha256=d901d8b24f21df20ba93f4ef641108afdc3731fc3c739573e6c86fff820d2e0a, manifest_sha256=5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83). 100% synthetic utilization data; zero PHI; zero billing/RCM."
```

### Step 3.6 — Activate GitHub Pages (`workflow` Source) & Dispatch Deployment
Configure GitHub Pages to deploy from GitHub Actions workflows and trigger `.github/workflows/deploy-pages.yml`:

```bash
# Enable GitHub Pages with GitHub Actions workflow deployment source
gh api --method POST repos/dansarmiento/ClinicAtlas/pages \
  -f build_type=workflow || \
gh api --method PUT repos/dansarmiento/ClinicAtlas/pages \
  -f build_type=workflow

# Dispatch the deployment workflow for v1.0.0 with pinned manifest_sha256 seal
gh workflow run deploy-pages.yml \
  --repo dansarmiento/ClinicAtlas \
  -f release_tag="${RELEASE_TAG}" \
  -f expected_manifest_sha256="5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83"

# Watch both CI and Pages deployment runs to green
gh run list --repo dansarmiento/ClinicAtlas --limit 5
gh run watch --repo dansarmiento/ClinicAtlas
```

### Step 3.7 — Live Post-Deploy `HTTP 206` & Manifest Seal Smoke Verification
Run the zero-dependency read-only smoke verifier against the live GitHub Pages deployment:

```bash
uv run --offline python scripts/smoke_live_site.py \
  --base-url https://dansarmiento.github.io/ClinicAtlas/
```

Expected passing checks (`4/4`):
1. `index_html_and_csp`: `HTTP 200`, `<meta http-equiv="Content-Security-Policy">` with `default-src 'self'`, `0` external CDN tags.
2. `release_manifest_seal`: `HTTP 200`, `total_files=1525`, exact `manifest_sha256` and `bundle_tree_sha256` match.
3. `pmtiles_http_206_range`: strict **`HTTP 206 Partial Content`**, `Content-Range: bytes 0-16383/80082058`, `16,384` bytes, magic header `b"PMTiles"`.
4. `sample_assets_and_shards`: `assets/app.js`, `C4` (`500` features), sample `C5` (`3` isochrones), and sample `C6b` (`15` routes) all `HTTP 200`.

---

## 4. Finalizing `docs/milestones/M6_receipt.md`
Once Steps 3.1–3.7 succeed cleanly in the Native Terminal:
- Record the verbatim outputs of `clinic-atlas-g1 --milestone M5`, `clinic-atlas-g4 --cohort prod`, GitHub Actions `ci.yml` & `deploy-pages.yml` run URLs/statuses, `gh release view v1.0.0`, and `scripts/smoke_live_site.py --base-url https://dansarmiento.github.io/ClinicAtlas/` into `docs/milestones/M6_receipt.md`.
- Confirm zero heavy scratch artifacts were ever staged into the Git working tree (`git status --short`).
