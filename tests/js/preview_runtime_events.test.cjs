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

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function previewHarness() {
  const dist = path.join(root, "preview_wasm/dist");
  const createModule = require(path.join(dist, "lvgl_preview.js"));
  const load = deferred();
  const imageRequests = new Map();
  const paints = [];
  const raf = new Map();
  let nextRaf = 0;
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
    document: { getElementById: (id) => id === "lvgl-canvas" ? canvas : null },
    ImageData: class { constructor(data, w, h) { Object.assign(this, { data, width: w, height: h }); } },
    location: { search: "?automation=1&defer_wasm=1" }, addEventListener() {},
    requestAnimationFrame(callback) { raf.set(++nextRaf, callback); return nextRaf; },
    cancelAnimationFrame(id) { raf.delete(id); },
    CanvasInteract: { setScene() {}, bind() {} },
    // The harness renders real WASM pixels; there is no DOM selection layer.
    CanvasRenderer: {
      paintScene() {},
      updateInteraction(scene) { assert.deepEqual(Array.from(scene.selected_ids), []); },
      buildSceneFromSnapshot(_snapshot, options) { return overlay(0, options.page); },
    },
    createLvglPreview: () => load.promise.then(() => createModule({ locateFile: (name) => path.join(dist, name) })),
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  function run(file) { vm.runInContext(fs.readFileSync(path.join(root, file), "utf8"), sandbox, { filename: file }); }
  run("canvas_web/bridge.js");
  run("preview_wasm/js/lvgl_preview_runtime.js");
  const bridge = sandbox.CanvasBridgeClient;
  bridge.push = () => {};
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
  run("canvas_web/app.js");
  // Expose only the production acceptance predicate; do not run an unrelated
  // WebView workflow just to exercise its startup wait.
  const automation = fs.readFileSync(path.join(root, "canvas_web/automation.js"), "utf8");
  const predicate = automation.slice(automation.indexOf("  function hasCurrentPreviewFrame("), automation.indexOf("  async function startWasmAcceptance("));
  vm.runInContext("const bridge = CanvasBridgeClient;\n" + predicate, sandbox);
  return {
    send: (message) => bridge.handleInbound(message), pixel: () => rgba, paints, canvas, load,
    start: sandbox.CanvasApp.startWasmPreview, snapshot: sandbox.CanvasApp.getPerformanceSnapshot,
    accepted: () => sandbox.hasCurrentPreviewFrame(sandbox.CanvasApp.getPerformanceSnapshot()),
    waitForApply: async () => { await runtime._applyTail; await Promise.resolve(); },
    tick() {
      for (const [id, callback] of [...raf]) { raf.delete(id); callback(16); }
    },
    delayAsset(scope) {
      const request = { started: deferred(), bytes: deferred() };
      imageRequests.set(`${scope}/tile.png`, request);
      return request;
    },
    destroy: () => runtime?.destroy(),
  };
}

const bluePng = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEElEQVR4nGNgYPiPAw0pCQCpcD/BFMrqcwAAAABJRU5ErkJggg==", "base64");
const greenPng = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEElEQVR4nGNg+M+AHQ0tCQDpMD/B9YBzjgAAAABJRU5ErkJggg==", "base64");
const bluePixel = [0, 0, 255, 255];
const greenPixel = [0, 255, 0, 255];

function overlay(runtimeRevision, page = "main") {
  return { page, runtime_revision: runtimeRevision, screen: { width: 80, height: 60 }, nodes: [] };
}

function loadPreview(scope, revision, runtimeRevision) {
  return {
    type: "load", revision, snapshot: { project: scope },
    options: { page: "main", asset_context_token: scope }, scene: overlay(runtimeRevision),
  };
}

function imageProgram(scope, generation, revision, runtimeRevision, page = "main") {
  return {
    type: "preview_program", document_revision: revision, runtime_revision: runtimeRevision, page,
    program: {
      version: 2, generation, resource_scope: scope, screen: { width: 80, height: 60 }, initial_page: page,
      ops: [
        { op: "reset" }, { op: "create", kind: "image", handle: 1, object_id: "picture" },
        { op: "attach", handle: 1, parent: 0 }, { op: "set_geometry", handle: 1, x: 6, y: 6, w: 8, h: 8 },
        { op: "load_image", handle: 1, asset: `${scope}/tile.png`, align: "stretch" }, { op: "commit" },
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
    h.send({ type: "options", options: { asset_context_token: "superseded" } });
    h.send({ type: "scene", scene: overlay(3) });
    h.send(imageProgram("superseded", 2, 12, 3));
    await discarded.started.promise;
    h.tick();
    assert.deepEqual(h.pixel(), bluePixel, "host creation and frame loop must not clear or overwrite the canvas");
    assert.equal(h.snapshot().requested_generation, 2);
    assert.equal(h.snapshot().painted_generation, 1);
    assert.equal(h.accepted(), false);

    h.send({ type: "options", options: { asset_context_token: "migrated" } });
    h.send(imageProgram("superseded", 3, 12, 3)); // delayed compiler result, same DSL and runtime revisions
    assert.equal(h.snapshot().scene_resource_scope, "migrated");
    assert.equal(h.snapshot().requested_generation, NaN);
    discarded.bytes.resolve(greenPng); // controlled reader intentionally ignores abort
    await h.waitForApply();
    assert.deepEqual(h.paints, [bluePixel]);

    const migrated = h.delayAsset("migrated");
    h.send({ type: "scene", scene: overlay(3) });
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
