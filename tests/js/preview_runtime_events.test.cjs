"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const root = path.resolve(__dirname, "../..");
require(path.join(root, "preview_wasm/js/lvgl_preview_runtime.js"));
const Runtime = globalThis.LvglPreviewRuntime;
const RunInput = require(path.join(root, "canvas_web/run_input.js"));

test("loading rejects stale kernels without the requested 16-bit display even with the correct release", async t => {
  for (const [lvglRelease, version, factory] of [["8.4.0", 80400, "createLvglPreview8"], ["9.5.0", 90500, "createLvglPreview"]]) {
    const original = globalThis[factory];
    t.after(() => { if (original) globalThis[factory] = original; else delete globalThis[factory]; });
    for (const depth of [undefined, 32, 16]) {
      const failures = [];
      globalThis[factory] = async () => ({
        _js_preview_lvgl_version: () => version,
        _js_preview_color_depth: depth === undefined ? undefined : () => depth,
      });
      const runtime = new Runtime({ lvglRelease, onError: error => failures.push(error) });
      assert.equal(await runtime.load(), depth === 16);
      assert.equal(Boolean(runtime.module), depth === 16);
      if (depth !== 16) assert.match(failures[0].message, /RGB565/);
      else assert.equal(failures.length, 0);
    }
  }
});

function eventDispatchHarness(runtime, runMode) {
  const sent = [];
  const bridge = { options: { run_mode: runMode }, intent: (intent) => sent.push(intent) };
  const frame = { generation: 1, target: { page: "main", documentRevision: 2, resourceScope: "project", runEpoch: 3 } };
  const input = RunInput.create({
    runtime: () => runtime, lvgl: () => Runtime, paintedFrame: () => frame, canUseInput: () => true, resume() {},
    bridge: () => bridge, encoderToggle: { checked: false }, setFocusedWidget() {}, dialogOpen: () => false,
  });
  return { dispatch: (events) => input.dispatchEvents(events, frame), bridge, sent };
}

test("real LVGL animates across candidate hosts, settles, and preserves the entered widget's opacity", async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const runtime = new Runtime();
  runtime.module = await require(path.join(dist, "lvgl_preview.js"))({ locateFile: name => path.join(dist, name) });
  const program = (generation, color, entry) => ({
    version: 2, generation, screen: { width: 96, height: 64 }, initial_page: "page" + generation,
    ops: [{ op: "reset" }, { op: "create", kind: "button", handle: 1, object_id: "paint", entry, duration_ms: 80 },
      { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 0, y: 0, w: 96, h: 64 },
      { op: "apply_style", handle: 1, name: "bg_color", value: { kind: "color", rgb: color } },
      { op: "apply_style", handle: 1, name: "opa", value: 200 }, { op: "commit" }],
  });
  const pixel = () => [...runtime.copyFrame().slice((96 * 32 + 48) * 4, (96 * 32 + 48) * 4 + 3)];
  const tick = () => runtime.module._js_preview_host_tick(runtime.host, 16);
  try {
    await runtime.applyProgram(program(1, 0xee0000));
    const red = pixel();
    for (const [i, type] of ["fade", "move_left", "over_right"].entries()) {
      const color = i % 2 ? 0xee0000 : 0x0000ee;
      const next = program(2 + 2 * i, color, "fade");
      const from = Buffer.from(runtime.copyFrame());
      await runtime.applyProgram(next, { interactive: true, resetInput: true, entering: true, transition: { type, duration_ms: 144 } });
      for (let n = 0; n < 5; n++) tick();
      const middle = Buffer.from(runtime.copyFrame());
      for (let n = 0; n < 13; n++) tick();
      assert.ok(!from.equals(middle) && !middle.equals(Buffer.from(runtime.copyFrame())), `${type}: distinct intermediate frame`);
      const end = pixel();
      await runtime.applyProgram({ ...next, generation: next.generation + 1 }, { resetInput: true });
      assert.deepEqual(end, pixel(), `${type}: final pixels match design opacity`);
      assert.equal(end[2] > end[0], i % 2 === 0, `${type}: destination painted`);
      if (i % 2) assert.deepEqual(end, red);
    }
    await runtime.applyProgram(program(8, 0xee0000), {
      interactive: true, resetInput: true, entering: true, transition: { type: "fade", duration_ms: 224 },
    });
    for (let n = 0; n < 5; n++) tick();
    const interrupted = pixel();
    assert.notDeepEqual(interrupted, red);
    await runtime.applyProgram(program(9, 0x00ee00), {
      interactive: true, resetInput: true, entering: true, transition: { type: "over_left", duration_ms: 208 },
    });
    assert.deepEqual(pixel(), interrupted, "a second navigation starts from the composited frame");
    for (let n = 0; n < 18; n++) tick();
    assert.ok(pixel()[1] > pixel()[0] && pixel()[1] > pixel()[2]);
  } finally { runtime.destroy(); }
});

test("a hot value update animates the visible indicator in the real LVGL host", async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const runtime = new Runtime();
  runtime.module = await require(path.join(dist, "lvgl_preview.js"))({ locateFile: name => path.join(dist, name) });
  try {
    const range = { op: "set_value", handle: 1, min: 0, max: 100, value: 5, value_ms: 192 };
    await runtime.applyProgram({
      version: 2, generation: 1, screen: { width: 120, height: 36 }, initial_page: "main",
      ops: [{ op: "reset" }, { op: "create", handle: 1, kind: "bar", object_id: "level" },
        { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 8, y: 8, w: 104, h: 20 },
        range, { op: "commit" }],
    });
    const tick = () => runtime.module._js_preview_host_tick(runtime.host, 16);
    const start = Buffer.from(runtime.copyFrame());
    await runtime.applyDelta({ kind: "hot", base_generation: 1, generation: 2, ops: [{ ...range, value: 90 }] },
      null, { interactive: true });
    for (let n = 0; n < 5; n++) tick();
    const middle = Buffer.from(runtime.copyFrame());
    for (let n = 0; n < 15; n++) tick();
    const end = Buffer.from(runtime.copyFrame());
    assert.ok(!middle.equals(start) && !middle.equals(end), "indicator paints an intermediate position");
    assert.equal(runtime.module._js_preview_host_get_value(runtime.host, 1), 90);
    for (let n = 0; n < 5; n++) tick();
    assert.ok(end.equals(Buffer.from(runtime.copyFrame())), "indicator settles at the target");
  } finally { runtime.destroy(); }
});

test("events use the exported signed heap, retain uint32 IDs, and survive memory growth", () => {
  const runtime = new Runtime();
  runtime.host = 1;
  runtime.generation = 0xf0000001;
  runtime._handleToId[0xe0000002] = "high-id";
  const queue = [
    [1, 1, 4, 0], // stale generation must still be discarded
    [0xf0000001, 0xe0000002, 28, -17],
  ];
  let freed;
  const module = {
    HEAP32: new Int32Array(16),
    _malloc: () => 16,
    _free: (ptr) => { freed = ptr; },
    _js_preview_host_poll_event(_host, generation, handle, code, value) {
      const event = queue.shift();
      if (!event) return 0;
      // Emscripten replaces views after memory growth. A cached heap would
      // miss the second event even though the pointer value is unchanged.
      this.HEAP32 = new Int32Array(this.HEAP32.length * 2);
      [generation, handle, code, value].forEach((ptr, index) => { this.HEAP32[ptr >> 2] = event[index]; });
      return 1;
    },
  };
  assert.equal(module.HEAPU32, undefined, "match the shipped module's export contract");
  runtime.module = module;
  assert.deepEqual(runtime.pollEvents(), [{
    generation: 0xf0000001, handle: 0xe0000002, code: 28, value: -17, id: "high-id", lvgl_event: 28,
  }]);
  assert.equal(freed, 16);
});

test("event polling frees its allocation when the native queue fails", () => {
  const runtime = new Runtime();
  runtime.host = 1;
  let freed = false;
  runtime.module = {
    _malloc: () => 16, _free: () => { freed = true; },
    _js_preview_host_poll_event() { throw new Error("native failure"); },
  };
  assert.throws(() => runtime.pollEvents(), /native failure/);
  assert.equal(freed, true);
});

test("event polling reads a real LVGL input event from the compiled module", async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const createModule = require(path.join(dist, "lvgl_preview.js"));
  const runtime = new Runtime();
  runtime.module = await createModule({ locateFile: (name) => path.join(dist, name) });
  try {
    await runtime.applyProgram({
      version: 2, generation: 1, screen: { width: 80, height: 60 },
      initial_page: "main", pages: ["main"], unsupported: [],
      ops: [
        { op: "reset", generation: 1 },
        { op: "create", handle: 1, kind: "button", object_id: "button" },
        { op: "attach", handle: 1, parent: 0 },
        { op: "set_geometry", handle: 1, x: 5, y: 5, w: 50, h: 35 },
        { op: "show", handle: 1 }, { op: "commit" },
      ],
    });
    const events = runtime.pollEvents();
    runtime.setPointer(20, 20, true);
    runtime.module._js_preview_host_tick(runtime.host, 32);
    events.push(...runtime.pollEvents());
    runtime.setPointer(20, 20, false);
    runtime.module._js_preview_host_tick(runtime.host, 32);
    events.push(...runtime.pollEvents());
    assert.ok(events.some((event) => event.id === "button" && event.generation === 1), "real input must reach JS with the correct widget and generation");
    const design = eventDispatchHarness(runtime, false);
    design.dispatch(events);
    assert.equal(design.sent.length, 0, "LVGL construction/input events cannot enter runtime while the editor is designing");
    design.bridge.options.run_mode = true;
    design.dispatch(events);
    assert.ok(design.sent.some((intent) => intent.type === "event" && intent.events.some((event) => event.id === "button")),
      "run mode must retain real LVGL event forwarding");
  } finally {
    runtime.destroy();
  }
});

