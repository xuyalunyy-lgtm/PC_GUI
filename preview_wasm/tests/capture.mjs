/* 与 native_capture.c 使用同一语义，输出 WASM 原始 RGBA。 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const release = process.argv[3] || "9.5.0";
const legacy = release === "8.4.0";
const dist = path.resolve(here, "..", "dist", legacy ? "lvgl8" : ".");
const output = process.argv[2] || path.join(here, "wasm.rgba");
const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis[legacy ? "createLvglPreview8" : "createLvglPreview"] = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));
const runtime = new globalThis.LvglPreviewRuntime({ lvglRelease: release, wasmUrl: path.join(dist, "lvgl_preview.wasm") });
if (!await runtime.load()) throw new Error("Could not start LVGL " + release);
await runtime.applyProgram({
  version: 2, generation: 1, screen: { width: 160, height: 80 },
  initial_page: "main", pages: ["main"], unsupported: [],
  ops: [
    { op: "reset", code: 0, generation: 1 },
    { op: "create", code: 3, handle: 1, kind: "button", kind_code: 1 },
    { op: "attach", code: 4, handle: 1, parent: 0 },
    { op: "set_geometry", code: 5, handle: 1, x: { kind: "px", value: 20 }, y: { kind: "px", value: 20 }, w: { kind: "px", value: 120 }, h: { kind: "px", value: 40 } },
    { op: "set_text", code: 6, handle: 1, text: "LVGL WASM", role: "button_label" },
    { op: "apply_style", code: 10, handle: 1, name: "bg_color", style_code: 0, value: { kind: "color", rgb: 0x3478c9 }, part: "main", part_code: 0, state: "default", state_code: 0 },
    { op: "show", code: 17, handle: 1 }, { op: "commit", code: 20 },
  ],
});
runtime.module._js_preview_host_tick(runtime.host, 32);
runtime.module._js_preview_host_commit(runtime.host, 1);
fs.writeFileSync(output, Buffer.from(runtime.copyFrame()));
runtime.destroy();

