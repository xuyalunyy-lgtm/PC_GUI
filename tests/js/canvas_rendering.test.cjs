"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function harness(canvasContext) {
  const writes = [];
  const elements = new Map();
  class Element {
    constructor(tag, style) {
      this.tag = tag;
      this.children = [];
      this.dataset = {};
      this.hidden = false;
      const classes = new Set();
      this.classList = {
        add: (name) => classes.add(name), remove: (name) => classes.delete(name),
        contains: (name) => classes.has(name),
        toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
      };
      this.style = new Proxy({ setProperty(key, value) { this[key] = value; }, ...style }, {
        set: (properties, key, value) => {
          writes.push([this, key]);
          properties[key] = value;
          return true;
        },
      });
    }
    cloneNode(deep) {
      assert.equal(deep, false);
      const copy = new Element(this.tag, this.style);
      copy.className = this.className;
      copy.dataset = { ...this.dataset };
      writes.push([copy, "clone"]);
      return copy;
    }
    set id(value) { elements.set(value, this); }
    set innerHTML(value) {
      this.markup = value;
      if (value.includes('id="btn-exit-scope"')) {
        this.appendChild(new Element("span"));
        const button = new Element("button");
        button.id = "btn-exit-scope";
        this.appendChild(button);
      }
    }
    get innerHTML() { return this.markup; }
    querySelector(selector) {
      return selector[0] === "#" ? elements.get(selector.slice(1)) : this.children.find((child) => child.tag === selector);
    }
    get firstChild() { return this.children[0] || null; }
    get nextSibling() {
      const siblings = this.parentElement?.children;
      return siblings?.[siblings.indexOf(this) + 1] || null;
    }
    appendChild(child) { return this.insertBefore(child, null); }
    replaceChildren(fragment) {
      writes.push([this, "replaceChildren"]);
      for (const child of this.children) child.parentElement = null;
      this.children.length = 0;
      this.appendChild(fragment);
    }
    prepend(child) { return this.insertBefore(child, this.firstChild); }
    insertBefore(child, cursor) {
      writes.push([this, "insert"]);
      if (child.tag === "fragment") {
        for (const element of [...child.children]) this.insertBefore(element, cursor);
        return child;
      }
      if (child === cursor) return child;
      child.remove();
      const index = cursor === null ? this.children.length : this.children.indexOf(cursor);
      assert.ok(index >= 0);
      this.children.splice(index, 0, child);
      child.parentElement = this;
      return child;
    }
    replaceWith(child) {
      this.parentElement.insertBefore(child, this);
      this.remove();
    }
    remove() {
      if (!this.parentElement) return;
      const parent = this.parentElement;
      writes.push([parent, "remove"]);
      parent.children.splice(parent.children.indexOf(this), 1);
      this.parentElement = null;
    }
    addEventListener() {}
    setAttribute(key, value) { this[key] = value; }
    getContext() { return canvasContext; }
  }
  for (const id of ["stage-wrap", "stage-slot", "stage", "screen", "assist", "selection", "lvgl-canvas"]) {
    elements.set(id, new Element("div"));
  }
  elements.get("stage-wrap").clientWidth = 850;
  elements.get("stage-wrap").clientHeight = 600;
  const window = {
    URLSearchParams, performance, location: { hash: "", search: "?defer_wasm=1" }, addEventListener() {},
    document: {
      getElementById: (id) => elements.get(id) || null,
      createElement: (tag) => new Element(tag),
      createDocumentFragment: () => new Element("fragment"),
    },
  };
  window.window = window;
  const context = vm.createContext(window);
  const run = (file) => vm.runInContext(fs.readFileSync(path.join(__dirname, "../../canvas_web", file), "utf8"), context, { filename: file });
  run("renderer.js");
  run("interact.js");
  run("bridge.js");
  window.CanvasBridgeClient.push = () => {};
  window.CanvasBridgeClient.pullLoop = () => {};
  run("run_input.js");
  run("app.js");
  const screen = elements.get("screen");
  const selection = elements.get("selection");
  const assist = elements.get("assist");
  return {
    screen, selection, assist, writes,
    roots: { screen, selection, assist, stage: elements.get("stage") },
    app: window.CanvasApp, renderer: window.CanvasRenderer, interact: window.CanvasInteract,
    send: (message) => window.CanvasBridgeClient.handleInbound(message),
  };
}

