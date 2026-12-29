"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const web = path.resolve(__dirname, "../../canvas_web");

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test("Generate waits for the SDK choice before picking a folder and exporting", async () => {
  const dialog = new EventTarget();
  dialog.showModal = () => { dialog.open = true; };
  const select = new EventTarget();
  select.replaceChildren = function (...options) { this.options = options; this.value = options[0].value; };
  const node = () => ({ replaceChildren() {}, appendChild() {} });
  const proceed = {};
  const elements = { "generate-target": dialog, "generate-lvgl": select, status: {},
    "generate-findings": node(), "generate-continue": proceed, "generate-check": {},
    "generate-compile": { checked: false }, "compile-preflight": {} };
  const nextTick = () => new Promise(resolve => setImmediate(resolve));
  const slow = deferred();
  const calls = [];
  let compiled = false, shown = [];
  const { createExportDialog } = require(path.join(web, "export_dialog.js"));
  let compileFindings = [];
  const context = createExportDialog({
    $: id => elements[id],
    document: { createElement: node },
    Option: class { constructor(label, value) { Object.assign(this, { label, value }); } },
    getLastUiState: () => ({ lvgl_release: "9.5.0", lvgl_targets: ["8.4.0", "9.5.0"] }),
    getDslUserEdited: () => false,
    flushPendingEdits: async () => ({ ok: true, payload: {} }),
    openIssuesPanel() {},
    renderIssues(items) { shown = items; },
    getCompileFindings: () => compileFindings,
    setCompileFindings: (items) => { compileFindings = items; },
    commandAsync: async (name, payload) => {
      calls.push({ name, payload });
      if (name === "preflight_export") {
        if (calls.length === 1) return slow.promise;
        if (payload.compile_check && !compiled) {
          compiled = true;
          return { ok: true, lvgl_release: "9.5.0", issues: [{ level: "error", stage: "compile",
            file: "ui_styles.c", line: 12, dsl_path: "/pages/0/widgets/save/style", page_id: "main",
            widget_id: "save", message: "ui_styles.c:12: expected identifier" }] };
        }
        return { ok: true, lvgl_release: payload.lvgl_release || "9.5.0", issues: payload.lvgl_release === "8.4.0"
          ? [{ level: "error", message: "scale", widget_id: "scale1" }] : [{ level: "warning", message: "warning" }] };
      }
      return name === "pick_output_folder" ? { ok: true, folder: "out" } : { ok: true, lvgl_release: "8.4.0" };
    },
  });
  const cancelled = context.generateProject();
  assert.deepEqual(select.options.map(o => o.value), ["", "8.4.0", "9.5.0"]);
  assert.match(select.options[0].label, /9\.5\.0/);
  await nextTick();
  assert.equal(proceed.disabled, true);
  dialog.open = false;
  dialog.dispatchEvent(new Event("close"));
  assert.equal((await cancelled).cancelled, true);
  const confirmed = context.generateProject();
  select.value = "8.4.0";
  select.dispatchEvent(new Event("change"));
  await nextTick();
  slow.resolve({ ok: true, issues: [], lvgl_release: "9.5.0" });
  await nextTick();
  assert.equal(proceed.disabled, true);
  assert.match(elements["generate-check"].textContent, /不能生成/);
  assert.ok(calls.every(c => c.name === "preflight_export"));
  select.value = "9.5.0";
  select.dispatchEvent(new Event("change"));
  await nextTick();
  assert.equal(proceed.disabled, false);
  await elements["compile-preflight"].onclick();
  assert.equal(proceed.disabled, true);
  assert.equal(shown[0].widget_id, "save");
  assert.equal(shown[0].line, 12);
  assert.equal(calls.at(-1).payload.compile_check, true);
  await elements["compile-preflight"].onclick();
  assert.equal(proceed.disabled, false);
  elements["generate-compile"].checked = true;
  dialog.returnValue = "continue";
  dialog.open = false;
  dialog.dispatchEvent(new Event("close"));
  await confirmed;
  assert.deepEqual(calls.slice(-2).map(c => c.name), ["pick_output_folder", "generate"]);
  assert.equal(calls.at(-1).payload.lvgl_release, "9.5.0");
  assert.equal(calls.at(-1).payload.compile_check, true);
});

