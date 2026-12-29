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
  free.handlers.dragend();
});

test("overlapping confirms settle both promises without replacing the first buttons", async () => {
  const { createFileDialogs } = require(path.join(web, "file_dialogs.js"));
  const actions = { appendChild(button) { this.button = button; } };
  const elements = { "confirm-modal": {}, "confirm-modal-title": {}, "confirm-modal-hint": {},
    "confirm-modal-actions": actions };
  const dialogs = createFileDialogs({ $: key => elements[key],
    document: { createElement() { return fakeRow(); } } });
  const first = dialogs.askConfirm("first", "", [{ label: "yes", value: "yes" }]);
  const stale = actions.button;
  assert.equal(await dialogs.askConfirm("second", "", []), null);
  assert.equal(elements["confirm-modal-title"].textContent, "first");
  stale.handlers.click();
  assert.equal(await first, "yes");
  const third = dialogs.askConfirm("third", "", []);
  stale.handlers.click();
  dialogs.cancelConfirm();
  assert.equal(await third, null);
});

test("dropping a tree row on itself or a child never reaches the page root", () => {
  const items = { box: { id: "box" }, child: { id: "child", parent: "box" } };
  for (const item of Object.values(items)) {
    const row = fakeRow(), root = fakeRow();
    row.getBoundingClientRect = () => ({ top: 0, height: 30 });
    const onReparent = () => assert.fail("invalid drop moved a widget");
    treeOps.attachTreeRootDrop(root, { onReparent });
    treeOps.attachTreeRowDragDrop(row, item, { getWidgetsById: () => items, onReparent });
    for (const event of ["dragover", "drop"]) {
      let stopped = false;
      const e = { clientY: 10, dataTransfer: { getData: () => "box" }, preventDefault() {},
        stopPropagation() { stopped = true; } };
      row.handlers[event](e);
      if (!stopped) root.handlers[event](e);
      assert.ok(stopped);
    }
  }
});

test("focus loss releases space, capture and any unfinished pan", () => {
  const { attachStagePan } = require(path.join(web, "stage_pan.js"));
  const win = fakeRow(), stage = fakeRow();
  let released;
  stage.hasPointerCapture = id => id === 7;
  stage.releasePointerCapture = id => { released = id; };
  const pan = attachStagePan({ targetWindow: win, stageWrap: stage });
  win.handlers.keydown({ code: "Space" });
  stage.handlers.pointerdown({ button: 0, pointerId: 7, preventDefault() {}, stopPropagation() {} });
  assert.ok(pan.isPanning());
  win.handlers.blur();
  assert.equal(released, 7);
  assert.ok(!pan.isSpaceHeld() && !pan.isPanning());
  stage.handlers.pointerdown({ button: 0 });
  assert.ok(!pan.isPanning());
});
