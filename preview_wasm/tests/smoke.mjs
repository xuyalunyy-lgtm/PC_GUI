/* 使用最终 dist 产物执行无浏览器冒烟，确保 framebuffer 不是空壳。 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(here, "..", "dist");
const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));

const runtime = new globalThis.LvglPreviewRuntime({
  wasmUrl: path.join(dist, "lvgl_preview.wasm"),
});
runtime.module = await createLvglPreview({
  locateFile: (name) => name.endsWith(".wasm") ? path.join(dist, name) : name,
});
await runtime.applyProgram({
  version: 2,
  generation: 1,
  screen: { width: 160, height: 80 },
  initial_page: "main",
  pages: ["main"],
  unsupported: [],
  ops: [
    { op: "reset", generation: 1 },
    { op: "create", handle: 1, kind: "button", object_id: "ok" },
    { op: "attach", handle: 1, parent: 0 },
    { op: "set_geometry", handle: 1, x: { kind: "px", value: 20 }, y: { kind: "px", value: 20 }, w: { kind: "px", value: 120 }, h: { kind: "px", value: 40 } },
    { op: "set_text", handle: 1, text: "LVGL WASM", role: "button_label" },
    { op: "apply_style", handle: 1, name: "bg_color", value: { kind: "color", rgb: 0x3478c9 }, part: "main", state: "default" },
    { op: "show", handle: 1 },
    { op: "commit" },
  ],
});
runtime.module._js_preview_host_tick(runtime.host, 32);
runtime.module._js_preview_host_commit(runtime.host, 1);
const frame = runtime.copyFrame();
if (!frame || frame.length !== 160 * 80 * 4) throw new Error("framebuffer size mismatch");
const colors = new Set();
for (let i = 0; i < frame.length; i += 4) colors.add(`${frame[i]},${frame[i + 1]},${frame[i + 2]}`);
if (colors.size < 4) throw new Error(`framebuffer appears blank: ${colors.size} colors`);

// 第二页逐个创建能力矩阵中的 24 类控件，任何 creator 缺失都会立即失败。
const widgetKinds = Object.keys(globalThis.LvglPreviewRuntime.WIDGET);
if (widgetKinds.length !== 24) throw new Error(`widget registry mismatch: ${widgetKinds.length}`);
const galleryOps = [{ op: "reset", generation: 2 }];
widgetKinds.forEach((kind, index) => {
  const handle = index + 1;
  const column = index % 6;
  const row = Math.floor(index / 6);
  galleryOps.push(
    { op: "create", handle, kind, object_id: `gallery_${kind}` },
    { op: "attach", handle, parent: 0 },
    { op: "set_geometry", handle,
      x: { kind: "px", value: column * 98 + 2 }, y: { kind: "px", value: row * 98 + 2 },
      w: { kind: "px", value: 92 }, h: { kind: "px", value: 92 } },
  );
  if (kind !== "keyboard") galleryOps.push({ op: "show", handle });
  if (kind === "dropdown" || kind === "roller") {
    galleryOps.push({ op: "set_options", handle, text: "A\nB\nC" }, { op: "set_value", handle, value: 2 });
  }
  if (kind === "led") galleryOps.push({ op: "set_state", handle, checked: true });
});
galleryOps.push({ op: "commit" });
await runtime.applyProgram({
  version: 2, generation: 2, screen: { width: 590, height: 394 },
  initial_page: "gallery", pages: ["gallery"], unsupported: [], ops: galleryOps,
});
const galleryFrame = runtime.copyFrame();
for (const [kind, expected] of [["led", 1], ["dropdown", 2], ["roller", 2]]) {
  const handle = widgetKinds.indexOf(kind) + 1;
  const actual = runtime.module._js_preview_host_get_value(runtime.host, handle);
  if (actual !== expected) throw new Error(`Incorrect ${kind} state after replay: ${actual}`);
}
for (const kind of ["led", "switch", "checkbox"]) {
  const handle = widgetKinds.indexOf(kind) + 1;
  for (const value of ["1", "0"]) {
    if (!runtime.setTransientProperty(`gallery_${kind}`, "value", value)
        || runtime.module._js_preview_host_get_value(runtime.host, handle) !== Number(value)) {
      throw new Error(`Incorrect ${kind} state after setting numeric value ${value}`);
    }
  }
}
if (!galleryFrame || galleryFrame.length !== 590 * 394 * 4) throw new Error("gallery framebuffer size mismatch");

// 直接喂入一个 1×1 GIF，验证走的是 LVGL GIF decoder，而不是浏览器首帧占位。
await runtime.applyProgram({
  version: 2, generation: 3, screen: { width: 80, height: 60 },
  initial_page: "gif", pages: ["gif"], unsupported: [], ops: [
    { op: "reset", generation: 3 },
    { op: "create", handle: 1, kind: "image", object_id: "gif" },
    { op: "attach", handle: 1, parent: 0 },
    { op: "set_geometry", handle: 1, x: { kind: "px", value: 0 }, y: { kind: "px", value: 0 }, w: { kind: "px", value: 80 }, h: { kind: "px", value: 60 } },
    { op: "show", handle: 1 }, { op: "commit" },
  ],
});
const gif = Buffer.from("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==", "base64");
const gifPtr = runtime.module._malloc(gif.length);
runtime.module.HEAPU8.set(gif, gifPtr);
const gifResult = runtime.module._js_preview_host_set_image_gif(runtime.host, 3, 1, gifPtr, gif.length, 0);
runtime.module._free(gifPtr);
if (gifResult !== 0) throw new Error(`LVGL GIF decoder failed: ${gifResult}`);

console.log(JSON.stringify({ ok: true, width: 160, height: 80, colors: colors.size, widgets: widgetKinds.length, gif: true }));
runtime.destroy();
