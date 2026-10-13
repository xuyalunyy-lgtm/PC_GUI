"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const web = path.resolve(__dirname, "../../canvas_web");

class Element {
  constructor(tag = "div") {
    this.tagName = tag; this.children = []; this.dataset = {}; this.style = {};
    this.listeners = {}; this.hidden = true;
  }
  replaceChildren() { this.children = []; }
  append(...children) { children.forEach((child) => this.appendChild(child)); }
  appendChild(child) { child.parent = this; this.children.push(child); }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  querySelector() { return null; }
  click() { this.listeners.click(); }
  remove() { this.parent.children = this.parent.children.filter((child) => child !== this); }
  getBoundingClientRect() { return { left: 50, bottom: 80 }; }
}

function valueSourceHarness() {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const elements = new Map(Array.from(html.matchAll(/\bid="([^"]+)"/g), (match) => [match[1], new Element()]));
  const box = new Element(); box.dataset.id = "bound";
  const sandbox = {
    $: (id) => elements.get(id),
    document: {
      createElement: (tag) => new Element(tag),
      querySelectorAll: (selector) => selector === "#selection .sel-box"
        ? [box] : box.children.filter((child) => child.className === "canvas-value-source-badge"),
    },
  };
  sandbox.window = { innerWidth: 1200, innerHeight: 900 };
  vm.createContext(sandbox);
  // Execute the actual renderer and click handler without constructing the
  // unrelated editor panels. Containers come from the shipped HTML shell.
  const source = fs.readFileSync(path.join(web, "editor.js"), "utf8");
  const metadataStart = source.indexOf("  const BINDING_LABELS =");
  const metadataEnd = source.indexOf("  function externalControlProperties(", metadataStart);
  assert.ok(metadataStart >= 0 && metadataEnd > metadataStart, "binding metadata must be declared by the production editor");
  vm.runInContext(source.slice(metadataStart, metadataEnd), sandbox);
  const start = source.indexOf("  function showValueSourceDetail(");
  const end = source.indexOf("  function renderScenarioStatus(", start);
  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), sandbox);
  const wizardStart = source.indexOf("  function selectedBindingProperties(");
  const wizardEnd = source.indexOf("  function renderBindingWizardReview(", wizardStart);
  vm.runInContext(source.slice(wizardStart, wizardEnd), sandbox);
  return { sandbox, elements, box };
}

const selectedState = {
  selected_ids: ["bound"], selected_value_sources: [{
    property: "text", source_label: "设备值", final_value: "device-30",
    reason: "设备值生效", point: "automation.text", mode: "two_way",
  }],
};

test("the shipped inspector renders bound values, explains them, and clears old selection", () => {
  const h = valueSourceHarness();
  const host = h.elements.get("selected-value-sources");
  const panel = h.elements.get("value-source-popover");
  assert.ok(host, "the inspector must include its value-source container");
  assert.ok(panel, "the explanation popup must exist in the shipped shell");
  h.sandbox.renderSelectedValueSources(selectedState);
  assert.equal(host.dataset.selectionKey, '["bound"]');
  assert.equal(host.children[0].children[0].textContent, "文字 · device-30");
  host.children[0].children[1].click();
  assert.equal(panel.hidden, false);
  assert.equal(panel.children[0].textContent, "text · 设备值");
  assert.equal(panel.children[1].textContent, "设备值生效");
  assert.equal(h.box.children[0].className, "canvas-value-source-badge");
  h.sandbox.renderSelectedValueSources({ selected_ids: [], selected_value_sources: [] });
  assert.equal(host.children.length, 0);
  assert.equal(host.dataset.selectionKey, "[]");
  assert.equal(h.box.children.length, 0);
});

test("a missing inspector container does not abort the canvas value-source badge", () => {
  const h = valueSourceHarness();
  h.elements.delete("selected-value-sources");
  h.sandbox.renderSelectedValueSources(selectedState);
  assert.equal(h.box.children[0].className, "canvas-value-source-badge");
});

