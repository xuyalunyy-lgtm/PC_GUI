"use strict";

/* The real LVGL preview models the device's font/text inheritance, framed
 * containers and the arc value label (codegen/framed.py, preview_program.py). */
const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const root = path.resolve(__dirname, "../..");
const dist = path.join(root, "preview_wasm/dist");
require(path.join(root, "preview_wasm/js/lvgl_preview_runtime.js"));
const Runtime = globalThis.LvglPreviewRuntime;

const W = 240, H = 200;
const style = (handle, name, value, extra) => ({ op: "apply_style", handle, name, value, part: "main", state: "default", ...extra });
const color = (rgb) => ({ kind: "color", rgb });
const widget = (handle, kind, parent, x, y, w, h, extra = []) => [
  { op: "create", handle, kind, object_id: kind + handle }, { op: "attach", handle, parent },
  { op: "set_geometry", handle, x, y, w, h }, ...extra, { op: "show", handle },
];

async function render(ops, before) {
  const runtime = new Runtime();
  runtime.module = await require(path.join(dist, "lvgl_preview.js"))({ locateFile: (name) => path.join(dist, name) });
  await runtime.applyProgram({ version: 2, generation: 1, screen: { width: W, height: H }, initial_page: "main",
    ops: [{ op: "reset" }, ...ops, { op: "commit" }] });
  if (before) await before(runtime);
  return runtime;
}

/* Bounding box of the pixels in [x0,x1)×[y0,y1) that match ``hit``. */
function ink(frame, [x0, y0, x1, y1], hit) {
  let left = Infinity, top = Infinity, right = -1, bottom = -1;
  for (let y = y0; y < y1; y++) {
    for (let x = x0; x < x1; x++) {
      const p = (y * W + x) * 4;
      if (hit(frame[p], frame[p + 1], frame[p + 2])) {
        left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y);
      }
    }
  }
  return right < 0 ? null : { left, top, width: right - left + 1, height: bottom - top + 1 };
}
const dark = (r, g, b) => r < 100 && g < 100 && b < 100;
const red = (r, g, b) => r > 150 && g < 90 && b < 90;

test("widgets inherit the page font; a framed container passes text styles and side padding to its children", async () => {
  const ops = [
    { op: "set_default_font", size: 14, family: "latin" },
    ...widget(1, "label", 0, 0, 0, 100, 30, [{ op: "set_text", handle: 1, text: "Ag" }]),
    ...widget(2, "container", 0, 0, 40, 220, 90, [
      style(2, "font_family", "latin"), style(2, "font_size", 28), style(2, "text_color", color(0xc00000)),
      style(2, "pad_left", 30), style(2, "border_width", 2)]),
    ...widget(3, "label", 2, 0, 0, 150, 60, [{ op: "set_text", handle: 3, text: "Ag" }]),
  ];
  const runtime = await render(ops);
  try {
    const frame = runtime.copyFrame();
    const plain = ink(frame, [0, 0, W, 36], dark);
    const child = ink(frame, [4, 44, 216, 126], red);
    assert.ok(plain && child, "both labels drew text");
    assert.ok(child.height > plain.height * 1.5, `container font reaches the child (${child.height} vs ${plain.height})`);
    assert.ok(child.left >= 30, `pad_left insets the child like an unframed container (${child.left})`);
  } finally { runtime.destroy(); }
});

test("tabviews follow their parent's font instead of the LVGL theme font", async () => {
  const label = (font) => render([
    { op: "set_default_font", size: font, family: "latin" },
    ...widget(1, "tabview", 0, 0, 0, 200, 120, [{ op: "set_tabs", handle: 1, titles: ["Ag"] }]),
  ]);
  const heights = [];
  for (const font of [12, 28]) {
    const runtime = await label(font);
    try {
      // Tab titles are drawn in the theme's blue above the active-tab indicator line.
      heights.push(ink(runtime.copyFrame(), [0, 0, 200, 54], (r) => r < 120).height);
    } finally { runtime.destroy(); }
  }
  assert.ok(heights[1] > heights[0] * 1.5, `tab titles use the inherited font (${heights})`);
});

test("a framed container's frame shows its pressed style while the content object is pressed", async () => {
  const runtime = await render([
    ...widget(1, "container", 0, 20, 20, 160, 100, [
      style(1, "bg_color", color(0xffffff)), style(1, "bg_color", color(0xff0000), { state: "pressed" }), style(1, "border_width", 0)]),
  ]);
  const pixel = () => { const f = runtime.copyFrame(), p = (70 * W + 100) * 4; return [f[p], f[p + 1], f[p + 2]]; };
  const step = () => { runtime.module._js_preview_host_tick(runtime.host, 40); runtime.module._js_preview_host_commit(runtime.host, runtime.generation); };
  try {
    assert.deepEqual(pixel(), [255, 255, 255]);
    runtime.module._js_preview_host_set_pointer(runtime.host, 100, 70, 1);
    for (let i = 0; i < 8; i++) step();
    assert.deepEqual(pixel(), [255, 0, 0], "pressed style on the frame");
    runtime.module._js_preview_host_set_pointer(runtime.host, 100, 70, 0);
    for (let i = 0; i < 8; i++) step();
    assert.deepEqual(pixel(), [255, 255, 255]);
  } finally { runtime.destroy(); }
});

