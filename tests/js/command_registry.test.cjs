"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

function loadRegistry() {
  const sandbox = {};
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.resolve(__dirname, "../../canvas_web/command_registry.js"), "utf8"), sandbox);
  return sandbox.CommandRegistry;
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function keyEvent(key, options = {}) {
  return Object.assign({
    key, target: { tagName: "BODY" }, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.propagationStopped = true; },
  }, options);
}

test("undo and redo use exact modifiers and preserve native text editing and composition", () => {
  const registry = loadRegistry().create([
    { id: "undo", shortcuts: ["Ctrl+Z"], run() {} },
    { id: "redo", shortcuts: ["Ctrl+Shift+Z", "Ctrl+Y"], run() {} },
    { id: "save", shortcuts: ["Ctrl+S"], allowInInput: true, run() {} },
  ]);
  assert.equal(registry.matchKey(keyEvent("z", { ctrlKey: true })).id, "undo");
  assert.equal(registry.matchKey(keyEvent("Z", { ctrlKey: true, shiftKey: true })).id, "redo");
  assert.equal(registry.matchKey(keyEvent("y", { ctrlKey: true })).id, "redo");
  assert.equal(registry.matchKey(keyEvent("z", { metaKey: true, shiftKey: true })).id, "redo");
  for (const options of [{}, { shiftKey: true }, { ctrlKey: true, altKey: true }, { metaKey: true, altKey: true }]) {
    assert.equal(registry.matchKey(keyEvent("z", options)), null);
  }
  for (const target of [{ tagName: "INPUT" }, { tagName: "TEXTAREA" }, { tagName: "SELECT" }, { isContentEditable: true }]) {
    assert.equal(registry.matchKey(keyEvent("z", { ctrlKey: true, target })), null);
    assert.equal(registry.matchKey(keyEvent("s", { ctrlKey: true, target })).id, "save");
  }
  for (const options of [{ isComposing: true }, { keyCode: 229 }, { defaultPrevented: true }]) {
    assert.equal(registry.matchKey(keyEvent("s", { ctrlKey: true, ...options })), null);
  }
});

test("disabled actions stay blocked and dynamic availability refreshes without recreating the registry", async () => {
  let enabled = false;
  let calls = 0;
  let notifications = 0;
  const registry = loadRegistry().create([
    { id: "generate", label: () => enabled ? "Generate" : "Open a project first", enabled: () => enabled, run() { calls += 1; } },
    { id: "internal", palette: false, run() {} },
  ]);
  const unsubscribe = registry.subscribe(() => { notifications += 1; });
  assert.equal((await registry.execute("generate")).blocked, true);
  assert.equal((await registry.execute("missing")).blocked, true);
  assert.equal(calls, 0);
  assert.equal(registry.get("generate").enabled, false);
  assert.equal(registry.get("missing"), null);
  assert.equal(registry.list().length, 1);
  enabled = true;
  registry.refresh();
  assert.equal(notifications, 1);
  assert.equal(registry.get("generate").label, "Generate");
  assert.equal((await registry.execute("generate")).ok, true);
  assert.equal(calls, 1);
  unsubscribe();
  const before = notifications;
  registry.refresh();
  assert.equal(notifications, before);
});

test("double clicks share the same operation and release busy state on completion", async () => {
  const completion = deferred();
  let calls = 0;
  const results = [];
  const busyStates = [];
  const registry = loadRegistry().create([
    { id: "generate", run() { calls += 1; return completion.promise; } },
    { id: "other", run() { return { ok: true, unrelated: true }; } },
  ], { onResult: (result, id) => results.push({ result, id }) });
  registry.subscribe(() => busyStates.push(registry.get("generate").busy));
  const first = registry.execute("generate");
  const repeated = registry.execute("generate");
  assert.equal(first, repeated);
  assert.equal(registry.get("generate").busy, true);
  assert.equal(registry.get("generate").enabled, false);
  assert.equal((await registry.execute("other")).unrelated, true, "another action must not share a global lock");
  assert.equal(calls, 1);
  const result = { ok: true, output: "project.c" };
  completion.resolve(result);
  assert.equal(await first, result);
  assert.equal(registry.get("generate").busy, false);
  assert.equal(registry.get("generate").enabled, true);
  assert.equal(results.filter((item) => item.id === "generate").length, 1);
  assert.equal(busyStates[0], true);
  assert.equal(busyStates.at(-1), false);
});

