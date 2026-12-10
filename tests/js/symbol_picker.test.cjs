const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const root = path.resolve(__dirname, "..", "..");
const picker = require(path.join(root, "canvas_web", "symbol_picker.js"));

test("LVGL_SYMBOLS covers core icons and filterSymbols matches macro/label/category", () => {
  assert.ok(picker.LVGL_SYMBOLS.length >= 35);
  const wifi = picker.filterSymbols("wifi");
  assert.equal(wifi.length, 1);
  assert.equal(wifi[0].macro, "LV_SYMBOL_WIFI");
  assert.equal(wifi[0].char, "\uf1eb");

  const power = picker.filterSymbols("电量");
  assert.ok(power.length >= 4);
});

test("insertSymbolIntoText inserts at cursor or replaces selection", () => {
  const res1 = picker.insertSymbolIntoText("设置", "\uf013", 0, 0);
  assert.equal(res1.text, "\uf013设置");
  assert.equal(res1.cursor, 1);

  const res2 = picker.insertSymbolIntoText("A[x]B", "\uf00c", 1, 4);
  assert.equal(res2.text, "A\uf00cB");
  assert.equal(res2.cursor, 2);
});