function widget(id, overrides) {
  return { id, type: "button", x: 1, y: 2, w: 20, h: 10, text: id, style: {}, ...overrides };
}

function scene(nodes, selected = []) {
  return { page: "main", screen: { width: 100, height: 80 }, nodes, selected_ids: selected, layout_assist: true };
}

function ids(element) { return element.children.map((child) => child.dataset.id); }

function load(h, initial) {
  h.send({ type: "load", revision: 1, options: { page: "main" }, snapshot: {}, scene: initial });
}

function updateScene(h, next, options) {
  h.send({ type: "scene", revision: 1, options, scene: next });
}

test("dense outlines refresh only for geometry and release their canvas on small pages", () => {
  let paints = 0;
  const h = harness({
    setTransform() {}, scale() {}, clearRect() { paints++; }, roundRect() {}, setLineDash() {},
    beginPath() {}, stroke() {}, drawImage() {},
  });
  const nodes = Array.from({ length: 200 }, (_, index) => widget(String(index)));
  load(h, scene(nodes, ["0"]));
  const layer = h.assist.__boundsLayer;
  assert.equal(layer.rectangles.size, nodes.length);
  assert.equal(h.assist.__bounds.size, 0);
  const before = paints;
  const change = (revision, props) => h.send({
    type: "patch", revision, base_revision: revision - 1, operations: [],
    scene_delta: { kind: "incremental", leaf_only: true, upsert_nodes: [widget("0", props)], selected_ids: ["0"] },
  });
  change(2, { text: "changed" });
  assert.equal(paints, before);
  change(3, { x: 72 });
  assert.equal(paints, before + 1);
  assert.equal(layer.rectangles.get("0").x, 72);
  assert.equal(h.selection.firstChild.style.left, "72px");
  assert.equal(h.interact.hitTest(75, 4).id, "0");
  h.send({ type: "scene", revision: 3, scene: scene([widget("solo")]) });
  assert.equal(layer.canvas.parentElement, null);
  assert.equal(h.assist.__bounds.size, 1);
});

