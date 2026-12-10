const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const ops = require(path.join(root, "canvas_web", "widget_tree_ops.js"));

test("computeTreeDropTarget supports before/inside/after for containers and rejects cycles", () => {
  const byId = new Map([
    ["box1", { id: "box1", type: "container", parent: null }],
    ["box2", { id: "box2", type: "container", parent: "box1" }],
    ["btn1", { id: "btn1", type: "button", parent: "box2" }],
    ["lbl1", { id: "lbl1", type: "label", parent: null }],
  ]);

  assert.deepEqual(
    ops.computeTreeDropTarget("lbl1", byId.get("box1"), 0.5, true, byId),
    { mode: "inside", parent: "box1" }
  );
  assert.deepEqual(
    ops.computeTreeDropTarget("lbl1", byId.get("box1"), 0.1, true, byId),
    { mode: "before", parent: null, before_id: "box1" }
  );
  assert.deepEqual(
    ops.computeTreeDropTarget("lbl1", byId.get("box1"), 0.9, true, byId),
    { mode: "after", parent: null, after_id: "box1" }
  );
  // Leaf widget splits 50/50 before/after
  assert.deepEqual(
    ops.computeTreeDropTarget("lbl1", byId.get("btn1"), 0.3, false, byId),
    { mode: "before", parent: "box2", before_id: "btn1" }
  );
  assert.deepEqual(
    ops.computeTreeDropTarget("lbl1", byId.get("btn1"), 0.7, false, byId),
    { mode: "after", parent: "box2", after_id: "btn1" }
  );
  // Reject self and descendant cycles
  assert.equal(ops.computeTreeDropTarget("box1", byId.get("box1"), 0.5, true, byId), null);
  assert.equal(ops.computeTreeDropTarget("box1", byId.get("box2"), 0.5, true, byId), null);
  assert.equal(ops.computeTreeDropTarget("box1", byId.get("btn1"), 0.5, false, byId), null);
});
