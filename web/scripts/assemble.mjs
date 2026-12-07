import { createHash } from "node:crypto";
import {
  cpSync,
  existsSync,
  linkSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  copyFileSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const webDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(webDir, "..");

function parseCohortArg(argv) {
  let cohort = "mini";
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === "--cohort") {
      const value = argv[i + 1];
      if (value !== "mini" && value !== "prod") {
        throw new Error(`Invalid --cohort '${String(value)}'. Expected 'mini' or 'prod'.`);
      }
      cohort = value;
      i += 1;
    }
  }
  return cohort;
}

function isInsideRepo(candidate, root) {
  const rel = path.relative(root, candidate);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function resolveScratchDir() {
  const raw = process.env.CLINIC_ATLAS_SCRATCH_DIR?.trim();
  const base = raw && raw.length > 0 ? raw : path.join(os.homedir(), "Developer", "ClinicAtlas-scratch");
  const resolved = path.resolve(base);
  if (isInsideRepo(resolved, repoRoot)) {
    throw new Error(`Scratch directory '${resolved}' must reside strictly outside Git repo '${repoRoot}'.`);
  }
  return resolved;
}

function hardlinkOrCopy(src, dst) {
  mkdirSync(path.dirname(dst), { recursive: true });
  try {
    linkSync(src, dst);
  } catch {
    copyFileSync(src, dst);
  }
}

function sha256File(filePath) {
  return createHash("sha256").update(readFileSync(filePath)).digest("hex");
}

function collectReleaseFiles(bundleRoot) {
  const entries = [];
  const stack = [bundleRoot];
  while (stack.length > 0) {
    const cur = stack.pop();
    if (!cur) continue;
    for (const entry of readdirSync(cur, { withFileTypes: true })) {
      const full = path.join(cur, entry.name);
      if (entry.isDirectory()) {
        stack.push(full);
      } else if (entry.isFile()) {
        const relpath = path.relative(bundleRoot, full).split(path.sep).join("/");
        if (relpath === "release_manifest.json") continue;
        entries.push({
          relpath,
          bytes: statSync(full).size,
          sha256: sha256File(full),
        });
      }
    }
  }
  entries.sort((a, b) => (a.relpath < b.relpath ? -1 : a.relpath > b.relpath ? 1 : 0));
  return entries;
}

function sumTreeStats(dir) {
  let files = 0;
  let totalBytes = 0;
  const stack = [dir];
  while (stack.length > 0) {
    const cur = stack.pop();
    if (!cur) continue;
    for (const entry of readdirSync(cur, { withFileTypes: true })) {
      const full = path.join(cur, entry.name);
      if (entry.isDirectory()) {
        stack.push(full);
      } else if (entry.isFile()) {
        files += 1;
        totalBytes += statSync(full).size;
      }
    }
  }
  return { files, totalBytes };
}

const cohort = parseCohortArg(process.argv.slice(2));
const scratchDir = resolveScratchDir();
const distDir = path.join(webDir, "dist");
const styleSrc = path.join(repoRoot, "data", "spatial", "basemap", "style.json");
const basemapDir = path.join(scratchDir, "basemap");
const couplingDir = path.join(scratchDir, "coupling", cohort);
const bundleDir = path.join(scratchDir, "web_bundle", cohort);

if (isInsideRepo(bundleDir, repoRoot)) {
  throw new Error(`Target bundle '${bundleDir}' must reside strictly outside Git repo.`);
}

const requiredPaths = [
  path.join(distDir, "index.html"),
  path.join(distDir, "assets", "app.js"),
  path.join(distDir, "assets", "app.css"),
  path.join(distDir, "assets", "maplibre-gl-worker.js"),
  styleSrc,
  path.join(basemapDir, "la_mainland.pmtiles"),
  path.join(basemapDir, "glyphs"),
  path.join(basemapDir, "sprites"),
  path.join(couplingDir, "c4_clinic_summary.geojson"),
  path.join(couplingDir, "c5"),
  path.join(couplingDir, "c6a_peer_matrix.json"),
  path.join(couplingDir, "c6b"),
  path.join(couplingDir, "build_manifest.json"),
];
for (const req of requiredPaths) {
  if (!existsSync(req)) {
    throw new Error(`Missing required build/scratch input: ${req}`);
  }
}

rmSync(bundleDir, { recursive: true, force: true });
mkdirSync(bundleDir, { recursive: true });

cpSync(distDir, bundleDir, { recursive: true });

const outBasemap = path.join(bundleDir, "basemap");
mkdirSync(outBasemap, { recursive: true });
copyFileSync(styleSrc, path.join(outBasemap, "style.json"));
hardlinkOrCopy(path.join(basemapDir, "la_mainland.pmtiles"), path.join(outBasemap, "la_mainland.pmtiles"));
cpSync(path.join(basemapDir, "glyphs"), path.join(outBasemap, "glyphs"), { recursive: true });
cpSync(path.join(basemapDir, "sprites"), path.join(outBasemap, "sprites"), { recursive: true });

const outData = path.join(bundleDir, "data");
mkdirSync(outData, { recursive: true });
copyFileSync(path.join(couplingDir, "c4_clinic_summary.geojson"), path.join(outData, "c4_clinic_summary.geojson"));
copyFileSync(path.join(couplingDir, "c6a_peer_matrix.json"), path.join(outData, "c6a_peer_matrix.json"));
copyFileSync(path.join(couplingDir, "build_manifest.json"), path.join(outData, "build_manifest.json"));
cpSync(path.join(couplingDir, "c5"), path.join(outData, "c5"), { recursive: true });
cpSync(path.join(couplingDir, "c6b"), path.join(outData, "c6b"), { recursive: true });

const inputLockPath = path.join(repoRoot, "manifests", "input_lock.json");
const inputLockRaw = readFileSync(inputLockPath);
const inputLockJson = JSON.parse(inputLockRaw.toString("utf8"));
const inputLockSha256 = createHash("sha256").update(inputLockRaw).digest("hex");
const couplingBuildManifestSha256 = sha256File(path.join(outData, "build_manifest.json"));

const releaseFiles = collectReleaseFiles(bundleDir);
const totalBytesExcludingManifest = releaseFiles.reduce((acc, item) => acc + item.bytes, 0);
const treeLines = releaseFiles.map((item) => `${item.sha256}  ${item.relpath}\n`).join("");
const bundleTreeSha256 = createHash("sha256").update(treeLines, "utf8").digest("hex");

const releaseManifest = {
  bundle_tree_sha256: bundleTreeSha256,
  cohort_mode: cohort,
  coupling_build_manifest_sha256: couplingBuildManifestSha256,
  files: releaseFiles,
  input_lock_sha256: inputLockSha256,
  reference_cutoff_date: inputLockJson.reference_cutoff_date,
  run_seed_master: inputLockJson.run_seed_master,
  schema_version: "1.0",
  thread_pool_size: inputLockJson.thread_pool_size,
  total_bytes_excluding_manifest: totalBytesExcludingManifest,
  total_files: releaseFiles.length,
};
writeFileSync(
  path.join(bundleDir, "release_manifest.json"),
  `${JSON.stringify(releaseManifest, null, 2)}\n`,
  "utf8",
);

const { files, totalBytes } = sumTreeStats(bundleDir);
console.log(
  `Assembled ClinicAtlas static bundle (cohort=${cohort}): files=${files}, total_bytes=${totalBytes}, bundle_tree_sha256=${bundleTreeSha256} -> $CLINIC_ATLAS_SCRATCH_DIR/web_bundle/${cohort}`
);