test("a dense leaf edit clips the old and new pixels and redraws overlapping outlines once", () => {
  const cleared = [], drawn = [], clips = [], scales = [];
  let path, clipped = false;
  const h = harness({
    setTransform(scale) { scales.push(scale); },
    save() { assert.equal(clipped, false); },
    restore() { assert.equal(clipped, true); clipped = false; },
    beginPath() { path = []; },
    rect(...args) { path.push(args); },
    clip() { clips.push(path); clipped = true; },
    clearRect(...args) { cleared.push(args); },
    drawImage(_stamp, x, y) { drawn.push([x, y, clipped]); },
    scale() {}, roundRect() {}, setLineDash() {}, stroke() {},
  });
  const nodes = [
    widget("moving"), widget("left", { x: 15 }), widget("gap", { x: 41 }),
    widget("right", { x: 70, y: 8 }),
    ...Array.from({ length: 160 }, (_, i) => widget("off" + i, { x: -200 })),
  ];
  load(h, scene(nodes));
  const layer = h.assist.__boundsLayer;
  const gap = layer.rectangles.get("gap");
  let revision = 1;
  function change(props, other = [], screen) {
    cleared.length = drawn.length = clips.length = 0;
    h.send({ type: "patch", base_revision: revision, revision: ++revision, operations: [],
      scene_delta: { kind: "incremental", leaf_only: true, screen, upsert_nodes: [widget("moving", props), ...other] } });
    assert.equal(clipped, false);
    assert.equal(layer.rectangles.get("moving").x, props.x);
    assert.equal(layer.rectangles.size, nodes.length);
  }
  change({ x: 76.25, y: 7.25 });
  assert.deepEqual(scales, [2]);
  assert.deepEqual(cleared, [[1, 2, 20, 10], [76, 7, 20.5, 10.5]]);
  assert.deepEqual(clips, [cleared]);
  assert.deepEqual(drawn, [[76.25, 7.25, true], [15, 2, true], [70, 8, true]]);
  assert.equal(layer.rectangles.get("gap"), gap);
  change({ x: 73, y: 7, w: 16 });
  assert.deepEqual(cleared, [[76, 7, 20.5, 10.5], [73, 7, 16, 10]]);
  assert.deepEqual(drawn, [[73, 7, true], [70, 8, true]]);
  change({ x: -30 });
  assert.deepEqual(cleared, [[73, 7, 16, 10]]);
  assert.deepEqual(drawn, [[70, 8, true]]);
  change({ x: 180 });
  assert.deepEqual([cleared, clips, drawn], [[], [], []]);
  change({ x: 96.6, y: 77.7 });
  assert.deepEqual(cleared, [[96.5, 77.5, 3.5, 2.5]]);
  assert.deepEqual(drawn, [[96.6, 77.7, true]]);
  change({ x: 96.6, y: 77.7, text: "no geometry change" });
  assert.deepEqual(cleared, []);

  // Resizing the backing store or replacing several leaves requires the full pass.
  change({ x: 8.25 }, [], { width: 1024, height: 720 });
  assert.deepEqual(scales, [2, 1]);
  assert.deepEqual(cleared, [[0, 0, 1024, 720]]);
  change({ x: -3.75, y: -2.5 });
  assert.deepEqual(cleared, [[8, 2, 21, 10], [0, 0, 17, 8]]);
  change({ x: 45 }, [widget("gap", { x: 15 })]);
  assert.deepEqual(cleared, [[0, 0, 1024, 720]]);
  assert.equal(layer.rectangles.get("gap").x, 15);
  assert.ok(drawn.every(([, , clip]) => !clip));
});

test("batch mounting reuses text widget styles while keeping offscreen geometry and updates independent", () => {
  const h = harness();
  const nodes = [
    widget("first"),
    widget("offscreen", { x: 35, y: 160, w: 32, h: 15, text: "" }),
    widget("styled", { style: { bg_color: "#abc", radius: 4 } }),
    widget("title", { type: "label" }),
    widget("caption", { type: "label", text: "" }),
    widget("hidden", { type: "label", hidden: true }),
  ];
  load(h, scene(nodes));
  const [first, offscreen, styled, title, caption, hidden] = h.screen.children;
  assert.deepEqual(ids(h.screen), nodes.map(n => n.id));
  assert.deepEqual(h.writes.filter(([, key]) => key === "clone").map(([el]) => el.dataset.id), ["offscreen", "caption"]);
  assert.equal(offscreen.textContent, "offscreen");
  assert.equal(offscreen.style.background, "#3478C9");
  assert.equal(offscreen.style.top, "160px");
  assert.equal(offscreen.style.width, "32px");
  assert.equal(offscreen.style.height, "15px");
  assert.equal(styled.style.background, "#abc");
  assert.equal(styled.style.borderRadius, "4px");
  assert.equal(caption.className, "widget label");
  assert.equal(caption.textContent, "");
  assert.equal(hidden.style.display, "none");

  nodes[1].y = 2;
  nodes[4].style.text_color = "#123";
  updateScene(h, scene(nodes.slice()));
  assert.equal(h.screen.children[1], offscreen);
  assert.equal(offscreen.style.top, "2px");
  assert.equal(first.style.left, "1px");
  assert.equal(h.interact.hitTest(36, 3).id, "offscreen");
  assert.equal(h.screen.children[3], title);
  assert.notEqual(h.screen.children[4], caption);
  assert.equal(h.screen.children[4].style.color, "#123");
  assert.equal(h.screen.__widgetOrder[4].element, h.screen.children[4]);
});

