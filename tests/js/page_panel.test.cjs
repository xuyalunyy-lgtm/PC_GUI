"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { initialize, STORAGE_KEY } = require("../../canvas_web/page_panel.js");

class Element {
  constructor() {
    this.handlers = new Map();
    this.attrs = {};
    this.hidden = false;
    this.classes = new Set();
    this.classList = {
      toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name),
      remove: (name) => this.classes.delete(name),
      add: (name) => this.classes.add(name),
    };
    this.properties = {};
    this.style = { setProperty: (key, value) => { this.properties[key] = value; } };
  }
  addEventListener(type, handler) {
    if (!this.handlers.has(type)) this.handlers.set(type, new Set());
    this.handlers.get(type).add(handler);
  }
  removeEventListener(type, handler) { this.handlers.get(type)?.delete(handler); }
  emit(type, values = {}) {
    const event = { preventDefault() { this.prevented = true; }, ...values };
    for (const handler of this.handlers.get(type) || []) handler(event);
    return event;
  }
  setAttribute(key, value) { this.attrs[key] = value; }
  focus() { this.focused = true; }
}

function harness(saved, height = 720, storageError = false) {
  const elements = {};
  for (const name of ["left", "page-panel", "page-panel-content", "page-panel-toggle", "page-panel-resizer", "page-current-select"]) {
    elements[name] = new Element();
  }
  elements.left.clientHeight = height;
  elements["page-panel-resizer"].offsetHeight = 8;
  const data = new Map(saved === undefined ? [] : [[STORAGE_KEY, saved]]);
  const storage = {
    getItem: (key) => { if (storageError) throw Error("denied"); return data.get(key); },
    setItem: (key, value) => { if (storageError) throw Error("denied"); data.set(key, value); },
  };
  const win = new Element();
  win.getComputedStyle = (element) => element === elements.left
    ? { paddingTop: "12px", paddingBottom: "12px", rowGap: "12px" }
    : { marginTop: "-7px", marginBottom: "-7px" };
  let resize;
  let disconnected = false;
  class ResizeObserver {
    constructor(callback) { resize = callback; }
    observe() {}
    disconnect() { disconnected = true; }
  }
  const doc = { defaultView: win, getElementById: (id) => elements[id] };
  const changes = [];
  const api = initialize(doc, { storage, ResizeObserver, onChange: (state) => changes.push(state) });
  return {
    elements, api, doc, win, data, changes,
    toggle: elements["page-panel-toggle"], handle: elements["page-panel-resizer"],
    resize: (nextHeight) => { elements.left.clientHeight = nextHeight; resize(); },
    get disconnected() { return disconnected; },
  };
}

test("collapsing preserves current page control and restores preferred height", () => {
  const h = harness();
  assert.equal(h.toggle.attrs["aria-expanded"], "true");
  h.toggle.emit("click");
  assert.equal(h.toggle.attrs["aria-expanded"], "false");
  assert.equal(h.elements["page-panel-content"].hidden, true);
  assert.equal(h.elements["page-current-select"].hidden, false);
  assert.equal(h.handle.hidden, true);
  assert.deepEqual(JSON.parse(h.data.get(STORAGE_KEY)), { collapsed: true, height: 260 });
  h.toggle.emit("click");
  assert.equal(h.api.getState().renderedHeight, 260);
  assert.equal(h.handle.hidden, false);
});

test("keyboard resizes, clamps at bounds, and persists across initialization", () => {
  const h = harness();
  assert.equal(h.handle.emit("keydown", { key: "ArrowDown" }).prevented, true);
  assert.equal(h.api.getState().height, 276);
  h.handle.emit("keydown", { key: "ArrowUp", shiftKey: true });
  assert.equal(h.api.getState().height, 228);
  h.handle.emit("keydown", { key: "Home" });
  assert.equal(h.api.getState().height, Number(h.handle.attrs["aria-valuemin"]));
  h.handle.emit("keydown", { key: "ArrowUp" });
  assert.equal(h.api.getState().height, Number(h.handle.attrs["aria-valuemin"]));
  h.handle.emit("keydown", { key: "End" });
  const saved = h.data.get(STORAGE_KEY);
  assert.equal(h.api.getState().height, Number(h.handle.attrs["aria-valuemax"]));
  const restored = harness(saved);
  assert.equal(restored.api.getState().height, h.api.getState().height);
  assert.equal(h.handle.emit("keydown", { key: "x" }).prevented, undefined);
});

test("small windows reserve tree space without overwriting the preferred height", () => {
  const h = harness(JSON.stringify({ collapsed: false, height: 400 }));
  h.resize(360);
  assert.ok(h.api.getState().renderedHeight < 200);
  assert.equal(h.api.getState().height, 400);
  h.resize(0); // A hidden narrow-layout drawer must keep the current bounds.
  assert.ok(h.api.getState().renderedHeight < 200);
  h.resize(720);
  assert.equal(h.api.getState().renderedHeight, 400);
});

