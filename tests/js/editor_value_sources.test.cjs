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
  replaceChildren(...children) { this.children = []; this.append(...children); }
  append(...children) { children.forEach((child) => this.appendChild(child)); }
  appendChild(child) { child.parent = this; this.children.push(child); }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  setAttribute(name, value) { this[name] = value; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return this.parent || {}; }
  click() { (this.onclick || this.listeners.click)(); }
  remove() { this.parent.children = this.parent.children.filter((child) => child !== this); }
  getBoundingClientRect() { return { left: 50, bottom: 80 }; }
}

function valueSourceHarness(wizardDeps = {}) {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const elements = new Map(Array.from(html.matchAll(/\bid="([^"]+)"/g), (match) => [match[1], new Element()]));
  const box = new Element(); box.dataset.id = "bound";
  const sandbox = {
    $: (id) => elements.get(id),
    document: {
      createElement: (tag) => new Element(tag),
      createElementNS: (namespaceURI, tag) => Object.assign(new Element(tag), { namespaceURI }),
      createTextNode: (text) => ({ textContent: text }),
      querySelectorAll: (selector) => selector === "#selection .sel-box"
        ? [box] : box.children.filter((child) => child.className === "canvas-value-source-badge"),
    },
  };
  const valueSourcesMod = require(path.join(web, "value_sources.js"));
  const vs = valueSourcesMod.createValueSources({
    $: sandbox.$,
    document: sandbox.document,
    window: { innerWidth: 1200, innerHeight: 900 },
    askConfirm: async () => false,
    command: () => {},
  });
  const bw = valueSourcesMod.createBindingWizard({
    $: sandbox.$,
    document: sandbox.document,
    getLastUiState: () => sandbox.lastUiState,
    getLatestRevision: () => sandbox.latestRevision || 0,
    getBindingWizardState: () => sandbox.bindingWizardState,
    setBindingWizardState: (next) => { sandbox.bindingWizardState = next; },
    commandAsync: sandbox.commandAsync || (async () => ({ ok: true })),
    ...wizardDeps,
  });
  Object.assign(sandbox, valueSourcesMod, vs, bw);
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
  assert.ok(!h.sandbox.dataBindingProperties("tabview").some(([prop]) => prop === "text"));
  h.sandbox.lastUiState = {
    selected_ids: ["bound"], selected_widget: { id: "bound", type: "textarea" },
    widgets: [{ id: "bound", type: "textarea" }],
    data_contract: { points: [
      { id: "text-point", type: "string", access: "read_write" },
      { id: "number-point", type: "number", access: "read" },
    ] },
  };
  const properties = h.sandbox.selectedBindingProperties(h.sandbox.lastUiState);
  h.sandbox.bindingWizardState = { step: 1, operation: "bind", properties, property: "text", point: "" };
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

test("multi-selection only offers shared port types and compatible directions", () => {
  const { sandbox } = valueSourceHarness();
  const selection = {
    selected_ids: ["slider", "card"],
    widgets: [{ id: "slider", type: "slider" }, { id: "card", type: "component", component: "panel" }],
    data_contract: { component_ports: [{ component: "panel", ports: [
      { id: "value", type: "number", direction: "out" }, { id: "visible", type: "string", direction: "in" },
    ] }] },
  };
  const properties = sandbox.selectedBindingProperties(selection);
  assert.deepEqual([...properties.keys()], ["value"]);
  assert.equal(sandbox.bindingModeCompatible({ access: "read_write" }, "read", properties.get("value")), false);
  assert.equal(sandbox.bindingModeCompatible({ access: "read_write" }, "write", properties.get("value")), true);
});

test("mock source keeps the device draft separate, previews groups and sends only typed preview data", async (t) => {
  const requests = [];
  const { sandbox } = valueSourceHarness({
    capturePropertyTarget: () => ({ target_page: "home", target_scope: "", target_ids: ["gauge"] }),
    commandAsync: async (name, request) => {
      requests.push({ name, request });
      return { can_apply: true, plan: request, targets: [{ widget_id: "gauge", status: "added" }] };
    },
  });
  const $ = sandbox.$;
  sandbox.lastUiState = { selected_ids: ["gauge"], selected_widget: { id: "gauge", type: "bar" } };
  sandbox.latestRevision = 23;
  await sandbox.openBindingWizard();
  t.after(() => sandbox.closeBindingWizard());
  const state = sandbox.bindingWizardState;
  state.step = 2; sandbox.renderBindingWizard();
  assert.equal($("binding-sources").hidden, false);
  $("binding-new-id").value = "device.load";
  $("binding-source-mock").click();
  assert.equal($("binding-device").hidden, true);
  assert.equal($("binding-mock-preset").value, "temperature");
  $("binding-mock-preset").value = "battery";
  $("binding-mock-preset").onchange();
  assert.deepEqual(state.series.values, [96, 58, 12]);
  $("binding-mock-values").value = "0\n50\n100";
  $("binding-mock-values").oninput();
  assert.equal($("binding-mock-preset").value, "custom");
  $("binding-mock-interval").value = "0.1";
  $("binding-mock-interval").oninput();
  assert.equal($("binding-wizard-next").disabled, true);
  $("binding-source-device").click();
  assert.equal($("binding-wizard-next").disabled, false);
  assert.equal($("binding-new-id").value, "device.load");
  $("binding-source-mock").click();
  $("binding-mock-interval").value = "1.25";
  $("binding-mock-interval").oninput();
  state.step = 3; sandbox.renderBindingWizard();
  assert.equal($("binding-playback-value").textContent, "0");
  $("binding-playback-next").click();
  assert.equal($("binding-playback-value").textContent, "50");
  state.step = 4; sandbox.renderBindingWizard();
  await new Promise(setImmediate);
  assert.deepEqual(requests, [{ name: "preflight_data_binding", request: {
    operation: "simulate", property: "value", target_page: "home", target_scope: "", target_ids: ["gauge"],
    base_revision: 23, excluded_ids: [], simulator_data: { preset: "custom", interval_ms: 1250, values: [0, 50, 100] },
  } }]);
  assert.equal($("binding-wizard-apply").disabled, false);
});

test("preview-only component wizard restores stored sequences and removes only the chosen property", async () => {
  const { sandbox } = valueSourceHarness({
    capturePropertyTarget: () => ({ target_scope: "dashboard", target_ids: ["plot"] }),
  });
  const $ = sandbox.$;
  const display = { preset: "custom", values: [[0, 1], [2, 3, 4]], interval_ms: 700 };
  sandbox.lastUiState = { lvgl_release: "8.4.0", selected_ids: ["plot"],
    selected_widget: { id: "plot", type: "chart", simulator_data: { display } } };
  $("native-demo-data").checked = false;
  await sandbox.openBindingWizard(true);
  assert.equal($("binding-operation-row").hidden, true);
  const state = sandbox.bindingWizardState;
  state.step = 2; sandbox.renderBindingWizard();
  assert.equal($("binding-device").hidden, true);
  assert.equal($("binding-sources").hidden, true);
  assert.equal($("binding-mock-values").value, "0, 1\n2, 3, 4");
  assert.equal($("binding-mock-interval").value, "0.7");
  assert.match($("binding-mock-note").textContent, /已关闭轮播/);
  assert.deepEqual(sandbox.bindingWizardRequest().simulator_data, display);
  assert.equal(sandbox.bindingWizardRequest().target_scope, "component:dashboard");
  $("binding-mock-remove").click();
  assert.equal(sandbox.bindingWizardRequest().simulator_data, null);
  $("binding-mock-remove").click();
  assert.deepEqual(sandbox.bindingWizardRequest().simulator_data, display);
  state.step = 3; sandbox.renderBindingWizard();
  try {
    const [plot, samples] = $("binding-playback-value").children;
    assert.equal(plot.tagName, "svg");
    assert.equal(plot.children[0].points.split(" ").length, 2);
    assert.equal(samples.textContent, "0, 1");
    $("binding-playback-next").click();
    assert.equal($("binding-playback-value").children[0].children[0].points.split(" ").length, 3);
  } finally {
    sandbox.closeBindingWizard();
  }
});

test("simulated values preserve types and enforce group, sample, column and interval limits", () => {
  const { readMockSeries: read, mockPresets } = valueSourceHarness().sandbox;
  const parse = (kind, text) => read(kind, "custom", text, "0.2").values;
  assert.deepEqual(parse("boolean", "开\nfalse\n0\n1"), [true, false, false, true]);
  assert.deepEqual(parse("table", "甲|32\n乙|22\n\n甲|70\n乙|56"), ["甲|32\n乙|22", "甲|70\n乙|56"]);
  assert.deepEqual(parse("chart", "0,12，1\n-12,2"), [[0, 12, 1], [-12, 2]]);
  assert.deepEqual(parse("chart", "-32768,32766\n3,4"), [[-32768, 32766], [3, 4]]);
  assert.throws(() => parse("chart", "0,32767\n1,2"), /32766/);
  assert.deepEqual(parse("options", "开\n关\n\n一\n二"), ["开\n关", "一\n二"]);
  assert.ok(mockPresets("string").some(([key, , values]) => key === "speed" && values[0].endsWith(" rpm")));
  assert.throws(() => parse("number", "5\n4.4"), /第 2 组/);
  assert.throws(() => parse("number", "5\n32768"), /第 2 组/);
  assert.throws(() => parse("boolean", "开\nunknown"), /第 2 组/);
  assert.throws(() => parse("color", "#888\n#000000"), /第 1 组/);
  assert.throws(() => parse("list", "a|b|c\n\nfoo"), /2 列/);
  assert.throws(() => parse("chart", "1\n2"), /采样/);
  assert.throws(() => parse("string", "x\n".repeat(65)), /64/);
  assert.throws(() => read("string", "custom", "a\nb", "3.0001"), /轮播间隔/);
});

test("multi-selection loads stored series from the active document without confusing same-id widgets on other pages", async () => {
  const rows = [{ id: "a", type: "switch" }, { id: "b", type: "switch" }];
  const checked = { preset: "switch", values: [true, false], interval_ms: 2000 };
  const project = { pages: [
    { name: "other", widgets: rows },
    { name: "active", widgets: [rows[0], { ...rows[1], simulator_data: { checked } }] },
  ] };
  const { sandbox } = valueSourceHarness({ getSnapshot: () => project });
  const $ = sandbox.$;
  sandbox.lastUiState = { current_page: "active", selected_ids: ["a", "b"], widgets: rows };
  await sandbox.openBindingWizard();
  const state = sandbox.bindingWizardState;
  state.step = 2; sandbox.renderBindingWizard();
  assert.match($("binding-mock-note").textContent, /原配置不同/);
  assert.equal($("binding-mock-remove").hidden, false);
  $("binding-mock-remove").click();
  assert.deepEqual(sandbox.bindingWizardRequest().simulator_data, null);
  assert.deepEqual(project.pages[1].widgets[1].simulator_data, { checked });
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
      isPreviewFrameCurrent: () => true,  // this fixture always shows the current frame
      getPerformanceSnapshot: () => ({
        frame_current: true, painted_generation: 1, requested_generation: 1,
        painted_document_revision: bridge.revision, scene_document_revision: bridge.revision,
        painted_runtime_revision: 0, scene_runtime_revision: 0,
        painted_page: bridge.options.page, scene_page: bridge.options.page,
        painted_resource_scope: "fixture", scene_resource_scope: "fixture",
      }),
    },
    document: {
      getElementById: (id) => id === "props" ? props : id === "selected-value-sources" ? sourceHost : null,
      querySelector: (selector) => selector === "#selected-value-sources button" ? button : null,
    },
    EditorChrome: {
      async commandAsync(name, payload) {
        if (name === "open_text") {
          bridge.snapshot = JSON.parse(payload.text);
          bridge.revision = 2;
          bridge.options.page = bridge.snapshot.initial_page;
        }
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
      project: { initial_page: "page_0", pages: [
        { name: "page_0", widgets: [{ id: "p0_btn_0" }, { id: "p0_btn_42" }] },
        { name: "page_1", widgets: [] },
      ] }, rounds: 1,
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

function resourceDrawerHarness() {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const elements = new Map(Array.from(html.matchAll(/\bid="([^"]+)"/g), (match) => [match[1], new Element()]));
  const actions = elements.get("confirm-modal-actions");
  Object.defineProperty(actions, "innerHTML", { set: () => actions.replaceChildren() });
  const commands = [];
  const sandbox = {
    $: (id) => elements.get(id),
    document: { createElement: (tag) => new Element(tag) },
    legacyAssetMigrationPending: false,
    confirmResolver: null,
    lastUiState: null,
    desktopFileIo: true,
    flushPendingEdits: async () => ({ ok: true, payload: {} }),
    commandResult: { ok: true },
    commandAsync: async (name, payload) => {
      commands.push({ name, payload: JSON.parse(JSON.stringify(payload)) });
      return sandbox.commandResult;
    },
  };
  const { createFileDialogs } = require(path.join(web, "file_dialogs.js"));
  const { createIssuesPanel } = require(path.join(web, "issues_panel.js"));
  const dialogs = createFileDialogs({
    $: sandbox.$,
    document: sandbox.document,
    getDesktopFileIo: () => sandbox.desktopFileIo,
    flushPendingEdits: sandbox.flushPendingEdits,
    commandAsync: sandbox.commandAsync,
  });
  const issues = createIssuesPanel({
    $: sandbox.$,
    document: sandbox.document,
    getLastUiState: () => sandbox.lastUiState,
    isConfirmOpen: () => dialogs.isConfirmOpen(),
    askConfirm: dialogs.askConfirm,
    commandAsync: sandbox.commandAsync,
  });
  Object.assign(sandbox, dialogs, issues);
  return { sandbox, elements, commands, actions };
}

test("the issue drawer shows legacy sources and migrates only the explicitly confirmed rows", async () => {
  const h = resourceDrawerHarness();
  const asset = { asset: "wide.gif", source: "C:\\共享\\wide.gif", digest: "gif-digest", locations: [{ scope: "component:hero", widget_id: "image" }] };
  const second = { asset: "cover.png", source: "C:\\共享\\cover.png", digest: "cover-digest" };
  const state = { revision: 9, asset_context_token: "first", desktop_file_io: false, legacy_assets: [asset, second] };
  h.sandbox.lastUiState = state;
  const panel = h.elements.get("legacy-assets");
  const button = h.elements.get("btn-migrate-legacy-assets");
  const modal = h.elements.get("confirm-modal");
  h.sandbox.renderLegacyAssets(state);
  assert.equal(panel.hidden, false);
  assert.equal(button.hidden, true);
  await h.sandbox.migrateLegacyAssets();
  assert.equal(modal.hidden, true);
  const [row] = h.elements.get("legacy-assets-list").children;
  assert.equal(row.children[0].textContent, asset.asset);
  assert.match(row.children[1].textContent, /component:hero \/ image/);
  assert.ok(row.children[1].textContent.includes(asset.source));

  state.desktop_file_io = true;
  h.sandbox.renderLegacyAssets(state);
  assert.equal(button.hidden, false);
  const cancelled = h.sandbox.migrateLegacyAssets();
  assert.equal(modal.hidden, false);
  assert.equal(button.disabled, true);
  const confirmation = h.elements.get("confirm-modal-hint").textContent;
  assert.ok(confirmation.includes(asset.source) && confirmation.includes(second.source));
  h.actions.children[0].click();
  await cancelled;
  assert.deepEqual(h.commands, []);
  assert.equal(button.disabled, false);

  const confirmed = h.sandbox.migrateLegacyAssets();
  h.sandbox.lastUiState = { ...state, revision: 10, asset_context_token: "switched", legacy_assets: [second] };
  h.actions.children[1].click();
  await confirmed;
  assert.deepEqual(h.commands, [{ name: "migrate_legacy_assets", payload: {
    base_revision: 9, token: "first", confirmed: [{ asset: asset.asset, source: asset.source, digest: asset.digest }, second],
  } }]);
  assert.equal(modal.hidden, true);
  h.sandbox.renderLegacyAssets({ ...state, legacy_assets: [] });
  assert.equal(panel.hidden, true);
});

test("Save and Save As show resource errors with no overwrite choice", async () => {
  const h = resourceDrawerHarness();
  const status = h.elements.get("status");
  const modal = h.elements.get("confirm-modal");
  h.sandbox.commandResult = { ok: false, asset_conflict: true, conflict: true, error: "images/cover.png 内容不同" };
  const conflictingSave = h.sandbox.saveProject(true);
  await new Promise(setImmediate);
  assert.equal(modal.hidden, true);
  await conflictingSave;
  assert.equal(status.textContent, h.sandbox.commandResult.error);
  h.sandbox.commandResult = { ok: false, asset_conflict: true, error: "main.picture.asset: 缺少图片 cover.png" };
  await h.sandbox.saveProject(false);
  assert.equal(status.textContent, h.sandbox.commandResult.error);
  assert.deepEqual(h.commands, [{ name: "save_as", payload: { need_file_dialog: true } }, { name: "save", payload: { need_file_dialog: true } }]);
  assert.deepEqual(h.actions.children, []);

  h.sandbox.commandResult = { ok: false, conflict: true, message: "外部文件已变化" };
  const externalConflict = h.sandbox.saveProject(false);
  await new Promise(setImmediate);
  assert.equal(modal.hidden, false);
  assert.deepEqual(h.actions.children.map((button) => button.textContent), ["取消", "另存为", "覆盖"]);
  h.actions.children[0].click();
  assert.equal((await externalConflict).cancelled, true);
});

