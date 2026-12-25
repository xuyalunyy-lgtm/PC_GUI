const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const { projectFontSettings } = require(path.join(root, "canvas_web", "project_tools.js"));

test("font compression is stored only when switched on", () => {
  const imported = { source: "fonts/brand.otf", bpp: 2 };
  assert.deepEqual(projectFontSettings(imported, { bpp: 4, characters: "0-9", compress: true }),
    { source: "fonts/brand.otf", bpp: 4, characters: "0-9", compress: true });
  assert.deepEqual(projectFontSettings({ ...imported, compress: true }, { bpp: 2, characters: "", compress: false }),
    { source: "fonts/brand.otf", bpp: 2, characters: "" });
  assert.equal(imported.compress, undefined, "the shown settings are not modified");
});