test("full scene refresh after leaf replacement keeps the mounted widget and stacking order", () => {
  const h = harness();
  load(h, scene([widget("a"), widget("b")]));
  h.send({ type: "patch", revision: 2, base_revision: 1, operations: [],
    scene_delta: {kind: "incremental", leaf_only: true, upsert_nodes: [widget("b", {text: "leaf"})]} });
  const replacement = h.screen.children[1];
  assert.equal(replacement.textContent, "leaf");
  const refresh = nodes => h.send({ type: "scene", revision: 2, scene: scene(nodes) });
  refresh([widget("a"), widget("b", {text: "leaf", x: 17})]);
  assert.equal(h.screen.children[1], replacement);
  assert.equal(replacement.style.left, "17px");
  refresh([widget("b", {text:"front"}), widget("a")]);
  refresh([widget("b", {text:"updated"}), widget("a")]);
  assert.deepEqual(ids(h.screen), ["b", "a"]);
  assert.equal(h.screen.children[0].textContent, "updated");
  assert.equal(h.screen.children[0], h.screen.__widgetElements.get("b"));
});

test("compatible dense pages reuse text elements and reindex selection, hit testing and bounds", () => {
  let clears = 0;
  const h = harness({
    setTransform() {}, scale() {}, clearRect() { clears++; }, roundRect() {}, setLineDash() {},
    beginPath() {}, stroke() {}, drawImage() {},
  });
  const page = prefix => scene(Array.from({ length: 200 }, (_, i) =>
    widget(prefix + i, { type: i % 2 ? "button" : "label", text: i === 199 ? "" : prefix + i })), [prefix + 199]);
  load(h, page("before"));
  const original = h.screen.children.slice();
  const count = clears;
  const next = page("after");
  next.page = "settings";
  updateScene(h, next, { page: next.page });
  assert.equal(clears, count);
  assert.ok(original.every((node, i) => h.screen.children[i] === node));
  assert.equal(original[0].textContent, "after0");
  assert.equal(original[199].textContent, "after199");
  assert.equal(h.screen.__widgetElements.has("before199"), false);
  assert.equal(h.screen.__widgetOrder[199].id, "after199");
  assert.equal(h.interact.hitTest(3, 4).id, "after199");
  assert.equal(h.selection.firstChild.dataset.id, "after199");
  assert.equal(h.assist.__boundsLayer.rectangles.has("before199"), false);
  h.app.previewPropertyPatch("after199", { x: 70 });
  assert.equal(h.assist.__boundsLayer.rectangles.get("after199").x, 70);
  assert.equal(h.interact.hitTest(3, 4).id, "after198");
  assert.equal(h.interact.hitTest(71, 4).id, "after199");
  const different = page("other");
  different.nodes[3].style.bg_color = "#abc";
  different.nodes[0].type = "textarea";
  updateScene(h, different, { page: different.page });
  assert.notEqual(h.screen.children[0], original[0]);
  assert.equal(h.screen.children[1], original[1]);
  assert.notEqual(h.screen.children[3], original[3]);
  assert.equal(h.screen.children[3].style.background, "#abc");
  assert.equal(h.screen.__widgetOrder[3].element, h.screen.children[3]);
  assert.equal(h.screen.__widgetElements.get("other0"), h.screen.children[0]);
});

