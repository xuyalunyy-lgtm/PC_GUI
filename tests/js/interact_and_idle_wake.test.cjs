"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function createInteractHarness() {
  const intents = [];
  const transientCalls = [];
  const windowListeners = new Map();
  const stageListeners = new Map();
  const wrapListeners = new Map();
  let rafQueue = [];
  let nextRafId = 1;
  let captured = [];
  let released = [];
  let stageRect = { left: 100, top: 50, width: 320, height: 240 };

  function addListener(map, type, fn) {
    if (!map.has(type)) map.set(type, []);
    map.get(type).push(fn);
  }
  function emit(map, type, ev) {
    for (const fn of (map.get(type) || [])) fn(ev);
  }

  const stageWrap = {
    addEventListener: (t, fn) => addListener(wrapListeners, t, fn),
  };
  const stage = {
    parentElement: stageWrap,
    dataset: { scale: "1" },
    getBoundingClientRect: () => ({ ...stageRect }),
    addEventListener: (t, fn) => addListener(stageListeners, t, fn),
    setPointerCapture: (id) => captured.push(id),
    releasePointerCapture: (id) => released.push(id),
  };

  const window = {
    performance,
    addEventListener: (t, fn) => addListener(windowListeners, t, fn),
    requestAnimationFrame: (fn) => {
      const id = nextRafId++;
      rafQueue.push({ id, fn });
      return id;
    },
    cancelAnimationFrame: (id) => {
      rafQueue = rafQueue.filter((item) => item.id !== id);
    },
    CanvasBridgeClient: {
      options: {},
      revision: 1,
      intent: (msg) => intents.push(msg),
    },
    CanvasRenderer: {
      updateInteraction() {},
      updateTransientNode() {},
      updateMarquee() {},
      updateLayoutTarget() {},
      updateSnapGuides() {},
      updateTransformHud() {},
      updateEditScope() {},
    },
    CanvasApp: {
      beginTransientEdit: (id) => transientCalls.push(["begin", id]),
      updateTransientGeometry: (id, patch) => transientCalls.push(["resize", id, patch.width]),
      updateTransientGeometryBatch: () => {},
      commitTransientEdit: (id) => transientCalls.push(["commit", id]),
      rollbackTransientEdit: (id) => transientCalls.push(["rollback", id]),
    },
  };
  window.window = window;
  const ctx = vm.createContext(window);
  const src = fs.readFileSync(path.join(__dirname, "../../canvas_web/interact.js"), "utf8");
  vm.runInContext(src, ctx, { filename: "interact.js" });
  window.CanvasInteract.bind({ stage, screen: {}, assist: {}, selection: {} });

  const flushRaf = () => {
    const list = rafQueue.splice(0);
    for (const item of list) item.fn(16);
  };

  return {
    interact: window.CanvasInteract,
    window,
    intents,
    transientCalls,
    captured,
    released,
    stage,
    setStageRect: (r) => { stageRect = r; },
    flushRaf,
    down: (ev) => emit(stageListeners, "pointerdown", { button: 0, pointerId: 1, isTrusted: true, target: {}, preventDefault() {}, ...ev }),
    move: (ev) => emit(windowListeners, "pointermove", { pointerId: 1, buttons: 1, pointerType: "mouse", isTrusted: true, ...ev }),
    up: (ev) => emit(windowListeners, "pointerup", { pointerId: 1, buttons: 0, pointerType: "mouse", isTrusted: true, ...ev }),
    cancel: (ev) => emit(windowListeners, "pointercancel", { pointerId: 1, ...ev }),
    keydown: (key) => emit(windowListeners, "keydown", { key, preventDefault() {}, stopPropagation() {} }),
    scrollWrap: () => emit(wrapListeners, "scroll", {}),
  };
}

