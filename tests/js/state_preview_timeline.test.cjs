const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const tl = require(path.join(root, "canvas_web", "state_preview_timeline.js"));

test("computeTimelineScaleMs scales cleanly in 500ms increments", () => {
  assert.equal(tl.computeTimelineScaleMs([]), 1000);
  assert.equal(tl.computeTimelineScaleMs([{ animation: { delay_ms: 800, duration_ms: 400 } }]), 1500);
});

test("applyBarDragDelta adjusts delay on move and duration on resize with 10ms snap", () => {
  const moved = tl.applyBarDragDelta({
    mode: "move",
    initialDelay: 100,
    initialDuration: 300,
    deltaPx: 50,
    trackWidthPx: 500,
    scaleMs: 1000,
  });
  assert.deepEqual(moved, { delay_ms: 200, duration_ms: 300 });

  const resized = tl.applyBarDragDelta({
    mode: "resize",
    initialDelay: 100,
    initialDuration: 300,
    deltaPx: 75,
    trackWidthPx: 500,
    scaleMs: 1000,
  });
  assert.deepEqual(resized, { delay_ms: 100, duration_ms: 450 });

  const clampedMin = tl.applyBarDragDelta({
    mode: "resize",
    initialDelay: 100,
    initialDuration: 100,
    deltaPx: -500,
    trackWidthPx: 500,
    scaleMs: 1000,
  });
  assert.equal(clampedMin.duration_ms, 50);
});
