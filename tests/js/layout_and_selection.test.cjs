"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const web = path.resolve(__dirname, "../../canvas_web");

function layoutHarness(choice = "cancel") {
  const writes = [], timers = new Map(), events = {}, closes = [];
  let finishClose;
  const prompts = [], posted = [], reviews = [];
  const stage = {
    dataset: { scale: 3 }, reads: 0,
    getBoundingClientRect() { this.reads++; return { left: 0, top: 0 }; },
  };
  function element() {
    return {
      hidden: true, textContent: "", dataset: {}, elements: {}, style: { setProperty() {} },
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      setAttribute() {}, getAttribute() {}, addEventListener() {}, append() {}, appendChild() {},
      insertBefore() {}, remove() {}, querySelectorAll() { return []; },
      querySelector(selector) { return selector === ".binding-transform" ? element() : null; },
    };
  }
  const nodes = new Map([
    ["stage", stage], ["stage-wrap", { addEventListener(name, callback) { events[name] = callback; } }],
    ["status", element()], ["widget-tree", null],
  ]);
  const document = {
    body: element(), documentElement: element(), createElement: element, createElementNS: element,
    querySelector: element, querySelectorAll: () => [], addEventListener() {},
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, element());
      return nodes.get(id);
    },
  };
  document.documentElement.dataset.theme = "dark";
  let refreshes = 0;
  const later = (callback) => { timers.set(callback, callback); return callback; };
  const cancel = (callback) => timers.delete(callback);
  const commandAsync = (name, payload) => new Promise((resolve, reject) => {
    assert.equal(name, "set_workspace_layout");
    writes.push({ ...payload.workspace_layout, resolve, reject });
  });
  const env = {
    document, performance, URLSearchParams, innerWidth: 1440, innerHeight: 900,
    location: { search: "?automation=1" }, addEventListener() {}, MutationObserver: class { observe() {} },
    setTimeout: later, clearTimeout: cancel, requestAnimationFrame: later, cancelAnimationFrame: cancel,
    chrome: { webview: { postMessage(message) {
      posted.push({ ...message });
      if (message.name === "close_cancelled") finishClose();
    } } },
    CanvasBridgeClient: { options: {}, snapshot: {} },
    CanvasRenderer: { setZoom(value) { if (value !== "fit") stage.dataset.scale = value; } },
    EditorCommandDispatch: { createCommandDispatch: () => ({ commandAsync }) },
    EditorFileDialogs: { createFileDialogs: () => ({
      handleCloseRequest(id) { closes.push(id); finishClose(); },
      async askConfirm(title, hint, buttons) { prompts.push({ title, hint, buttons }); return choice; },
    }) },
    EditorWidgetPalette: {
      PALETTE_GROUPS: require(path.join(web, "widget_palette.js")).PALETTE_GROUPS,
      mountWidgetPalette: () => ({ refresh() { refreshes++; } }),
    },
    DesignReview: { sync(next, previous) { reviews.push({ next, previous }); } },
    WorkspaceGuidance: { create: () => ({ sync() {} }) },
    createDataCenterPanel: () => ({ renderDataCenter() {} }),
    createProjectTools: () => ({ sync() {} }),
    createInspectorPanel: () => ({ renderProps() {} }),
    createThemeTemplates: () => ({ renderCompositeTemplates() {}, renderThemePresets() {} }),
  };
  env.window = env;
  vm.createContext(env);
  // Load complete scripts and drive the same layout, host-event and UI hooks
  // as the editor. Inspector rendering is exercised separately below.
  for (const file of ["edit_session.js", "command_client.js", "command_registry.js", "widget_catalog.js",
    "stage_pan.js", "issues_panel.js", "export_dialog.js", "value_sources.js", "preview_mode_commands.js",
    "widget_tree_view.js", "editor.js"]) {
    vm.runInContext(fs.readFileSync(path.join(web, file), "utf8"), env, { filename: file });
  }
  return {
    writes, status: nodes.get("status"), stage, closes, prompts, posted, reviews, layout: env.__workspaceLayout,
    persistWorkspaceLayout: env.__persistWorkspaceLayout,
    handleCloseRequest(id) {
      const completed = new Promise(resolve => { finishClose = resolve; });
      env.CanvasBridgeClient.onHostEvent({ name: "close_request", request_id: id });
      return completed;
    },
    refresh(state) {
      env.CanvasBridgeClient.onUiState({ type: "ui_state", ...state });
      return refreshes;
    },
    snapshot: env.CanvasBridgeClient.snapshot,
    wheel: () => events.wheel({ ctrlKey: true, deltaY: -100, preventDefault() {}, stopPropagation() {} }),
    tick() { for (const callback of [...timers.keys()]) if (timers.delete(callback)) callback(); },
  };
}

