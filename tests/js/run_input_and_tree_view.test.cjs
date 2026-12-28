"use strict";

// Modules split out of app.js and editor.js, exercised through their own API.
const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");

const web = path.resolve(__dirname, "../../canvas_web");
const RunInput = require(path.join(web, "run_input.js"));
const TreeView = require(path.join(web, "widget_tree_view.js"));

const LV = { LV_EVENT: { PRESSED: 1, CLICKED: 7, RELEASED: 8, FOCUSED: 14, DEFOCUSED: 15, VALUE_CHANGED: 28 },
  LV_KEY: { UP: 17, DOWN: 18, RIGHT: 19, LEFT: 20, ESC: 27, DEL: 127, BACKSPACE: 8, ENTER: 10, NEXT: 9, PREV: 11, HOME: 2, END: 3 } };

function harness({ canUse = true } = {}) {
  const calls = [];
  const sent = [];
  const runtime = {
    host: 1,
    setPointer: (x, y, down) => calls.push(["pointer", x, y, down]),
    flushInput: () => calls.push(["flush"]),
    cancelInput: (pointerOnly) => calls.push(["cancel", pointerOnly]),
    setKey: (key, down) => calls.push(["key", key, down]),
    focusedId: () => "",
  };
  const frame = { generation: 3, target: { page: "main", documentRevision: 9, resourceScope: "scope", runEpoch: 2 } };
  const bridge = { options: { run_mode: true, run_input_sequence: 40 }, intent: (message) => sent.push(message) };
  const state = { canUse, resumed: 0, focused: [] };
  const input = RunInput.create({
    runtime: () => runtime, lvgl: () => LV, paintedFrame: () => frame, canUseInput: () => state.canUse,
    resume: () => { state.resumed += 1; }, bridge: () => bridge, encoderToggle: null,
    setFocusedWidget: (id, editing) => state.focused.push([id, editing]), dialogOpen: () => false,
  });
  return { input, runtime, frame, bridge, sent, calls, state };
}

test("a drag sends its last slider value once, on release, with a sequence above the kernel's", () => {
  const h = harness();
  assert.equal(h.input.forwardPointer({ pointerId: 5 }, "down", { x: 10.4, y: 20.6 }), true);
  assert.equal(h.input.busy(), true);
  const change = (value) => h.input.dispatchEvents([{ generation: 3, id: "level", code: LV.LV_EVENT.VALUE_CHANGED, value }], h.frame);
  change(11);
  h.input.forwardPointer({ pointerId: 5 }, "move", { x: 30, y: 20 });
  change(42);
  assert.deepEqual(h.sent, [], "intermediate values are held while the pointer is down");
  assert.equal(h.input.forwardPointer({ pointerId: 5 }, "up", { x: 30, y: 20 }), true);
  assert.equal(h.sent.length, 1);
  assert.deepEqual(h.sent[0].events, [{ id: "level", event: "value_changed", value: 42 }]);
  assert.equal(h.sent[0].sequence, 41);
  assert.deepEqual([h.sent[0].page, h.sent[0].document_revision, h.sent[0].resource_scope, h.sent[0].run_epoch], ["main", 9, "scope", 2]);
  assert.equal(h.input.valueSequence(), 41, "an older program must not overwrite this value");
  assert.equal(h.input.busy(), false);
  assert.equal(h.state.resumed, 1);
  assert.deepEqual(h.calls[0], ["pointer", 10, 21, true]);
});

test("input is refused when the frame cannot take it, and another pointer cannot join a press", () => {
  const blocked = harness({ canUse: false });
  assert.equal(blocked.input.forwardPointer({ pointerId: 1 }, "down", { x: 1, y: 1 }), false);
  assert.equal(blocked.input.busy(), false);
  const h = harness();
  h.input.forwardPointer({ pointerId: 1 }, "down", { x: 1, y: 1 });
  assert.equal(h.input.forwardPointer({ pointerId: 2 }, "move", { x: 5, y: 5 }), false);
  assert.equal(h.input.forwardPointer({ pointerId: 2 }, "down", { x: 5, y: 5 }), false);
  h.state.canUse = false;  // the frame was replaced mid-press
  assert.equal(h.input.forwardPointer({ pointerId: 1 }, "move", { x: 5, y: 5 }), false);
  assert.equal(h.input.busy(), false);
  assert.deepEqual(h.calls.at(-1), ["cancel", true]);
});