test("an invalid inspector draft rolls back optimistic selection and releases its drag", async () => {
  const h = createInteractHarness();
  for (const file of ["edit_session.js", "command_client.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../../canvas_web", file), "utf8"), h.window, { filename: file });
  }
  let invalid = true;
  const client = h.window.CommandClient.create({
    editSession: h.window.EditSession.create({
      needsFlush: () => invalid,
      validate: () => invalid ? { ok: false, error: "invalid width" } : null,
    }),
    sendIntent: h.window.CanvasBridgeClient.intent,
    setTimeout, clearTimeout,
  });
  h.window.CanvasBridgeClient.intent = client.intent;
  h.window.CanvasBridgeClient.options.selected_ids = ["a"];
  const painted = [];
  h.window.CanvasRenderer.updateInteraction = scene => painted.push(Array.from(scene.selected_ids));
  const scene = { page: "main", screen: { width: 320, height: 240 }, selected_ids: ["a"], nodes: [
    { id: "a", type: "button", x: 100, y: 30, w: 60, h: 30 },
    { id: "b", type: "button", x: 20, y: 30, w: 60, h: 30 },
  ] };
  h.interact.setScene(scene);
  const click = { clientX: 130, clientY: 90 };
  h.down(click);
  assert.deepEqual(painted.at(-1), ["b"]);
  await new Promise(setImmediate);
  assert.deepEqual(painted.at(-1), ["a"]);
  assert.equal(h.interact.drag, null);
  assert.deepEqual(h.released, [1]);
  h.move({ clientX: 160, clientY: 90 });
  h.up({ clientX: 160, clientY: 90 });
  assert.equal(scene.nodes[1].x, 20);
  assert.equal(h.intents.length, 0);
  h.down({ ...click, shiftKey: true });
  assert.deepEqual(painted.at(-1), ["a", "b"]);
  await new Promise(setImmediate);
  assert.deepEqual(painted.at(-1), ["a"]);
  h.down({ clientX: 105, clientY: 55 });
  h.up(click);
  assert.deepEqual(painted.at(-1), ["b"]);
  await new Promise(setImmediate);
  assert.deepEqual(painted.at(-1), ["a"]);
  h.window.EditorChrome = { showWidgetContextMenu: (_x, _y, _node, ids) => client.command("select", { ids }) };
  h.interact.onContextMenu({ ...click, preventDefault() {} });
  assert.deepEqual(painted.at(-1), ["b"]);
  await new Promise(setImmediate);
  assert.deepEqual(painted.at(-1), ["a"]);
  scene.nodes[0].parent = "frame";
  h.interact.selectParent();
  assert.deepEqual(painted.at(-1), ["frame"]);
  await new Promise(setImmediate);
  assert.deepEqual(painted.at(-1), ["a"]);
  assert.equal(h.intents.length, 0);
  invalid = false;
  h.down(click);
  assert.deepEqual(painted.at(-1), ["b"]);
  await new Promise(setImmediate);
  assert.deepEqual(painted.at(-1), ["b"]);
  assert.equal(h.intents.length, 1);
  assert.deepEqual(Array.from(h.intents[0].ids), ["b"]);
});

test("late selection failures cannot undo a later click, confirmation or page change", async () => {
  for (const update of ["click", "confirmation", "page"]) {
    const h = createInteractHarness();
    const scene = { page: "main", screen: { width: 320, height: 240 }, selected_ids: [], nodes: [
      { id: "a", type: "button", x: 20, y: 30, w: 60, h: 30 },
      { id: "b", type: "button", x: 100, y: 30, w: 60, h: 30 },
    ] };
    h.interact.setScene(scene);
    h.window.CanvasBridgeClient.options.selected_ids = [];
    let finish;
    h.window.CanvasBridgeClient.intent = () => new Promise(resolve => { finish = resolve; });
    h.down({ clientX: 130, clientY: 90 });
    h.up({ clientX: 130, clientY: 90 });
    if (update === "click") {
      h.window.CanvasBridgeClient.intent = () => Promise.resolve({ ok: true });
      h.down({ clientX: 210, clientY: 90 });
    } else if (update === "confirmation") scene.selected_ids = ["b"];
    else h.interact.setScene({ ...scene, page: "settings", selected_ids: ["b"] });
    finish({ ok: false, blocked: true });
    await new Promise(setImmediate);
    assert.deepEqual(Array.from(h.interact.scene.selected_ids), ["b"]);
    if (update === "click") assert.equal(h.interact.drag.id, "b");
  }
});

