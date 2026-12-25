/* Missing-resource soft failure and stale-generation discard, with images read
 * from --asset-dir. The warning must be the real missing-file error: without a
 * loader Node fails on the relative asset URL instead, which would satisfy a
 * "some warning" check for any asset, present or not. */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { assetReader, disableFetch } from "./asset_dir.mjs";

// A packaged image that must load without warnings, as the positive control.
const CONTROL_ASSET = "placeholder.png";

const here = path.dirname(fileURLToPath(import.meta.url));

const [programPath, flag, assetDir] = process.argv.slice(2);
if (!programPath || flag !== "--asset-dir" || !assetDir) {
  console.error("usage: node failure_fixture_smoke.mjs <program.json> --asset-dir DIR");
  process.exit(2);
}
disableFetch("pass --asset-dir");
const program = JSON.parse(fs.readFileSync(programPath, "utf8"));
const require = createRequire(import.meta.url);
const release = program.lvgl_release || (String(program.lvgl_version) === "8" ? "8.4.0" : "9.5.0");
const legacy = release === "8.4.0";
const dist = path.resolve(here, "..", "dist", legacy ? "lvgl8" : ".");
globalThis[legacy ? "createLvglPreview8" : "createLvglPreview"] = require(path.join(dist, "lvgl_preview.js"));
require(path.join(dist, "lvgl_preview_runtime.js"));
const runtime = new globalThis.LvglPreviewRuntime({
  lvglRelease: release, wasmUrl: path.join(dist, "lvgl_preview.wasm"),
  readAssetBytes: assetDir ? assetReader(assetDir) : undefined });
if (!await runtime.load()) throw new Error("Failed to load LVGL " + release);
const missing = program.ops.find((op) => op.op === "load_image").asset;
const first = await runtime.applyProgram(program);
const stale = await runtime.applyProgram({ ...program, generation: 1 });
const warnings = (first && first.warnings) || [];
const assetErrors = (((first && first.diagnostics) || {}).assets || {}).errors || [];
const soft = warnings.length > 0 || assetErrors.length > 0;
const genuine = warnings.length === 1 && warnings[0].asset === missing
  && /ENOENT/.test(warnings[0].message) && warnings[0].message.includes(missing);

const control = new globalThis.LvglPreviewRuntime({ readAssetBytes: assetReader(assetDir) });
control.module = runtime.module;
const present = await control.applyProgram({
  ...program,
  ops: program.ops.map((op) => op.op === "load_image" ? { ...op, asset: CONTROL_ASSET } : op),
});
const controlReady = control.getAssetDiagnostics().entries
  .some((entry) => entry.path === CONTROL_ASSET && entry.status === "ready");
const controlClean = present.mode === "wasm" && present.warnings.length === 0 && controlReady;
control.destroy();

const ok = first && first.mode === "wasm" && stale && stale.mode === "stale" && soft && genuine && controlClean;
console.log(JSON.stringify({
  ok,
  soft,
  genuine_missing_file: genuine,
  control_clean: controlClean,
  warnings: warnings.length,
  warning: warnings[0] ? warnings[0].message : "",
  control_warnings: present.warnings.length,
  asset_errors: assetErrors.length,
  diagnostics: first.diagnostics || null,
}));
runtime.destroy();
process.exit(ok ? 0 : 1);