test("five-control encoder group wraps in DSL order and submits a slider only on Enter", async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const runtime = new Runtime();
  runtime.module = await require(path.join(dist, "lvgl_preview.js"))({ locateFile: name => path.join(dist, name) });
  const controls = [["a", "button", 4], ["slider", "slider", 3], ["power", "switch", 1],
    ["b", "button", 5], ["check", "checkbox", 2]];
  const ops = controls.flatMap(([id, kind, rank], i) => [
    { op: "create", handle: i + 1, object_id: id, kind, focusable: true, focus_order: rank },
    { op: "attach", handle: i + 1, parent: 0 },
    { op: "set_geometry", handle: i + 1, x: 10, y: 4 + 30 * i, w: 60, h: 18 },
  ]);
  const program = { version: 2, generation: 1, screen: { width: 110, height: 170 },
    ops: [{ op: "reset" }, ...ops, { op: "set_value", handle: 2, min: 0, max: 10, value: 4 }, { op: "commit" }] };
  const paintedFrame = { program, generation: 1, target: { runMode: true, page: "main", runEpoch: 4 } };
  const sent = [], listeners = {}, highlights = [];
  const toggle = { checked: true };
  const bridge = { options: { run_mode: true }, intent: msg => sent.push(msg) };
  const input = RunInput.create({
    runtime: () => runtime, lvgl: () => Runtime, paintedFrame: () => paintedFrame, canUseInput: () => true, resume() {},
    bridge: () => bridge, encoderToggle: toggle, setFocusedWidget: (id, editing) => highlights.push([id, editing]),
    dialogOpen: () => false,
  });
  input.bind({ addEventListener: (type, handler) => { listeners[type] = handler; } });
  const press = (key, shiftKey = false) => {
    const event = { key, shiftKey, preventDefault() {} };
    listeners.keydown(event);
    listeners.keyup(event);
    return runtime.focusedId();
  };
  const values = () => sent.flatMap(batch => batch.events).filter(e => e.id === "slider" && e.event === "value_changed");
  try {
    await runtime.applyProgram(program, { interactive: true });
    runtime.onEvents = events => input.dispatchEvents(events, paintedFrame);
    toggle.onchange();
    assert.equal(runtime.focusedId(), "power");
    assert.deepEqual(highlights.at(-1), ["power", false]);
    assert.deepEqual(Array.from({ length: 5 }, () => press("Tab")), ["check", "slider", "a", "b", "power"]);
    assert.deepEqual(Array.from({ length: 5 }, () => press("Tab", true)), ["b", "a", "slider", "check", "power"]);
    press(" ");
    assert.equal(runtime.getValue("power"), 1);
    press("Tab"); press("Tab"); press("Enter");
    assert.deepEqual(highlights.at(-1), ["slider", true]);
    press("ArrowRight");
    assert.equal(runtime.getValue("slider"), 5);
    assert.equal(values().length, 0);
    press("Escape");
    assert.equal(runtime.getValue("slider"), 4);
    press(" "); press("ArrowLeft"); press("Enter");
    assert.deepEqual(values().map(e => e.value), [3]);
    assert.deepEqual(highlights.at(-1), ["slider", false]);
    assert.equal(press("Tab"), "a");
  } finally { runtime.destroy(); }
});

test("dirty redraw keeps other pixels and restores removed styles", async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const createModule = require(path.join(dist, "lvgl_preview.js"));
  const runtime = new Runtime();
  runtime.module = await createModule({ locateFile: name => path.join(dist, name) });
  const program = (generation, color) => ({
    version: 2, generation, screen: { width: 81, height: 61 },
    ops: [{ op: "reset" }, ...[1, 2].flatMap(handle => [
      { op: "create", handle, kind: "button" },
      { op: "attach", handle, parent: 0 },
      { op: "set_geometry", handle, x: handle === 1 ? 8 : 54, y: 28, w: 20, h: 20 },
      ...((handle === 2 || color != null) ? [{ op: "apply_style", handle, name: "bg_color",
        value: { kind: "color", rgb: handle === 2 ? 0x006600 : color } }] : []),
    ]), { op: "commit" }],
  });
  const pixel = (x, y) => Array.from(runtime.copyFrame().subarray((y * 81 + x) * 4, (y * 81 + x) * 4 + 4));
  try {
    await runtime.applyProgram(program(1, null));
    const defaultPixel = pixel(18, 38);
    await runtime.applyProgram(program(2, 0xff0000));
    assert.deepEqual(pixel(18, 38), [255, 0, 0, 255]);
    const other = pixel(64, 38);
    runtime.module._js_preview_host_take_dirty(runtime.host);
    const style = program(3, 0x0000ff).ops.find(op => op.op === "apply_style" && op.handle === 1);
    await runtime.applyDelta({ kind: "hot", base_generation: 2, generation: 3, ops: [style] }, program(3, 0x0000ff));
    assert.ok(runtime.module._js_preview_host_dirty_width(runtime.host) < 81);
    assert.deepEqual(pixel(18, 38), [0, 0, 255, 255]);
    assert.deepEqual(pixel(64, 38), other);
    await runtime.applyProgram(program(4, null));
    assert.deepEqual(pixel(18, 38), defaultPixel);
    assert.deepEqual(pixel(64, 38), other);
  } finally { runtime.destroy(); }
});

for (const sdk of ["8.4.0", "9.5.0"]) {
  test(sdk + " paints and edits the last widget on a 2,000-control page", async () => {
    const dist = path.join(root, "preview_wasm/dist", sdk === "8.4.0" ? "lvgl8" : "");
    const runtime = new Runtime();
    runtime.module = await require(path.join(dist, "lvgl_preview.js"))({ locateFile: name => path.join(dist, name) });
    const handles = {};
    const ops = [{ op: "reset" }];
    for (let handle = 1; handle <= 2000; handle++) {
      const object_id = "control" + handle;
      handles[object_id] = handle;
      ops.push({ op: "create", kind: "button", object_id, handle }, { op: "attach", handle, parent: 0 },
        { op: "set_geometry", handle, x: handle === 2000 ? 4 : 120, y: 4, w: 36, h: 32 });
    }
    const slot = ops.length - 1;
    ops.push({ op: "apply_style", handle: 2000, name: "bg_color", value: { kind: "color", rgb: 0x2468ae } },
      { op: "commit" });
    const program = { version: 2, generation: 1, screen: { width: 100, height: 48 }, initial_page: "main", ops, handles };
    const pixel = x => [...runtime.copyFrame().slice((100 * 20 + x) * 4, (100 * 20 + x) * 4 + 3)];
    try {
      await runtime.applyProgram(program);
      assert.deepEqual(pixel(20), [33, 105, 173]); // #2468ae on RGB565
      const next = { ...program, generation: 2, ops: ops.slice() };
      next.ops[slot] = { ...ops[slot], x: 56 };
      const index = runtime._handleToId;
      const applied = await runtime.applyDelta({
        kind: "hot", indexed: true, generation: 2, base_generation: 1, ops: [next.ops[slot]],
      }, next);
      assert.equal(applied.delta, true);
      assert.equal(runtime._handleToId, index);
      assert.equal(runtime._geometryById.control2000.x, 56);
      assert.deepEqual(pixel(72), [33, 105, 173]);
      assert.notDeepEqual(pixel(20), pixel(72));
    } finally { runtime.destroy(); }
  });
}

test("resizing and recoloring one of 500 controls stays within its dirty region", async (t) => {
  const h = previewHarness();
  const screen = { width: 800, height: 480 };
  const ops = [{ op: "reset" }];
  for (let n = 0; n < 500; n++) {
    const handle = n + 1;
    ops.push({ op: "create", kind: "button", object_id: `b${n}`, handle }, { op: "attach", handle, parent: 0 },
      { op: "set_geometry", handle, x: 8 + (n % 25) * 30, y: 8 + Math.floor(n / 25) * 22, w: 16, h: 12 });
  }
  ops.push({ op: "commit" });
  try {
    h.send(loadPreview("large", 1, 0));
    h.send({ type: "preview_program", page: "main", document_revision: 1, runtime_revision: 0,
      program: { version: 2, generation: 1, resource_scope: "large", screen, initial_page: "main", ops } });
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    const runtime = h.runtime();
    assert.equal(runtime.beginTransientEdit("b260"), true);
    const samples = [];
    let maxArea = 0;
    for (let i = 0; i < 40; i++) {
      const count = h.blits.length;
      const start = performance.now();
      const ok = i % 2 === 0 ? runtime.setTransientGeometry("b260", { width: 17 + (i % 7) })
        : runtime.setTransientProperty("b260", "bg_color", i % 4 === 1 ? "#0077bb" : "#c85a22");
      samples.push(performance.now() - start);
      assert.ok(ok);
      assert.equal(h.blits.length, count + 1);
      const [left, top, w, height] = h.blits.at(-1);
      assert.ok(w > 0 && height > 0 && left >= 280 && top >= 200 && left + w <= 360 && top + height <= 265,
        `unexpected dirty rect at edit ${i}: ${left},${top} ${w}×${height}`);
      maxArea = Math.max(maxArea, w * height);
    }
    assert.equal(runtime.commitTransientEdit("b260"), true);
    samples.sort((a, b) => a - b);
    t.diagnostic(`500 controls, ${samples.length} edits: p95 ${samples[37].toFixed(2)} ms; max dirty area ${maxArea}/${screen.width * screen.height} px`);
  } finally { h.destroy(); }
});