test("full text and lock updates reuse the spatial grid and dense outlines while replacing live nodes", () => {
  let paints = 0;
  const h = harness({
    setTransform() {}, scale() {}, clearRect() { paints++; }, roundRect() {}, setLineDash() {},
    beginPath() {}, stroke() {}, drawImage() {},
  });
  const makeScene = () => scene(Array.from({ length: 2000 }, (_, i) => widget("w" + i)), ["w1999"]);
  load(h, makeScene());
  assert.equal(h.writes.filter(([, key]) => key === "clone").length, 1999);
  const buckets = h.interact.spatialBuckets;
  const order = h.interact.zOrderById;
  const mounted = h.screen.__widgetOrder;
  const count = paints;
  const changed = makeScene();
  changed.nodes[1999].text = "保存";
  changed.nodes[1999].locked = true;
  changed.nodes[1998].style = { bg_color: "#222222", bg_grad_color: "#FFFFFF", bg_grad_dir: "ver" };
  updateScene(h, changed);
  assert.equal(h.interact.spatialBuckets, buckets);
  assert.equal(h.interact.zOrderById, order);
  assert.equal(h.screen.__widgetOrder, mounted);
  assert.equal(paints, count);
  assert.equal(h.screen.children[1999].textContent, "保存");
  assert.equal(h.interact.hitTest(3, 4), changed.nodes[1998]);
  assert.equal(h.interact.getNode("w1999"), changed.nodes[1999]);
  const other = makeScene();
  other.page = "settings";
  other.nodes[1998].style = { ...changed.nodes[1998].style, bg_grad_dir: "hor" };
  other.screen.width = 120;
  updateScene(h, other, { page: other.page });
  assert.equal(h.interact.hitTest(3, 4), other.nodes[1999]);
  assert.match(h.screen.children[1998].style.backgroundImage, /to right/);
  assert.equal(h.assist.__boundsLayer.canvas.width, 240);
  assert.equal(paints, count + 1);
  h.app.previewPropertyPatch("w1999", { x: 75 });
  assert.equal(h.interact.hitTest(76, 3).id, "w1999");
  const restored = makeScene();
  restored.nodes[1998].hidden = true;
  updateScene(h, restored, { page: restored.page });
  assert.equal(h.interact.hitTest(76, 3), null);
  assert.equal(h.interact.hitTestAll(3, 4).length, 1999);
  assert.equal(h.interact.hitTest(3, 4), restored.nodes[1999]);
  assert.equal(h.assist.__boundsLayer.rectangles.get("w1999").x, 1);
});

test("bringing a widget to the front moves only that widget in the fallback layer", () => {
  const h = harness();
  const nodes = Array.from({length: 250}, (_, i) => widget("w" + i));
  load(h, scene(nodes));
  h.writes.length = 0;
  const reordered = nodes.slice();
  reordered.push(...reordered.splice(42, 1));
  updateScene(h, scene(reordered));
  assert.deepEqual(ids(h.screen), reordered.map(node => node.id));
  assert.equal(h.writes.filter(([el, action]) => el === h.screen && action === "insert").length, 1);
  updateScene(h, scene(nodes));
  assert.deepEqual(ids(h.screen), nodes.map(node => node.id));
});

test("reordered, deferred and unrelated pages keep DOM order and hit testing aligned", () => {
  const h = harness();
  load(h, scene([widget("front"), widget("back")]));
  const old = h.interact.getNode("front");
  old.x = 72; // A mutable scene cannot serve as a snapshot of indexed coordinates.
  updateScene(h, scene([widget("front", { x: 72 }), widget("back")]));
  assert.equal(h.interact.hitTest(74, 4).id, "front");
  const next = scene([widget("back"), widget("front")]);
  h.interact.setScene(next);
  h.renderer.paintScene(next, h.roots, true);
  assert.deepEqual(ids(h.screen), ["front", "back"]);
  assert.equal(h.interact.hitTest(3, 4).id, "front");
  h.renderer.paintScene(next, h.roots);
  assert.deepEqual(ids(h.screen), ["back", "front"]);
  h.writes.length = 0;
  updateScene(h, scene([widget("other"), widget("new")]));
  assert.deepEqual(ids(h.screen), ["other", "new"]);
  assert.equal(h.interact.hitTest(3, 4).id, "new");
  assert.equal(h.interact.getNode("front"), null);
  assert.equal(h.writes.filter(([el, action]) => el === h.screen && action === "replaceChildren").length, 1);
  assert.equal(h.writes.filter(([el, action]) => el === h.screen && action === "remove").length, 0);
  updateScene(h, scene([]));
  assert.deepEqual(ids(h.screen), []);
  assert.equal(h.interact.hitTest(3, 4), null);
});