test("an arc without text shows its value, and follows it, as the device label does", async () => {
  const arc = (value, text, role) => widget(1, "arc", 0, 60, 40, 120, 120, [
    { op: "set_value", handle: 1, min: 0, max: 100, value }, { op: "set_text", handle: 1, text, role }]);
  const centre = (runtime) => Buffer.from(runtime.copyFrame()).toString("base64");
  const labelled = await render(arc(75, "75", "arc_label"));
  const value = await render(arc(60, "60", "arc_value"), async (runtime) => {
    runtime._applyOp({ op: "set_value", handle: 1, min: 0, max: 100, value: 75 });
    runtime.module._js_preview_host_commit(runtime.host, runtime.generation);
  });
  try {
    assert.ok(ink(labelled.copyFrame(), [100, 80, 140, 120], dark), "the label is drawn");
    assert.equal(centre(value), centre(labelled), "the value label follows set_value");
  } finally { labelled.destroy(); value.destroy(); }
});

/* Framed card with pad_left 40 and a red child label (codegen.framed: pad_all reaches only the frame). */
const paddedCard = (styles) => [
  ...widget(1, "container", 0, 0, 0, 220, 120, styles),
  ...widget(2, "label", 1, 0, 0, 100, 30, [{ op: "set_text", handle: 2, text: "Ag" }, style(2, "text_color", color(0xc00000))]),
];
const program = (generation, ops) => ({ version: 2, generation, screen: { width: W, height: H }, initial_page: "main",
  ops: [{ op: "reset" }, ...ops, { op: "commit" }] });

test("a pad_all state rule on a framed container does not move its children", async () => {
  const runtime = await render(paddedCard([style(1, "pad_left", 40), style(1, "border_width", 2),
    style(1, "pad_all", 5, { state: "pressed" })]));
  const left = () => ink(runtime.copyFrame(), [0, 0, W, 130], red).left;
  const step = () => { runtime.module._js_preview_host_tick(runtime.host, 40); runtime.module._js_preview_host_commit(runtime.host, runtime.generation); };
  try {
    assert.ok(left() >= 40, `released: the child is inset by pad_left (${left()})`);
    runtime.module._js_preview_host_set_pointer(runtime.host, 150, 90, 1);
    for (let i = 0; i < 8; i++) step();
    assert.ok(left() >= 40, `pressed: pad_all draws on the frame only, as on the device (${left()})`);
  } finally { runtime.destroy(); }
});

test("a hot pad_all delta keeps a framed container's per-side padding", async () => {
  const card = (all) => paddedCard([style(1, "pad_all", all), style(1, "pad_left", 40), style(1, "border_width", 2)]);
  const runtime = await render(card(10));
  try {
    const before = ink(runtime.copyFrame(), [0, 0, W, 130], red).left;
    assert.ok(before >= 40, `full program: pad_left insets the child (${before})`);
    const result = await runtime.applyDelta({ kind: "hot", generation: 2, base_generation: runtime.generation,
      screen: { width: W, height: H }, ops: [style(1, "pad_all", 12)] }, program(2, card(12)));
    assert.equal(result.delta, true);
    assert.equal(ink(runtime.copyFrame(), [0, 0, W, 130], red).left, before, "the child stays where a full rebuild puts it");
  } finally { runtime.destroy(); }
});

test("a font family without a size follows a new page font on a retained host", async () => {
  const page = (size, generation) => program(generation, [
    { op: "set_default_font", size, family: "latin" },
    ...widget(1, "label", 0, 0, 0, 200, 60, [{ op: "set_text", handle: 1, text: "Ag" },
      style(1, "font_family", "latin"), style(1, "text_color", color(0xc00000))]),
  ]);
  const height = (runtime) => ink(runtime.copyFrame(), [0, 0, W, 70], red).height;
  const retained = await render([]);
  const fresh = await render([]);
  try {
    await retained.applyProgram(page(14, 2));
    const small = height(retained);
    const result = await retained.applyProgram(page(28, 3));
    assert.equal(result.incremental, true, "the host is retained");
    await fresh.applyProgram(page(28, 2));
    assert.ok(height(retained) > small * 1.5, `the label grows with the page font (${small} -> ${height(retained)})`);
    assert.equal(height(retained), height(fresh), "same size as a full rebuild");
  } finally { retained.destroy(); fresh.destroy(); }
});
