/* 通用：对任意 PreviewProgram JSON 截取 WASM 固定帧 RGBA。 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(here, "..", "dist");
const programPath = process.argv[2];
const output = process.argv[3] || path.join(here, "wasm_program.rgba");
const tickMs = Number(process.argv[4] || 32) || 32;
if (!programPath) {
  console.error("usage: node capture_program.mjs <program.json> [out.rgba] [tick_ms]");
  process.exit(2);
}
const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));
const program = JSON.parse(fs.readFileSync(programPath, "utf8"));
const runtime = new globalThis.LvglPreviewRuntime();
runtime.module = await createLvglPreview({ locateFile: (name) => path.join(dist, name) });
await runtime.applyProgram(program);
if (program._fixture?.focused_widget) {
  runtime.setFocusChain(program);
  if (runtime.focusedId() !== program._fixture.focused_widget) throw new Error("wrong LVGL group focus");
}
runtime.module._js_preview_host_tick(runtime.host, tickMs);
runtime.module._js_preview_host_commit(runtime.host, program.generation || 1);
fs.writeFileSync(output, Buffer.from(runtime.copyFrame()));
runtime.destroy();
