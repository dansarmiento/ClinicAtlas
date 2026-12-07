import { copyFileSync, mkdirSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const webDir = path.resolve(__dirname, "..");
const distDir = path.join(webDir, "dist");
const assetsDir = path.join(distDir, "assets");

rmSync(distDir, { recursive: true, force: true });
mkdirSync(assetsDir, { recursive: true });

await esbuild.build({
  entryPoints: [path.join(webDir, "src", "main.ts")],
  outfile: path.join(assetsDir, "app.js"),
  bundle: true,
  minify: true,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  legalComments: "none",
  sourcemap: false,
  logLevel: "info",
});

await esbuild.build({
  entryPoints: [path.join(webDir, "node_modules", "maplibre-gl", "dist", "maplibre-gl-worker.mjs")],
  outfile: path.join(assetsDir, "maplibre-gl-worker.js"),
  bundle: true,
  minify: true,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  legalComments: "none",
  sourcemap: false,
  logLevel: "info",
});

copyFileSync(path.join(webDir, "index.html"), path.join(distDir, "index.html"));
console.log("Built web/dist/ offline bundle (app.js, app.css, maplibre-gl-worker.js, index.html).");