test("workspace persists the first value, skips a confirmed repeat, and retries a failed change", async () => {
  const h = layoutHarness();
  const first = h.persistWorkspaceLayout(true);
  h.writes[0].resolve({ ok: true });
  await first;
  h.persistWorkspaceLayout();
  h.tick();
  assert.equal(h.writes.length, 1);
  h.layout.theme = "light";
  const failed = h.persistWorkspaceLayout(true);
  h.writes[1].resolve({ ok: false, error: "write failed" });
  await failed;
  assert.match(h.status.textContent, /write failed/);
  const retry = h.persistWorkspaceLayout(true);
  assert.equal(h.writes[2].theme, "light");
  h.writes[2].resolve({ ok: true });
  await retry;
});

test("close waits for the latest layout even if it reverts an outstanding write", async () => {
  const h = layoutHarness();
  const first = h.persistWorkspaceLayout(true);
  h.writes[0].resolve({ ok: true });
  await first;
  h.layout.theme = "light";
  h.persistWorkspaceLayout(true);
  h.layout.theme = "dark";
  h.persistWorkspaceLayout();
  const closing = h.handleCloseRequest("7");
  assert.equal(h.writes.length, 2);
  assert.equal(h.writes[1].theme, "light");
  h.writes[1].resolve({ ok: true });
  await new Promise(setImmediate);
  assert.deepEqual(h.closes, []);
  assert.equal(h.writes[2].theme, "dark");
  h.writes[2].resolve({ ok: true });
  await closing;
  h.tick();
  assert.equal(h.writes.length, 3);
  assert.deepEqual(h.closes, ["7"]);
});

test("close drains pending wheel zoom and the maximum zoom does not cause extra layout or writes", async () => {
  const h = layoutHarness();
  h.wheel();
  const closing = h.handleCloseRequest("zoom");
  assert.equal(h.writes[0].zoom, 400);
  assert.equal(h.writes[0].zoom_mode, "manual");
  h.writes[0].resolve({ ok: true });
  await closing;
  const reads = h.stage.reads;
  h.wheel();
  h.tick();
  h.tick();
  assert.equal(h.stage.reads, reads);
  assert.equal(h.writes.length, 1);
});

test("cancelling a failed in-flight layout save keeps the editor open and retries on the next close", async () => {
  for (const choice of ["cancel", null]) {
    const h = layoutHarness(choice);
    h.layout.right_width = 333;
    h.persistWorkspaceLayout(true);
    const closing = h.handleCloseRequest("1");
    h.writes[0].resolve({ ok: false, error: "disk full" });
    await closing;
    assert.equal(h.prompts.length, 1);
    assert.match(h.prompts[0].hint, /disk full/);
    assert.deepEqual(h.posted, [{ type: "host_control", name: "close_cancelled", request_id: "1" }]);
    assert.deepEqual(h.closes, []);
    const retry = h.handleCloseRequest("2");
    assert.equal(h.writes[1].right_width, 333);
    h.writes[1].resolve({ ok: true });
    await retry;
    assert.deepEqual(h.closes, ["2"]);
    assert.equal(h.prompts.length, 1);
  }
});

test("continuing after a layout failure still invokes the normal project close checks", async () => {
  const h = layoutHarness("continue");
  h.persistWorkspaceLayout();
  const closing = h.handleCloseRequest("3");
  h.writes[0].reject(new Error("not writable"));
  await closing;
  assert.match(h.prompts[0].hint, /not writable/);
  assert.deepEqual(h.closes, ["3"]);
  assert.deepEqual(h.posted, []);
});

