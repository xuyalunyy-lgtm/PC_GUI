/* 通用：对任意 PreviewProgram JSON 截取 WASM 固定帧 RGBA。
 * Images are read from --asset-dir. Any asset failure exits 3, so a capture
 * cannot silently show an empty image widget. --ticks writes <out>_t<ms>.rgba at each checkpoint; --step
 * advances time in slices because LVGL's GIF timer plays at most one frame per
 * timer run, so a single large tick would show the wrong frame. */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { assetReader, disableFetch } from "./asset_dir.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));

const positional = [];
let assetDir = "", fontDir = "", checkpoints = null, step = 0, badArgument = false;
const args = process.argv.slice(2);
for (let i = 0; i < args.length; i++) {
  const arg = args[i];
  if (arg === "--asset-dir") assetDir = args[++i];
  else if (arg === "--font-dir") fontDir = args[++i];
  else if (arg === "--ticks") checkpoints = String(args[++i]).split(",").map(Number);
  else if (arg === "--step") step = Number(args[++i]);
  else if (arg.startsWith("--")) badArgument = true;
  else positional.push(arg);
}
const [programPath, output = path.join(here, "wasm_program.rgba"), tickArg] = positional;
const tickMs = Number(tickArg || 32) || 32;
const increasing = (list) => list.every((value, index) =>
  Number.isInteger(value) && (index ? value > list[index - 1] : value >= 0));
if (!programPath || badArgument || assetDir === undefined || (checkpoints && !increasing(checkpoints))
    || !Number.isInteger(step) || step < 0) {
  console.error("usage: node capture_program.mjs <program.json> [out.rgba] [tick_ms] [--asset-dir DIR] [--font-dir DIR]"
    + " [--ticks MS,MS,...] [--step MS]");
  process.exit(2);
}
disableFetch("pass --asset-dir");
const require = createRequire(import.meta.url);
const program = JSON.parse(fs.readFileSync(programPath, "utf8"));
const release = program.lvgl_release || (String(program.lvgl_version) === "8" ? "8.4.0" : "9.5.0");
const legacy = release === "8.4.0";
const dist = path.resolve(here, "..", "dist", legacy ? "lvgl8" : ".");
globalThis[legacy ? "createLvglPreview8" : "createLvglPreview"] = require(path.join(dist, "lvgl_preview.js"));
require(path.join(dist, "lvgl_preview_runtime.js"));
const runtime = new globalThis.LvglPreviewRuntime({
  lvglRelease: release, wasmUrl: path.join(dist, "lvgl_preview.wasm"),
  readFontBytes: fontDir ? assetReader(fontDir) : undefined,
  readAssetBytes: assetDir ? assetReader(assetDir) : undefined });
if (!await runtime.load()) throw new Error("Failed to load LVGL " + release);
const result = await runtime.applyProgram(program);
if (result.mode !== "wasm") {
  console.error(`program was not rendered by WASM (mode ${result.mode})`);
  runtime.destroy();
  process.exit(3);
}
const assets = runtime.getAssetDiagnostics();
const notReady = program.ops.filter((op) => op.op === "load_image").map((op) => op.asset)
  .filter((asset) => !assets.entries.some((entry) => entry.path === asset && entry.status === "ready"));
if (result.warnings.length || assets.errors.length || notReady.length) {
  console.error("ASSET_LOAD_FAILED " + JSON.stringify({
    warnings: result.warnings, asset_errors: assets.errors, not_ready: notReady,
  }));
  runtime.destroy();
  process.exit(3);
}
if (program._fixture?.focused_widget) {
  runtime.setFocusChain(program);
  if (runtime.focusedId() !== program._fixture.focused_widget) throw new Error("wrong LVGL group focus");
}
let elapsed = 0;
for (const at of checkpoints || [tickMs]) {
  while (elapsed < at) {
    const delta = step ? Math.min(step, at - elapsed) : at - elapsed;
    runtime.module._js_preview_host_tick(runtime.host, delta);
    elapsed += delta;
  }
  runtime.module._js_preview_host_commit(runtime.host, program.generation || 1);
  const target = checkpoints ? output.replace(/(\.rgba)?$/, `_t${at}.rgba`) : output;
  fs.writeFileSync(target, Buffer.from(runtime.copyFrame()));
}
runtime.destroy();