test("Export preferences reset across A, B, wizard C and A, including cancelled edits", async () => {
  const dialog = new EventTarget();
  dialog.showModal = () => { dialog.open = true; };
  const select = () => Object.assign(new EventTarget(), { replaceChildren() {} });
  const board = select(), sdk = select(), check = {}, summary = {}, folders = [];
  const elements = { "generate-target": dialog, "generate-lvgl": sdk, "generate-board": board,
    "generate-findings": select(), "generate-check": summary, "generate-continue": {},
    "generate-compile": check, "compile-preflight": {}, status: {} };
  const remembered = Object.freeze({ board_target: "esp_idf", lvgl_release: "8.4.0", compile_check: true, folder: "A/out" });
  const states = [{ last_export_settings: remembered }, { last_generated_dir: "B/generated" }, { board_target: "stm32cubeide" }];
  let current;
  const ctx = require(path.join(web, "export_dialog.js")).createExportDialog({
    $: id => elements[id], getLastUiState: () => current,
    commandAsync: async (name, payload) => {
      if (name === "preflight_export") return { ok: true, issues: [], lvgl_release: "9.5.0",
        ...(payload.compile_check && { compile_check: "unavailable", compile_message: "缺少 SDK",
          compile_scope: { summary: "默认宏 · 未编译链接" } }) };
      assert.equal(name, "pick_output_folder");
      folders.push(payload.initial_folder);
      return { cancelled: true };
    },
  });
  for (const index of [0, 1, 2, 0]) {
    current = { ...states[index], document_open_revision: folders.length, lvgl_release: "9.5.0",
      lvgl_targets: ["8.4.0", "9.5.0"], board_targets: ["generic_cmake", "esp_idf", "stm32cubeide"].map(id => ({ id })) };
    const pending = ctx.generateProject();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(board.value, ["esp_idf", "generic_cmake", "stm32cubeide"][index]);
    assert.equal(sdk.value, index ? "" : "8.4.0");
    assert.equal(check.checked, index === 0);
    await elements["compile-preflight"].onclick();
    assert.match(summary.textContent, /默认宏.*未编译链接.*缺少 SDK/);
    assert.equal(elements["generate-continue"].disabled, false);
    check.checked = !check.checked;
    dialog.returnValue = "continue";
    dialog.open = false;
    dialog.dispatchEvent(new Event("close"));
    assert.equal((await pending).cancelled, true);
  }
  assert.deepEqual(folders, ["A/out", "B/generated", "", "A/out"]);
});

test("focus warnings in the Problems drawer navigate to their originating controls", async () => {
  const host = { children: [], appendChild(n) { this.children.push(n); } }, sent = [];
  const element = () => ({ appendChild(n) { (this.children ||= []).push(n); },
    addEventListener(name, fn) { this[name] = fn; } });
  const { createIssuesPanel } = require(path.join(web, "issues_panel.js"));
  const ctx = createIssuesPanel({
    $: id => id === "issues" ? host : null,
    document: { createElement: element, querySelectorAll: () => [] },
    getIssueFilter: () => ({ warning: true }),
    normalizeIssueLevel: i => i.level,
    openIssuesPanel() {},
    commandAsync: async (name, item) => { sent.push([name, item]); return item; },
  });
  const list = ["duplicate", "missing", "hidden", "covered"].map((kind, i) => ({
    level: "warning", code: "focus." + kind, page_id: "main", widget_id: "w" + i,
    dsl_path: `/pages/main/widgets/${i}/focus_order`, message: kind, property: "focus_order" }));
  ctx.renderIssues(list);
  for (const row of host.children) row.click();
  assert.deepEqual(sent.map(([name, i]) => [name, i.page_id, i.widget_id, i.dsl_path]),
    list.map(i => ["focus_issue", i.page_id, i.widget_id, i.dsl_path]));
});

function harness(adapter = {}) {
  const timers = new Map();
  let timerId = 0;
  const sent = [];
  const sandbox = { Blob, chrome: { webview: { postMessage: (message) => sent.push(message) } } };
  sandbox.window = sandbox;
  sandbox.setTimeout = (callback) => { timers.set(++timerId, callback); return timerId; };
  sandbox.clearTimeout = (id) => timers.delete(id);
  vm.createContext(sandbox);
  for (const file of ["bridge.js", "edit_session.js", "command_client.js"]) {
    vm.runInContext(fs.readFileSync(path.join(web, file), "utf8"), sandbox, { filename: file });
  }
  const bridge = sandbox.CanvasBridgeClient;
  const session = sandbox.EditSession.create(adapter);
  const client = sandbox.CommandClient.create({
    editSession: session,
    send: (message) => bridge.push(message),
    sendIntent: (intent) => bridge.sendIntent(intent),
    now: () => 100,
  });
  bridge.intentDispatcher = (intent) => client.intent(intent);
  bridge.onCommandResult = (result) => client.resolveCommandResult(result);
  function editorModeCommands() {
    const feedback = { dataset: {} };
    const { createPreviewModeController } = require(path.join(web, "preview_mode_commands.js"));
    vm.runInContext(fs.readFileSync(path.join(web, "command_registry.js"), "utf8"), sandbox);
    let registry = null;
    const ctrl = createPreviewModeController({
      $: (id) => id === "preview-operation-status" ? feedback : null,
      commandAsync: client.commandAsync,
      flushPendingEdits: session.flushPendingEdits,
      onRefresh: () => { if (registry) registry.refresh(); },
    });
    const definitions = [
      { id: "design", label: "返回编辑", repeatable: true, enabled: () => ctrl.canSwitchMode(), run: () => ctrl.performPreviewAction("design") },
      { id: "run", label: "交互预览", repeatable: true, enabled: () => ctrl.canSwitchMode(), run: () => ctrl.performPreviewAction("run") },
      { id: "native", label: () => ["idle", "failed"].includes(ctrl.getSimulatorStage()) ? "原生验证" : "停止原生验证",
        enabled: () => ctrl.canSwitchMode() && !ctrl.isPreviewModePending(), run: () => ctrl.performPreviewAction("native") },
    ];
    registry = sandbox.CommandRegistry.create(definitions, { onResult: (result) => {
      if (result && result.ok === false && result.error && !result.cancelled) ctrl.reportEditFailure(result);
    } });
    return { registry, feedback };
  }
  return { bridge, client, session, sent, timers, webview: sandbox.chrome.webview, editorModeCommands };
}

