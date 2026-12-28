"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../canvas_web/bridge.js"), "utf8");
const turn = () => new Promise(resolve => setImmediate(resolve));
const options = { page: "main", lvgl_release: "9.5.0", asset_context_token: "project" };
const load = { type: "load", revision: 7, options, snapshot: {}, scene: { page: "main", runtime_revision: 1 } };
const patch = { type: "patch", base_revision: 7, revision: 8, operations: [] };

function ticket(sequence, changes = {}) {
  return { type: "preview_program", sequence, ticket: "frame-" + sequence, bytes: 75000,
    document_revision: 7, runtime_revision: 1, page: "main", lvgl_release: "9.5.0",
    resource_scope: "project", ...changes };
}

function inline(ref) {
  const { sequence, document_revision, runtime_revision, page, lvgl_release, resource_scope } = ref;
  return { type: "preview_program", sequence, document_revision, runtime_revision, page, lvgl_release,
    program: { generation: sequence, initial_page: page, lvgl_release, resource_scope,
      ops: [{ op: "reset", generation: sequence }] } };
}

function harness(disable) {
  const sent = [], requests = [], frames = [], timers = new Map();
  let receive;
  const sandbox = {
    Blob, AbortController,
    chrome: { webview: {
      addEventListener(event, listener) { assert.equal(event, "message"); receive = listener; },
      postMessage(message) { sent.push(message); },
    } },
    setTimeout(callback, delay) { timers.set(callback, delay); return callback; },
    clearTimeout(callback) { timers.delete(callback); },
    fetch(url, init) {
      return new Promise((resolve, reject) => {
        // Resolve superseded requests explicitly to exercise the guard even
        // when the response has passed the point at which abort can stop it.
        requests.push({ url, init, reject,
          respond: (frame, status = 200) => resolve({ ok: status === 200, status, json: async () => frame }),
        });
      });
    },
  };
  if (disable) delete sandbox[disable];
  sandbox.window = sandbox;
  vm.runInNewContext(source, sandbox, { filename: "bridge.js" });
  const bridge = sandbox.CanvasBridgeClient;
  bridge.onPreviewProgram = frame => frames.push(frame);
  bridge.pullLoop();
  bridge.ready();
  const deliver = (...messages) => receive({ data: { messages } });
  const deliverText = (...messages) => receive({ data: JSON.stringify({ messages }) });
  deliver(load);
  return { deliver, deliverText, bridge, sent, requests, frames, timers,
    syncs: () => sent.filter(message => message.type === "request_full_sync") };
}

test("superseded transfers waiting for a canvas click never start, current tickets still arrive", async () => {
  for (const supersede of [false, true]) {
    const h = harness();
    let release;
    h.bridge.beforePreviewFetch = () => new Promise(resolve => { release = resolve; });
    const ref = ticket(1);
    h.deliver(ref);
    assert.equal(h.requests.length, 0);
    if (supersede) h.deliver(patch);
    release();
    await turn();
    assert.equal(h.requests.length, supersede ? 0 : 1);
    if (!supersede) {
      h.requests[0].respond(inline(ref));
      await turn();
    }
    assert.equal(h.frames.length, supersede ? 0 : 1);
    assert.equal(h.timers.size, 0);
    assert.equal(h.syncs().length, 0);
  }
});

test("a click during transfer can still hold decoding until the page is superseded", async () => {
  const h = harness();
  const ref = ticket(1);
  h.deliver(ref);
  let release;
  h.bridge.beforePreviewDecode = () => new Promise(resolve => { release = resolve; });
  h.requests[0].respond(inline(ref));
  await turn();
  assert.equal(h.frames.length, 0);
  h.deliver(patch);
  release();
  await turn();
  assert.equal(h.frames.length, 0);
  assert.equal(h.timers.size, 0);
  assert.equal(h.syncs().length, 0);
});

test("selection keeps the context at pointer down while an edit is flushing", () => {
  const { bridge, deliver, sent } = harness();
  deliver({ type: "options", options: { run_epoch: 4 } });
  let pending;
  bridge.intentDispatcher = intent => { pending = intent; };
  bridge.intent({ type: "select", ids: ["save"] });
  deliver({ type: "options", options: { page: "other", run_epoch: 5 } });
  bridge.sendIntent(pending);
  assert.deepEqual({ ...sent.at(-1).intent.selection_context },
    { page: "main", run_epoch: 4, asset_context_token: "project", edit_scope: null });
  assert.equal(bridge.selectionContext().page, "other");
});