test("resize paints a repeated release point once, and a newer release wins over a queued frame", () => {
  for (const [painted, release, expected] of [[true, 200, 80], [false, 210, 90]]) {
    const h = createInteractHarness();
    const box = { id: "b1", type: "button", x: 20, y: 30, w: 60, h: 30 };
    h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [box], selected_ids: ["b1"] });
    const handle = { dataset: { id: "b1", direction: "e" } };
    h.down({ clientX: 180, clientY: 95, target: {closest: selector => selector === ".sel-handle" ? handle : null} });
    h.move({ clientX: 200, clientY: 95 });
    if (painted) h.flushRaf();
    h.up({ clientX: release, clientY: 95 });
    h.flushRaf();
    assert.deepEqual(h.transientCalls.filter(row => row[0] === "resize"), [["resize", "b1", expected]]);
    assert.deepEqual(h.intents.filter(row => row.type === "resize").map(row => row.width), [expected]);
  }
});

test("a scene refresh between the last frame and pointerup preserves the drag on the current nodes", () => {
  for (const mode of ["resize", "move"]) {
    const h = createInteractHarness();
    const scene = () => ({
      page: "home", screen: { width: 320, height: 240 }, selected_ids: ["b1"],
      nodes: [{ id: "b1", type: "button", x: 20, y: 30, w: 60, h: 30 }],
    });
    h.interact.setScene(scene());
    const handle = { dataset: { id: "b1", direction: "nw" } };
    const target = mode === "resize" ? { closest: s => s === ".sel-handle" ? handle : null } : {};
    h.down({ clientX: 120, clientY: 80, target });
    h.move({ clientX: 104, clientY: 64 });
    h.flushRaf();
    const fresh = scene();
    h.interact.setScene(fresh);
    h.up({ clientX: 104, clientY: 64 });
    const committed = h.intents.filter(event => event.type === mode);
    assert.equal(committed.length, 1);
    // The left edge at x=4 snaps to the screen boundary.
    assert.deepEqual([committed[0].x, committed[0].y], [0, 14]);
    if (mode === "resize") assert.deepEqual([committed[0].width, committed[0].height], [80, 46]);
    assert.equal(h.interact.hitTest(5, 15), fresh.nodes[0]);
  }
});

test("a page switch, lock or removal cancels a pending drag without restoring obsolete geometry", () => {
  for (const change of ["page", "lock", "remove"]) {
    const h = createInteractHarness();
    const box = { id: "b1", type: "button", x: 20, y: 30, w: 60, h: 30 };
    const original = { page: "home", screen: { width: 320, height: 240 }, nodes: [box], selected_ids: ["b1"] };
    h.interact.setScene(original);
    h.down({ clientX: 130, clientY: 90 });
    h.move({ clientX: 146, clientY: 90 });
    const next = { ...box, x: 190, locked: change === "lock" };
    h.interact.setScene({ ...original, page: change === "page" ? "settings" : "home", nodes: change === "remove" ? [] : [next] });
    h.flushRaf();
    h.up({ clientX: 146, clientY: 90 });
    assert.equal(next.x, 190);
    assert.equal(h.interact.drag, null);
    assert.equal(h.intents.filter(intent => intent.type === "move").length, 0);
    assert.deepEqual(h.transientCalls, [["begin", "b1"], ["rollback", "b1"]]);
  }
});

test("a click never scans off-target widgets for descendants, layout siblings or snap edges", () => {
  for (const layout of [undefined, "grid"]) {
    const h = createInteractHarness();
    let reads = 0;
    const first = { id: "a", x: 20, y: 30, w: 60, h: 30, parent_layout: layout };
    const second = { id: "b", get x() { reads++; return 240; }, y: 140, w: 60, h: 30,
      get parent() { reads++; return undefined; }, parent_layout: layout };
    h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [first, second], selected_ids: [] });
    reads = 0;
    h.down({ clientX: 130, clientY: 90 });
    h.move({ clientX: 133, clientY: 90 });
    h.up({ clientX: 133, clientY: 90 });
    assert.equal(reads, 0);
    assert.deepEqual(h.intents.map(event => event.type), ["select"]);
    assert.deepEqual(h.transientCalls, []);
    assert.deepEqual(h.released, [1]);
  }
});