test("binding wizard uses production property labels and filters by the declared data type", () => {
  const h = valueSourceHarness();
  h.sandbox.lastUiState = {
    selected_ids: ["bound"], selected_widget: { id: "bound", type: "textarea" },
    widgets: [{ id: "bound", type: "textarea" }],
    data_contract: { points: [
      { id: "text-point", type: "string", access: "read_write" },
      { id: "number-point", type: "number", access: "read" },
    ] },
  };
  h.sandbox.bindingWizardState = { step: 1, operation: "bind", property: "text", point: "" };
  h.sandbox.renderBindingWizard();
  const choices = h.elements.get("binding-property-options").children;
  assert.equal(choices[0].children[1].textContent, "文字");
  assert.equal(choices[0].children[2].textContent, "需要 string 数据");
  for (const choice of choices) assert.doesNotMatch(choice.children[2].textContent, /undefined/);
  h.sandbox.bindingWizardState.step = 2;
  h.sandbox.renderBindingWizard();
  let points = h.elements.get("binding-point-options").children;
  assert.equal(points.length, 1);
  assert.equal(points[0].children[1].textContent, "text-point");
  assert.equal(h.elements.get("binding-new-type").value, "string");
  h.elements.get("binding-show-incompatible").checked = true;
  h.sandbox.renderBindingWizard();
  points = h.elements.get("binding-point-options").children;
  assert.equal(points[1].disabled, true);
  assert.equal(points[1].children[2].textContent, "类型为 number，需要 string");
});

test("automation waits for selection projection and the matching deferred source renderer", async () => {
  const timers = new Set();
  const phases = [];
  const props = { dataset: {} };
  const sourceHost = { dataset: { selectionKey: '["old-selection"]' } };
  const bridge = {
    revision: 1, snapshot: {}, options: { page: "main", selected_ids: [] },
    uiProjection: { selected_ids: [] }, ready() {}, requestFullSync() {}, push() {},
  };
  const schedule = (callback, ms) => {
    const timer = setTimeout(() => { timers.delete(timer); callback(); }, ms);
    timers.add(timer); return timer;
  };
  const cancel = (timer) => { clearTimeout(timer); timers.delete(timer); };
  let runtimeReads = 0;
  let button = { click() { throw new Error("stale value-source button clicked"); } };
  const sandbox = {
    URLSearchParams, location: { search: "?automation=1" }, performance,
    setTimeout: schedule, clearTimeout: cancel,
    requestAnimationFrame(callback) {
      if (callback.name !== "monitorFrame") schedule(() => callback(performance.now()), 0);
    },
    CanvasBridgeClient: bridge,
    CanvasApp: {
      startWasmPreview: async () => {},
      getPerformanceSnapshot: () => ({ painted_generation: 1, requested_generation: 1, scene_document_revision: bridge.revision }),
    },
    document: {
      getElementById: (id) => id === "props" ? props : id === "selected-value-sources" ? sourceHost : null,
      querySelector: (selector) => selector === "#selected-value-sources button" ? button : null,
    },
    EditorChrome: {
      async commandAsync(name, payload) {
        if (name === "open_text") { bridge.revision = 2; bridge.options.page = "page_0"; }
        if (name === "set_page") bridge.options.page = payload.page;
        if (name === "select") {
          bridge.options.selected_ids = payload.ids;
          if (payload.ids[0] === "p0_btn_0") {
            phases.push("command-result");
            schedule(() => { bridge.uiProjection.selected_ids = payload.ids; phases.push("projection"); }, 5);
            schedule(() => { props.dataset.selectionKey = JSON.stringify(payload.ids); phases.push("inspector"); }, 20);
            schedule(() => {
              sourceHost.dataset.selectionKey = JSON.stringify(payload.ids); phases.push("source-render");
              button = { click() { phases.push("click"); throw new Error("explanation reached"); } };
            }, 45);
          } else {
            bridge.uiProjection.selected_ids = payload.ids;
            props.dataset.selectionKey = JSON.stringify(payload.ids);
          }
        }
        if (name === "get_runtime_data") {
          const states = [
            { pending: { write_request_id: "write-1" } },
            { pending: null, display_value: "ui-20", source: "session" },
            { pending: null, display_value: "device-30", source: "data" },
          ];
          return { ok: true, runtime_point: states[runtimeReads++], session_id: "session-1" };
        }
        return { ok: true };
      },
    },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(web, "automation.js"), "utf8"), sandbox);
  try {
    await assert.rejects(sandbox.AgentGuiAutomation.run({
      project: { initial_page: "page_0", pages: [{ name: "page_0" }] }, rounds: 1,
    }), /explanation reached/);
    assert.deepEqual(phases, ["command-result", "projection", "inspector", "source-render", "click"]);
  } finally {
    for (const timer of timers) clearTimeout(timer);
  }
});

