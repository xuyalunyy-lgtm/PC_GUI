const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const palette = require(path.join(root, "canvas_web", "widget_palette.js"));
const wizard = require(path.join(root, "canvas_web", "project_wizard.js"));

test("clientToStagePoint maps scaled screen coordinates, clamps bounds, and snaps to grid", () => {
  const rect = { left: 100, top: 50, width: 640, height: 480 }; // 2x zoom of 320x240
  assert.deepEqual(palette.clientToStagePoint(260, 170, rect, 320, 240, 0), { x: 80, y: 60 });
  assert.deepEqual(palette.clientToStagePoint(266, 174, rect, 320, 240, 8), { x: 80, y: 64 });
  assert.deepEqual(palette.clientToStagePoint(0, 0, rect, 320, 240, 0), { x: 0, y: 0 });
  assert.deepEqual(palette.clientToStagePoint(9999, 9999, rect, 320, 240, 0), { x: 319, y: 239 });
});

test("filterPaletteTypes matches type id, Chinese label, and usage keywords", () => {
  const catalog = {
    WIDGET_TYPE_LABELS: { slider: "滑块", button: "按钮", chart: "图表", label: "文本" },
    WIDGET_USES: { slider: "拖动调节亮度或参数", button: "响应点击", chart: "采样点曲线" },
  };
  const all = palette.filterPaletteTypes("", catalog);
  assert.equal(all.length, palette.PALETTE_GROUPS.length);

  const byLabel = palette.filterPaletteTypes("滑块", catalog);
  assert.equal(byLabel.length, 1);
  assert.deepEqual(byLabel[0].types, ["slider"]);

  const byUse = palette.filterPaletteTypes("曲线", catalog);
  assert.equal(byUse.length, 1);
  assert.deepEqual(byUse[0].types, ["chart"]);
});

test("buildNewProjectPayload normalizes dimensions, SDK release, project name, and board target", () => {
  const res = wizard.buildNewProjectPayload({
    starter: "industrial",
    project_name: "  hmi_panel  ",
    width: 1024,
    height: 600,
    lvgl_release: "8.4.0",
    board_target: "esp_idf",
  });
  assert.deepEqual(res, {
    discard: true,
    starter: "industrial",
    project_name: "hmi_panel",
    width: 1024,
    height: 600,
    lvgl_release: "8.4.0",
    board_target: "esp_idf",
  });

  const clamped = wizard.buildNewProjectPayload({ starter: "blank", width: 10, height: 99999, board_target: "" });
  assert.equal(clamped.width, 64);
  assert.equal(clamped.height, 4096);
  assert.equal("board_target" in clamped, false);
  assert.equal("project_name" in clamped, false);
});
