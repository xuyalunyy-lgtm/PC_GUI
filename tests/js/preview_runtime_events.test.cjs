"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const root = path.resolve(__dirname, "../..");
require(path.join(root, "preview_wasm/js/lvgl_preview_runtime.js"));
const Runtime = globalThis.LvglPreviewRuntime;

function eventDispatchHarness(runtime, runMode) {
  const sent = [];
  const bridge = { options: { run_mode: runMode }, intent: (intent) => sent.push(intent) };
  const sandbox = { previewRuntime: runtime, window: { CanvasBridgeClient: bridge, LvglPreviewRuntime: Runtime } };
  vm.createContext(sandbox);
  const source = fs.readFileSync(path.join(root, "canvas_web/app.js"), "utf8");
  const start = source.indexOf("  function dispatchWasmEvents(");
  const end = source.indexOf("  function mapDomKeyToLvgl(", start);
  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), sandbox);
  return { dispatch: sandbox.dispatchWasmEvents, bridge, sent };
}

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
    assert.ok(design.sent.some((intent) => intent.id === "button" && intent.type === "event"), "run mode must retain real LVGL event forwarding");
  } finally {
    runtime.destroy();
  }
});

test("design-mode dispatch drops construction events without reading values or replaying them later", () => {
  let textReads = 0;
  const h = eventDispatchHarness({ getText() { textReads += 1; return "runtime text"; } }, false);
  const events = [
    { id: "textarea", code: Runtime.LV_EVENT.FOCUSED, value: 0 },
    { id: "textarea", code: Runtime.LV_EVENT.VALUE_CHANGED, value: 0 },
  ];
  h.dispatch(events);
  assert.equal(h.sent.length, 0);
  assert.equal(textReads, 0);
  h.bridge.options.run_mode = true;
  h.dispatch([]);
  assert.equal(h.sent.length, 0, "discarded design events must not replay on entering run mode");
  h.dispatch(events);
  assert.deepEqual(JSON.parse(JSON.stringify(h.sent)), [
    { type: "event", id: "textarea", event: "focused", value: 0 },
    { type: "event", id: "textarea", event: "value_changed", value: "runtime text" },
  ]);
  assert.equal(textReads, 1);
  h.bridge.options.run_mode = false;
  h.dispatch(events);
  assert.equal(h.sent.length, 2, "events received after leaving run mode must also be discarded");
  h.bridge.options = null;
  h.dispatch(events);
  assert.equal(textReads, 1, "an uninitialized mode must be treated as design mode");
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
  const sandbox = { $: () => stage, window: { addEventListener() {} } };
  vm.createContext(sandbox);
  const source = fs.readFileSync(path.join(root, "canvas_web/editor.js"), "utf8");
  const start = source.indexOf("  let spaceHeld = false;");
  const end = source.indexOf('    stageWrap.addEventListener("wheel",', start);
  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end) + "\n}", sandbox);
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