test("events of an older frame are dropped and a context reset clears the input state", () => {
  const h = harness();
  h.input.dispatchEvents([{ generation: 2, id: "old", code: LV.LV_EVENT.CLICKED }], h.frame);
  assert.deepEqual(h.sent, []);
  h.input.dispatchEvents([{ generation: 3, id: "ok", code: LV.LV_EVENT.VALUE_CHANGED, value: 1 }], h.frame);
  assert.equal(h.input.valueSequence(), 41);
  h.input.forwardPointer({ pointerId: 1 }, "down", { x: 1, y: 1 });
  h.input.resetContext(7);
  assert.equal(h.input.busy(), false);
  assert.equal(h.input.valueSequence(), 0);
  assert.deepEqual(h.state.focused.at(-1), ["", false]);
  h.bridge.options.run_input_sequence = 0;
  h.input.dispatchEvents([{ generation: 3, id: "ok", code: LV.LV_EVENT.CLICKED }], h.frame);
  assert.equal(h.sent.at(-1).sequence, 8, "numbering restarts from the kernel's sequence");
});

test("DOM keys map to LVGL keys", () => {
  const map = (key, shiftKey = false) => RunInput.mapDomKeyToLvgl({ key, shiftKey }, LV.LV_KEY);
  assert.deepEqual([map("ArrowUp"), map("Enter"), map("Tab"), map("Tab", true), map("Delete"), map("a"), map("F5")],
    [LV.LV_KEY.UP, LV.LV_KEY.ENTER, LV.LV_KEY.NEXT, LV.LV_KEY.PREV, LV.LV_KEY.DEL, 97, 0]);
  assert.equal(RunInput.mapDomKeyToLvgl({ key: "Enter" }, undefined), 0, "no key table before the runtime loads");
});

test("tree filter keeps matches with their ancestors and expands the path to them", () => {
  const widgets = [
    { id: "panel", type: "container" }, { id: "inner", type: "container", parent: "panel" },
    { id: "save_btn", type: "button", parent: "inner", text: "保存" }, { id: "other", type: "label" },
    { id: "orphan", type: "label", parent: "missing" },
  ];
  const forest = TreeView.buildWidgetForest(widgets);
  assert.deepEqual(forest.roots.map((w) => w.id), ["panel", "other", "orphan"], "an unknown parent makes a root");
  assert.deepEqual(forest.children.inner.map((w) => w.id), ["save_btn"]);
  const expanded = { panel: false };
  const { matched, keepAncestors } = TreeView.collectVisibleTreeIds(forest, "保存", expanded);
  assert.deepEqual([...matched].sort(), ["inner", "panel", "save_btn"]);
  assert.deepEqual([...keepAncestors].sort(), ["inner", "panel"]);
  assert.deepEqual(expanded, { panel: true, inner: true });
  assert.equal(TreeView.widgetMatchesFilter({ id: "A", type: "button" }, "button"), true);
  assert.equal(TreeView.widgetMatchesFilter({ id: "A", type: "button" }, "slider"), false);
});

test("tree structure key changes with what a row shows, not with geometry", () => {
  const widget = { id: "a", type: "label", text: "x", x: 1 };
  const key = (w, filter = "", expanded = {}) => TreeView.treeStructureKey([w], filter, expanded);
  assert.equal(key(widget), key({ ...widget, x: 99 }));
  for (const change of [{ text: "y" }, { locked: true }, { visible: false }, { parent: "p" }, { data_bound: true }]) {
    assert.notEqual(key(widget), key({ ...widget, ...change }), JSON.stringify(change));
  }
  assert.notEqual(key(widget), key(widget, "q"));
  assert.notEqual(key(widget), key(widget, "", { a: false }));
});