test("only a pure reselect acknowledgement skips rendering and still advances the projection", () => {
  const h = layoutHarness();
  const state = { revision: 3, projection_sequence: 1, selected_ids: ["a"], selected_widget: { id: "a" } };
  function advance(changes) {
    Object.assign(state, changes);
    state.projection_sequence++;
    h.refresh(state);
  }
  const ack = (request_id) => ({ ok: true, command: "select", request_id });
  h.refresh(state);
  advance({ command_result: ack("cmd-1") });
  advance({ command_result: null, selection_interaction_id: "click-2" });
  assert.equal(h.reviews.length, 1);
  advance({ command_result: ack("cmd-3"), status: "updated" });
  assert.equal(h.reviews[1].previous.selection_interaction_id, "click-2");
  assert.equal(h.reviews[1].previous.projection_sequence, 3);
  assert.equal(h.status.textContent, "updated");
  advance({ command_result: { ...ack("error"), ok: false } });
  advance({ command_result: ack("edit"), selected_widget: { id: "a", text: "changed" } });
  advance({ command_result: ack("revision"), revision: 4 });
  advance({ command_result: ack("switch"), selected_ids: ["b"], selected_widget: { id: "b" } });
  assert.equal(h.reviews.length, 6);
});

test("the draggable palette refreshes for real availability changes, not ordinary selection", () => {
  const h = layoutHarness();
  const state = { lvgl_release: "9.5.0", widgets: [{ id: "a" }, { id: "b" }] };
  const initial = h.refresh(state);
  state.selected_ids = ["b"];
  assert.equal(h.refresh(state), initial);
  state.widgets = [...state.widgets, { id: "new" }];
  assert.equal(h.refresh(state), initial);
  h.snapshot.components = [{ name: "comp" }];
  assert.equal(h.refresh(state), initial + 1);
  state.lvgl_release = "8.4.0";
  assert.equal(h.refresh(state), initial + 2);
  state.widgets = [...state.widgets, { id: "clip", native_mp4: "clip.mp4" }];
  assert.equal(h.refresh(state), initial + 3);
  state.run_mode = true;
  assert.equal(h.refresh(state), initial + 4);
});

function inspectorHarness() {
  class Element {
    constructor(name = "") {
      this.name = name;
      this.dataset = {};
      this.classes = new Set();
      this.classList = {
        toggle: (key, flag) => flag ? this.classes.add(key) : this.classes.delete(key),
        contains: key => this.classes.has(key),
        remove: key => this.classes.delete(key),
      };
      this.validity = { valid: true };
      this.options = [];
      this.rebuilds = this.writes = this.textWrites = this.labelLookups = 0;
      this.children = new Map();
      this.listeners = new Map();
    }
    addEventListener(name, callback) { this.listeners.set(name, callback); }
    focus() { this.listeners.get("focus")?.(); }
    set value(value) { this.writes++; this.current = String(value); }
    get value() { return this.current || ""; }
    set textContent(text) { this.textWrites++; this.text = text; }
    get textContent() { return this.text || ""; }
    replaceChildren(...items) { this.rebuilds++; this.options = items; this.current = items[0]?.value || ""; }
    querySelector(selector) {
      if (!this.children.has(selector)) this.children.set(selector, new Element());
      return this.children.get(selector);
    }
    querySelectorAll() { return []; }
    closest() { this.labelLookups++; return this.querySelector("label"); }
    contains() { return false; }
    hasAttribute() { return false; }
  }
  const document = new Element();
  document.activeElement = new Element();
  const $ = (id) => ["component-summary", "external-control-group", "layout-panel"].includes(id)
    ? null : document.querySelector("#" + id);
  const form = $("props");
  const names = ["id", "text", "width", "font_id", "parent", "opa", "image_align", "event_page",
    "event_action", "event_trigger", "event_target", "visible", "locked"];
  const fields = form.elements = Object.fromEntries(names.map(name => [name, new Element(name)]));
  const window = {};
  class Option {
    constructor(text, value) { this.textContent = text; this.value = value; }
  }
  vm.runInNewContext(fs.readFileSync(path.join(web, "inspector_panel.js"), "utf8"), { window, document, Option });
  const state = {
    selected_ids: ["a"], widgets: [{ id: "a" }, { id: "b" }], current_page: "home",
    editable_properties: names, project_fonts: [{ id: "f", label: "工程字体" }],
    parent_options: [{ id: "" }, { id: "box" }], pages: [{ name: "home", initial: true }, { name: "next" }],
    event_capability: { supported: true, events: ["clicked", "pressed"] }, lvgl_release: "9.5.0",
  };
  const edits = {};
  const { renderProps, setEventDependentFields } = window.createInspectorPanel({
    $, LIVE_PROPERTY_FIELDS: new Set(["text", "width"]), bindingUnavailable: () => false,
    commandAvailable: () => true, getFormState: () => edits,
  });
  const render = values => renderProps({ id: state.selected_ids[0], type: "button", width: 48, ...values }, state);
  return { $, fields, form, state, edits, render, setEventDependentFields };
}