test("a refresh before crossing the move threshold uses live descendants and takes one snap snapshot", () => {
  const h = createInteractHarness();
  const scene = { page: "home", screen: { width: 320, height: 240 }, selected_ids: ["box"],
    nodes: [{ id: "box", x: 10, y: 10, w: 90, h: 60 }] };
  h.interact.setScene(scene);
  const exclusions = [];
  const collect = h.interact.collectSnapTargets;
  h.interact.collectSnapTargets = function(ids) {
    exclusions.push(Array.from(ids));
    return collect.call(this, ids);
  };
  h.down({ clientX: 115, clientY: 75 });
  const parent = { ...scene.nodes[0], x: 30 };
  const child = { id: "label", x: 45, y: 20, w: 30, h: 24, parent: "box" };
  h.interact.setScene({ ...scene, nodes: [parent, child] });
  assert.deepEqual(exclusions, []);
  h.move({ clientX: 119, clientY: 75 });
  h.move({ clientX: 135, clientY: 75 });
  h.flushRaf();
  assert.deepEqual(exclusions, [["box", "label"]]);
  assert.deepEqual([parent.x, child.x], [50, 65]);
  h.cancel();
  assert.deepEqual([parent.x, child.x, scene.nodes[0].x], [30, 45, 10]);
  assert.deepEqual(h.transientCalls, [["begin", "box"], ["rollback", "box"]]);
});

test("cancelling an unarmed group cannot restore one widget's geometry over the others", () => {
  const h = createInteractHarness();
  const scene = { page: "home", screen: { width: 320, height: 240 }, selected_ids: ["a", "b"], nodes: [
    { id: "a", x: 20, y: 30, w: 60, h: 30 }, { id: "b", x: 115, y: 52, w: 44, h: 28 },
  ] };
  h.interact.setScene(scene);
  h.down({ clientX: 130, clientY: 90 });
  const updated = scene.nodes.map(node => ({ ...node, x: node.x + 10 }));
  h.interact.setScene({ ...scene, nodes: updated });
  h.keydown("Escape");
  assert.deepEqual(updated.map(node => [node.x, node.y]), [[30, 30], [125, 52]]);
  assert.deepEqual(h.transientCalls, []);
  assert.deepEqual(h.released, [1]);
});

test("a layout reorder uses the current siblings and cannot cross pages", () => {
  for (const switched of [false, true]) {
    const h = createInteractHarness();
    const node = { id: "a", x: 20, y: 30, w: 60, h: 30, parent: "group", parent_layout: "flex" };
    const scene = { page: "home", screen: { width: 320, height: 240 }, selected_ids: ["a"],
      nodes: [node, { ...node, id: "old", x: 140 }] };
    h.interact.setScene(scene);
    h.down({ clientX: 130, clientY: 90 });
    h.interact.setScene({ ...scene, page: switched ? "other" : "home", nodes: [{ ...node }, { ...node, id: "next", x: 140 }] });
    h.move({ clientX: 250, clientY: 90 });
    h.up({ clientX: 250, clientY: 90 });
    assert.deepEqual(h.intents.filter(e => e.type === "layout_move").map(e => e.target_id), switched ? [] : ["next"]);
    assert.deepEqual(h.transientCalls, []);
  }
});

test("drag below 4px threshold emits no move, >= 4px commits move", () => {
  const h = createInteractHarness();
  const box = { id: "b1", type: "button", x: 20, y: 30, w: 60, h: 30 };
  h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [box], selected_ids: ["b1"] });

  // Sub-threshold click-jitter (2px)
  h.down({ clientX: 130, clientY: 90 });
  h.move({ clientX: 132, clientY: 91 });
  h.flushRaf();
  h.up({ clientX: 132, clientY: 91 });
  assert.equal(h.intents.filter((m) => m.type === "move").length, 0);
  assert.equal(box.x, 20);
  assert.equal(box.y, 30);

  // Real drag (15px right, 10px down)
  h.down({ clientX: 130, clientY: 90 });
  h.move({ clientX: 145, clientY: 100 });
  h.flushRaf();
  h.up({ clientX: 145, clientY: 100 });
  const moves = h.intents.filter((m) => m.type === "move");
  assert.equal(moves.length, 1);
  assert.equal(moves[0].x, 35);
  assert.equal(moves[0].y, 40);
  assert.deepEqual(h.captured, [1, 1]);
  assert.deepEqual(h.released, [1, 1]);
});