test("a pending clang check neither queues edits nor overwrites a reopened dialog", async () => {
  const h = harness();
  const turn = () => new Promise(resolve => setImmediate(resolve));
  const dialog = new EventTarget();
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; dialog.dispatchEvent(new Event("close")); };
  const sdk = Object.assign(new EventTarget(), { replaceChildren() {} });
  const summary = {}, proceed = {};
  const elements = { "generate-target": dialog, "generate-lvgl": sdk, "generate-check": summary,
    "generate-continue": proceed, "generate-findings": { replaceChildren() {} }, "compile-preflight": {} };
  const state = { revision: 10, document_open_revision: 7, lvgl_release: "8.4.0", lvgl_targets: ["8.4.0", "9.5.0"] };
  const shown = [];
  const ctx = require(path.join(web, "export_dialog.js")).createExportDialog({
    $: id => elements[id], getLastUiState: () => state, commandAsync: h.client.commandAsync,
    flushPendingEdits: h.session.flushPendingEdits, renderIssues: issues => shown.push(issues),
    openIssuesPanel: () => assert.fail("old compile diagnostics reopened the issues panel"),
  });
  const reply = (message, result = {}) => h.bridge.handleInbound({ type: "command_result",
    result: { request_id: message.payload.request_id, ok: true, ...result } });
  const first = ctx.generateProject();
  await turn();
  reply(h.sent[0], { lvgl_release: "8.4.0", issues: [] });
  await turn();
  const slow = elements["compile-preflight"].onclick();
  await turn();
  const old = h.sent.at(-1);
  assert.equal(old.payload.compile_check, true);
  assert.equal(proceed.disabled, true);
  dialog.close();
  assert.equal((await first).cancelled, true);
  const cancel = h.sent.at(-1);
  assert.equal(cancel.name, "cancel_preflight_export");
  assert.equal(cancel.payload.preflight_id, old.payload.preflight_id);
  const editing = h.client.commandAsync("apply_properties", { patch: { text: "Changed" } });
  assert.equal(h.sent.at(-1).name, "apply_properties");
  reply(h.sent.at(-1));
  assert.equal((await editing).ok, true);
  reply(cancel);
  Object.assign(state, { revision: 12, document_open_revision: 12, lvgl_release: "9.5.0" });
  const second = ctx.generateProject();
  await turn();
  reply(h.sent.at(-1), { lvgl_release: "9.5.0", issues: [] });
  await turn();
  const retry = elements["compile-preflight"].onclick();
  await turn();
  assert.equal(h.sent.at(-1).payload.document_open_revision, 12);
  reply(h.sent.at(-1), { revision: 12, lvgl_release: "9.5.0", issues: [],
    compile_check: "passed", compile_scope: { summary: "默认宏" } });
  await retry;
  reply(old, { revision: 10, lvgl_release: "8.4.0", issues: [{ level: "error", stage: "compile", message: "OLD" }] });
  await slow;
  assert.deepEqual(shown, [[]]);
  assert.match(summary.textContent, /9\.5\.0.*预检通过/);
  assert.equal(proceed.disabled, false);
  dialog.close();
  await second;
  assert.equal(h.timers.size, 0);
});

test("native demo data can be disabled for an exact preview without changing the project", async () => {
  const calls = [];
  const ctrl = require(path.join(web, "preview_mode_commands.js")).createPreviewModeController({
    $: id => id === "native-demo-data" ? { checked: false } : null,
    flushPendingEdits: async () => ({ ok: true, payload: {} }),
    commandAsync: async (name, payload) => { calls.push({ name, payload }); return { ok: true }; },
  });
  await ctrl.performNativePreviewAction();
  assert.deepEqual(calls, [{ name: "start_simulator", payload: { demo_data: false } }]);
});