test("switching widgets preserves shared options, updates values, and replaces stale choices", () => {
  const { $, fields, form, state, render } = inspectorHarness();
  render({ text: "A", font_id: "f", parent: "box", event_action: "navigate", event_page: "next" });
  const options = [fields.font_id, fields.parent, fields.event_page, fields.event_trigger, $("event-target-options")];
  const writes = fields.width.writes;
  assert.equal(fields.font_id.value, "f");
  assert.equal(fields.parent.value, "box");
  assert.equal(fields.event_page.disabled, false);
  state.selected_ids = ["b"];
  render({ text: "B", event_trigger: "pressed" });
  assert.equal(form.dataset.selectionKey, '["b"]');
  assert.equal(fields.text.value, "B");
  assert.equal(fields.width.writes, writes);
  assert.equal(fields.font_id.value, "");
  assert.equal(fields.parent.value, "");
  assert.equal(fields.event_trigger.value, "pressed");
  assert.equal(fields.event_page.disabled, true);
  assert.deepEqual(options.map(el => el.rebuilds), [1, 1, 1, 1, 1]);
  state.project_fonts = [{ id: "g" }];
  state.parent_options = [{ id: "" }];
  state.pages = [{ name: "other" }];
  state.event_capability = { supported: true, events: ["released"] };
  state.widgets = [{ id: "b" }];
  render({ font_id: "g" });
  assert.deepEqual(options.map(el => el.rebuilds), [2, 2, 2, 2, 2]);
  assert.equal(fields.event_trigger.value, "released");
  assert.equal(fields.font_id.value, "g");
  assert.equal(fields.parent.disabled, true);
});

test("alternating large-page selections avoids rebuilding unchanged labels and trigger values", () => {
  const { $, fields, state, render } = inspectorHarness();
  state.lvgl_release = "8.4.0";
  state.widgets = Array.from({ length: 2000 }, (_, i) => ({ id: "btn_" + i }));
  const select = i => {
    state.selected_ids = ["btn_" + i];
    render({ text: "Title " + i, width: 2 * i });
    assert.equal(fields.id.value, "btn_" + i);
    assert.equal(fields.text.value, "Title " + i);
    assert.equal(fields.width.value, String(2 * i));
    assert.equal(fields.event_trigger.value, "clicked");
  };
  select(42);
  const counts = () => [fields.event_trigger.writes, fields.text.labelLookups, fields.width.labelLookups,
    $("page-settings-hint").textWrites, $("opacity-percent").textWrites];
  const initial = counts();
  select(43);
  select(42);
  assert.deepEqual(counts(), initial);
  state.event_capability = {supported: true, events: ["clicked", "value_changed", "pressed"]};
  render({ type: "switch" });
  assert.equal(fields.event_trigger.value, "value_changed");
  render({ type: "switch", event_trigger: "pressed" });
  assert.equal(fields.event_trigger.value, "pressed");
  select(43);
  state.edit_scope = {name: "badge"};
  render({});
  assert.match($("page-settings-hint").textContent, /组件/);
});