test("a banded rebuild publishes only a complete, current framebuffer", { timeout: 5000 }, async () => {
  const dist = path.join(root, "preview_wasm/dist");
  const createModule = require(path.join(dist, "lvgl_preview.js"));
  const sandbox = {
    performance: { now: () => 0 }, TextEncoder, AbortController,
    requestAnimationFrame: () => 1, cancelAnimationFrame() {},
    ImageData: class { constructor(data, width, height) { Object.assign(this, { data, width, height }); } },
  };
  vm.runInNewContext(fs.readFileSync(path.join(root, "preview_wasm/js/lvgl_preview_runtime.js"), "utf8"), sandbox);
  const paints = [];
  const canvas = { width: 128, height: 73, getContext: () => ({
    putImageData(image) { paints.push(Buffer.from(image.data)); },
  }) };
  const runtime = new sandbox.LvglPreviewRuntime({ canvas });
  runtime.module = await createModule({ locateFile: name => path.join(dist, name) });
  const program = (generation, color, resource_scope) => ({
    version: 2, generation, resource_scope, screen: { width: 128, height: 73 },
    ops: [{ op: "reset" }, ...Array.from({ length: 64 }, (_unused, i) => {
      const handle = i + 1;
      return [
        { op: "create", handle, kind: "button", object_id: `b${i}` },
        { op: "attach", handle, parent: 0 },
        { op: "set_geometry", handle, x: (i % 8) * 14, y: Math.floor(i / 8) * 9, w: 28, h: 21 },
        { op: "set_text", handle, role: "button_label", text: String(i) },
        { op: "apply_style", handle, name: "bg_color", value: { kind: "color", rgb: color } },
      ];
    }).flat(), { op: "commit" }],
  });
  try {
    await runtime.applyProgram(program(1, 0x3178e3, "initial"));
    const bandDrawn = deferred(), resume = deferred();
    sandbox.scheduler = { yield() { bandDrawn.resolve(); return resume.promise; } };
    const superseded = runtime.applyProgram(program(2, 0x229955, "superseded"), { yieldToUi: true });
    await bandDrawn.promise;
    assert.equal(paints.length, 1, "a partial frame must not reach the canvas");
    const current = program(3, 0xcc5922, "current");
    const recovering = runtime.applyProgram(current, { yieldToUi: true });
    resume.resolve();
    assert.equal((await superseded).mode, "stale");
    assert.equal((await recovering).painted, true);
    assert.equal(paints.length, 2, "the superseded frame must never be blitted");
    const beginBatch = runtime.module._js_preview_host_begin_rebuild;
    try {
      // Reference the normal LVGL path with its scrollbars enabled during layout.
      runtime.module._js_preview_host_begin_rebuild = () => {};
      await runtime.applyProgram({ ...current, generation: 4, resource_scope: "synchronous-reference" });
    } finally { runtime.module._js_preview_host_begin_rebuild = beginBatch; }
    assert.notDeepEqual(paints[1], paints[0]);
    assert.deepEqual(paints[1], paints[2], "scan bands must not leave seams or unpainted pixels");
  } finally { runtime.destroy(); }
});

test("design-mode dispatch drops construction events without reading values or replaying them later", () => {
  let textReads = 0;
  const h = eventDispatchHarness({ getText() { textReads += 1; return "runtime text"; } }, false);
  const events = [
    { id: "textarea", generation: 1, code: Runtime.LV_EVENT.FOCUSED, value: 0 },
    { id: "textarea", generation: 1, code: Runtime.LV_EVENT.VALUE_CHANGED, value: 0 },
    { id: "obsolete", generation: 0, code: Runtime.LV_EVENT.CLICKED, value: 0 },
  ];
  h.dispatch(events);
  assert.equal(h.sent.length, 0);
  assert.equal(textReads, 0);
  h.bridge.options.run_mode = true;
  h.dispatch([]);
  assert.equal(h.sent.length, 0, "discarded design events must not replay on entering run mode");
  h.dispatch(events);
  assert.deepEqual(JSON.parse(JSON.stringify(h.sent)), [{
    type: "event", source: "wasm", sequence: 1, page: "main", document_revision: 2, resource_scope: "project", run_epoch: 3,
    events: [
      { id: "textarea", event: "focused", value: 0 },
      { id: "textarea", event: "value_changed", value: "runtime text" },
    ],
  }]);
  assert.equal(textReads, 1);
  h.bridge.options.run_mode = false;
  h.dispatch(events);
  assert.equal(h.sent.length, 1, "events received after leaving run mode must also be discarded");
  h.bridge.options = null;
  h.dispatch(events);
  assert.equal(textReads, 1, "an uninitialized mode must be treated as design mode");
});

test("a real slider drag sends only its final value and waits for the matching program", async () => {
  const h = previewHarness();
  const slider = (generation, sequence, value) => {
    const message = switchProgram(generation, generation, false, sequence);
    const ops = message.program.ops;
    ops[1].kind = "slider";
    ops[1].object_id = "volume";
    ops[3] = { op: "set_geometry", handle: 1, x: 5, y: 15, w: 65, h: 10 };
    ops[4] = { op: "set_value", handle: 1, min: 0, max: 100, value };
    return message;
  };
  const values = () => h.intents.flatMap((intent) => intent.events.filter((row) => row.event === "value_changed"));
  try {
    const initial = loadPreview("project", 12, 1);
    Object.assign(initial.options, { run_mode: true, run_epoch: 3 });
    h.send(initial);
    h.send(slider(1, 0, 0));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    h.pointer("down", 8);
    h.send(slider(2, h.intents.at(-1).sequence, 0));
    for (const x of [20, 32, 44, 56]) {
      h.pointer("move", x);
      h.tick();
    }
    const intermediate = h.value("volume");
    assert.ok(intermediate > 0);
    assert.deepEqual(values(), []);
    // The final move arrives just before release, without another rAF.
    h.pointer("move", 65);
    h.pointer("up", 65);
    await h.waitForApply();
    const final = h.value("volume");
    assert.ok(final > intermediate);
    assert.deepEqual(values(), [{ id: "volume", event: "value_changed", value: final }]);
    const release = h.intents.at(-1);
    assert.equal(release.events[0].event, "value_changed");
    assert.ok(release.events.some((row) => row.event === "released"));
    assert.equal(h.snapshot().painted_generation, 1);
    h.send(slider(3, release.sequence, final));
    await h.waitForApply();
    assert.equal(h.value("volume"), final);
    assert.equal(h.accepted(), true);
  } finally { h.destroy(); }
});

function panHarness(captureError) {
  const handlers = {};
  const classes = new Set();
  const captures = [];
  const stage = {
    scrollLeft: 100, scrollTop: 80,
    addEventListener: (name, handler) => { handlers[name] = handler; },
    setPointerCapture(id) { if (captureError) throw captureError; captures.push(id); },
    classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name) },
  };
  const { attachStagePan } = require(path.join(root, "canvas_web/stage_pan.js"));
  attachStagePan({ stageWrap: stage, targetWindow: { addEventListener() {} } });
  return { handlers, stage, captures, classes };
}

test("synthetic panning skips pointer capture but still moves and completes the gesture", () => {
  const h = panHarness(new Error("capture must not be called for synthetic input"));
  const event = { isTrusted: false, pointerId: 918, button: 1, clientX: 20, clientY: 20, preventDefault() {}, stopPropagation() {} };
  h.handlers.pointerdown(event);
  assert.equal(h.classes.has("is-panning"), true);
  h.handlers.pointermove({ ...event, clientX: 50, clientY: 40 });
  assert.equal(h.stage.scrollLeft, 70);
  assert.equal(h.stage.scrollTop, 60);
  h.handlers.pointerup();
  assert.equal(h.classes.has("is-panning"), false);
});