test("native revision notice survives build and launch, with one guarded retry and no late updates", async () => {
  const elements = { "btn-sim": { dataset: {} }, "preview-operation-status": { dataset: {} },
    "native-validation-version": { dataset: {} }, "btn-revalidate": {} };
  const version = elements["native-validation-version"], retry = elements["btn-revalidate"];
  const calls = [], flush = deferred();
  const ctrl = require(path.join(web, "preview_mode_commands.js")).createPreviewModeController({
    $: id => elements[id], flushPendingEdits: () => flush.promise,
    commandAsync: async (name, payload) => { calls.push({ name, payload }); return { ok: true }; },
  });
  const original = { revision: 8, document_open_revision: 2, simulator_sequence: 4, simulator_stage: "building",
    simulator_snapshot: { revision: 8, document_open_revision: 2, lvgl_release: "8.4.0", request_id: 4, stale: false } };
  ctrl.updatePreviewOperation(original);
  assert.match(version.textContent, /验证稿 r8.*8\.4\.0/);
  assert.equal(retry.hidden, true);
  const edited = { ...original, revision: 10, simulator_snapshot: { ...original.simulator_snapshot, stale: true } };
  for (const stage of ["building", "running"]) {
    ctrl.updatePreviewOperation({ ...edited, simulator_stage: stage });
    assert.match(version.textContent, /工程已修改，需重新验证.*r8.*8\.4\.0.*当前 r10/);
    assert.equal(retry.hidden, false);
    assert.equal(ctrl.canRevalidate(), true);
  }
  const revalidating = ctrl.performNativePreviewAction(true);
  assert.equal(ctrl.canRevalidate(), false);
  assert.deepEqual(calls, [], "the running window stays open until edits are accepted");
  flush.resolve({ ok: true, payload: {} });
  await revalidating;
  assert.deepEqual(calls, [{ name: "start_simulator",
    payload: { document_open_revision: 2, simulator_sequence: 4, revalidate: true } }]);
  ctrl.updatePreviewOperation({ ...edited, simulator_sequence: 6,
    simulator_snapshot: { ...original.simulator_snapshot, revision: 10, request_id: 6, lvgl_release: "9.5.0" } });
  ctrl.updatePreviewOperation({ ...edited, simulator_stage: "failed", native_sdk_missing: true });
  assert.match(version.textContent, /验证稿 r10.*9\.5\.0/);
  assert.equal(ctrl.getSimulatorStage(), "building");
  assert.equal(retry.hidden, true);
  ctrl.updatePreviewOperation({ simulator_sequence: 7, document_open_revision: 11, simulator_stage: "idle", simulator_snapshot: null });
  ctrl.updatePreviewOperation({ ...edited, simulator_stage: "running" });
  assert.equal(ctrl.getSimulatorStage(), "idle");
  assert.equal(version.hidden, true);
  assert.equal(retry.hidden, true);
  assert.equal(elements["preview-operation-status"].hidden, true);
});

test("a failed edit or project switch during retry leaves the current simulator untouched", async () => {
  for (const switchProject of [true, false]) {
    const flush = deferred();
    const ctrl = require(path.join(web, "preview_mode_commands.js")).createPreviewModeController({
      $: () => null, flushPendingEdits: () => flush.promise,
      commandAsync: async () => assert.fail("no stop or start is expected"),
    });
    ctrl.updatePreviewOperation({ simulator_sequence: 2, simulator_stage: "running", document_open_revision: 7,
      simulator_snapshot: { revision: 7, document_open_revision: 7, stale: true } });
    const retry = ctrl.performNativePreviewAction(true);
    if (switchProject) ctrl.updatePreviewOperation({ simulator_sequence: 3, simulator_stage: "idle", document_open_revision: 10 });
    flush.resolve(switchProject ? { ok: true, payload: {} } : { ok: false, error: "invalid property" });
    assert.equal((await retry).ok, false);
    assert.equal(ctrl.getSimulatorStage(), switchProject ? "idle" : "running");
  }
});

function pendingEdit() {
  const completion = deferred();
  let pending = true;
  let inflight = [];
  let commits = 0;
  const errors = [];
  return {
    completion, errors,
    get commits() { return commits; },
    adapter: {
      needsFlush: () => pending || inflight.length,
      hasPending: () => pending,
      getInflight: () => inflight.slice(),
      commit: () => {
        if (!pending || inflight.length) return;
        commits += 1;
        pending = false;
        const tracked = completion.promise.finally(() => { inflight = []; });
        inflight.push(tracked);
      },
      onFailure: (result) => errors.push(result),
      getPayload: () => ({ dsl_user_edited: false, dsl_base_revision: 7 }),
    },
  };
}