test("native string envelopes preserve Unicode content and ordering with normal envelopes", () => {
  const h = harness();
  const text = "测试中文😀".repeat(15000);
  h.deliverText({ ...load, snapshot: { text } }, patch);
  h.deliver({ type: "options", options: { selected_ids: ["a"] } });
  assert.equal(h.bridge.revision, 8);
  assert.equal(h.bridge.snapshot.text, text);
  assert.equal(h.bridge.options.selected_ids[0], "a");
  assert.equal(h.syncs().length, 0);
});

test("ready negotiates fetch only with cancellation support and always accepts inline programs", () => {
  for (const disable of [null, "fetch", "AbortController"]) {
    const h = harness(disable);
    const ready = h.sent[0];
    assert.equal(ready.type, "ready");
    assert.equal(ready.preview_fetch, !disable);
    assert.equal(ready.preview_op_edits, true);
    assert.equal(ready.omit_property_capabilities, true);
    h.deliver(inline(ticket(1)));
    assert.equal(h.frames.length, 1);
    assert.equal(h.requests.length, 0);
  }
});

test("a pending preview leaves selection and acknowledgements responsive and supplies the next delta base", async () => {
  const h = harness();
  const ref = ticket(10);
  const events = [];
  h.bridge.onOptions = opts => events.push(opts.selected_ids[0]);
  h.bridge.onUiState = state => events.push(state.selected_widget.id);
  h.bridge.onCommandResult = result => events.push(result.request_id);
  h.deliver(ref, { type: "options", options: { selected_ids: ["save"] } },
    { type: "ui_state", revision: 7, selected_widget: { id: "save" } },
    { type: "command_result", result: { command: "select", request_id: "select-1", ok: true } });
  assert.deepEqual(events, ["save", "save", "select-1"]);
  assert.equal(h.frames.length, 0);
  const request = h.requests[0];
  assert.equal(request.url, "/api/preview");
  assert.deepEqual({ ...request.init.headers }, { "X-Preview-Ticket": ref.ticket });
  assert.equal(request.init.cache, "no-store");
  assert.equal(request.init.redirect, "error");
  assert.equal(request.init.signal.aborted, false);
  const bytes = h.bridge.getTelemetry().inbound_bytes;
  request.respond(inline(ref));
  await turn();
  assert.equal(h.bridge.getTelemetry().inbound_bytes - bytes, ref.bytes);
  assert.equal(h.frames.length, 1);
  assert.equal(h.timers.size, 0);
  h.deliver(patch, { type: "preview_program", document_revision: 8, page: "main", resource_scope: "project",
    preview_generation: 11, preview_delta: { base_generation: 10 }, op_edits: [[0, { op: "reset", generation: 11 }]] });
  assert.equal(h.frames[1].program.ops[0].generation, 11);
  assert.equal(h.frames[0].program.ops[0].generation, 10);
  assert.equal(h.syncs().length, 0);
});

test("a newer ticket or inline frame supersedes older JSON still decoding", async () => {
  for (const direct of [false, true]) {
    const h = harness();
    let finish;
    const body = new Promise(resolve => { finish = resolve; });
    h.deliver(ticket(10));
    h.requests[0].respond(body);
    await turn();
    h.deliver(direct ? inline(ticket(11)) : ticket(11));
    assert.equal(h.requests[0].init.signal.aborted, true);
    if (!direct) h.requests[1].respond(inline(ticket(11)));
    await turn();
    finish(inline(ticket(10)));
    await turn();
    assert.deepEqual(h.frames.map(frame => frame.sequence), [11]);
    assert.equal(h.bridge.previewBase.program.generation, 11);
    assert.equal(h.syncs().length, 0);
    assert.equal(h.timers.size, 0);
  }
});