test("filter and clear reuse the current page and restore the pre-search viewport", () => {
  const search = TreeView.createTreeSearch();
  const widgets = Array.from({ length: 500 }, (_, i) => ({ id: "p0_btn_" + i, type: "button" }));
  const original = search.project(widgets, "", false, {}, 1200);
  const filtered = search.project(widgets, "p0_btn_42", true, {}, 1200);
  assert.equal(filtered.forest, original.forest);
  assert.equal(filtered.rows.length, 11);
  assert.equal(filtered.scrollTop, 0);
  assert.equal(TreeView.treeScrollTop(filtered.rows, 0, 300, ["p0_btn_42"]), 0);
  assert.deepEqual(search.project(widgets, "missing", true, {}, 16).rows, []);
  const cleared = search.project(widgets, "", true, {}, 0);
  assert.equal(cleared.rows, original.rows);
  assert.equal(cleared.scrollTop, 1200);
  assert.equal(TreeView.treeScrollTop(cleared.rows, cleared.scrollTop, 300, ["p0_btn_42"]), 1200);
  const changed = widgets.slice();
  changed[0] = { ...changed[0], text: "新名称" };
  const updated = search.project(changed, "新名称", true, {}, 1200);
  assert.notEqual(updated.forest, original.forest);
  assert.deepEqual(updated.rows.map(r => r.widget.id), ["p0_btn_0"]);
  search.reset();
  const otherPage = search.project(widgets, "", true, {}, 0);
  assert.equal(otherPage.scrollTop, 0);
  assert.notEqual(otherPage.forest, original.forest);
});

test("clearing nested search restores collapsed branches and the old list offset", () => {
  const search = TreeView.createTreeSearch();
  const widgets = [{ id: "panel" }, { id: "child", parent: "panel", text: "选项" }];
  const filtered = search.project(widgets, "选项", true, { panel: false }, 90);
  assert.equal(filtered.forest.flat, false);
  TreeView.collectVisibleTreeIds(filtered.forest, "选项", filtered.expanded);
  assert.equal(filtered.expanded.panel, true);
  const reset = search.project(widgets, "", true, filtered.expanded, 0);
  assert.deepEqual(reset.expanded, { panel: false });
  assert.equal(reset.scrollTop, 90);
});

test("tree scroll offsets keep selected rows in view without scrolling ancestor panels", () => {
  const rows = Array.from({ length: 500 }, (_, i) => ({ widget: { id: String(i) } }));
  const short = rows.slice(0, 25);
  assert.equal(TreeView.treeScrollTop(short, 300, 90, ["1"]), 30);
  assert.equal(TreeView.treeScrollTop(short, 0, 90, ["6"]), 120);
  assert.equal(TreeView.treeScrollTop(short, 135, 90, ["5"]), 135);
  assert.equal(TreeView.treeScrollTop(short, 300, 90, ["missing"]), 300);
  assert.equal(TreeView.treeScrollTop(rows, 0, 300, ["42"]), 1200);
  assert.equal(TreeView.treeScrollTop(rows, 0, 300, ["missing", "42"]), 1200);
  assert.equal(TreeView.treeScrollTop(rows, 0, 60, ["42"]), 1230);
  assert.equal(TreeView.treeScrollTop(rows, 0, 300, ["499"]), 14700);
  assert.equal(TreeView.treeScrollTop([], 1200, 300, ["missing"]), 0);
  assert.equal(TreeView.needsTreeReveal([], ["42"], new Set(["42"])), false, "typing can leave an empty result");
  assert.equal(TreeView.needsTreeReveal(short, ["42"], new Set(["1"])), true, "show newly selected hidden items");
  assert.equal(TreeView.needsTreeReveal(rows, ["42"], new Set(["1"])), false, "a virtual offscreen item is in the list");
});