test("Escape and pointercancel roll back drag and release pointer capture", () => {
  const h = createInteractHarness();
  const box = { id: "b1", type: "button", x: 10, y: 10, w: 50, h: 30 };
  h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [box], selected_ids: ["b1"] });

  h.down({ clientX: 120, clientY: 70 });
  h.move({ clientX: 150, clientY: 90 });
  h.flushRaf();
  assert.equal(box.x, 40);
  h.keydown("Escape");
  assert.equal(h.interact.drag, null);
  assert.equal(box.x, 10);
  assert.equal(box.y, 10);
  assert.equal(h.intents.filter((m) => m.type === "move").length, 0);
  assert.ok(h.transientCalls.some(([op, id]) => op === "rollback" && id === "b1"));

  // pointercancel also rolls back cleanly
  h.down({ clientX: 120, clientY: 70, pointerId: 2 });
  h.move({ clientX: 145, clientY: 85, pointerId: 2 });
  h.flushRaf();
  h.cancel({ pointerId: 2 });
  assert.equal(h.interact.drag, null);
  assert.equal(box.x, 10);
  assert.equal(box.y, 10);
});

test("multi-select drag ignores locked and hidden nodes and refreshes stage rect on scroll", () => {
  const h = createInteractHarness();
  const movable = { id: "m1", type: "button", x: 10, y: 10, w: 40, h: 20 };
  const locked = { id: "l1", type: "button", x: 180, y: 10, w: 40, h: 20, locked: true };
  const hidden = { id: "h1", type: "button", x: 140, y: 10, w: 40, h: 20, hidden: true };
  h.interact.setScene({
    screen: { width: 320, height: 240 },
    nodes: [movable, locked, hidden],
    selected_ids: ["m1", "l1", "h1"],
  });

  h.down({ clientX: 120, clientY: 65 });
  h.move({ clientX: 125, clientY: 65 }); // arm drag (+5px)
  h.flushRaf();
  // Simulate canvas scrolled 20px left mid-drag
  h.setStageRect({ left: 80, top: 50, width: 320, height: 240 });
  h.scrollWrap();
  h.move({ clientX: 125, clientY: 65 }); // same clientX, stage moved -20px => +25px local total!
  h.flushRaf();
  h.up({ clientX: 125, clientY: 65 });

  const moves = h.intents.filter((m) => m.type === "move" || m.type === "move_many");
  assert.equal(moves.length, 1);
  assert.equal(moves[0].type, "move");
  assert.equal(moves[0].id, "m1");
  assert.equal(moves[0].x, 35);
  assert.equal(locked.x, 180);
  assert.equal(hidden.x, 140);
});

test("dragging either selected parent or child translates both once, with one LVGL root", () => {
  for (const x of [115, 128]) {
    const h = createInteractHarness();
    const parent = { id: "box", type: "container", x: 10, y: 10, w: 130, h: 90 };
    const child = { id: "label", parent: "box", x: 24, y: 20, w: 50, h: 24 };
    h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [parent, child], selected_ids: ["label", "box"] });
    h.down({ clientX: x, clientY: 75 });
    h.move({ clientX: x + 20, clientY: 75 });
    h.flushRaf();
    assert.deepEqual([parent.x, child.x], [30, 44]);
    h.up({ clientX: x + 20, clientY: 75 });
    assert.deepEqual(h.transientCalls, [["begin", "box"], ["commit", "box"]]);
    const move = h.intents.find(i => i.type === "move_many");
    assert.equal(move.items.length, 1);
    assert.equal(move.items[0].id, "box");
    assert.equal(move.items[0].x, 30);
  }
});

