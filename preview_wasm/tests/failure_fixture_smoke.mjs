import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(here, "..", "dist");
const program = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));
const runtime = new globalThis.LvglPreviewRuntime();
runtime.module = await createLvglPreview({ locateFile: (name) => path.join(dist, name) });
const first = await runtime.applyProgram(program);
const stale = await runtime.applyProgram({ ...program, generation: 1 });
const warnings = (first && first.warnings) || [];
const assetErrors = (((first && first.diagnostics) || {}).assets || {}).errors || [];
const soft = warnings.length > 0 || assetErrors.length > 0;
const ok = first && first.mode === "wasm" && stale && stale.mode === "stale" && soft;
console.log(JSON.stringify({
  ok,
  soft,
  warnings: warnings.length,
  asset_errors: assetErrors.length,
  diagnostics: first.diagnostics || null,
}));
runtime.destroy();
process.exit(ok ? 0 : 1);