function treeElement() {
  const classes = new Set();
  return {
    style: {}, dataset: {}, attributes: {}, classes,
    classList: {
      toggle(name, active) { if (active) classes.add(name); else classes.delete(name); },
      remove(...names) { for (const name of names) classes.delete(name); },
    },
    setAttribute(key, value) { this.attributes[key] = value; },
    getAttribute(key) { return this.attributes[key]; },
    get nextSibling() { return this.parent.children[this.parent.children.indexOf(this) + 1]; },
    get previousSibling() { return this.parent.children[this.parent.children.indexOf(this) - 1]; },
    remove() { this.removed = true; this.parent.children.splice(this.parent.children.indexOf(this), 1); },
    replaceWith(other) { other.parent = this.parent; this.parent.children[this.parent.children.indexOf(this)] = other; },
  };
}

function treeHost() {
  return {
    clientHeight: 300, scrollTop: 0,
    replaceChildren(...nodes) {
      this.children = nodes.flatMap(node => node.rows || [node]);
      for (const node of this.children) node.parent = this;
    },
    insertBefore(fragment, before) {
      for (const node of fragment.rows) node.parent = this;
      this.children.splice(this.children.indexOf(before), 0, ...fragment.rows);
    },
    querySelectorAll() { return this.children.filter(node => node.dataset.widget); },
    addEventListener(type, fn) { this[type] = fn; },
    removeEventListener(type, fn) { if (this[type] === fn) delete this[type]; },
  };
}

function withTreeDom(run) {
  const saved = { document: globalThis.document, window: globalThis.window };
  globalThis.document = { createElement: treeElement, createDocumentFragment: () => ({ rows: [], appendChild(row) { this.rows.push(row); } }) };
  globalThis.window = { requestAnimationFrame: (fn) => { fn(); return 0; }, cancelAnimationFrame() {} };
  try { run(); } finally { Object.assign(globalThis, saved); }
}

test("long trees mount only the rows near the viewport", () => {
  withTreeDom(() => {
    const host = treeHost();
    const rows = Array.from({ length: 1000 }, (_, index) => ({ widget: { id: "w" + index } }));
    const rendered = [];
    const renderRow = ({ widget }) => {
      rendered.push(widget.id);
      const el = treeElement();
      el.dataset.widget = widget.id;
      return el;
    };
    TreeView.mountWidgetRows(host, rows, renderRow, 0);
    assert.equal(rendered.length, 18, "10 visible rows and four extra per side");
    assert.equal(host.children[0].style.height, "0px");
    assert.equal(host.children.at(-1).style.height, (982 * 30) + "px");
    host.scrollTop = 15000;
    host.scroll();
    assert.equal(rendered.at(-1), "w513");
    assert.equal(host.children[0].style.height, (496 * 30) + "px");

    const savedObserver = globalThis.ResizeObserver;
    try {
      let resize, reads = 0, height = 300, position = 0, disconnected = false;
      globalThis.ResizeObserver = class {
        constructor(callback) { resize = callback; }
        observe() {}
        disconnect() { disconnected = true; }
      };
      const measured = {
        ...treeHost(),
        get clientHeight() { reads++; return height; },
        get scrollTop() { reads++; return position; },
        set scrollTop(value) { position = value; },
      };
      TreeView.mountWidgetRows(measured, rows, renderRow, 0, [], { top: 0, height });
      TreeView.updateTreeSelectionOnly(measured, ["w5"]);
      TreeView.updateTreeSelectionOnly(measured, ["w6"]);
      assert.equal(reads, 0, "nearby selections use the measured viewport");
      height = 90;
      resize();
      TreeView.updateTreeSelectionOnly(measured, ["w6"]);
      assert.equal(position, 120);
      position = 300;
      measured.scroll();
      TreeView.updateTreeSelectionOnly(measured, ["w12"]);
      assert.equal(position, 300);
      TreeView.mountWidgetRows(measured, rows.slice(0, 1), renderRow, 0);
      assert.ok(disconnected);
    } finally {
      globalThis.ResizeObserver = savedObserver;
    }

    const small = treeHost();
    TreeView.mountWidgetRows(small, rows.slice(0, 200), renderRow, 12);
    assert.equal(small.children.length, 200, "short trees are mounted whole");
    assert.equal(small.scrollTop, 12);
    let writes = 0;
    const short = { clientHeight: 360, set scrollTop(value) { writes++; },
      replaceChildren(...nodes) { this.mounted = nodes; } };
    TreeView.mountWidgetRows(short, rows.slice(0, 11), renderRow, 0, ["w0"]);
    assert.equal(writes, 0, "fitting results do not force layout to restore a stale scrollTop");
    const events = [];
    const restored = {
      get clientHeight() { events.push("measure"); return 300; },
      set scrollTop(value) { events.push("scroll " + value); },
      replaceChildren(...nodes) { this.mounted = nodes; events.push("mount"); },
      addEventListener() {},
    };
    TreeView.mountWidgetRows(restored, rows, renderRow, 1200, ["w42"]);
    assert.deepEqual(events, ["measure", "mount", "scroll 1200"]);
    assert.equal(restored.mounted[1].rows[6].dataset.widget, "w42");
    events.length = 0;
    const reduced = { replaceChildren: restored.replaceChildren, set scrollTop(value) { events.push("scroll " + value); } };
    TreeView.mountWidgetRows(reduced, rows.slice(0, 11), renderRow, 0, ["w0"], { height: 300, top: 1200 });
    assert.deepEqual(events, ["scroll 0", "mount"]);
  });
});