test("a late frame cannot replace a new document, page, SDK, revision or asset scope", async () => {
  const transitions = [
    load, patch,
    { type: "scene", revision: 7, options: { page: "other" }, scene: { page: "other", runtime_revision: 2 } },
    { type: "options", options: { page: "other" } },
    { type: "options", options: { run_epoch: 2 } },
    { type: "options", options: { lvgl_release: "8.4.0" } },
    { type: "options", options: { asset_context_token: "next" } },
  ];
  for (const transition of transitions) {
    for (const expired of [false, true]) {
      const h = harness();
      h.deliver(ticket(10), transition);
      h.requests[0].respond(inline(ticket(10)), expired ? 404 : 200);
      await turn();
      assert.deepEqual(h.frames, [], JSON.stringify(transition));
      assert.equal(h.bridge.previewBase, null);
      assert.equal(h.syncs().length, 0, "obsolete failures must not disable fetch for " + JSON.stringify(transition));
      assert.equal(h.timers.size, 0);
    }
  }
});

test("the new 8.4 frame survives a late 9.5 failure with the same page and document revision", async () => {
  const h = harness();
  const current = ticket(11, { lvgl_release: "8.4.0" });
  h.deliver(ticket(10), { type: "options", options: { lvgl_release: "8.4.0" } }, current);
  assert.equal(h.requests.length, 2);
  h.requests[0].reject(new Error("stale fetch"));
  await turn();
  assert.equal(h.syncs().length, 0);
  assert.equal(h.requests[1].init.signal.aborted, false);
  h.requests[1].respond(inline(current));
  await turn();
  assert.deepEqual(h.frames.map(frame => frame.sequence), [11]);
  assert.equal(h.bridge.previewBase.release, "8.4.0");
  assert.equal(h.timers.size, 0);
});

test("stale tickets, scenes and inline programs cannot cancel a current fetch", async () => {
  const h = harness();
  const current = ticket(10);
  h.deliver(current);
  for (const mismatch of [{ document_revision: 6 }, { page: "other" }, { lvgl_release: "8.4.0" },
      { resource_scope: "old" }, { runtime_revision: 0 }, { sequence: 9 }]) {
    // A late computation may be queued after the current program. Exercise
    // each metadata guard independently of the transport sequence check.
    const old = ticket(11, mismatch);
    h.deliver(old, inline(old));
    assert.equal(h.requests[0].init.signal.aborted, false, JSON.stringify(mismatch));
  }
  h.deliver({ type: "scene", revision: 6, scene: { page: "old", runtime_revision: 2 } },
    { type: "scene", revision: 7, scene: { page: "main", runtime_revision: 0 } });
  assert.equal(h.requests[0].init.signal.aborted, false);
  assert.equal(h.requests.length, 1);
  h.requests[0].respond(inline(current));
  await turn();
  assert.deepEqual(h.frames.map(frame => frame.sequence), [10]);
  assert.equal(h.syncs().length, 0);
});

test("expired, invalid, disconnected or timed-out fetch requests a single inline resync", async () => {
  const ref = ticket(10);
  for (const failure of ["expired", "wrong sequence", "nested ticket", "missing program", "network", "timeout"]) {
    const h = harness();
    h.deliver(ref);
    const request = h.requests[0];
    if (failure === "expired") request.respond(null, 404);
    if (failure === "wrong sequence") request.respond(inline(ticket(11)));
    if (failure === "nested ticket") request.respond({ ...inline(ref), ticket: "again" });
    if (failure === "missing program") request.respond({ ...inline(ref), program: null });
    if (failure === "network") request.reject(new Error("connection closed"));
    if (failure === "timeout") {
      request.init.signal.addEventListener("abort", () => request.reject(new Error("aborted")));
      assert.deepEqual([...h.timers.values()], [3000]);
      [...h.timers.keys()][0]();
      assert.equal(request.init.signal.aborted, true);
    }
    await turn();
    assert.equal(h.syncs().length, 1, failure);
    assert.equal(h.syncs()[0].inline_preview, true);
    assert.equal(h.frames.length, 0);
    assert.equal(h.requests.length, 1);
    assert.equal(h.timers.size, 0);
    h.deliver(load, inline(ticket(12)));
    assert.equal(h.frames[0].sequence, 12);
    assert.equal(h.requests.length, 1);
  }
});