test("leaf patches reuse scene order, move spatial hits and repaint only the edited element", () => {
  const h = harness();
  const first = widget("a");
  load(h, scene([first, widget("b", { x: 35 })], ["a"]));
  const order = h.interact.zOrderById;
  const untouched = h.screen.children[1];
  const positions = h.interact.spatialBuckets;
  const patch = (revision, changed) => h.send({
    type: "patch", revision, base_revision: revision - 1, operations: [],
    scene_delta: { kind: "incremental", leaf_only: true, upsert_nodes: changed, selected_ids: ["a"] },
  });
  patch(2, [widget("a", { x: 72, text: "changed" })]);
  assert.equal(h.interact.zOrderById, order);
  assert.equal(h.interact.spatialBuckets, positions);
  assert.equal(h.interact.hitTest(3, 4), null);
  assert.equal(h.interact.hitTest(75, 4).text, "changed");
  assert.equal(h.screen.children[1], untouched);
  assert.equal(h.selection.firstChild.style.left, "72px");
  patch(3, [widget("a", { x: 72, hidden: true })]);
  assert.equal(h.interact.hitTest(75, 4), null);
  patch(4, [widget("c", { x: 35 })]);
  assert.notEqual(h.interact.zOrderById, order, "unknown IDs require a rebuilt index");
  assert.equal(h.interact.hitTest(38, 4).id, "c");
});

test("LED drawing honors an explicit off flag before the legacy numeric value", () => {
  const h = harness();
  const widgets = [{ id: "off", type: "led", checked: false, value: 1 }, { id: "on", type: "led", value: 1 }];
  const frame = h.renderer.buildSceneFromSnapshot({ pages: [{ name: "main", widgets }] });
  load(h, frame);
  assert.doesNotMatch(h.screen.children[0].style.background, /gradient/);
  assert.match(h.screen.children[1].style.background, /gradient/);
});

test("replacing an MP4 updates its caption without changing the playback area", () => {
  const h = harness();
  const box = widget("video", { type: "container", native_mp4: "测试.mp4" });
  load(h, scene([box]));
  assert.match(h.screen.firstChild.textContent, /测试\.mp4/);
  updateScene(h, scene([{ ...box, native_mp4: "videos/新片.mp4" }]));
  assert.equal(h.screen.firstChild.textContent, "▶  新片.mp4");
  assert.equal(h.interact.hitTest(2, 3).id, "video");
});

test("canvas reconciliation keeps stable elements and paints authoritative z-order", () => {
  const h = harness();
  load(h, scene([widget("a"), widget("b"), widget("c")]));
  assert.equal(h.interact.hitTest(2, 3).id, "c");
  const [a, b, c] = h.screen.children;
  h.writes.length = 0;
  updateScene(h, scene([widget("a"), widget("b", { selected: true }), widget("c")]));
  assert.deepEqual(h.writes, [], "equivalent geometry/appearance should not touch the DOM");
  assert.deepEqual(h.screen.children, [a, b, c]);

  updateScene(h, scene([widget("c", { x: 3 }), widget("b", { text: "new text" }), widget("d", { locked: true })]));
  assert.deepEqual(ids(h.screen), ["c", "b", "d"]);
  assert.equal(h.screen.children[0], c);
  assert.equal(c.style.left, "3px");
  assert.equal(h.screen.children[1].textContent, "new text");
  assert.equal(h.interact.hitTest(4, 3).id, "b", "a topmost locked control must not win hit-testing");
});

test("selection uses shared scene state without repainting widgets or the assist layer", () => {
  const h = harness();
  load(h, scene([widget("a"), widget("b", { x: 40 })], ["a"]));
  const initial = h.interact.scene;
  const setScene = h.interact.setScene;
  let calls = 0;
  h.interact.setScene = function (...args) { calls += 1; return setScene.apply(this, args); };
  h.writes.length = 0;
  h.send({ type: "options", options: { selected_ids: ["b"] } });
  assert.deepEqual(ids(h.selection), ["b"]);
  assert.equal(h.selection.firstChild.style.left, "40px");
  assert.equal(h.selection.firstChild.children.length, 8);
  assert.equal(calls, 0);
  assert.equal(h.interact.scene, initial);
  assert.deepEqual(Array.from(initial.selected_ids), ["b"]);
  assert.ok(h.writes.every(([element]) => element !== h.screen && element !== h.assist && !h.assist.children.includes(element)));
  h.writes.length = 0;
  h.app.updateSelection(["b"]);
  assert.deepEqual(h.writes, [], "acknowledging the same selection must not rewrite the handle geometry");

  updateScene(h, scene([widget("b", { hidden: true })], ["b"]), { run_mode: true });
  assert.deepEqual(ids(h.selection), []);
  assert.equal(h.screen.firstChild.style.display, "none");
  assert.equal(h.interact.hitTest(2, 3), null);
  updateScene(h, scene([widget("b")], ["b"]), { run_mode: false });
  assert.deepEqual(ids(h.selection), ["b"]);
  assert.notEqual(h.screen.firstChild.style.display, "none");
});