test("unfinished edits survive same-context updates and mixed multi-selection clears on return", () => {
  const { fields, state, edits, render } = inspectorHarness();
  render({ text: "A" });
  edits.unfinished = true;
  fields.text.value = "拼音输入";
  render({ text: "old" });
  assert.equal(fields.text.value, "拼音输入");
  edits.unfinished = false;
  edits.pending = true;
  render({ text: "old" });
  assert.equal(fields.text.value, "拼音输入");
  edits.pending = false;
  state.selected_ids = ["a", "b"];
  state.mixed_fields = ["text", "visible"];
  render({ text: "A" });
  assert.equal(fields.text.value, "");
  assert.equal(fields.text.placeholder, "混合值");
  assert.equal(fields.visible.disabled, false);
  state.selected_ids = ["b"];
  state.mixed_fields = [];
  render({ text: "B" });
  assert.equal(fields.text.value, "B");
  assert.equal(fields.text.placeholder, "");
  assert.equal(fields.visible.disabled, true);
});

test("a large target list is mounted only for target actions and is immediately usable on focus", () => {
  const { $, fields, form, state, render, setEventDependentFields } = inspectorHarness();
  const list = $("event-target-options");
  state.widgets = Array.from({ length: 2000 }, (_, i) => ({ id: "btn_" + i }));
  state.selected_ids = ["btn_1"];
  render({ event_action: "navigate", event_page: "next" });
  state.selected_ids = ["btn_2"];
  render({ event_action: "callback" });
  assert.equal(list.rebuilds, 0);
  assert.equal(fields.event_target.disabled, true);
  for (const action of ["toggle", "show", "hide", "set"]) {
    fields.event_action.value = action;
    setEventDependentFields(form);
    assert.equal(fields.event_target.disabled, false);
    assert.equal(list.options.length, 2000);
    assert.equal(list.options[1999].value, "btn_1999");
    fields.event_target.focus();
    assert.equal(list.rebuilds, 1);
  }
  fields.event_action.value = "navigate";
  setEventDependentFields(form);
  assert.equal(list.options.length, 0);
  assert.equal(fields.event_target.disabled, true);
  // A previously hidden input can also be enabled and focused directly.
  fields.event_target.disabled = false;
  fields.event_target.focus();
  assert.equal(list.options.length, 2000);
  assert.equal(list.rebuilds, 3);
});

test("target suggestions follow renames, page, scope and project changes without touching a draft", () => {
  const { $, fields, state, edits, render } = inspectorHarness();
  const list = $("event-target-options");
  const rows = prefix => [{ id: "a" }, ...Array.from({ length: 499 }, (_, i) => ({ id: prefix + i }))];
  state.widgets = rows("main");
  render({ event_action: "show", event_target: "main1" });
  assert.equal(list.options[2].value, "main1");
  edits.unfinished = true;
  fields.event_target.value = "正在输入";
  state.widgets = state.widgets.map(row => ({ ...row, text: "new" }));
  render({ event_action: "show" });
  assert.equal(list.rebuilds, 1, "text-only changes retain option nodes");
  state.widgets = state.widgets.map(row => row.id === "main1" ? { id: "renamed" } : row);
  render({ event_action: "show" });
  assert.equal(list.options[2].value, "renamed");
  assert.equal(fields.event_target.value, "正在输入");
  edits.unfinished = false;
  for (const context of [
    { current_page: "next", prefix: "page" },
    { edit_scope: { name: "card" }, prefix: "child" },
    { asset_context_token: "another-project", prefix: "other" },
  ]) {
    Object.assign(state, context, { widgets: rows(context.prefix) });
    render({ event_action: "set", event_target: context.prefix + "1" });
    assert.equal(list.options[2].value, context.prefix + "1");
    assert.equal(fields.event_target.value, context.prefix + "1");
  }
  state.run_mode = true;
  render({ event_action: "show" });
  assert.equal(list.options.length, 0);
  state.run_mode = false;
  state.widgets = rows("latest");
  render({ event_action: "hide" });
  assert.equal(list.options[2].value, "latest1");
});