test("commands and canvas intents use the same leave-edit policy", async (t) => {
  for (const action of ["set_page", "select", "undo", "redo", "exit_scope", "enter_component"]) {
    for (const channel of ["command", "intent"]) {
      await t.test(`${channel}: ${action}`, async () => {
        const edit = pendingEdit();
        const h = harness(edit.adapter);
        const dispatched = channel === "command"
          ? h.client.command(action, { ids: ["next"] })
          : h.bridge.intent({ type: action, ids: ["next"] });
        assert.equal(h.sent.length, 0, "must retain the old edit target until commit completes");
        edit.completion.resolve({ ok: true });
        assert.equal((await dispatched).ok, true);
        assert.equal(h.sent.length, 1);
        assert.equal(h.sent[0].type, channel);
        assert.equal(channel === "command" ? h.sent[0].name : h.sent[0].intent.type, action);
      });
    }
  }
});

test("clean selection and property commits transmit immediately", async () => {
  let checks = 0;
  const h = harness({ needsFlush: () => { checks += 1; return false; } });
  const selected = h.client.command("select", { ids: ["button"] });
  assert.equal(h.sent.length, 1);
  const patched = h.client.command("apply_properties", { patch: { text: "new" } });
  assert.equal(h.sent.length, 2);
  assert.equal(checks, 1, "property traffic must not query leave-edit state");
  await Promise.all([selected, patched]);
});

test("simultaneous command and intent share a flush and preserve dispatch order", async () => {
  const edit = pendingEdit();
  const h = harness(edit.adapter);
  const first = h.client.command("select", { ids: ["button"] });
  const second = h.bridge.intent({ type: "enter_component", id: "button" });
  assert.equal(edit.commits, 1);
  edit.completion.resolve({ ok: true });
  await Promise.all([first, second]);
  assert.deepEqual(h.sent.map((message) => message.type), ["command", "intent"]);
  assert.equal(h.sent[1].intent.interaction_id, "web-2");
});

test("preview actions wait for the property request already started by blur", async (t) => {
  for (const [action, payload] of [["set_run_mode", { run: true }], ["set_run_mode", { run: false }], ["start_simulator", {}]]) {
    await t.test(`${action}: ${JSON.stringify(payload)}`, async () => {
      const edit = pendingEdit();
      const h = harness(edit.adapter);
      edit.adapter.commit();
      assert.equal(edit.adapter.hasPending(), false, "blur already submitted the edit");
      const requested = h.client.commandAsync(action, payload);
      assert.equal(h.sent.length, 0, "preview must wait even after the pending patch was consumed");
      edit.completion.resolve({ ok: true });
      await new Promise((resolve) => setImmediate(resolve));
      assert.equal(h.sent.length, 1);
      assert.equal(h.sent[0].name, action);
      assert.equal(h.sent[0].payload.run, payload.run);
      assert.equal(edit.commits, 1);
      h.bridge.handleInbound({ type: "command_result", result: { request_id: h.sent[0].payload.request_id, ok: true } });
      assert.equal((await requested).ok, true);
      assert.equal(h.timers.size, 0);
    });
  }
});

test("simultaneous previews share one flush while property traffic remains independent", async () => {
  const edit = pendingEdit();
  const h = harness(edit.adapter);
  const interaction = h.client.command("set_run_mode", { run: true });
  const native = h.client.command("start_simulator", {});
  assert.equal(edit.commits, 1);
  await h.client.command("apply_properties", { patch: { text: "pending update" } });
  assert.deepEqual(h.sent.map((message) => message.name), ["apply_properties"]);
  edit.completion.resolve({ ok: true });
  await Promise.all([interaction, native]);
  assert.deepEqual(h.sent.map((message) => message.name), ["apply_properties", "set_run_mode", "start_simulator"]);
});

test("mode requests stay available and the latest choice wins before and during dispatch", async () => {
  const edit = pendingEdit();
  const h = harness(edit.adapter);
  const { registry, feedback } = h.editorModeCommands();
  const turn = () => new Promise((resolve) => setImmediate(resolve));
  const modeRequests = () => h.sent.filter((message) => message.name === "set_run_mode");
  const complete = (index, run) => {
    const request = modeRequests()[index];
    assert.equal(request.payload.run, run);
    h.bridge.handleInbound({ type: "options", options: { run_mode: run } });
    h.bridge.handleInbound({ type: "command_result", result: { request_id: request.payload.request_id, ok: true } });
  };

  const first = registry.execute("run");
  await turn();
  assert.equal(registry.get("run").busy, true);
  assert.equal(registry.get("run").enabled, true);
  const whileFlushing = [registry.execute("design"), registry.execute("run")];
  assert.equal(modeRequests().length, 0);
  edit.completion.resolve({ ok: true });
  await turn();
  assert.equal(edit.commits, 1);
  assert.deepEqual(modeRequests().map((message) => message.payload.run), [true]);

  const leave = registry.execute("design");
  await turn();
  assert.equal(modeRequests().length, 1, "mode requests must not overtake an in-flight command");
  complete(0, true);
  await turn();
  assert.deepEqual(modeRequests().map((message) => message.payload.run), [true, false]);
  assert.equal(feedback.dataset.state, "pending", "an obsolete response must not show success");

  const reenter = registry.execute("run");
  await turn();
  complete(1, false);
  await turn();
  complete(2, true);
  assert.ok((await Promise.all([first, ...whileFlushing, leave, reenter])).every((result) => result.ok));
  assert.deepEqual(modeRequests().map((message) => message.payload.run), [true, false, true]);
  assert.equal(h.bridge.options.run_mode, true);
  assert.equal(registry.get("run").busy, false);
  assert.equal(feedback.dataset.state, "success");
});

