const test = require("node:test");
const assert = require("node:assert/strict");
const { WorkspaceGuidance: { create, step } } = require("../../canvas_web/workspace_guidance.js");

const guide = { document_open_revision: 8, page: "basic", id: "save", x: 16, y: 56 };
const opened = { document_open_revision: 8, current_page: "basic", revision: 8, selected_widget: { ...guide } };
const moved = { ...opened, revision: 9, dirty: true, selected_widget: { ...guide, x: 32 } };
const saved = { ...moved, dirty: false, document_path: "example.json" };

function setup() {
  const nodes = {};
  const $ = id => nodes[id] ||= {
    hidden: true, dataset: {}, addEventListener(event, listener) { this[event] = listener; },
  };
  let state = opened;
  const calls = [];
  const ctrl = create({ $, state: () => state, snapshot: () => null,
    execute: async id => { calls.push(id); return { ok: false, cancelled: true }; },
    send: async (name, payload) => { calls.push([name, payload]); return { ok: true }; },
  });
  return { $, ctrl, calls, update(next) { const previous = state; state = next; ctrl.sync(next, previous); } };
}

test("the first-run guide follows the actual movement, undo, save, export and document state", () => {
  assert.equal(step(guide, opened, opened.selected_widget).action, "select");
  assert.equal(step(guide, moved, moved.selected_widget).action, "save");
  assert.equal(step(guide, saved, saved.selected_widget).action, "generate");
  assert.equal(step({ ...guide, exported: 9 }, saved, saved.selected_widget).action, "done");
  assert.equal(step(guide, saved, opened.selected_widget).action, "select");
  assert.equal(step(guide, { ...saved, edit_scope: { name: "card" } }, guide).hidden, true);
  assert.equal(step(guide, { ...saved, document_open_revision: 12 }, guide), null);
});

test("cancelled saves and stale exports never advance the guide, dismissal never modifies the document", async () => {
  const { $, ctrl, calls, update } = setup();
  ctrl.start(guide);
  const next = $("starter-next");
  await next.click();
  assert.deepEqual(calls[0], ["focus_issue", { page_id: "basic", widget_id: "save" }]);
  update(moved);
  await next.click();
  assert.equal(next.dataset.action, "save");
  update(saved);
  await next.click();
  assert.equal(next.dataset.action, "generate");
  update({ ...saved, command_result: { command: "generate", revision: 8, ok: true } });
  assert.equal(next.dataset.action, "generate");
  update({ ...saved, command_result: { command: "generate", revision: 9, ok: true } });
  assert.equal(next.dataset.action, "done");
  $("starter-close").click();
  update(moved);
  assert.equal($("starter-guide").hidden, true);
  assert.deepEqual(calls.slice(1), ["save", "generate"]);
});

test("welcome distinguishes the base editor, source profile and browser debug mode", () => {
  const { $, ctrl } = setup();
  ctrl.welcome({ editor_edition: "base" });
  assert.match($("welcome-edition").textContent, /基础版/);
  assert.equal($("welcome-sdk").hidden, false);
  assert.equal($("welcome-guide").disabled, false);
  ctrl.welcome({ editor_edition: "source" });
  assert.match($("welcome-sdk-description").textContent, /-EditorOnly/);
  ctrl.welcome({ desktop_file_io: false });
  assert.equal($("welcome-guide").disabled, true);
  assert.equal($("welcome-sdk").hidden, true);
});

test("only the active definition displays its actual impact and empty definitions have no locator", () => {
  const { $, update } = setup();
  const btn = $("component-impact");
  update({ ...opened, component_impact: { page_count: 2, instance_count: 3 }, run_mode: false });
  assert.equal(btn.hidden, false);
  assert.equal(btn.textContent, "影响 2 个页面 · 3 个实例");
  assert.equal(btn.disabled, false);
  update({ ...opened, component_impact: { page_count: 0, instance_count: 0 }, run_mode: false });
  assert.equal(btn.disabled, true);
  update(moved);
  assert.equal(btn.hidden, true);
});