test("deferred widget layers keep hit testing current without writing hidden DOM", () => {
  const h = harness();
  load(h, scene([widget("before")]));
  const after = scene([widget("after", { x: 40 })]);
  h.writes.length = 0;
  h.interact.setScene(after);
  h.renderer.paintScene(after, h.roots, true);
  assert.deepEqual(h.writes, []);
  assert.equal(h.interact.hitTest(2, 3), null);
  assert.equal(h.interact.hitTest(41, 3).id, "after");
  assert.deepEqual(ids(h.screen), ["before"]);
  h.renderer.paintScene(after, h.roots);
  assert.deepEqual(ids(h.screen), ["after"]);
});

test("a drag can commit back to its original geometry and hot patches override optimistic edits", () => {
  const h = harness();
  load(h, scene([widget("a"), widget("b", { type: "slider" })], ["a"]));
  const [a, slider] = h.screen.children;
  const node = h.interact.getNode("a");
  const original = { x: node.x, y: node.y, w: node.w, h: node.h };
  Object.assign(node, { x: 19, y: 7, w: 31 });
  h.renderer.updateTransientNode(node, h.roots, original);
  assert.match(a.style.transform, /translate3d/);
  assert.equal(a.style.width, "31px");

  updateScene(h, scene([widget("a"), widget("b", { type: "slider" })], ["a"]));
  assert.equal(h.screen.firstChild, a);
  assert.equal(a.style.transform, "");
  assert.equal(a.style.left, "1px");
  assert.equal(a.style.width, "20px");
  assert.equal(h.selection.firstChild.style.left, "1px");
  h.app.previewPropertyPatch("a", { x: 41 });
  assert.equal(a.style.left, "41px");
  assert.equal(h.selection.firstChild.style.left, "41px");

  h.send({ type: "patch", revision: 2, base_revision: 1, operations: [], scene_delta: {
    kind: "incremental", upsert_nodes: [widget("a", { x: 17 }), widget("b", { type: "slider", w: 31 })],
  } });
  assert.equal(h.screen.firstChild, a);
  assert.equal(a.style.left, "17px");
  assert.equal(h.selection.firstChild.style.left, "17px");
  assert.equal(h.assist.firstChild.style.left, "17px");
  assert.equal(h.interact.hitTest(20, 3).id, "b");
  assert.equal(h.interact.getNode("a").x, 17);
  assert.match(h.screen.children[1].innerHTML, /viewBox="0 0 31 10"/);
  assert.notEqual(h.screen.children[1], slider);
});

test("a component scene is authoritative within its containing page", () => {
  const h = harness();
  load(h, scene([widget("outside")]));
  const edit_scope = { kind: "component", name: "card" };
  updateScene(h, { ...scene([widget("inside")], ["inside"]), page: "component:card", edit_scope }, { page: "main", edit_scope });
  assert.deepEqual(ids(h.screen), ["inside"]);
  assert.deepEqual(ids(h.selection), ["inside"]);
  assert.equal(h.app.getSceneSnapshot().page, "component:card");
  assert.equal(h.app.getPerformanceSnapshot().scene_page, "main", "the runtime compiler still targets the containing page");
  updateScene(h, scene([widget("outside")], ["outside"]), { edit_scope: null });
  assert.deepEqual(ids(h.screen), ["outside"]);
  assert.deepEqual(ids(h.selection), ["outside"]);
});
