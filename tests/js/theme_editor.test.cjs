const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const te = require(path.join(root, "canvas_web", "theme_editor.js"));

test("buildCustomThemePayload normalizes hex colors and clamps radii", () => {
  const res = te.buildCustomThemePayload({
    name: "品牌蓝",
    mode: "dark",
    screen_bg: "#101820",
    primary: "#00aaff",
    accent: "not-a-color",
    card_radius: 50,
    button_radius: -4,
  }, "project");
  assert.equal(res.scope, "project");
  assert.equal(res.tokens.mode, "dark");
  assert.equal(res.tokens.screen_bg, "#101820");
  assert.equal(res.tokens.primary, "#00AAFF");
  assert.equal(res.tokens.accent, "#0D9488");
  assert.equal(res.tokens.card_radius, 32);
  assert.equal(res.tokens.button_radius, 0);
});

test("parseThemeJsonText validates format and rejects invalid payloads", () => {
  const ok = te.parseThemeJsonText(JSON.stringify({ schema: 1, format: "lvgl-theme", name: "Acme", tokens: { primary: "#FF5500" } }));
  assert.equal(ok.name, "Acme");
  assert.throws(() => te.parseThemeJsonText('{"format":"wrong"}'), /不支持/);
  assert.throws(() => te.parseThemeJsonText("[]"), /JSON 对象/);
});