test("automation failure reports distinguish absent source data from an empty renderer", async () => {
  const listeners = {};
  const messages = [];
  let onMessage;
  const sandbox = {
    URLSearchParams, location: { search: "?automation=1" }, performance,
    setTimeout, clearTimeout, addEventListener: (name, handler) => { listeners[name] = handler; },
    chrome: { webview: {
      addEventListener: (_name, handler) => { onMessage = handler; },
      postMessage: (message) => { messages.push(message); },
    } },
    CanvasBridgeClient: {
      revision: 2, options: { page: "main", selected_ids: ["bound"] },
      uiProjection: { revision: 2, selected_ids: ["bound"], selected_widget: { id: "bound", binding: { text: "point" } } },
    },
    document: { getElementById: (id) => ({
      props: { dataset: { selectionKey: '["bound"]' } },
      "selected-value-sources": { dataset: { selectionKey: '["bound"]' }, innerHTML: "", childElementCount: 0 },
      status: { textContent: "ready" },
    }[id] || null) },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(web, "automation.js"), "utf8"), sandbox);
  listeners.error({ message: "render failed", filename: "editor.js", lineno: 100 });
  onMessage({ data: { type: "automation_start", scenario: {} } });
  await new Promise((resolve) => setImmediate(resolve));
  let result = messages.find((message) => message.type === "automation_result").result;
  assert.equal(result.ok, false);
  assert.match(result.error, /scenario must contain/);
  assert.equal(result.diagnostics.projection.has_selected_value_sources, false);
  assert.equal(result.diagnostics.projection.selected_value_sources, null);
  assert.equal(result.diagnostics.value_source_host.selection_key, '["bound"]');
  assert.equal(result.diagnostics.value_source_host.child_count, 0);
  assert.equal(result.diagnostics.browser_errors[0].message, "render failed");
  messages.length = 0;
  sandbox.CanvasBridgeClient.uiProjection.selected_value_sources = [];
  onMessage({ data: { type: "automation_start", scenario: {} } });
  await new Promise((resolve) => setImmediate(resolve));
  result = messages.find((message) => message.type === "automation_result").result;
  assert.equal(result.diagnostics.projection.has_selected_value_sources, true);
  assert.equal(result.diagnostics.projection.selected_value_sources.length, 0);
});

test("page acceptance uses the frame from before switching even when WASM finishes before selection", async () => {
  const source = fs.readFileSync(path.join(web, "automation.js"), "utf8");
  const start = source.indexOf("      const nextIndex = (round + 1) % pageCount;");
  const end = source.indexOf("      await setSelectedPage(firstPage, firstId);", start);
  assert.ok(start >= 0 && end > start);
  for (const completesDuringSelection of [true, false]) {
    let generation = 1;
    let timestamp = 100;
    const sandbox = {
      round: 0, pageCount: 4, scenario: { project: { pages: [{ name: "page_0" }, { name: "page_1" }] } },
      began: 0, now: () => timestamp, bridge: { revision: 14 },
      timings: { page_overlay: [], page_wasm: [] },
      CanvasApp: { getPerformanceSnapshot: () => ({
        painted_generation: generation, requested_generation: generation, scene_document_revision: 14,
      }) },
      async setSelectedPage(page, id) {
        assert.equal(page, "page_1"); assert.equal(id, "p1_btn_42");
        timestamp = 120;
        if (completesDuringSelection) generation = 2;
      },
      async waitFor(predicate) {
        if (!completesDuringSelection) {
          assert.equal(predicate(), false, "the previous page's frame must not pass");
          generation = 2; timestamp = 130;
        }
        assert.equal(predicate(), true, "the first completed new-page frame must pass");
      },
    };
    sandbox.global = sandbox;
    vm.createContext(sandbox);
    await vm.runInContext("(async function () {\n" + source.slice(start, end) + "\n})()", sandbox);
    assert.equal(sandbox.timings.page_wasm[0], completesDuringSelection ? 20 : 30);
  }
});

test("the final report retains only a WASM snapshot matching the final document revision", async () => {
  const source = fs.readFileSync(path.join(web, "automation.js"), "utf8");
  const end = source.indexOf("    const bridgeTelemetry = bridge.getTelemetry");
  const start = source.lastIndexOf("    await frame();", end);
  assert.ok(start >= 0 && end > start);
  let current = { painted_generation: 8, requested_generation: 8, scene_document_revision: 13 };
  const sandbox = {
    bridge: { revision: 14 }, monitorFrames: true,
    frame: async () => {},
    CanvasApp: { getPerformanceSnapshot: () => current },
    async waitFor(predicate, label) {
      assert.equal(label, "final WASM frame");
      assert.equal(predicate(), false, "an old document's completed frame must not pass");
      current = { painted_generation: 8, requested_generation: 9, scene_document_revision: 14 };
      assert.equal(predicate(), false, "a requested but unpainted frame must not pass");
      current = { painted_generation: 9, requested_generation: 9, scene_document_revision: 14 };
      assert.equal(predicate(), true);
    },
  };
  sandbox.global = sandbox;
  vm.createContext(sandbox);
  const snapshot = await vm.runInContext("(async function () {\n" + source.slice(start, end) + "\nreturn snapshot;\n})()", sandbox);
  assert.equal(snapshot, current);
  assert.equal(sandbox.monitorFrames, false);
});