test("thrown and returned errors reach the caller and permit a later retry", async () => {
  let attempts = 0;
  const resultError = { ok: false, error: "invalid width", property_error: true };
  const results = [];
  const registry = loadRegistry().create([
    { id: "preview", run() {
      attempts += 1;
      if (attempts === 1) throw new Error("disconnected");
      if (attempts === 2) return Promise.reject(new Error("request failed"));
      return resultError;
    } },
  ], { onResult: (result) => results.push(result) });
  const thrown = await registry.execute("preview");
  assert.equal(thrown.ok, false);
  assert.equal(thrown.error, "disconnected");
  assert.equal(registry.get("preview").busy, false);
  const rejected = await registry.execute("preview");
  assert.equal(rejected.ok, false);
  assert.equal(rejected.error, "request failed");
  assert.equal(registry.get("preview").busy, false);
  assert.equal(await registry.execute("preview"), resultError);
  assert.equal(registry.get("preview").enabled, true);
  assert.equal(attempts, 3);
  assert.equal(results.length, 3);
});

// This adapter only supplies DOM event, focus and tree primitives. Filtering,
// keyboard selection and command execution all run through the shipped module.
class Element {
  constructor(doc, tag = "div") {
    this.ownerDocument = doc;
    this.tagName = tag.toUpperCase();
    this.children = []; this.dataset = {}; this.attributes = new Map();
    this.listeners = new Map(); this.hidden = false; this.isConnected = true;
    this.classes = new Set();
    this.classList = { toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name) };
  }
  setAttribute(name, value) { this.attributes.set(name, value); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  removeAttribute(name) { this.attributes.delete(name); }
  appendChild(child) { this.children.push(child); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(type, listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(listener);
  }
  emit(type, event = {}) { for (const listener of this.listeners.get(type) || []) listener(event); return event; }
  click() { if (!this.disabled) this.emit("click"); }
  focus() { this.ownerDocument.activeElement = this; }
  scrollIntoView() { this.scrolledIntoView = true; }
}

function paletteHarness(definitions) {
  const api = loadRegistry();
  const registry = api.create(definitions);
  const doc = { createElement: (tag) => new Element(doc, tag) };
  const previousFocus = new Element(doc, "button");
  previousFocus.focus();
  const palette = new Element(doc);
  palette.hidden = true;
  const input = new Element(doc, "input");
  const host = new Element(doc);
  const guidance = new Element(doc);
  palette.querySelector = (selector) => ({ input, ".command-items": host, ".command-guidance": guidance })[selector];
  const controller = api.bindPalette(palette, registry);
  return {
    registry, doc, previousFocus, palette, input, host, guidance, controller,
    key: (key, options) => palette.emit("keydown", keyEvent(key, { target: input, ...options })),
    search: (value) => { input.value = value; input.emit("input"); },
    rows: () => host.children.filter((child) => child.tagName === "BUTTON"),
    activeId: () => input.getAttribute("aria-activedescendant"),
  };
}

test("palette arrows select and wrap, and Enter executes the selected command", async () => {
  const called = [];
  const h = paletteHarness(["open", "save", "generate"].map((id) => ({ id, label: id, run: () => called.push(id) })));
  h.controller.open();
  assert.equal(h.palette.hidden, false);
  assert.equal(h.doc.activeElement, h.input);
  assert.equal(h.input.getAttribute("aria-expanded"), "true");
  assert.equal(h.activeId(), "command-option-open");
  h.key("ArrowUp");
  assert.equal(h.activeId(), "command-option-generate");
  h.key("ArrowDown");
  assert.equal(h.activeId(), "command-option-open");
  h.key("ArrowDown");
  assert.equal(h.activeId(), "command-option-save");
  const selected = h.rows()[1];
  assert.equal(selected.getAttribute("aria-selected"), "true");
  assert.equal(selected.classes.has("active"), true);
  const event = h.key("Enter");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(event.defaultPrevented, true);
  assert.equal(event.propagationStopped, true);
  assert.deepEqual(called, ["save"]);
  assert.equal(h.palette.hidden, true);
  assert.equal(h.doc.activeElement, h.previousFocus);
});

test("palette search resets selection and Enter uses the filtered result rather than the original first command", async () => {
  const called = [];
  const h = paletteHarness([
    { id: "open", label: "Open", run: () => called.push("open") },
    { id: "generate", label: "Generate", keywords: "code build", run: () => called.push("generate") },
    { id: "save", label: "Save", run: () => called.push("save") },
  ]);
  h.controller.open();
  h.key("ArrowDown");
  h.key("ArrowDown");
  h.search("  BUILD  ");
  assert.equal(h.rows().length, 1);
  assert.equal(h.activeId(), "command-option-generate");
  h.key("Enter");
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(called, ["generate"]);
});

test("empty or disabled palette results cannot execute and Escape restores the previous focus", async () => {
  let calls = 0;
  const h = paletteHarness([{ id: "generate", label: "Generate", enabled: () => false, run() { calls += 1; } }]);
  h.controller.open();
  assert.equal(h.rows().length, 0);
  h.key("Enter");
  assert.equal(h.palette.hidden, false);
  h.search("missing command");
  assert.equal(h.rows().length, 0);
  assert.equal(h.activeId(), null);
  assert.match(h.host.children[0].textContent, /没有找到相关功能.*左侧搜索/);
  h.key("ArrowDown"); h.key("ArrowUp"); h.key("Enter");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(calls, 0);
  assert.equal(h.palette.hidden, false);
  h.key("Escape");
  assert.equal(h.palette.hidden, true);
  assert.equal(h.input.getAttribute("aria-expanded"), "false");
  assert.equal(h.doc.activeElement, h.previousFocus);
});

test("composition keys do not select commands or close the palette", async () => {
  let calls = 0;
  const h = paletteHarness([{ id: "open", label: "Open", run() { calls += 1; } }]);
  h.controller.open();
  for (const options of [{ isComposing: true }, { keyCode: 229 }]) {
    for (const key of ["Enter", "Escape", "ArrowDown"]) {
      assert.equal(h.key(key, options).defaultPrevented, false);
    }
  }
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(h.palette.hidden, false);
  assert.equal(calls, 0);
});

test("purpose searches show available actions and explain the missing first match", () => {
  let selected = false;
  const h = paletteHarness([
    { id: "add-button", label: "添加按钮", description: "按钮按下变色", run() {} },
    { id: "press", label: "按钮按下变色", description: "状态样式", keywords: "pressed",
      unavailable: () => selected ? "" : "请先单选按钮", run() {} },
  ]);
  h.controller.open();
  h.search("按钮按下变色");
  assert.deepEqual(h.rows().map((row) => row.dataset.commandId), ["add-button"]);
  assert.match(h.guidance.textContent, /请先单选按钮/);
  h.search("如何让按钮在按下时变色");
  assert.equal(h.rows().some((row) => row.dataset.commandId === "press"), false);
  assert.match(h.guidance.textContent, /请先单选按钮/);
  h.search("ＰＲＥＳＳＥＤ　状态样式");
  assert.equal(h.rows().length, 0);
  selected = true;
  h.registry.refresh();
  assert.equal(h.rows()[0].disabled, false);
  assert.equal(h.activeId(), "command-option-press");
  assert.equal(h.guidance.hidden, true);
});

test("opening an already open palette preserves the original focus destination", () => {
  const h = paletteHarness([{ id: "open", label: "Open", run() {} }]);
  h.controller.open();
  h.controller.open();
  h.key("Escape");
  assert.equal(h.palette.hidden, true);
  assert.equal(h.doc.activeElement, h.previousFocus);
});

test("an open palette reflects busy actions and preserves selection during refresh", async () => {
  const completion = deferred();
  const h = paletteHarness([
    { id: "open", label: "Open", run() {} },
    { id: "generate", label: "Generate", run: () => completion.promise },
  ]);
  h.controller.open();
  h.key("ArrowDown");
  const pending = h.registry.execute("generate");
  assert.equal(h.activeId(), "command-option-generate");
  assert.equal(h.rows()[1].disabled, true);
  assert.match(h.rows()[1].children[0].textContent, /处理中/);
  h.key("Enter");
  assert.equal(h.palette.hidden, false);
  completion.resolve({ ok: true });
  await pending;
  assert.equal(h.activeId(), "command-option-generate");
  assert.equal(h.rows()[1].disabled, false);
  assert.equal(h.rows()[1].children[0].textContent, "Generate");
});
