"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const root = path.resolve(__dirname, "../..");
require(path.join(root, "preview_wasm/js/lvgl_preview_runtime.js"));
const Runtime = globalThis.LvglPreviewRuntime;

/* lv_text_align_t: AUTO, LEFT, CENTER, RIGHT (lv_text.h). */
const LV_TEXT_ALIGN = { auto: 0, left: 1, center: 2, right: 3 };

function styleCalls(ops) {
  const calls = [];
  const runtime = new Runtime();
  runtime.module = { _js_preview_host_set_style: (...args) => { calls.push(args); return 0; } };
  runtime.host = 1;
  runtime.generation = 1;
  for (const op of ops) runtime._applyOp({ op: "apply_style", handle: 1, part: "main", state: "default", ...op });
  return calls;
}

test("text_align reaches the kernel as lv_text_align_t, with or without the program's value_code", () => {
  for (const [name, code] of Object.entries(LV_TEXT_ALIGN)) {
    const [withCode] = styleCalls([{ name: "text_align", value: name, value_code: code }]);
    const [withoutCode] = styleCalls([{ name: "text_align", value: name }]);
    assert.equal(withCode[4], code, name);
    assert.equal(withoutCode[4], code, name);
  }
});

test("the real LVGL preview places left, center and right text where the device does", async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const runtime = new Runtime();
  runtime.module = await require(path.join(dist, "lvgl_preview.js"))({ locateFile: name => path.join(dist, name) });
  const W = 200, H = 120;
  const names = ["auto", "left", "center", "right"];
  const ops = [{ op: "reset" }];
  names.forEach((name, i) => {
    const handle = i + 1;
    ops.push({ op: "create", handle, kind: "label", object_id: name }, { op: "attach", handle, parent: 0 },
      { op: "set_geometry", handle, x: 0, y: 30 * i, w: W, h: 24 }, { op: "set_text", handle, text: "IIII" },
      { op: "apply_style", handle, name: "text_align", value: name, value_code: LV_TEXT_ALIGN[name], part: "main", state: "default" });
  });
  ops.push({ op: "commit" });
  try {
    await runtime.applyProgram({ version: 2, generation: 1, screen: { width: W, height: H }, initial_page: "main", ops });
    const frame = runtime.copyFrame();
    const inkX = (row) => {
      const xs = [];
      for (let y = 30 * row; y < 30 * row + 24; y++) {
        for (let x = 0; x < W; x++) {
          const p = (y * W + x) * 4;
          if (frame[p] < 128 && frame[p + 1] < 128 && frame[p + 2] < 128) xs.push(x);
        }
      }
      return xs.length ? (Math.min(...xs) + Math.max(...xs)) / 2 : -1;
    };
    const [auto, left, center, right] = names.map((_, i) => inkX(i));
    assert.ok(left >= 0 && left < W / 4, `left text near the left edge (${left})`);
    assert.ok(Math.abs(center - W / 2) < 8, `center text centred (${center})`);
    assert.ok(right > (3 * W) / 4, `right text near the right edge (${right})`);
    assert.equal(auto, left, "auto is left for left-to-right text");
  } finally { runtime.destroy(); }
});