test("compact preview edits preserve the base and recover when a revision was missed", () => {
  const { bridge, sent } = harness();
  const options = { page: "main", asset_context_token: "project" };
  const base = { initial_page: "main", generation: 2, resource_scope: "project", ops: [{ op: "reset", generation: 2 }] };
  bridge.handleInbound({ type: "load", revision: 5, options, snapshot: {} });
  bridge.handleInbound({ type: "preview_program", document_revision: 5, page: "main", program: base });
  const advance = revision => bridge.handleInbound({ type: "patch", revision, base_revision: revision - 1, operations: [] });
  const programEdit = { type: "preview_program", document_revision: 6, page: "main", resource_scope: "project",
    preview_generation: 3, preview_delta: { base_generation: 2 }, op_edits: [[0, { op: "reset", generation: 3 }]] };
  let program;
  bridge.onPreviewProgram = message => { program = message.program; };
  advance(6);
  bridge.handleInbound(programEdit);
  assert.equal(program.generation, 3);
  assert.equal(program.ops[0].generation, 3);
  assert.equal(base.ops[0].generation, 2);
  advance(7);
  advance(8);
  bridge.handleInbound({ ...programEdit, document_revision: 8, preview_delta: { base_generation: 4 } });
  assert.equal(sent.at(-1).type, "request_full_sync");
  assert.equal(sent.at(-1).preview_only, true);
  assert.equal(sent.at(-1).document_revision, 8);
  assert.equal(sent.at(-1).preview_generation, 3);
  assert.equal(sent.at(-1).resource_scope, "project");
  assert.equal(program.generation, 3);
  bridge.handleInbound({ ...programEdit, document_revision: 8, preview_base_revision: 6,
    preview_generation: 5, preview_delta: { base_generation: 3 }, op_edits: [[0, { op: "reset", generation: 5 }]] });
  assert.equal(program.generation, 5);
  assert.equal(program.ops[0].generation, 5);
  assert.equal(base.ops[0].generation, 2);
  advance(10);  // document revision 9 is missing, so this requires a full sync
  assert.equal(sent.at(-1).type, "request_full_sync");
  assert.equal(sent.at(-1).preview_only, undefined);
});

test("compact edits cannot reuse a previous SDK's base, even with the same resource scope and generation", () => {
  const { bridge, sent } = harness();
  const options = { page: "main", asset_context_token: "project", lvgl_release: "9.5.0" };
  const base = { initial_page: "main", generation: 2, resource_scope: "project", lvgl_release: "9.5.0", ops: [] };
  bridge.handleInbound({ type: "load", revision: 5, options, snapshot: {} });
  bridge.handleInbound({ type: "preview_program", document_revision: 5, page: "main", program: base });
  bridge.handleInbound({ type: "patch", revision: 6, base_revision: 5, options: { lvgl_release: "8.4.0" }, operations: [] });
  const edit = { type: "preview_program", document_revision: 6, page: "main", resource_scope: "project",
    preview_generation: 3, preview_delta: { base_generation: 2 }, op_edits: [[0, { op: "reset", generation: 3 }]] };
  bridge.onPreviewProgram = () => assert.fail("a cross-SDK program reached the canvas");
  bridge.handleInbound({ ...edit, lvgl_release: "9.5.0" });
  assert.equal(sent.at(-1).type, "ack");
  bridge.handleInbound({ ...edit, lvgl_release: "8.4.0" });
  assert.equal(sent.at(-1).type, "request_full_sync");
});

test("HTTP fallback delivers preview inputs and mode commands in order without retrying failed writes", async () => {
  const turn = () => new Promise((resolve) => setImmediate(resolve));
  const requests = [];
  const sandbox = {
    Blob, URLSearchParams, location: { hash: "#bridge_token=test" },
    fetch(url, options) {
      assert.equal(url, "/api/push");
      const completion = deferred();
      requests.push({ message: JSON.parse(options.body), completion });
      return completion.promise.then((error) => { if (error) throw error; return { ok: true }; });
    },
  };
  sandbox.window = sandbox;
  vm.runInNewContext(fs.readFileSync(path.join(web, "bridge.js"), "utf8"), sandbox);
  const bridge = sandbox.CanvasBridgeClient;
  bridge.intent({ type: "event", source: "wasm", events: [{ event: "pressed" }] });
  bridge.intent({ type: "event", source: "wasm", events: [{ event: "value_changed", value: 1 }] });
  bridge.push({ type: "command", name: "set_run_mode", payload: { run: false } });
  await turn();
  assert.deepEqual(requests.map(({ message }) => message.sequence), [1]);
  requests[0].completion.resolve(new Error("connection lost"));
  await turn();
  assert.deepEqual(requests.map(({ message }) => message.sequence), [1, 2]);
  requests[1].completion.resolve();
  await turn();
  assert.deepEqual(requests.map(({ message }) => message.sequence), [1, 2, 3]);
  requests[2].completion.resolve();
});