test("canvas selections can prepare one detached tree window while waiting for confirmation", () => {
  withTreeDom(() => {
    const observer = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class { observe() {} disconnect() {} };
    try {
      let rendered = 0, scroll = 0;
      const actionRows = new Set();
      const host = {
        ...treeHost(),
        get scrollTop() { throw Error("unexpected scroll read"); },
        get clientHeight() { throw Error("unexpected layout read"); },
        set scrollTop(value) { scroll = value; },
      };
      const rows = Array.from({ length: 500 }, (_, i) => ({ widget: { id: "w" + i } }));
      const render = ({ widget }) => {
        rendered++;
        const row = treeElement();
        row.dataset.widget = widget.id;
        row.text = widget.text;
        row.__showActions = () => actionRows.add(widget.id);
        return row;
      };
      TreeView.mountWidgetRows(host, rows, render, 0, [], { height: 300, top: 0 });
      TreeView.updateTreeSelectionOnly(host, ["w1"]);
      const state = host.__virtualTree;
      const initial = host.children.slice();
      for (const ids of [["w2"], ["missing"], ["w59", "w119"]]) state.prepareSelection(ids);
      assert.equal(rendered, 18);
      state.prepareSelection(["w59"]);
      state.prepareSelection(["w59"]);
      assert.equal(rendered, 36);
      assert.equal(scroll, 0);
      assert.deepEqual(host.children, initial);
      assert.deepEqual([...state.selected], ["w1"]);
      assert.deepEqual([...actionRows], ["w1"], "preparing a row does not mount its action buttons");
      assert.equal(host.children[2].getAttribute("aria-selected"), "true");
      TreeView.updateTreeSelectionOnly(host, ["w59"]);
      assert.equal(rendered, 36, "confirmation consumes the prepared rows");
      assert.ok(initial.every(row => !row.removed), "a distant jump replaces the window as a unit");
      assert.equal(scroll, 57 * 30);
      const active = () => host.querySelectorAll().find(row => row.classes.has("active"));
      assert.equal(active().dataset.widget, "w59");
      assert.deepEqual([...actionRows], ["w1", "w59"], "confirmed rows expose actions even without hover");
      state.viewport = null; // A scroll event arrived just before the next click.
      state.prepareSelection(["w119"]);
      assert.equal(rendered, 54, "detached preparation may reuse the previous dimensions");
      assert.equal(state.viewport, null, "the last measurement cannot confirm a real scroll");
      state.mount(scroll, 300);
      state.prepareSelection(["w219"]);
      state.prepareSelection(["w119"]);
      assert.equal(rendered, 90, "superseded windows do not accumulate");
      const widgets = rows.map(row => row.widget);
      widgets[119] = { id: "w119", text: "edited while waiting" };
      assert.ok(state.refreshFlatRows(widgets));
      TreeView.updateTreeSelectionOnly(host, ["w119"]);
      assert.equal(rendered, 91, "only the edited row was invalidated");
      assert.equal(active().text, "edited while waiting");
      assert.equal(active().getAttribute("aria-selected"), "true");
      TreeView.mountWidgetRows(host, rows, render, 0, [], { height: 300, top: scroll });
      state.prepareSelection(["w419"]);
      assert.equal(rendered, 109, "discarded projections cannot prepare rows");
    } finally {
      globalThis.ResizeObserver = observer;
    }
  });
});

