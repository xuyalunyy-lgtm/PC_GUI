const test = require("node:test");
const assert = require("node:assert/strict");
const { offlineChangeRows } = require("../../canvas_web/project_tools.js");

test("offline review distinguishes a widget edit, a global resolution change and a new page", () => {
  assert.deepEqual(offlineChangeRows([
    { page: "home", widget: "next", property: "x", before: 0, after: 8 },
    { page: null, widget: null, property: "width", before: 320, after: 480 },
    { page: "hvac", widget: null, property: "page", before: null, after: 8 },
  ]), [
    ["home", "next", "X 坐标", "0", "8"],
    ["所有页面", "工程画布", "宽度", "320", "480"],
    ["hvac", "页面", "新增页面", "未设置", "8 个控件"],
  ]);
});