test("group drag excludes pinned descendants and layout items from the live preview", () => {
  const h = createInteractHarness();
  const nodes = [
    { id: "box", type: "container", locked: true, x: 100, y: 10, w: 120, h: 80 },
    { id: "child", parent: "box", x: 110, y: 20, w: 60, h: 20 },
    { id: "managed", parent_layout: "grid", x: 230, y: 20, w: 50, h: 30 },
    { id: "free", type: "button", x: 10, y: 10, w: 40, h: 20 },
  ];
  h.interact.setScene({ screen: { width: 320, height: 240 }, nodes, selected_ids: ["child", "managed", "free"] });
  h.down({ clientX: 120, clientY: 65 });
  h.move({ clientX: 140, clientY: 65 });
  h.flushRaf();
  assert.deepEqual(nodes.map(n => n.x), [100, 110, 230, 30]);
  h.up({ clientX: 140, clientY: 65 });
  assert.deepEqual(h.transientCalls, [["begin", "free"], ["commit", "free"]]);
});

test("cancel and zero displacement restore descendants without submitting a move", () => {
  for (const cancel of [true, false]) {
    const h = createInteractHarness();
    const parent = { id: "box", type: "container", x: 10, y: 10, w: 130, h: 90 };
    const child = { id: "label", parent: "box", x: 24, y: 20, w: 50, h: 24 };
    h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [parent, child], selected_ids: ["box"] });
    h.down({ clientX: 115, clientY: 75 });
    h.move({ clientX: 135, clientY: 75 });
    h.flushRaf();
    if (cancel) h.keydown("Escape");
    else h.up({ clientX: 115, clientY: 75 });
    assert.deepEqual([parent.x, child.x], [10, 24]);
    assert.equal(h.intents.some(i => i.type.startsWith("move")), false);
    assert.deepEqual(h.transientCalls, [["begin", "box"], ["rollback", "box"]]);
  }
});

