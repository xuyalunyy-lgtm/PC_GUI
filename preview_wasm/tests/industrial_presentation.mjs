/* Replay two exported pages on the shipped kernel, including a failed candidate route. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const dist = fileURLToPath(new URL("../dist/", import.meta.url));
const require = createRequire(import.meta.url);
const create = require(path.join(dist, "lvgl_preview.js"));
require(path.join(dist, "lvgl_preview_runtime.js"));
const [processPath, setupPath, output] = process.argv.slice(2);
const [first, second] = [processPath, setupPath].map(p => JSON.parse(fs.readFileSync(p, "utf8")));
const r = new globalThis.LvglPreviewRuntime();
const m = r.module = await create({ locateFile: f => path.join(dist, f) });
assert.equal(m._js_preview_color_depth(), 16);
const rgb565 = hex => {
  const [r, g, b] = Buffer.from(hex, "hex");
  return Buffer.from([(r & 248) | r >> 5, (g & 252) | g >> 6, (b & 248) | b >> 5]).toString("hex");
};
const opts = { interactive: true, runEpoch: 1 };
// A resource that fails to load is only a warning in the runtime; here it must fail the run.
const clean = result => { assert.deepEqual(result.warnings, []); return result; };
const enter = { ...opts, entering: true, resetInput: true };
const status = () => m._js_preview_overlay_visible(r.host, 0, -1);
const modal = () => m._js_preview_overlay_visible(r.host, 2, -1);
const toast = () => m._js_preview_overlay_visible(r.host, 3, -1);
const tick = ms => {
  for (let t = 0; t < ms; t += 16) m._js_preview_host_tick(r.host, Math.min(ms - t, 16));
  m._js_preview_host_commit(r.host, r.generation);
};
const pixel = (x, y) => Buffer.from(r.copyFrame().slice((320*y+x)*4, (320*y+x)*4+3)).toString("hex");
const crop = (x, y, w, h) => {
  const frame = Buffer.from(r.copyFrame());
  return Buffer.concat(Array.from({length: h}, (_, row) => frame.subarray(((y+row)*320+x)*4, ((y+row)*320+x+w)*4)));
};
const click = (x, y) => {
  r.setPointer(x, y, true);
  tick(32);
  r.setPointer(x, y, false);
  tick(32);
  return r.pollEvents();
};
let mounted = 0, transfers = 0;
for (const [name, count] of [["_js_preview_overlay_mount", () => mounted++], ["_js_preview_overlay_transfer", () => transfers++]]) {
  const original = m[name];
  m[name] = (...args) => { count(); return original(...args); };
}
clean(await r.applyProgram(first, enter));
const coord = m._malloc(4);
const readingX = () => {
  assert.equal(m._js_preview_host_get_coords(r.host, first.handles.reading, coord, 0, 0, 0), 1);
  return m.HEAP32[coord >> 2];
};
assert.equal(readingX(), -40);
tick(64);
assert.ok(readingX() > -40 && readingX() < 16);
assert.equal(pixel(35, 92), rgb565("eff3f6"));
tick(350);
assert.equal(readingX(), 16);
m._free(coord);
assert.equal(pixel(3, 8), rgb565("176488"));
for (let i = 0; i < 100; ++i) assert.ok(r.setTheme(["light", "contrast", "dark"][i % 3]));
r.setTheme("dark");
tick(20);
assert.equal(pixel(3, 8), rgb565("335568"));
assert.equal(pixel(4, 123), rgb565("182128"));
assert.equal(pixel(60, 112), rgb565("63d4bf"));
assert.ok(crop(194, 30, 100, 48).includes(Buffer.from(rgb565("63d4bf") + "ff", "hex")));
fs.writeFileSync(path.join(output, "wasm-process.rgba"), r.copyFrame());
const fullReading = crop(16, 34, 160, 40);
const dataOp = {...first.ops.find(op => op.op === "set_value" && op.handle === first.handles.pressure), value: 71};
const updated = {...first, generation: 2, ops: first.ops.map(op => op.op === dataOp.op && op.handle === dataOp.handle ? dataOp : op)};
clean(await r.applyDelta({kind: "hot", base_generation: 1, generation: 2, ops: [dataOp]}, updated, opts));
tick(32);
assert.notDeepEqual(crop(16, 34, 160, 40), fullReading);
tick(128);
const halfway = crop(16, 34, 160, 40);
clean(await r.applyDelta({kind: "hot", base_generation: 2, generation: 3, ops: [dataOp]}, {...updated, generation: 3}, opts));
assert.deepEqual(crop(16, 34, 160, 40), halfway);
tick(150);
assert.deepEqual(crop(16, 34, 160, 40), fullReading);
r.setFocusChain(first, "alarm_button");
click(48, 165);
assert.equal(modal(), 1);
assert.equal(r.focusedId(), "");
assert.ok(!click(222, 174).some(e => e.id === "settings"));
r.setOverlay("saved", true);
tick(1216);
assert.equal(toast(), 0);
assert.equal(modal(), 1);
const host = r.host;
const commit = m._js_preview_host_commit;
m._js_preview_host_commit = () => -5;
await assert.rejects(r.applyProgram(second, enter));
m._js_preview_host_commit = commit;
assert.equal(r.host, host);
assert.equal(modal(), 1);
assert.equal(transfers, 2);
r.setOverlay("alarm", false);
assert.equal(r.focusedId(), "alarm_button");
r.setOverlay("status", false);
assert.equal(status(), 0);
r.setOverlay("alarm", true);
clean(await r.applyProgram(second, {...enter, transition: {type: "move_left", duration_ms: 180}}));
assert.equal(transfers, 3);
assert.equal(mounted, 4);
assert.equal(modal(), 0);
assert.equal(status(), 0);
r.setOverlay("status", true);
for (let t = 0; t < 200; t += 20) {
  tick(20);
  assert.equal(pixel(3, 8), rgb565("335568"));
}
assert.equal(pixel(42, 109), rgb565("955d2d"));
r.setTheme("contrast");
tick(32);
assert.equal(pixel(42, 109), rgb565("955d2d"));
r.setTheme("dark");
r.setFocusChain(second, "setpoint");
r.setEncoderEditing(true);
const key = code => { r.setKey(code, true); tick(32); r.setKey(code, false); tick(32); };
key(r.constructor.LV_KEY.LEFT);
key(r.constructor.LV_KEY.UP);
assert.equal(r.getValue("setpoint"), 694);
r.setEncoderEditing(false, 684);
assert.equal(r.getValue("setpoint"), 684);
r.setFocusChain({ops: []});
// Restore the initial selected digit as well as the value for a static frame comparison.
clean(await r.applyProgram({...second, generation: 5}, enter));
r.setFocusChain({ops: []});
tick(50);
assert.equal(pixel(3, 8), rgb565("335568"));
fs.writeFileSync(path.join(output, "wasm-setup.rgba"), r.copyFrame());
assert.ok(click(220, 230).some(e => e.overlayRoute === "setup"));
r.destroy();
console.log("PASS: palette and instance pixels, mask and focus, toast, rollback, retained bars, transition frames and digit editing");