test("confirmed flat jumps reuse compatible rows, manual scrolling restores overscan", () => {
  withTreeDom(() => {
    const observer = globalThis.ResizeObserver;
    let resize;
    globalThis.ResizeObserver = class {
      constructor(fn) { resize = fn; }
      observe() {}
    };
    try {
      const host = treeHost();
      const rows = Array.from({ length: 500 }, (_, i) => ({ widget: { id: "w" + i } }));
      let created = 0;
      const render = ({ widget }) => {
        const row = treeElement();
        created++;
        row.__canReuse = () => !row.busy;
        row.__bindWidget = item => { row.dataset.widget = item.id; };
        row.__bindWidget(widget);
        return row;
      };
      TreeView.mountWidgetRows(host, rows, render, 0, [], { top: 0, height: 300 }, true);
      const state = host.__virtualTree;
      resize();
      assert.equal(created, 12);
      const initial = host.querySelectorAll();
      initial[0].busy = true;
      state.prepareSelection(["w59"]);
      assert.equal(created, 13);
      assert.equal(initial[3].dataset.widget, "w3", "no speculative rebinding");
      initial[1].busy = true;
      TreeView.updateTreeSelectionOnly(host, ["w59"]);
      assert.equal(created, 14, "a newly focused row also needs a replacement");
      assert.equal(initial[0].dataset.widget, "w0");
      assert.equal(initial[1].dataset.widget, "w1");
      assert.equal(initial[3].dataset.widget, "w59");
      assert.ok(initial[3].classes.has("active"));
      host.scroll();
      assert.equal(host.querySelectorAll().length, 12);
      host.scrollTop += 31;
      host.scroll();
      assert.equal(host.querySelectorAll().length, 18);
      assert.ok(host.querySelectorAll().includes(initial[3]));
      assert.equal(new Set(host.querySelectorAll().map(r => r.dataset.widget)).size, 18);
      TreeView.updateTreeSelectionOnly(host, ["w499"]);
      assert.equal(host.querySelectorAll().at(-1).dataset.widget, "w499");
      assert.ok(host.querySelectorAll().at(-1).classes.has("active"));
    } finally {
      globalThis.ResizeObserver = observer;
    }
  });
});

