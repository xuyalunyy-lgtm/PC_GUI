"use strict";

// The window-close flow and the issue rows, through their extracted modules.
const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const web = path.resolve(__dirname, "../../canvas_web");
const { createFileDialogs } = require(path.join(web, "file_dialogs.js"));
const { createIssuesPanel } = require(path.join(web, "issues_panel.js"));

class Element {
  constructor(tag = "div") {
    this.tagName = tag; this.children = []; this.dataset = {}; this.listeners = {};
    this.hidden = true; this.textContent = ""; this.writes = 0;
  }
  set innerHTML(_value) { this.children = []; this.writes += 1; }
  get innerHTML() { return ""; }
  appendChild(child) { this.children.push(child); this.writes += 1; }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  click() { this.listeners.click(); }
  setAttribute() {}
}

function closeHarness({ documentPath = "", results = {} } = {}) {
  const elements = new Map();
  const $ = (id) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const commands = [];
  const posted = [];
  const state = { document_path: documentPath };
  const dialogs = createFileDialogs({
    $,
    document: { createElement: (tag) => new Element(tag) },
    getDesktopFileIo: () => true,
    getLastUiState: () => state,
    flushPendingEdits: async () => ({ ok: true, payload: { dsl_user_edited: false } }),
    commandAsync: async (name, payload) => {
      commands.push({ name, payload });
      if (name === "save" && results.save && results.save.ok) state.document_path = "C:/work/untitled.json";
      return results[name] || { ok: true };
    },
    postHostMessage: (message) => posted.push(message),
  });
  // Answer the 退出前有未保存修改 prompt once it is shown.
  const choose = async (label) => {
    for (let i = 0; i < 20 && $("confirm-modal").hidden; i += 1) await new Promise(setImmediate);
    assert.equal($("confirm-modal-title").textContent, "退出前有未保存修改");
    const button = $("confirm-modal-actions").children.find((el) => el.textContent === label);
    button.click();
  };
  return { dialogs, commands, posted, choose, $ };
}

const dirty = { ok: true, allow: false, needs_confirm: "dirty", close_request_id: "7" };

test("保存并退出 on an untitled project saves through the host's Save dialog before confirm_close", async () => {
  const h = closeHarness({ results: {
    request_close: dirty,
    save: { ok: true, path: "C:/work/untitled.json", dirty: false },
    confirm_close: { ok: true, allow: true, close_request_id: "7" },
  } });
  const closing = h.dialogs.handleCloseRequest("7");
  await h.choose("保存并退出");
  await closing;
  assert.deepEqual(h.commands.map((c) => c.name), ["request_close", "save", "confirm_close"]);
  // The host shows its SaveFileDialog for a save that asks for one.
  assert.equal(h.commands[1].payload.need_file_dialog, true);
  assert.equal(h.commands[2].payload.action, "save");
  assert.equal(h.commands[2].payload.close_request_id, "7");
  assert.deepEqual(h.posted, []);
});

test("cancelling the Save dialog during 保存并退出 keeps the window open", async () => {
  const h = closeHarness({ results: { request_close: dirty, save: { ok: false, cancelled: true } } });
  const closing = h.dialogs.handleCloseRequest("7");
  await h.choose("保存并退出");
  await closing;
  assert.deepEqual(h.commands.map((c) => c.name), ["request_close", "save"]);
  assert.deepEqual(h.posted, [{ type: "host_control", name: "close_cancelled", request_id: "7" }]);
});

test("a saved project and 放弃并退出 go straight to confirm_close", async () => {
  for (const [label, action] of [["保存并退出", "save"], ["放弃并退出", "discard"]]) {
    const h = closeHarness({ documentPath: "C:/work/demo.json", results: {
      request_close: dirty, confirm_close: { ok: true, allow: true, close_request_id: "7" },
    } });
    const closing = h.dialogs.handleCloseRequest("7");
    await h.choose(label);
    await closing;
    assert.deepEqual(h.commands.map((c) => c.name), ["request_close", "confirm_close"], label);
    assert.equal(h.commands[1].payload.action, action);
    assert.deepEqual(h.posted, []);
  }
  const h = closeHarness({ results: { request_close: dirty } });
  const closing = h.dialogs.handleCloseRequest("7");
  await h.choose("放弃并退出");
  await closing;
  assert.deepEqual(h.commands.map((c) => c.name), ["request_close", "confirm_close"]);
});

function issuesHarness() {
  const elements = new Map();
  const $ = (id) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const panel = createIssuesPanel({
    $,
    document: { createElement: (tag) => new Element(tag), querySelectorAll: () => [] },
  });
  const rows = () => $("issues").children.map((li) => li.children[0].textContent);
  return { panel, rows, drawer: $("bottom-drawer"), host: $("issues") };
}

test("issue rows skip an unchanged list but catch up on a list that arrived while the drawer was closed", () => {
  const h = issuesHarness();
  const first = [{ level: "warning", message: "A" }];
  h.drawer.hidden = false;
  h.panel.refreshIssues(first);
  assert.deepEqual(h.rows(), ["warning: A"]);
  const writes = h.host.writes;
  h.panel.refreshIssues(first);
  assert.equal(h.host.writes, writes, "a new revision with the same list does not rebuild the rows");

  // Closed drawer: an edit adds a warning, only the badges can update.
  h.drawer.hidden = true;
  const second = [...first, { level: "warning", message: "B" }];
  h.panel.refreshIssues(second);
  assert.deepEqual(h.rows(), ["warning: A"]);
  // The drawer is opened on another panel, then the next edit keeps the same list.
  h.drawer.hidden = false;
  h.panel.refreshIssues(second);
  assert.deepEqual(h.rows(), ["warning: A", "warning: B"]);

  // A render that could not draw (e.g. a filter change while hidden) is never taken as current.
  h.drawer.hidden = true;
  h.panel.renderIssues(second);
  h.drawer.hidden = false;
  const before = h.host.writes;
  h.panel.refreshIssues(second);
  assert.ok(h.host.writes > before);

  // Compile findings are extra rows and always rebuild.
  const rebuilt = h.host.writes;
  h.panel.refreshIssues(second, [{ level: "error", message: "C" }]);
  assert.ok(h.host.writes > rebuilt);
  assert.deepEqual(h.rows(), ["warning: A", "warning: B", "error: C"]);
  h.panel.refreshIssues(second);
  assert.deepEqual(h.rows(), ["warning: A", "warning: B"]);
});