test("WASM runtime idles after 45 clean frames, wakes on hot edits/encoder, and keeps delayed timelines alive", async () => {
  let rafCb = null;
  let rafCalls = 0;
  const fetchCalls = [];
  const window = {
    TextEncoder,
    TextDecoder,
    AbortController,
    performance,
    requestAnimationFrame: (fn) => { rafCb = fn; rafCalls += 1; return rafCalls; },
    cancelAnimationFrame: () => { rafCb = null; },
    fetch: async (url, init) => {
      fetchCalls.push({ url, cache: init && init.cache });
      return { ok: true, arrayBuffer: async () => new Uint8Array([1, 2, 3, 4]).buffer };
    },
  };
  window.window = window;
  const ctx = vm.createContext(window);
  const src = fs.readFileSync(path.join(__dirname, "../../preview_wasm/js/lvgl_preview_runtime.js"), "utf8");
  vm.runInContext(src, ctx, { filename: "lvgl_preview_runtime.js" });

  const Runtime = window.LvglPreviewRuntime;
  const rt = new Runtime(null, {});
  rt.host = 1;
  rt.generation = 1;
  rt._idToHandle = { btn: 10 };
  rt._handleToId = { 10: "btn" };
  rt._kindById = { btn: "button" };
  rt.module = {
    HEAPU8: new Uint8Array(64),
    HEAP32: new Int32Array(16),
    _malloc: () => 8,
    _free: () => {},
    _js_preview_host_tick: () => {},
    _js_preview_host_poll_event: () => 0,
    _js_preview_host_take_dirty: () => 0,
    _js_preview_host_commit: () => 0,
    _js_preview_host_set_value: () => 0,
    _js_preview_host_encoder_edit: () => 0,
    _js_preview_host_focus_chain: () => 0,
    _js_preview_host_load_font: () => 0,
  };
  rt._paint = () => false;

  // 1. Idle sleep after 45 clean frames
  rt._startLoop();
  assert.ok(rt._raf > 0);
  for (let i = 0; i < 45; i += 1) {
    assert.ok(rafCb, `expected rAF on frame ${i}`);
    const fn = rafCb;
    rafCb = null;
    fn(16 * (i + 1));
  }
  assert.equal(rt._raf, 0, "rAF loop should sleep after 45 clean frames");

  // 2. Hot property edit wakes loop
  rt.setTransientProperty("btn", "value", 42, { type: "slider", min_value: 0, max_value: 100 });
  assert.ok(rt._raf > 0, "setTransientProperty must wake rAF loop");

  // Sleep again, then encoder edit wakes loop
  rt._raf = 0;
  rafCb = null;
  rt.setEncoderEditing(true, 42);
  assert.ok(rt._raf > 0, "setEncoderEditing must wake rAF loop");

  // 3. Delayed timeline (delay 1500ms + duration 300ms) keeps loop alive past 45 clean frames
  rt._extendKeepAlive(rt._timelineMaxDurationMs({
    timelines: [{ trigger: { event: "page_enter", widget: "" }, tracks: [{ delay_ms: 1500, duration_ms: 300 }] }],
  }, "page_enter"));
  assert.ok(rt._keepAliveUntil > Date.now() + 1500);
  rt._startLoop();
  for (let i = 0; i < 60; i += 1) {
    const fn = rafCb;
    rafCb = null;
    fn(16 * (i + 1));
  }
  assert.ok(rt._raf > 0, "delayed timeline keepAlive must prevent premature idle sleep");

  const faults = [];
  rt.onError = error => faults.push(error.message);
  const normalStep = rt._step;
  rt._step = () => { throw new Error("frame failure"); };
  rafCb(2000);
  assert.deepEqual(faults, ["frame failure"]);
  assert.equal(rt._raf, 0);
  assert.equal(rt._lastTs, 0);
  rt._step = normalStep;
  rt.wake();
  assert.ok(rt._raf > 0, "a recovered kernel must restart its loop");
  rt.lvglRelease = "8.4.0";
  rt.module._js_preview_host_set_style = () => 0;
  assert.equal(rt.setTransientProperty("btn", "outline_width", 1000, {}), false);
  assert.equal(rt.setTransientProperty("btn", "shadow_width", 1000, {}), false);
  assert.equal(rt.setTransientProperty("btn", "outline_width", 3, {}), true);
  assert.equal(rt.setTransientProperty("btn", "min_value", 50, { type: "slider", value: 10 }), false);
  assert.equal(rt.setTransientProperty("btn", "max_value", 0, { type: "arc", min_value: 0 }), false);
  assert.equal(rt.setTransientProperty("btn", "max_value", 100000, { type: "arc", value: 10 }), false);
  rt.lvglRelease = "9.5.0";
  assert.equal(rt.setTransientProperty("btn", "max_value", 100000, { type: "arc", value: 10 }), true);

  // 4. Font fetch uses default cache with digest, no-store without digest
  await rt._loadFont({ asset: "ui_project_font_14.bin", digest: "abc123", size: 14 }, [], () => true);
  await rt._loadFont({ asset: "ui_project_font_16.bin", digest: "", size: 16 }, [], () => true);
  assert.equal(fetchCalls[0].cache, "default");
  assert.ok(fetchCalls[0].url.includes("?v=abc123"));
  assert.equal(fetchCalls[1].cache, "no-store");
});

test("hover highlight coalesces burst pointermove into one rAF hit-test and clears on drag or leave", () => {
  const h = createInteractHarness();
  h.stage.contains = () => true;
  let rectReads = 0;
  const origRect = h.stage.getBoundingClientRect;
  h.stage.getBoundingClientRect = () => {
    rectReads += 1;
    return origRect();
  };
  const b1 = { id: "b1", type: "button", x: 10, y: 10, w: 40, h: 20 };
  const b2 = { id: "b2", type: "button", x: 70, y: 10, w: 40, h: 20 };
  h.interact.setScene({ screen: { width: 320, height: 240 }, nodes: [b1, b2], selected_ids: [] });

  // Multiple pointermove events in the same frame perform zero synchronous layout reads
  h.move({ clientX: 120, clientY: 65, target: h.stage });
  h.move({ clientX: 122, clientY: 65, target: h.stage });
  h.move({ clientX: 125, clientY: 65, target: h.stage });
  assert.equal(rectReads, 0);
  assert.equal(h.interact.hoveredId, null);

  // Flushing rAF reads layout exactly once and resolves hovered widget
  h.flushRaf();
  assert.equal(rectReads, 1);
  assert.equal(h.interact.hoveredId, "b1");

  // Moving onto second widget coalesces to one more layout read on next frame
  h.move({ clientX: 182, clientY: 65, target: h.stage });
  h.move({ clientX: 185, clientY: 65, target: h.stage });
  h.flushRaf();
  assert.equal(rectReads, 2);
  assert.equal(h.interact.hoveredId, "b2");

  // Pointer down cancels pending hover and clears active hover immediately
  h.move({ clientX: 120, clientY: 65, target: h.stage });
  h.down({ clientX: 185, clientY: 65 });
  assert.equal(h.interact.hoveredId, null);
  assert.equal(h.interact.hoverRaf, 0);
  h.up({ clientX: 185, clientY: 65 });
});