test("virtual tree keeps overlapping rows mounted and reuses at most one extra window", () => {
  withTreeDom(() => {
    const host = treeHost();
    const rows = Array.from({ length: 2000 }, (_, i) => ({ widget: { id: "w" + i } }));
    let rendered = 0;
    const render = ({ widget }) => {
      rendered++;
      const row = treeElement();
      row.dataset.widget = widget.id;
      row.text = widget.text;
      return row;
    };
    TreeView.mountWidgetRows(host, rows, render, 0);
    const state = host.__virtualTree;
    const scroll = n => {
      host.scrollTop = n * 30;
      host.scroll();
      const start = Math.max(0, n - 4);
      assert.deepEqual(host.querySelectorAll().map(row => row.dataset.widget),
        rows.slice(start, start + 18).map(row => row.widget.id));
    };
    const first = host.children[1], focused = host.children[18];
    TreeView.updateTreeSelectionOnly(host, ["w0"]);
    first.classes.add("drop-before");
    scroll(5);
    assert.equal(rendered, 19);
    assert.equal(host.children[17], focused);
    assert.ok(!focused.removed, "a focused overlapping row stays in the DOM");
    scroll(0);
    assert.equal(host.children[1], first);
    assert.ok(first.classes.has("active"));
    assert.ok(!first.classes.has("drop-before"));
    TreeView.updateTreeSelectionOnly(host, ["w500"]);
    scroll(0);
    assert.equal(host.children[1], first);
    assert.equal(first.getAttribute("aria-selected"), "false");
    assert.ok(!first.classes.has("active"));
    assert.equal(rendered, 37, "the previous window was reused");
    scroll(500);
    const widgets = rows.map(row => row.widget);
    widgets[0] = { id: "w0", text: "updated while parked" };
    widgets[500] = { id: "w500", text: "visible edit" };
    assert.ok(state.refreshFlatRows(widgets));
    assert.equal(host.children[5].text, "visible edit");
    scroll(0);
    assert.notEqual(host.children[1], first);
    assert.equal(host.children[1].text, "updated while parked");
    const updated = host.children[1];
    scroll(500);
    scroll(1000);
    scroll(0);
    assert.notEqual(host.children[1], updated, "old windows were evicted");
    const before = host.children[1];
    assert.equal(state.refreshFlatRows(widgets.toReversed()), false);
    TreeView.mountWidgetRows(host, rows, render, 0);
    assert.notEqual(host.children[1], before, "a new projection never inherits row listeners");
    state.mount(4500, 300);
    assert.equal(host.children[1].dataset.widget, "w0", "old scroll callbacks cannot mutate a new tree");
  });
});

const PreviewMode = require(path.join(web, "preview_mode_commands.js"));
const ExportDialog = require(path.join(web, "export_dialog.js"));

test("status bar shows a repeated sentence once and drops a finished feedback a newer status replaced", () => {
  const display = (overrides) => PreviewMode.feedbackDisplay({ hidden: false, state: "success", sameText: false,
    statusIsNewer: true, ageMs: 10000, ...overrides });
  assert.deepEqual(display({ sameText: true }), { duplicate: true, hide: false, recheckInMs: 0 });
  assert.deepEqual(display({}), { duplicate: false, hide: true, recheckInMs: 0 }, "stale success feedback goes away");
  assert.deepEqual(display({ ageMs: 1500 }), { duplicate: false, hide: false, recheckInMs: 2500 },
    "but not before it was readable for a few seconds");
  assert.equal(display({ statusIsNewer: false }).hide, false, "feedback newer than the status line stays");
  for (const state of ["error", "pending"]) {
    assert.equal(display({ state }).hide, false, state + " feedback stays until the next action");
  }
  assert.deepEqual(display({ hidden: true, sameText: true }), { duplicate: false, hide: false, recheckInMs: 0 });
});

test("the code panel opens on the page being edited, not on image data", () => {
  const files = ["dependencies/lvgl_assets/ui_img_placeholder.c", "pages/ui_page_basic.c", "pages/ui_page_basic.h",
    "pages/ui_page_input.c", "router/ui_router.c", "test_support/ui_mock_data_port.c", "ui_styles.c"];
  assert.equal(ExportDialog.preferredCodeFile(files, "input"), "pages/ui_page_input.c");
  assert.equal(ExportDialog.preferredCodeFile(files, "missing"), "pages/ui_page_basic.c");
  assert.equal(ExportDialog.preferredCodeFile(files, ""), "pages/ui_page_basic.c");
  assert.equal(ExportDialog.preferredCodeFile(["dependencies/a.c", "test_support/b.c", "ui_main.c"], "main"), "ui_main.c");
  assert.equal(ExportDialog.preferredCodeFile(["dependencies/a.c", "ui_manifest.json"], "main"), "ui_manifest.json");
  assert.equal(ExportDialog.preferredCodeFile(["dependencies/a.c"], "main"), "dependencies/a.c");
  assert.equal(ExportDialog.preferredCodeFile([], "main"), "");
});