test("invalid or composing input rejects asynchronous navigation without waiting for timeout", async () => {
  for (const reason of ["invalid property", "IME composition active"]) {
    for (const action of ["select", "set_run_mode", "start_simulator"]) {
      const h = harness({
        needsFlush: () => true,
        validate: () => ({ ok: false, error: reason, property_error: true }),
        commit: () => assert.fail("invalid input must not be submitted"),
      });
      const result = await h.client.commandAsync(action, { ids: ["next"], run: true });
      assert.equal(result.ok, false);
      assert.equal(result.blocked, true);
      assert.equal(result.error, reason);
      assert.equal(result.request_id, "req-1-100");
      assert.equal(h.timers.size, 0);
      assert.equal(h.sent.length, 0);
      assert.equal((await h.bridge.intent({ type: "exit_scope" })).blocked, true);
    }
  }
});

test("a failed property commit blocks every waiting departure", async () => {
  const edit = pendingEdit();
  const h = harness(edit.adapter);
  const requested = h.client.commandAsync("undo", {});
  const intended = h.bridge.intent({ type: "select", ids: ["next"] });
  const interaction = h.client.commandAsync("set_run_mode", { run: true });
  const native = h.client.commandAsync("start_simulator", {});
  edit.completion.resolve({ ok: false, error: "server rejected property" });
  const results = await Promise.all([requested, intended, interaction, native]);
  assert.equal(results.every((result) => result.blocked && !result.ok), true);
  assert.equal(edit.errors.length, 1);
  assert.equal(h.sent.length, 0);
  assert.equal(h.timers.size, 0);
});

test("input becoming invalid during a property request prevents a preview transition", async () => {
  const edit = pendingEdit();
  let invalid = false;
  edit.adapter.validate = () => invalid ? { ok: false, error: "unfinished width", property_error: true } : null;
  const h = harness(edit.adapter);
  const requested = h.client.commandAsync("set_run_mode", { run: true });
  invalid = true;
  edit.completion.resolve({ ok: true });
  const result = await requested;
  assert.equal(result.blocked, true);
  assert.equal(result.error, "unfinished width");
  assert.equal(h.sent.length, 0);
  assert.equal(h.timers.size, 0);
});

test("flush permits property requests and drains edits queued during an in-flight commit", async () => {
  let h;
  let pending = { text: "first" };
  let inflight = [];
  h = harness({
    needsFlush: () => pending || inflight.length,
    hasPending: () => !!pending,
    getInflight: () => inflight.slice(),
    commit: () => {
      if (!pending || inflight.length) return;
      const patch = pending;
      pending = null;
      const tracked = h.client.commandAsync("apply_properties", { patch }).finally(() => { inflight = []; });
      inflight.push(tracked);
    },
  });
  const departure = h.client.command("set_page", { page: "other" });
  assert.equal(h.sent[0].name, "apply_properties");
  pending = { text: "second" };
  const firstRequest = h.sent[0].payload.request_id;
  h.bridge.handleInbound({ type: "command_result", result: { request_id: firstRequest, ok: true } });
  // Yield a turn so the next property transaction is dispatched.
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(h.sent.length, 2);
  assert.equal(h.sent[1].payload.patch.text, "second");
  h.bridge.handleInbound({ type: "command_result", result: { request_id: h.sent[1].payload.request_id, ok: true } });
  await departure;
  assert.deepEqual(h.sent.map((message) => message.name), ["apply_properties", "apply_properties", "set_page"]);
  assert.equal(h.timers.size, 0);
});

test("command results correlate out of order and ignore duplicates and unknown replies", async () => {
  const h = harness();
  const sourcePayload = { text: "read-only caller object" };
  const first = h.client.commandAsync("request_code", sourcePayload);
  const second = h.client.commandAsync("validate", {});
  const [firstId, secondId] = h.sent.map((message) => message.payload.request_id);
  assert.equal(sourcePayload.request_id, undefined);
  assert.notEqual(firstId, secondId);
  h.bridge.handleInbound({ type: "command_result", result: { request_id: secondId, ok: true, value: 2 } });
  assert.equal((await second).value, 2);
  assert.equal(h.client.resolveCommandResult({ request_id: "unknown", ok: true }), false);
  assert.equal(h.client.resolveCommandResult({ request_id: secondId, ok: true }), false);
  // Legacy ui_state.command_result uses this same public resolution entry point.
  h.client.resolveCommandResult({ request_id: firstId, ok: true, value: 1 });
  assert.equal((await first).value, 1);
  assert.equal(h.timers.size, 0);
});