test("dragging tracks the initiating pointer and commits only when finished", () => {
  const h = harness();
  h.handle.emit("pointerdown", { button: 0, pointerId: 2, clientY: 300 });
  h.handle.emit("pointermove", { pointerId: 3, clientY: 400 });
  assert.equal(h.api.getState().height, 260);
  h.handle.emit("pointermove", { pointerId: 2, clientY: 350 });
  assert.equal(h.api.getState().height, 310);
  assert.equal(h.data.has(STORAGE_KEY), false);
  h.handle.emit("pointerup", { pointerId: 2 });
  assert.equal(JSON.parse(h.data.get(STORAGE_KEY)).height, 310);
  assert.equal(h.handle.focused, true);
});

test("cancelled pointer interaction restores prior preference", () => {
  const h = harness();
  h.handle.emit("pointerdown", { button: 0, pointerId: 2, clientY: 300 });
  h.handle.emit("pointermove", { pointerId: 2, clientY: 400 });
  h.handle.emit("pointercancel", { pointerId: 2 });
  assert.equal(h.api.getState().height, 260);
  assert.equal(h.handle.classes.has("is-resizing"), false);
});

test("malformed or unavailable storage does not block panel controls", () => {
  for (const h of [harness("bad json"), harness('{"height":"bad","collapsed":"yes"}'), harness(undefined, 720, true)]) {
    assert.equal(h.api.getState().height, 260);
    assert.equal(h.api.getState().collapsed, false);
    h.toggle.emit("click");
    assert.equal(h.api.getState().collapsed, true);
  }
});

test("initialization is idempotent and teardown removes listeners and observer", () => {
  const h = harness();
  assert.equal(initialize(h.doc), h.api);
  h.api.destroy();
  h.toggle.emit("click");
  assert.equal(h.api.getState().collapsed, false);
  assert.equal(h.disconnected, true);
});

test("backend state overrides browser storage without echoing a user change", () => {
  const h = harness(JSON.stringify({ collapsed: true, height: 500 }));
  assert.deepEqual(h.changes, []);
  h.api.applyState({ collapsed: false, height: 310 });
  assert.deepEqual(h.api.getState(), { collapsed: false, height: 310, renderedHeight: 310 });
  assert.deepEqual(JSON.parse(h.data.get(STORAGE_KEY)), { collapsed: false, height: 310 });
  h.resize(360);
  h.resize(720);
  assert.deepEqual(h.changes, []);
  h.toggle.emit("click");
  assert.deepEqual(h.changes, [{ collapsed: true, height: 310 }]);
});

test("only completed user changes notify persistence", () => {
  const h = harness();
  h.handle.emit("pointerdown", { button: 0, pointerId: 1, clientY: 260 });
  h.handle.emit("pointermove", { pointerId: 1, clientY: 300 });
  assert.deepEqual(h.changes, []);
  h.handle.emit("pointercancel", { pointerId: 1 });
  assert.deepEqual(h.changes, []);
  h.handle.emit("keydown", { key: "Home" });
  assert.deepEqual(h.changes, [{ collapsed: false, height: 180 }]);
  h.handle.emit("keydown", { key: "ArrowUp" });
  assert.equal(h.changes.length, 1);
  h.handle.emit("pointerdown", { button: 0, pointerId: 2, clientY: 260 });
  h.handle.emit("pointermove", { pointerId: 2, clientY: 300 });
  h.handle.emit("pointerup", { pointerId: 2 });
  assert.deepEqual(h.changes[1], { collapsed: false, height: 220 });
});

test("applying malformed state is safe and preference height uses persisted limits", () => {
  const h = harness();
  h.api.applyState({ height: -10, collapsed: "false" });
  assert.equal(h.api.getState().height, 260);
  assert.equal(h.api.getState().collapsed, false);
  h.api.applyState({ height: 20 });
  assert.equal(h.api.getState().height, 180);
  h.api.applyState({ height: 50000 });
  assert.equal(h.api.getState().height, 1200);
  assert.deepEqual(h.changes, []);
});

test("backend echoes do not interrupt an active resize gesture", () => {
  const h = harness();
  h.handle.emit("pointerdown", { button: 0, pointerId: 1, clientY: 260 });
  h.handle.emit("pointermove", { pointerId: 1, clientY: 300 });
  h.api.applyState({ height: 260, collapsed: true });
  assert.equal(h.api.getState().height, 300);
  assert.equal(h.api.getState().collapsed, false);
  h.handle.emit("pointermove", { pointerId: 1, clientY: 340 });
  h.handle.emit("pointerup", { pointerId: 1 });
  assert.deepEqual(h.changes, [{ collapsed: false, height: 340 }]);
  h.api.applyState({ height: 340, collapsed: false });
  assert.equal(h.changes.length, 1);
});

test("a tab strip above the page list comes out of the space the list may take", () => {
  const saved = JSON.stringify({ collapsed: false, height: 1200 });
  const plain = harness(saved);
  const tabbed = harness(saved);
  tabbed.elements.left.querySelector = (selector) => selector === ":scope > .side-tabs" ? { offsetHeight: 34 } : null;
  plain.resize(720);
  tabbed.resize(720);
  // The strip's 34 px row plus the 12 px gap after it.
  assert.equal(plain.api.getState().renderedHeight - tabbed.api.getState().renderedHeight, 46);
});