test("HiDPI fitStage supports half-integer auto-fit and crisp physical 100%/200% zoom at 125%/150% DPR", () => {
  function mountRenderer(dpr, wrapW, wrapH) {
    const elements = new Map();
    const mk = () => ({ style: { setProperty(k, v) { this[k] = v; } }, dataset: {}, clientWidth: wrapW, clientHeight: wrapH, offsetHeight: 0 });
    for (const id of ["stage-wrap", "stage-slot", "stage", "screen", "lvgl-canvas"]) elements.set(id, mk());
    const win = {
      devicePixelRatio: dpr,
      document: { getElementById: (id) => elements.get(id) || null },
    };
    win.window = win;
    const ctx = vm.createContext(win);
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../../canvas_web/renderer.js"), "utf8"), ctx, { filename: "renderer.js" });
    return { win, stage: elements.get("stage"), canvas: elements.get("lvgl-canvas") };
  }

  // 1. Standard 1x screen with 1.75x available space fits at 1.5x (half-integer) instead of dropping to 1.0x
  const r1 = mountRenderer(1.0, 584, 468);
  r1.win.CanvasRenderer.fitStage(r1.stage, 320, 240);
  assert.equal(Number(r1.stage.dataset.scale), 1.5);
  assert.equal(Number(r1.stage.dataset.physicalScale), 1.5);
  assert.equal(r1.canvas.style.imageRendering, "auto");

  // 2. 125% Windows DPR: 100% and 200% manual zoom render at exact 1:1 / 2:1 physical pixels ("pixelated")
  const r125 = mountRenderer(1.25, 500, 400);
  r125.win.CanvasRenderer.fitStage(r125.stage, 320, 240);
  const autoPhys = Number(r125.stage.dataset.physicalScale);
  assert.ok(Math.abs(autoPhys * 2 - Math.round(autoPhys * 2)) < 1e-6, `Expected half-integer physical fit, got ${autoPhys}`);

  r125.win.CanvasRenderer.setZoom(1.0);
  r125.win.CanvasRenderer.fitStage(r125.stage, 320, 240);
  assert.ok(Math.abs(Number(r125.stage.dataset.scale) - 0.8) < 1e-6);
  assert.ok(Math.abs(Number(r125.stage.dataset.physicalScale) - 1.0) < 1e-6);
  assert.equal(r125.canvas.style.imageRendering, "pixelated");

  r125.win.CanvasRenderer.setZoom(2.0);
  r125.win.CanvasRenderer.fitStage(r125.stage, 320, 240);
  assert.ok(Math.abs(Number(r125.stage.dataset.scale) - 1.6) < 1e-6);
  assert.ok(Math.abs(Number(r125.stage.dataset.physicalScale) - 2.0) < 1e-6);
  assert.equal(r125.canvas.style.imageRendering, "pixelated");

  // 3. 150% Windows DPR: 100% is exact 1:1 physical ("pixelated"), 150% is smooth ("auto")
  const r150 = mountRenderer(1.5, 600, 480);
  r150.win.CanvasRenderer.setZoom(1.0);
  r150.win.CanvasRenderer.fitStage(r150.stage, 320, 240);
  assert.ok(Math.abs(Number(r150.stage.dataset.physicalScale) - 1.0) < 1e-6);
  assert.equal(r150.canvas.style.imageRendering, "pixelated");

  r150.win.CanvasRenderer.setZoom(1.5);
  r150.win.CanvasRenderer.fitStage(r150.stage, 320, 240);
  assert.ok(Math.abs(Number(r150.stage.dataset.physicalScale) - 1.5) < 1e-6);
  assert.equal(r150.canvas.style.imageRendering, "auto");
});
