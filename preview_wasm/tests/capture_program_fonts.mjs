/* PreviewProgram + load_font → 固定帧 RGBA（供字库 e2e；本地目录用 fs，不依赖 file:// fetch）。 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(here, "..", "dist");
const programPath = process.argv[2];
const output = process.argv[3] || path.join(here, "wasm_program.rgba");
const fontDir = process.argv[4] || "";
if (!programPath) {
  console.error("usage: node capture_program_fonts.mjs <program.json> [out.rgba] [fontDir]");
  process.exit(2);
}
const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));
const program = JSON.parse(fs.readFileSync(programPath, "utf8"));
const runtime = new globalThis.LvglPreviewRuntime({
  readFontBytes: (asset) => {
    const file = path.join(fontDir || ".", String(asset || ""));
    return fs.readFileSync(file);
  },
});
runtime.module = await createLvglPreview({ locateFile: (name) => path.join(dist, name) });
const result = await runtime.applyProgram(program);
if (result.mode !== "wasm" || result.warnings?.length) {
  throw new Error("WASM program failed to load the supplied font: " + JSON.stringify(result.warnings));
}
runtime.module._js_preview_host_tick(runtime.host, 32);
runtime.module._js_preview_host_commit(runtime.host, program.generation || 1);
fs.writeFileSync(output, Buffer.from(runtime.copyFrame()));
runtime.destroy();