test("real panning still captures its pointer and does not suppress capture errors", () => {
  const event = { isTrusted: true, pointerId: 42, button: 1, clientX: 20, clientY: 20, preventDefault() {}, stopPropagation() {} };
  const h = panHarness();
  h.handlers.pointerdown(event);
  assert.deepEqual(h.captures, [42]);
  const failed = panHarness(new Error("real capture failed"));
  assert.throws(() => failed.handlers.pointerdown(event), /real capture failed/);
  assert.equal(failed.classes.has("is-panning"), false);
});

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function previewHarness(pageSnapshot) {
  const dist = path.join(root, "preview_wasm/dist");
  const createModule = require(path.join(dist, "lvgl_preview.js"));
  const load = deferred();
  const imageRequests = new Map();
  const paints = [];
  const intents = [];
  const stageEvents = new Map();
  const mode = { dataset: {} };
  const retry = { addEventListener(name, callback) { this[name] = callback; } };
  const windowEvents = new Map();
  const stage = {
    dataset: {}, getBoundingClientRect: () => ({ left: 0, top: 0 }),
    addEventListener: (name, handle) => stageEvents.set(name, handle),
  };
  const domScenes = [];
  const blits = [];
  const raf = new Map();
  let nextRaf = 0;
  let frameTime = 0;
  let rgba = [0, 0, 0, 0];
  let width = 80;
  let height = 60;
  const canvas = {
    hidden: true,
    get width() { return width; },
    set width(value) { width = value; rgba = [0, 0, 0, 0]; },
    get height() { return height; },
    set height(value) { height = value; rgba = [0, 0, 0, 0]; },
    getContext() {
      return {
        putImageData(imageData, _x, _y, left = 0, top = 0, w = width, h = height) {
          blits.push([left, top, w, h]);
          if (10 >= left && 10 < left + w && 10 >= top && 10 < top + h) {
            const offset = (10 * imageData.width + 10) * 4;
            rgba = Array.from(imageData.data.subarray(offset, offset + 4));
            paints.push(rgba);
          }
        },
        getImageData() { return { data: rgba }; },
      };
    },
  };
  const sandbox = {
    URLSearchParams, performance, Blob, TextEncoder, AbortController, setTimeout, clearTimeout, fetch() {
      throw new Error("Use the controlled asset reader");
    },
    document: { getElementById: id => ({"lvgl-canvas": canvas, "page-snapshot": pageSnapshot, stage, "preview-mode": mode, "retry-preview": retry})[id] || null },
    ImageData: class { constructor(data, w, h) { Object.assign(this, { data, width: w, height: h }); } },
    location: { hash: "", search: "?automation=1&defer_wasm=1" },
    // Keep the bridge's outbound hooks and sequence handling in the test path.
    chrome: { webview: { postMessage(message) {
      if (message.type === "intent") intents.push(JSON.parse(JSON.stringify(message.intent)));
    } } },
    addEventListener(name, handle) { windowEvents.set(name, [...(windowEvents.get(name) || []), handle]); },
    requestAnimationFrame(callback) { raf.set(++nextRaf, callback); return nextRaf; },
    cancelAnimationFrame(id) { raf.delete(id); },
    // The harness renders real WASM pixels; there is no DOM selection layer.
    CanvasRenderer: {
      paintScene(scene, _roots, deferred) {
        if (!deferred) domScenes.push(scene.nodes.map(node => node.id));
      },
      updateSelectionOnly(scene) { assert.deepEqual(Array.from(scene.selected_ids || []), []); },
      buildSceneFromSnapshot(_snapshot, options) { return overlay(0, options.page); },
    },
    createLvglPreview: () => load.promise.then(() => createModule({ locateFile: (name) => path.join(dist, name) })),
    createLvglPreview8: () => load.promise.then(() => require(path.join(dist, "lvgl8", "lvgl_preview.js"))({
      locateFile: name => path.join(dist, "lvgl8", name),
    })),
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  function run(file) { vm.runInContext(fs.readFileSync(path.join(root, file), "utf8"), sandbox, { filename: file }); }
  run("canvas_web/bridge.js");
  run("preview_wasm/js/lvgl_preview_runtime.js");
  const bridge = sandbox.CanvasBridgeClient;
  bridge.pullLoop = () => {};
  let runtime;
  sandbox.LvglPreviewRuntime = class extends sandbox.LvglPreviewRuntime {
    constructor(options) {
      super({ ...options, readAssetBytes: (asset) => {
        const request = imageRequests.get(asset);
        assert.ok(request, `Unexpected asset request: ${asset}`);
        request.started.resolve();
        return request.bytes.promise;
      } });
      runtime = this;
    }
  };
  run("canvas_web/interact.js");
  run("canvas_web/run_input.js");
  run("canvas_web/app.js");
  return {
    send: (message) => bridge.handleInbound(message), pixel: () => rgba, paints, canvas, load, domScenes, blits,
    intents, mode, retry, sandbox,
    pointer(phase, clientX = 25) {
      const event = { pointerId: 1, button: 0, clientX, clientY: 20, target: stage, preventDefault() {} };
      if (phase === "down") stageEvents.get("pointerdown")(event);
      else for (const handler of windowEvents.get(`pointer${phase}`)) handler(event);
    },
    value: (id = "enabled") => sandbox.CanvasApp.inspectPreview(0, 0, id)?.value,
    setTransientProperty: (id, name, value, meta) => runtime.setTransientProperty(id, name, value, meta),
    runtime: () => runtime,
    start: sandbox.CanvasApp.startWasmPreview, snapshot: sandbox.CanvasApp.getPerformanceSnapshot,
    // The acceptance run waits on this same production predicate.
    accepted: () => sandbox.CanvasApp.isPreviewFrameCurrent(sandbox.CanvasApp.getPerformanceSnapshot()),
    waitForApply: async () => { await runtime._applyTail; await Promise.resolve(); },
    tick() {
      frameTime += 16;
      for (const [id, callback] of [...raf]) { raf.delete(id); callback(frameTime); }
    },
    delayAsset(scope, file = "tile.png") {
      const request = { started: deferred(), bytes: deferred() };
      imageRequests.set(`${scope}/${file}`, request);
      return request;
    },
    destroy: () => runtime?.destroy(),
  };
}

const bluePng = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEElEQVR4nGNgYPiPAw0pCQCpcD/BFMrqcwAAAABJRU5ErkJggg==", "base64");
const greenPng = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEElEQVR4nGNg+M+AHQ0tCQDpMD/B9YBzjgAAAABJRU5ErkJggg==", "base64");

for (const release of ["8.4.0", "9.5.0"]) {
  const bundle = path.join(root, "preview_wasm/dist", release === "8.4.0" ? "lvgl8" : ".");
  const load = require(path.join(bundle, "lvgl_preview.js"));

  test(release + " empty encoder chain stays empty, pointer dispatches exactly one click", async () => {
    const runtime = new Runtime();
    runtime.module = await load();
    const program = {
      version: 2, generation: 1, screen: { width: 90, height: 64 },
      ops: [{ op: "reset" }, { op: "create", handle: 1, object_id: "save", kind: "button", focusable: false },
        { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 6, y: 8, w: 70, h: 36 },
        { op: "commit" }],
    };
    const tick = () => runtime.module._js_preview_host_tick(runtime.host, 40);
    try {
      assert.equal(runtime.module._js_preview_lvgl_version(), release === "8.4.0" ? 80400 : 90500);
      assert.equal(runtime.module._js_preview_color_depth(), 16);
      await runtime.applyProgram(program);
      runtime.setFocusChain(program);
      runtime.pollEvents();
      runtime.setKey(Runtime.LV_KEY.ENTER, true); tick();
      runtime.setKey(Runtime.LV_KEY.ENTER, false); tick();
      assert.equal(runtime.focusedId(), "");
      assert.ok(!runtime.pollEvents().some(e => e.code === Runtime.LV_EVENT.CLICKED));
      runtime.setPointer(24, 22, true); tick();
      runtime.setPointer(24, 22, false); tick();
      const clicks = runtime.pollEvents().filter(e => e.code === Runtime.LV_EVENT.CLICKED);
      assert.deepEqual(clicks.map(e => e.id), ["save"]);
      assert.equal(runtime._programNeedsContinuousLoop({ ops: [
        { op: "load_image", asset: "icon.gif", first_frame: true },
      ] }), false);
    } finally { runtime.destroy(); }
  });

  test(release + " a broken replacement cannot keep showing the previous PNG", async () => {
    const runtime = new Runtime({ readAssetBytes: asset => asset === "green.png" ? greenPng : Uint8Array.of(1, 2) });
    runtime.module = await load();
    const frame = (generation, asset) => ({
      version: 2, generation, screen: { width: 64, height: 48 }, resource_scope: "project",
      ops: [{ op: "reset" }, { op: "create", kind: "image", object_id: "photo", handle: 1 },
        { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 4, y: 4, w: 8, h: 8 },
        { op: "load_image", handle: 1, asset, align: "center" }, { op: "commit" }],
    });
    const pixel = () => Array.from(runtime.copyFrame().slice(2080, 2083));
    try {
      await runtime.applyProgram(frame(1, "green.png"));
      assert.deepEqual(pixel(), [0, 255, 0]);
      const next = frame(2, "unreadable.png");
      const result = await runtime.applyDelta({ kind: "resource", base_generation: 1, generation: 2,
        ops: next.ops.filter(op => op.op === "load_image") }, next);
      assert.ok(result.warnings.some(w => w.asset === "unreadable.png"));
      assert.notDeepEqual(pixel(), [0, 255, 0]);
    } finally { runtime.destroy(); }
  });
}
const bluePixel = [0, 0, 255, 255];
const greenPixel = [0, 255, 0, 255];

test("a running WASM overlay defers DOM widgets and restores the latest scene on edit or fallback", async () => {
  const h = previewHarness();
  try {
    h.delayAsset("design").bytes.resolve(bluePng);
    h.send(loadPreview("design", 1, 0));
    h.send(imageProgram("design", 1, 1, 0));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    h.send({ type: "options", options: { run_mode: true } });
    h.domScenes.length = 0;
    h.send({ type: "patch", revision: 2, base_revision: 1, operations: [],
      scene_delta: { kind: "incremental", upsert_nodes: [{ id: "added" }] } });
    assert.deepEqual(h.domScenes, []);
    h.send({ type: "options", options: { run_mode: false } });
    assert.deepEqual(Array.from(h.domScenes.at(-1)), ["added"]);
    h.send({ type: "scene", revision: 2, options: { run_mode: true },
      scene: { ...overlay(1), nodes: [{ id: "new" }] } });
    assert.equal(h.domScenes.length, 1);
    h.send({ type: "options", options: { wasm_preview: false } });
    assert.ok(h.canvas.hidden);
    assert.deepEqual(Array.from(h.domScenes.at(-1)), ["new"]);
  } finally { h.destroy(); }
});

test("coalesced indexed edits preserve both widgets when the intermediate preview missed its paint", async () => {
  const h = previewHarness();
  const ops = [{ op: "reset", generation: 1 }];
  for (const handle of [1, 2]) {
    ops.push({ op: "create", kind: "button", object_id: "btn" + handle, handle },
      { op: "attach", handle, parent: 0 },
      { op: "set_geometry", handle, x: 4, y: handle === 1 ? 4 : 32, w: 24, h: 22 },
      { op: "apply_style", handle, name: "bg_color", value: { kind: "color", rgb: 0x2468ae } });
  }
  ops.push({ op: "commit" });
  const program = { version: 2, generation: 1, resource_scope: "design", screen: { width: 80, height: 60 },
    initial_page: "main", ops, handles: { btn1: 1, btn2: 2 } };
  const frame = { type: "preview_program", page: "main", runtime_revision: 0, resource_scope: "design" };
  const advance = (revision, index) => {
    h.send({ type: "patch", revision, base_revision: revision - 1, operations: [], scene: overlay(0) });
    const move = { ...ops[index], x: 46 };
    h.send({ ...frame, document_revision: revision, preview_generation: revision,
      preview_delta: { kind: "hot", base_generation: revision - 1, generation: revision, ops: [move] },
      op_edits: [[0, { op: "reset", generation: revision }], [index, move]] });
  };
  try {
    h.send(loadPreview("design", 1, 0));
    h.send({ ...frame, document_revision: 1, program });
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    const pixel = (x, y) => Array.from(h.runtime().copyFrame().slice((80 * y + x) * 4, (80 * y + x) * 4 + 3));
    const color = pixel(16, 15);
    assert.notDeepEqual(pixel(58, 15), color);
    advance(2, 3);
    advance(3, 7);
    await h.waitForApply();
    assert.equal(h.snapshot().painted_generation, 3);
    assert.equal(h.runtime().getDiagnostics().last_apply_mode, "delta");
    assert.deepEqual(pixel(58, 15), color);
    assert.deepEqual(pixel(58, 43), color);
    assert.notDeepEqual(pixel(16, 15), color);
    assert.equal(ops[3].x, 4);
  } finally { h.destroy(); }
});

test("matching native switch and checkbox echoes advance the frame without forcing a refresh", async () => {
  const h = previewHarness();
  const program = (generation, states) => ({
    version: 2, generation, resource_scope: "design", screen: { width: 80, height: 60 }, initial_page: "main",
    ops: [{ op: "reset" }, ...["switch", "checkbox"].flatMap((kind, index) => [
      { op: "create", kind, handle: index + 1, object_id: kind }, { op: "attach", handle: index + 1, parent: 0 },
      { op: "set_geometry", handle: index + 1, x: 4 + 38 * index, y: 6, w: 34, h: 24 },
      { op: "set_state", handle: index + 1, checked: states[index] },
    ]), { op: "commit" }],
  });
  function send(generation, states, delta, style) {
    const full = program(generation, states);
    if (style) full.ops.splice(-1, 0, style);
    h.send({ type: "preview_program", page: "main", document_revision: 1, runtime_revision: generation,
      program: full, preview_delta: delta });
  }
  try {
    h.send(loadPreview("design", 1, 0));
    h.send({ type: "options", options: { run_mode: true } });
    send(1, [false, false]);
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    const runtime = h.runtime();
    const m = runtime.module;
    for (const [handle, x] of [[1, 16], [2, 50]]) {
      runtime.setPointer(x, 16, true);
      m._js_preview_host_tick(runtime.host, 32);
      runtime.setPointer(x, 16, false);
      m._js_preview_host_tick(runtime.host, 32);
      assert.equal(m._js_preview_host_get_value(runtime.host, handle), 1);
    }
    let commits = 0;
    const commit = m._js_preview_host_commit;
    m._js_preview_host_commit = (...args) => { commits++; return commit(...args); };
    const changes = [1, 2].map(handle => ({ op: "set_state", handle, checked: true }));
    send(2, [true, true], { kind: "hot", base_generation: 1, generation: 2, ops: changes });
    await h.waitForApply();
    assert.equal(commits, 0);
    assert.equal(runtime.getDiagnostics().applied_ops, 0);
    assert.equal(h.snapshot().painted_generation, 2);
    assert.equal(h.snapshot().frame_current, true);
    send(3, [false, true], { kind: "hot", base_generation: 2, generation: 3,
      ops: [{ op: "set_state", handle: 1, checked: false }] });
    await h.waitForApply();
    assert.ok(commits > 0, "a backend override must still reach LVGL");
    assert.equal(m._js_preview_host_get_value(runtime.host, 1), 0);
    const style = { op: "apply_style", handle: 1, name: "bg_color", value: { kind: "color", rgb: 0x116688 } };
    commits = 0;
    send(4, [false, true], { kind: "hot", base_generation: 3, generation: 4, ops: [changes[1], style] }, style);
    await h.waitForApply();
    assert.ok(commits > 0, "a matching toggle cannot suppress a style edit");
    // Relative to generation 1, only the checkbox changed. Relative to the
    // current frame the style must also be removed.
    send(5, [false, true], { kind: "hot", base_generation: 1, generation: 5, ops: [changes[1]] });
    await h.waitForApply();
    assert.equal(runtime.getDiagnostics().last_apply_mode, "full");
    assert.equal(h.snapshot().painted_generation, 5);
  } finally { h.destroy(); }
});

function overlay(runtimeRevision, page = "main") {
  return { page, runtime_revision: runtimeRevision, screen: { width: 80, height: 60 }, nodes: [] };
}

function loadPreview(scope, revision, runtimeRevision) {
  return {
    type: "load", revision, snapshot: { project: scope },
    options: { page: "main", asset_context_token: scope }, scene: overlay(runtimeRevision),
  };
}

function imageProgram(scope, generation, revision, runtimeRevision, page = "main", file = "tile.png") {
  return {
    type: "preview_program", document_revision: revision, runtime_revision: runtimeRevision, page,
    program: {
      version: 2, generation, resource_scope: scope, screen: { width: 80, height: 60 }, initial_page: page,
      ops: [
        { op: "reset" }, { op: "create", kind: "image", handle: 1, object_id: "picture" },
        { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 6, y: 6, w: 8, h: 8 },
        { op: "load_image", handle: 1, asset: `${scope}/${file}`, align: "stretch" }, { op: "commit" },
      ],
    },
  };
}

test("deferred WASM startup never paints the previous project program", { timeout: 5000 }, async () => {
  const h = previewHarness();
  try {
    const assetA = h.delayAsset("a");
    assetA.bytes.resolve(greenPng);
    h.send(loadPreview("a", 10, 1));
    h.send(imageProgram("a", 1, 10, 1));
    const starting = h.start();
    h.send(loadPreview("b", 11, 2));
    h.load.resolve();
    await starting;
    await h.waitForApply();
    assert.equal(h.snapshot().scene_document_revision, 11);
    assert.equal(h.snapshot().requested_generation, NaN);
    assert.equal(h.snapshot().painted_generation, NaN);
    assert.equal(h.canvas.hidden, true);
    assert.equal(h.accepted(), false);
    assert.deepEqual(h.paints, [], "A must not write the canvas while B is compiling");

    h.send(imageProgram("b", 2, 11, 1)); // late runtime state
    h.send(imageProgram("b", 2, 11, 2, "old-page"));
    assert.equal(h.snapshot().requested_generation, NaN);
    const assetB = h.delayAsset("b");
    h.send(imageProgram("b", 2, 11, 2));
    await assetB.started.promise;
    assert.equal(h.snapshot().requested_generation, 2);
    assert.equal(h.accepted(), false);
    assetB.bytes.resolve(bluePng);
    await h.waitForApply();
    assert.deepEqual(h.paints, [bluePixel]);
    assert.equal(h.snapshot().painted_runtime_revision, 2);
    assert.equal(h.snapshot().painted_resource_scope, "b");
    assert.equal(h.accepted(), true);

    h.send({ type: "patch", base_revision: 11, revision: 12, operations: [],
      scene_delta: { kind: "incremental", runtime_revision: 2 } });
    assert.equal(h.snapshot().scene_document_revision, 12);
    assert.equal(h.snapshot().painted_document_revision, 11);
    assert.equal(h.accepted(), false);
    h.send(imageProgram("b", 2, 11, 2)); // late result from before the patch
    assert.equal(h.snapshot().requested_generation, NaN);
    h.send(imageProgram("b", 2, 12, 2)); // cached program, unchanged active page
    await h.waitForApply();
    assert.equal(h.snapshot().painted_document_revision, 12);
    assert.deepEqual(h.pixel(), bluePixel);
    assert.equal(h.accepted(), true);
  } finally { h.destroy(); }
});

test("switching to a DOM-only SDK retires the WASM frame and rejects late programs", { timeout: 5000 }, async () => {
  const h = previewHarness();
  try {
    h.delayAsset("design").bytes.resolve(bluePng);
    h.send(loadPreview("design", 12, 3));
    h.send(imageProgram("design", 1, 12, 3));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    assert.equal(h.canvas.hidden, false);

    h.send({ type: "scene", revision: 12, options: { wasm_preview: false }, scene: overlay(3) });
    h.send(imageProgram("design", 2, 12, 3));
    assert.equal(h.canvas.hidden, true);
    assert.equal(h.accepted(), false);
    assert.equal(h.snapshot().requested_generation, NaN);
    assert.equal(h.snapshot().painted_generation, NaN);

    h.send({ type: "scene", revision: 12, options: { wasm_preview: true }, scene: overlay(3) });
    assert.equal(h.canvas.hidden, true);
    h.send(imageProgram("design", 3, 12, 3));
    await h.waitForApply();
    assert.equal(h.snapshot().painted_generation, 3);
    assert.equal(h.accepted(), true);
  } finally { h.destroy(); }
});

test("same-revision scope rotation retains the painted pixels until a current asset commits", { timeout: 5000 }, async () => {
  const h = previewHarness();
  try {
    const initial = h.delayAsset("original");
    initial.bytes.resolve(bluePng);
    h.send(loadPreview("original", 12, 3));
    h.send(imageProgram("original", 1, 12, 3));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    assert.deepEqual(h.pixel(), bluePixel);
    assert.equal(h.accepted(), true);

    const discarded = h.delayAsset("superseded");
    h.send({ type: "scene", revision: 12, options: { asset_context_token: "superseded" }, scene: overlay(3) });
    h.send(imageProgram("superseded", 2, 12, 3));
    await discarded.started.promise;
    h.tick();
    assert.deepEqual(h.pixel(), bluePixel, "host creation and frame loop must not clear or overwrite the canvas");
    assert.equal(h.snapshot().requested_generation, 2);
    assert.equal(h.snapshot().painted_generation, 1);
    assert.equal(h.accepted(), false);

    h.send({ type: "scene", revision: 12, options: { asset_context_token: "migrated" }, scene: overlay(3) });
    h.send(imageProgram("superseded", 3, 12, 3)); // delayed compiler result, same DSL and runtime revisions
    assert.equal(h.snapshot().scene_resource_scope, "migrated");
    assert.equal(h.snapshot().requested_generation, NaN);
    discarded.bytes.resolve(greenPng); // controlled reader intentionally ignores abort
    await h.waitForApply();
    assert.deepEqual(h.paints, [bluePixel]);

    const migrated = h.delayAsset("migrated");
    h.send(imageProgram("migrated", 4, 12, 3));
    await migrated.started.promise;
    assert.equal(h.snapshot().requested_generation, 4);
    assert.equal(h.snapshot().painted_document_revision, 12);
    assert.equal(h.snapshot().painted_resource_scope, "original");
    assert.equal(h.canvas.hidden, false);
    assert.deepEqual(h.pixel(), bluePixel);
    assert.equal(h.accepted(), false);
    migrated.bytes.resolve(greenPng);
    await h.waitForApply();
    assert.deepEqual(h.paints, [bluePixel, greenPixel]);
    assert.equal(h.snapshot().painted_generation, 4);
    assert.equal(h.snapshot().painted_resource_scope, "migrated");
    assert.equal(h.accepted(), true);

    h.send(loadPreview("replacement", 12, 3));
    assert.equal(h.canvas.hidden, true, "a different project must not expose the retained frame");
    assert.equal(h.accepted(), false);
    const replacement = h.delayAsset("replacement");
    h.send(imageProgram("replacement", 4, 12, 3));
    await replacement.started.promise;
    assert.equal(h.snapshot().requested_generation, h.snapshot().painted_generation);
    assert.equal(h.snapshot().painted_resource_scope, "migrated");
    assert.equal(h.accepted(), false, "reused revision/generation alone cannot accept a retained frame");
    replacement.bytes.resolve(bluePng);
    await h.waitForApply();
    assert.deepEqual(h.pixel(), bluePixel);
    assert.equal(h.snapshot().painted_resource_scope, "replacement");
    assert.equal(h.accepted(), true);

    h.send({ type: "patch", base_revision: 12, revision: 13, operations: [],
      options: { asset_context_token: "replacement-2" }, scene: overlay(3) });
    assert.equal(h.canvas.hidden, true, "opening a project can also arrive as an in-place bridge patch");
    assert.equal(h.accepted(), false);
  } finally { h.destroy(); }
});

test("an atomic page scene hides the old WASM page until the destination paints", { timeout: 5000 }, async () => {
  const h = previewHarness();
  try {
    const initial = h.delayAsset("project");
    initial.bytes.resolve(bluePng);
    h.send(loadPreview("project", 12, 3));
    h.send(imageProgram("project", 1, 12, 3));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    assert.deepEqual(h.pixel(), bluePixel);
    assert.equal(h.canvas.hidden, false);

    h.send({ type: "scene", revision: 12, options: { page: "next" }, scene: overlay(3, "next") });
    assert.equal(h.snapshot().scene_page, "next");
    assert.equal(h.canvas.hidden, true);
    h.send(imageProgram("project", 2, 12, 3));
    assert.equal(h.snapshot().requested_generation, NaN);

    const destination = h.delayAsset("project", "next.png");
    h.send(imageProgram("project", 3, 12, 3, "next", "next.png"));
    await destination.started.promise;
    assert.equal(h.canvas.hidden, true);
    assert.equal(h.accepted(), false);
    destination.bytes.resolve(greenPng);
    await h.waitForApply();
    assert.deepEqual(h.pixel(), greenPixel);
    assert.equal(h.snapshot().painted_page, "next");
    assert.equal(h.accepted(), true);
  } finally { h.destroy(); }
});

function switchProgram(generation, runtimeRevision, checked, inputSequence = 0) {
  return {
    type: "preview_program", document_revision: 12, runtime_revision: runtimeRevision, page: "main", run_input_sequence: inputSequence,
    program: {
      version: 2, generation, resource_scope: "project", screen: { width: 80, height: 60 }, initial_page: "main",
      ops: [
        { op: "reset" }, { op: "create", kind: "switch", handle: 1, object_id: "enabled" },
        { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 5, y: 5, w: 50, h: 30 },
        { op: "set_state", handle: 1, checked }, { op: "commit" },
      ],
    },
  };
}

function switchSdk(h, release, checked = false, generation = 1) {
  // Deliberately collide on revision, run epoch, widget IDs and resource token.
  const message = loadPreview("project", 12, 1);
  Object.assign(message.options, { lvgl_release: release, wasm_preview: true, run_mode: true, run_epoch: 1, run_input_sequence: 0 });
  h.send(message);
  const program = switchProgram(generation, 1, checked);
  program.lvgl_release = program.program.lvgl_release = release;
  h.send(program);
  return program;
}

async function densePageReturn(t, changes = {}, runtimeRevision = 3, reload = false) {
  const copies = [];
  const bitmap = { hidden: true, getContext: () => ({ drawImage(canvas) { copies.push(canvas); } }) };
  const h = previewHarness(bitmap);
  t.after(h.destroy);
  const message = loadPreview("project", 12, 1);
  Object.assign(message.options, { run_epoch: 1, default_preview_state: true });
  message.scene.nodes = Array.from({ length: 200 }, (_, i) => ({ id: "w" + i, type: "button", x: 0, y: 0, w: 10, h: 10 }));
  h.send(message);
  h.send(switchProgram(1, 1, false));
  h.load.resolve();
  await h.start();
  await h.waitForApply();
  assert.ok(h.accepted());
  h.send({ type: "scene", revision: 12, options: { page: "next", run_epoch: 2 }, scene: overlay(2, "next") });
  assert.deepEqual(copies, [h.canvas]);
  assert.equal(bitmap.hidden, true);
  const other = switchProgram(2, 2, false);
  other.page = other.program.initial_page = "next";
  h.send(other);
  await h.waitForApply();
  assert.ok(h.accepted());
  const back = reload ? loadPreview("project", 12, runtimeRevision)
    : { type: "scene", revision: 12, scene: overlay(runtimeRevision) };
  back.options = { ...message.options, run_epoch: 3, ...changes };
  h.send(back);
  assert.equal(h.canvas.hidden, true);
  assert.equal(h.accepted(), false);
  return { h, bitmap };
}

test("a hidden design page sleeps and a quick return resumes the existing animation loop", async t => {
  const h = previewHarness();
  t.after(h.destroy);
  h.send(loadPreview("project", 12, 1));
  h.send(switchProgram(1, 1, false));
  h.load.resolve();
  await h.start();
  await h.waitForApply();
  const runtime = h.runtime();
  const step = runtime._step.bind(runtime);
  const ticks = [];
  runtime._step = (ms, ...args) => { ticks.push(ms); return step(ms, ...args); };
  h.tick();
  assert.equal(ticks.length, 1);
  h.send({ type: "scene", revision: 12, options: { page: "next" }, scene: overlay(2, "next") });
  assert.equal(h.canvas.hidden, true);
  h.tick();
  h.tick();
  assert.equal(ticks.length, 1);
  assert.equal(runtime._raf, 0);
  h.send({ type: "scene", revision: 12, options: { page: "main" }, scene: overlay(3) });
  assert.equal(h.canvas.hidden, false);
  assert.equal(h.accepted(), false, "showing the old pixels is not a new confirmation");
  h.tick();
  assert.deepEqual(ticks, [16, 16], "resume once without catching up the hidden interval");
});

test("an interactive preview continues to tick during a page change", async t => {
  const h = previewHarness();
  t.after(h.destroy);
  switchSdk(h, "9.5.0");
  h.load.resolve();
  await h.start();
  await h.waitForApply();
  h.send({ type: "scene", revision: 12, options: { page: "next", run_mode: true }, scene: overlay(2, "next") });
  h.tick();
  assert.ok(h.runtime()._raf);
});

test("a dense return page can display its snapshot without claiming a current WASM frame", async t => {
  const { h, bitmap } = await densePageReturn(t);
  assert.equal(bitmap.hidden, false);
  assert.equal(h.snapshot().painted_page, "next");
  h.tick();
  assert.equal(h.runtime()._raf, 0);
  h.send(switchProgram(3, 3, false));
  await h.waitForApply();
  assert.ok(h.runtime()._raf, "the newly applied program starts its own loop");
  assert.ok(h.accepted());
  assert.equal(bitmap.hidden, true);
});

test("editing before the return frame arrives exposes the live DOM", async t => {
  const { h, bitmap } = await densePageReturn(t);
  assert.equal(bitmap.hidden, false);
  assert.equal(h.sandbox.CanvasApp.beginTransientEdit("enabled"), false);
  assert.equal(bitmap.hidden, true);
});

test("changes to scope, state, epoch or mode invalidate a previous design bitmap", async t => {
  for (const changes of [{ asset_context_token: "other" }, { default_preview_state: false }, { run_epoch: 4 }, { run_mode: true }]) {
    const { bitmap } = await densePageReturn(t, changes);
    assert.equal(bitmap.hidden, true);
    assert.equal(bitmap.width, 0);
  }
});

test("a locale revision jump or a different document with identical counters cannot reuse the bitmap", async t => {
  for (const [revision, reload] of [[4, false], [3, true]]) {
    const { bitmap } = await densePageReturn(t, {}, revision, reload);
    assert.equal(bitmap.hidden, true);
    assert.equal(bitmap.width, 0);
  }
});

async function selectionPreview(t) {
  const h = previewHarness();
  t.after(h.destroy);
  h.send(loadPreview("project", 12, 1));
  h.send(switchProgram(1, 1, false));
  h.load.resolve();
  await h.start();
  await h.waitForApply();
  assert.ok(h.accepted());
  const bridge = h.sandbox.CanvasBridgeClient;
  const selections = [];
  h.sandbox.CanvasRenderer.updateSelectionOnly = scene => selections.push(Array.from(scene.selected_ids));
  // Only advance the page clock, never the test runner or the WASM loader.
  let time = 0;
  const timers = new Map();
  h.sandbox.performance = { now: () => time };
  h.sandbox.setTimeout = (callback, delay) => {
    timers.set(callback, time + delay);
    return callback;
  };
  h.sandbox.clearTimeout = callback => timers.delete(callback);
  const advance = ms => {
    time += ms;
    for (const [callback, due] of [...timers]) {
      if (due <= time && timers.delete(callback)) callback();
    }
  };
  // The public inspectPreview only exposes values to run-mode input.
  const checked = () => h.runtime().module._js_preview_host_get_value(h.runtime().host, 1);
  return { ...h, bridge, selections, advance, timers, checked };
}

test("a selection gives a full preview only the remaining 16 ms, even during continuous multi-select", async t => {
  const h = await selectionPreview(t);
  h.bridge.push({ type: "command", name: "select", payload: { ids: ["enabled"] } });
  h.advance(6);
  const next = switchProgram(2, 2, true);
  h.send(next);
  assert.deepEqual([...h.timers.values()], [16]);
  for (let i = 0; i < 3; i++) {
    h.advance(3);
    const ids = ["enabled", "button" + i];
    h.bridge.intent({ type: "select", ids, additive: true });
    h.send({ type: "options", options: { selected_ids: ids } });
    h.send(next);
    await h.waitForApply();
    assert.deepEqual(h.selections.at(-1), ids);
    assert.equal(h.snapshot().requested_generation, 2);
    assert.equal(h.snapshot().painted_generation, 1);
    assert.equal(h.accepted(), false);
    assert.deepEqual([...h.timers.values()], [16], "selection must not reset the deadline");
  }
  h.advance(1);
  await h.waitForApply();
  assert.ok(h.accepted());
  assert.equal(h.checked(), 1);
  assert.equal(h.timers.size, 0);
  h.advance(16);
  h.send(switchProgram(3, 3, false));
  await h.waitForApply();
  assert.equal(h.snapshot().painted_generation, 3, "an expired selection must not defer the next program");
});

test("a lost projection or continuous page selections cannot starve a full rebuild", async t => {
  const h = await selectionPreview(t);
  const click = () => h.bridge.intent({ type: "select", ids: ["enabled"] });
  h.send({ type: "scene", revision: 12, options: { page: "next" }, scene: overlay(2, "next") });
  const next = switchProgram(2, 2, true);
  next.page = next.program.initial_page = "next";
  click();
  h.send(next);
  assert.deepEqual([...h.timers.values()], [112]);
  h.advance(56);
  click();
  h.advance(55);
  click();
  assert.deepEqual([...h.timers.values()], [112]);
  assert.equal(h.snapshot().painted_generation, 1);
  h.advance(1);
  await h.waitForApply();
  assert.ok(h.accepted());
  assert.equal(h.snapshot().painted_page, "next");
});

test("the latest page selection waits for its own inspector projection and frame", async t => {
  const h = await selectionPreview(t);
  h.send({ type: "scene", revision: 12, options: { page: "next" }, scene: overlay(2, "next") });
  const next = switchProgram(2, 2, true);
  next.page = next.program.initial_page = "next";
  h.bridge.intent({ type: "select", ids: ["enabled"], interaction_id: "first" });
  h.advance(22);
  h.send(next);
  h.send({ type: "ui_state", revision: 12, projection_sequence: 1, selection_interaction_id: "first" });
  h.tick();
  h.bridge.push({ type: "command", name: "select", payload: { ids: ["enabled"], request_id: "second" } });
  assert.equal(h.bridge.beforePreviewFetch(), undefined, "commands may fetch while the inspector updates");
  h.advance(0);
  h.send({ type: "ui_delta", revision: 12, projection_sequence: 2, changes: {
    command_result: { request_id: "other" },
  } });
  h.advance(24);
  h.tick();
  await h.waitForApply();
  assert.equal(h.snapshot().painted_generation, 1);
  h.send({ type: "ui_delta", revision: 12, projection_sequence: 3, changes: {
    command_result: { request_id: "second", command: "select", ok: true },
  } });
  await h.waitForApply();
  assert.equal(h.snapshot().painted_generation, 1);
  h.tick();
  h.advance(0);
  await h.waitForApply();
  assert.ok(h.accepted());
  assert.equal(h.timers.size, 0);
});

test("preview decoding yields to the latest page click with a single bounded wait", async t => {
  const h = await selectionPreview(t);
  h.send({ type: "scene", revision: 12, options: { page: "next" }, scene: overlay(2, "next") });
  const click = interaction_id => h.bridge.intent({ type: "select", ids: ["enabled"], interaction_id });
  const confirm = id => h.send({ type: "ui_state", revision: 12, selection_interaction_id: id });
  click("first");
  h.advance(56);
  let ready = false;
  assert.equal(h.bridge.beforePreviewFetch(), h.bridge.beforePreviewDecode(), "one budget for transfer and parsing");
  const wait = h.bridge.beforePreviewDecode().then(() => { ready = true; });
  click("second");
  assert.ok(h.bridge.beforePreviewDecode());
  confirm("first");
  h.tick();
  await Promise.resolve();
  assert.equal(ready, false);
  confirm("second");
  h.advance(22);
  await Promise.resolve();
  assert.equal(ready, false, "a second selection still owns the paint after 78 ms");
  h.tick();
  h.advance(0);
  await wait;
  assert.ok(ready);
  assert.equal(h.timers.size, 0);
  click("lost");
  const expired = h.bridge.beforePreviewDecode();
  h.advance(40);
  click("again");
  h.advance(72);
  await expired;
  assert.equal(h.bridge.beforePreviewDecode(), undefined);
});

test("a delayed canvas selection cannot paint the old page or start the next page early", async t => {
  const h = await selectionPreview(t);
  h.bridge.intent({ type: "select", ids: ["enabled"] });
  const old = switchProgram(2, 2, true);
  h.send(old);
  assert.deepEqual([...h.timers.values()], [16]);
  h.advance(5);
  h.send({ type: "scene", revision: 12, options: { page: "next" }, scene: overlay(3, "next") });
  h.bridge.intent({ type: "select", ids: ["enabled"], interaction_id: "next-selection" });
  const next = switchProgram(3, 3, false);
  next.page = next.program.initial_page = "next";
  h.send(next);
  const blits = h.blits.length;
  h.advance(11);
  h.send(old);
  await h.waitForApply();
  assert.equal(h.blits.length, blits);
  assert.equal(h.canvas.hidden, true);
  assert.equal(h.snapshot().requested_generation, 3);
  h.advance(5);
  h.send({ type: "ui_state", revision: 12, selection_interaction_id: "next-selection" });
  h.tick();
  h.advance(0);
  await h.waitForApply();
  assert.ok(h.accepted());
  assert.equal(h.snapshot().painted_page, "next");
  assert.equal(h.checked(), 0);
});

test("a hot preview delta during selection bypasses the full-program delay", async t => {
  const h = await selectionPreview(t);
  h.bridge.intent({ type: "select", ids: ["enabled"] });
  const update = switchProgram(2, 2, true);
  update.preview_delta = {
    kind: "hot", generation: 2, base_generation: 1,
    ops: update.program.ops.filter(op => op.op === "set_state"),
  };
  h.send(update);
  await h.waitForApply();
  assert.equal(h.timers.size, 0);
  assert.ok(h.accepted());
  assert.equal(h.snapshot().delta_count, 1);
  assert.equal(h.checked(), 1);
});

test("retiring the SDK discards its delayed frame and run mode never waits for editor selection", async t => {
  const h = await selectionPreview(t);
  h.bridge.intent({ type: "select", ids: ["enabled"] });
  const old = switchProgram(2, 1, false);
  h.send(old);
  assert.equal(h.timers.size, 1);
  const previous = h.runtime();
  switchSdk(h, "8.4.0", true, 2);
  await h.start();
  await h.waitForApply();
  assert.equal(previous.module, null);
  assert.ok(h.accepted());
  assert.equal(h.snapshot().painted_lvgl_release, "8.4.0");
  const blits = h.blits.length;
  h.advance(16);
  h.send(old);
  await h.waitForApply();
  assert.equal(h.blits.length, blits);
  assert.equal(h.value(), 1);
  assert.ok(h.accepted());
  assert.equal(h.timers.size, 0);
});

test("only the latest SDK can paint and dispatch after 8→9→8 with unresolved loads and held input", { timeout: 10000 }, async () => {
  const h = previewHarness();
  try {
    switchSdk(h, "8.4.0");
    const obsolete8 = h.start();
    const stale9 = switchSdk(h, "9.5.0", true, 99);
    const obsolete9 = h.start();
    switchSdk(h, "8.4.0");
    h.load.resolve();
    await Promise.all([obsolete8, obsolete9, h.start()]);
    await h.waitForApply();
    assert.ok(h.accepted());
    assert.equal(h.runtime().lvglRelease, "8.4.0");
    assert.equal(h.mode.textContent, "LVGL 8.4.0 · WASM");
    assert.equal(h.value(), 0);
    h.send(stale9);
    assert.equal(h.snapshot().requested_generation, 1);
    h.pointer("down");
    assert.equal(h.intents.at(-1).lvgl_release, "8.4.0");
    const count = h.intents.length;
    switchSdk(h, "9.5.0", true);
    assert.equal(h.canvas.hidden, true);
    assert.equal(h.accepted(), false);
    await h.start();
    await h.waitForApply();
    assert.equal(h.snapshot().painted_lvgl_release, "9.5.0");
    assert.equal(h.value(), 1);
    h.pointer("up");
    assert.equal(h.intents.length, count, "a release must not reach the new kernel");
    switchSdk(h, "8.4.0");
    await h.start();
    await h.waitForApply();
    assert.equal(h.value(), 0);
    assert.equal(h.snapshot().painted_lvgl_release, "8.4.0");
    assert.equal(h.retry.hidden, true);
  } finally { h.destroy(); }
});

for (const release of ["8.4.0", "9.5.0"]) {
  test(release + " restarts a trapped frame once, then waits for a new program", { timeout: 12000 }, async () => {
    const h = previewHarness();
    try {
      h.load.resolve();
      switchSdk(h, release, true, 1);
      await h.start();
      await h.waitForApply();
      assert.ok(h.accepted());
      const first = h.runtime();
      const trap = () => { throw new WebAssembly.RuntimeError("tick interrupted"); };
      first._step = trap;
      h.tick();
      assert.notEqual(h.runtime(), first);
      await h.start();
      await h.waitForApply();
      assert.ok(h.accepted());
      assert.equal(h.value(), 1);
      const second = h.runtime();
      second._step = trap;
      h.tick();
      assert.equal(h.accepted(), false);
      assert.equal(h.runtime(), second);
      assert.equal(h.retry.hidden, false);
      switchSdk(h, release, false, 2);
      await h.start();
      await h.waitForApply();
      assert.ok(h.accepted());
      assert.equal(h.value(), 0);
    } finally { h.destroy(); }
  });
}

test("a mismatched kernel blocks interaction and offers retry without showing old pixels", { timeout: 10000 }, async () => {
  const h = previewHarness();
  try {
    h.load.resolve();
    switchSdk(h, "9.5.0");
    await h.start();
    await h.waitForApply();
    assert.ok(h.accepted());
    const factory8 = h.sandbox.createLvglPreview8;
    h.sandbox.createLvglPreview8 = h.sandbox.createLvglPreview;
    const message = switchSdk(h, "8.4.0");
    await h.start();
    assert.ok(h.canvas.hidden);
    assert.equal(h.accepted(), false);
    assert.match(h.mode.textContent, /8\.4\.0.*近似布局/);
    assert.equal(h.retry.hidden, false);
    h.pointer("down");
    h.pointer("up");
    assert.deepEqual(h.intents, []);
    h.sandbox.createLvglPreview8 = factory8;
    h.retry.click();
    h.send(message);
    await h.start();
    await h.waitForApply();
    assert.ok(h.accepted());
    assert.equal(h.snapshot().painted_lvgl_release, "8.4.0");
    assert.equal(h.retry.hidden, true);
  } finally { h.destroy(); }
});

test("transient switch value patches update checked state in real WASM", { timeout: 5000 }, async () => {
  const h = previewHarness();
  try {
    const message = loadPreview("project", 12, 1);
    Object.assign(message.options, { run_mode: true, run_epoch: 1, run_input_sequence: 0 });
    h.send(message);
    h.send(switchProgram(1, 1, false));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    assert.equal(h.value(), 0);
    assert.equal(h.setTransientProperty("enabled", "value", 1, { type: "switch" }), true);
    assert.equal(h.value(), 1);
  } finally { h.destroy(); }
});

test("rapid real switches keep both edges and ignore intermediate authoritative echoes", { timeout: 5000 }, async () => {
  const h = previewHarness();
  function echo(revision, sequence) {
    h.send({ type: "scene", revision: 12, options: { run_input_sequence: sequence }, scene: overlay(revision) });
  }
  try {
    const message = loadPreview("project", 12, 1);
    Object.assign(message.options, { run_mode: true, run_epoch: 1, run_input_sequence: 0 });
    h.send(message);
    h.send(switchProgram(1, 1, false));
    h.load.resolve();
    await h.start();
    await h.waitForApply();
    h.tick();
    assert.equal(h.value(), 0);
    assert.deepEqual(h.intents, [], "committing a native program cannot forward construction events");

    h.pointer("down");
    assert.ok(h.intents.at(-1).events.some((event) => event.event === "pressed"));
    echo(2, h.intents.at(-1).sequence);
    h.send(switchProgram(2, 2, false, h.intents.at(-1).sequence));
    await h.waitForApply();
    assert.equal(h.snapshot().painted_generation, 1, "do not rebuild under a held pointer");
    h.pointer("up");
    assert.equal(h.value(), 1);
    const firstRelease = h.intents.at(-1);
    assert.deepEqual(firstRelease.events.map((event) => event.event), ["value_changed", "released", "clicked"]);
    assert.equal(firstRelease.events[0].value, 1);

    h.pointer("down");
    h.pointer("up");
    assert.equal(h.value(), 0, "same widget must toggle again before backend sync completes");
    assert.equal(h.intents.at(-1).events[0].value, 0);
    echo(3, firstRelease.sequence);
    h.send(switchProgram(3, 3, true, firstRelease.sequence));
    await h.waitForApply();
    assert.equal(h.value(), 0, "the echo of the first click must not overwrite the second result");
    assert.equal(h.snapshot().painted_generation, 1);
    h.send({ type: "options", options: { run_input_sequence: h.intents.at(-1).sequence } });
    await h.waitForApply();
    assert.equal(h.value(), 0, "an options acknowledgment cannot make an older program authoritative");
    echo(4, h.intents.at(-1).sequence);
    h.send(switchProgram(4, 4, false, h.intents.at(-1).sequence));
    await h.waitForApply();
    assert.equal(h.snapshot().painted_generation, 4);
    assert.equal(h.value(), 0);
    assert.equal(h.accepted(), true);
  } finally { h.destroy(); }
});

test("pointer cancellation and run epoch changes cannot replay old switch releases", { timeout: 5000 }, async () => {
  const h = previewHarness();
  try {
    const message = loadPreview("project", 12, 1);
    Object.assign(message.options, { run_mode: true, run_epoch: 1, run_input_sequence: 0 });
    h.send(message);
    h.send(switchProgram(1, 1, false));
    h.load.resolve();
    await h.start();
    await h.waitForApply();

    h.pointer("down");
    const afterPress = h.intents.length;
    h.pointer("cancel");
    h.tick();
    assert.equal(h.intents.length, afterPress, "cancellation cannot dispatch RELEASED/CLICKED");
    assert.equal(h.value(), 0);

    h.pointer("down");
    const priorInput = h.intents.at(-1).sequence;
    h.send({ type: "scene", revision: 12, options: { run_mode: false, run_epoch: 2, run_input_sequence: priorInput }, scene: overlay(2) });
    h.send(switchProgram(2, 2, false));
    await h.waitForApply();
    h.send({ type: "scene", revision: 12, options: { run_mode: true, run_epoch: 3 }, scene: overlay(3) });
    h.pointer("up"); // Browser still owned the gesture in the earlier run epoch.
    h.pointer("down"); // Incoming run epoch has not published a WASM frame yet.
    h.pointer("up");
    assert.equal(h.intents.at(-1).sequence, priorInput, "never send a stale release or switch to DOM during rebuild");
    h.send(switchProgram(3, 3, false));
    await h.waitForApply();
    h.pointer("down");
    h.pointer("up");
    assert.equal(h.value(), 1, "the first fresh gesture after re-entry must complete normally");
    assert.equal(h.intents.at(-1).run_epoch, 3);
    assert.equal(h.intents.at(-1).events[0].value, 1);
  } finally { h.destroy(); }
});
