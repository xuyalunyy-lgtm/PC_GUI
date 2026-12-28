"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const web = path.resolve(__dirname, "..", "..", "canvas_web");
const { createCommandDispatch } = require(path.join(web, "command_dispatch.js"));
const treeOps = require(path.join(web, "widget_tree_ops.js"));

function dispatchWith(state) {
  const calls = [];
  const dispatch = createCommandDispatch({
    commandClient: {
      commandAsync: (name, payload, options) => {
        calls.push({ name, payload, options });
        return Promise.resolve({ ok: true });
      },
    },
    getDesktopFileIo: () => true,
    getLastUiState: () => state,
    getAppElement: () => ({ inert: false }),
  });
  return { dispatch, calls };
}

test("every native picker is a no-deadline dialog command, including adding a project font", () => {
  const { dispatch } = dispatchWith({ document_path: null });
  for (const name of ["pick_output_folder", "pack_project", "unpack_project", "import_video", "add_project_font"]) {
    assert.equal(dispatch.isFileDialogCommand(name, {}), true, name);
  }
  assert.equal(dispatch.isFileDialogCommand("set_asset_settings", { import_font: true }), true);
  assert.equal(dispatch.isFileDialogCommand("set_asset_settings", {}), false);
});

test("dialogs start next to the open project and the archive is named after it", async () => {
  const { dispatch, calls } = dispatchWith({ document_path: "D:\\work\\demo\\panel.json" });
  await dispatch.commandAsync("pack_project", { dsl_text: "{}" });
  await dispatch.commandAsync("import_video", { initial_dir: "E:/clips" });
  await dispatch.commandAsync("validate", {});

  assert.deepEqual(calls[0].payload, { dsl_text: "{}", initial_dir: "D:/work/demo", initial_file: "panel.lvglproj.zip" });
  assert.deepEqual(calls[0].options, { timeoutMs: 0 });
  assert.equal(calls[1].payload.initial_dir, "E:/clips", "an explicit folder is kept");
  assert.equal(calls[2].payload.initial_dir, undefined, "ordinary commands get no hints");
});

test("without an open project the payload is left as it is", async () => {
  const { dispatch, calls } = dispatchWith({ document_path: null });
  const payload = { discard: true };
  await dispatch.commandAsync("unpack_project", payload);
  assert.deepEqual(calls[0].payload, { discard: true });
});

function fakeRow() {
  const handlers = {};
  return {
    draggable: false,
    classList: { add() {}, remove() {} },
    addEventListener(name, fn) { handlers[name] = fn; },
    handlers,
  };
}

test("a rebound tree row uses the live drag source and drop destination", () => {
  const source = fakeRow(), target = fakeRow();
  target.getBoundingClientRect = () => ({ top: 0, height: 30 });
  let sourceItem = { id: "old" }, targetItem = { id: "other" }, dropped;
  treeOps.attachTreeRowDragDrop(source, sourceItem, { getWidget: () => sourceItem });
  treeOps.attachTreeRowDragDrop(target, targetItem, {
    getWidget: () => targetItem, onReparent: payload => { dropped = payload; },
  });
  sourceItem = { id: "current" };
  targetItem = { id: "destination" };
  const data = {};
  source.handlers.dragstart({ dataTransfer: { setData(k, v) { data[k] = v; } } });
  assert.equal(data["text/plain"], "current");
  target.handlers.drop({ clientY: 1, preventDefault() {}, stopPropagation() {} });
  assert.deepEqual(dropped, { id: "current", parent: null, before_id: "destination", after_id: null });
});

test("locked rows cannot start a tree drag", () => {
  const locked = fakeRow();
  treeOps.attachTreeRowDragDrop(locked, { id: "pinned", type: "label", locked: true }, { isEditEnabled: () => true });
  assert.equal(locked.draggable, false);
  let prevented = false;
  locked.handlers.dragstart({ preventDefault() { prevented = true; }, dataTransfer: { setData() {} } });
  assert.equal(prevented, true);

  const free = fakeRow();
  treeOps.attachTreeRowDragDrop(free, { id: "free", type: "label" }, { isEditEnabled: () => true });
  assert.equal(free.draggable, true);
  const data = {};
  free.handlers.dragstart({ preventDefault() { assert.fail("an unlocked row must start dragging"); },
    dataTransfer: { setData(type, value) { data[type] = value; } } });
  assert.equal(data["text/plain"], "free");
});