test("a timed-out gated request cannot send a delayed navigation or preview after the edit finishes", async () => {
  for (const action of ["set_page", "set_run_mode", "start_simulator"]) {
    const edit = pendingEdit();
    const h = harness(edit.adapter);
    const request = h.client.commandAsync(action, { page: "late", run: true });
    const timeout = [...h.timers.values()][0];
    timeout();
    const result = await request;
    assert.equal(result.timeout, true);
    edit.completion.resolve({ ok: true });
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(h.sent.length, 0);
    assert.equal(h.timers.size, 0);
    assert.equal(h.client.resolveCommandResult({ request_id: result.request_id, ok: true }), false);
  }
});

test("adapter and transport errors resolve requests without leaking waiters", async () => {
  const brokenEdit = harness({ needsFlush: () => true, validate: () => { throw new Error("validation failed"); } });
  const failure = await brokenEdit.client.commandAsync("undo", {});
  assert.equal(failure.ok, false);
  assert.equal(failure.error, "validation failed");
  assert.equal(brokenEdit.timers.size, 0);

  const brokenTransport = harness();
  brokenTransport.webview.postMessage = () => { throw new Error("disconnected"); };
  const result = await brokenTransport.client.commandAsync("validate", {});
  assert.equal(result.ok, false);
  assert.equal(result.error, "disconnected");
  assert.equal(brokenTransport.timers.size, 0);
});

test("explicit flush returns the latest DSL payload and detects a blocked commit", async () => {
  let dsl = "edited DSL";
  const h = harness({ getPayload: () => ({ dsl_text: dsl, dsl_user_edited: true, dsl_base_revision: 7 }) });
  assert.equal((await h.session.flushPendingEdits()).payload.dsl_text, "edited DSL");
  dsl = "newer DSL";
  assert.equal((await h.session.flushPendingEdits()).payload.dsl_text, "newer DSL");

  const blocked = harness({ hasPending: () => true, commit: () => {} });
  assert.equal((await blocked.session.flushPendingEdits()).property_error, true);
});

test("bridge intent remains usable without the editor and keeps caller data immutable", () => {
  const h = harness();
  h.bridge.intentDispatcher = null;
  const intent = { type: "move", id: "widget", x: 12 };
  h.bridge.intent(intent);
  assert.equal(h.sent[0].intent.interaction_id, "web-1");
  assert.equal(intent.interaction_id, undefined);
  assert.equal(h.sent[0].document_revision, 0);
});

test("the page loads transaction modules before editor composition", () => {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const scripts = Array.from(html.matchAll(/<script src="([^"]+)"/g), (match) => match[1]);
  for (const module of ["bridge.js", "edit_session.js", "command_client.js"]) {
    assert.ok(scripts.indexOf(module) >= 0);
    assert.ok(scripts.indexOf(module) < scripts.indexOf("editor.js"));
  }
});


test("extracted editor modules load before editor.js and no JS test slices editor.js source", () => {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const scripts = Array.from(html.matchAll(/<script\s+src="([^"]+)"/g), (m) => m[1]);
  const editorIndex = scripts.indexOf("editor.js");
  assert.ok(editorIndex > 0, "editor.js must be loaded in index.html");
  for (const mod of [
    "stage_pan.js",
    "command_dispatch.js",
    "file_dialogs.js",
    "issues_panel.js",
    "export_dialog.js",
    "value_sources.js",
    "preview_mode_commands.js",
    "widget_palette.js",
    "project_wizard.js",
    "widget_tree_ops.js",
    "widget_tree_view.js",
    "symbol_picker.js",
    "theme_editor.js",
    "state_preview_timeline.js",
  ]) {
    const idx = scripts.indexOf(mod);
    assert.ok(idx >= 0 && idx < editorIndex, `${mod} must load before editor.js`);
  }
  const testDir = __dirname;
  for (const name of fs.readdirSync(testDir)) {
    if (!name.endsWith(".test.cjs")) continue;
    const text = fs.readFileSync(path.join(testDir, name), "utf8");
    assert.equal(
      /readFileSync\([^)]*editor\.js/.test(text),
      false,
      `${name} must import extracted modules instead of slicing editor.js source`,
    );
    // Cutting a function out of a shipped script by its name tests a copy that
    // silently breaks when the function moves; load the module instead.
    assert.equal(
      /indexOf\(\s*["'`]\s*(async\s+)?function\s/.test(text),
      false,
      `${name} must not slice functions out of shipped scripts`,
    );
  }
  assert.ok(scripts.indexOf("run_input.js") >= 0 && scripts.indexOf("run_input.js") < scripts.indexOf("app.js"),
    "run_input.js must load before app.js");
});
