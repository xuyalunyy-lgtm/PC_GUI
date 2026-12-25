"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..", "..");
const web = path.join(root, "canvas_web");
const timeline = require(path.join(web, "state_preview_timeline.js"));
const { createPreviewModeController } = require(path.join(web, "preview_mode_commands.js"));
const { createCommandDispatch } = require(path.join(web, "command_dispatch.js"));

function loadRuntime() {
  const timers = new Map();
  let timerId = 0;
  let rafCalls = 0;
  const window = {
    TextEncoder, TextDecoder, AbortController, performance,
    requestAnimationFrame: () => { rafCalls += 1; return rafCalls; },
    cancelAnimationFrame: () => {},
    setTimeout: (fn, ms) => { timers.set(++timerId, { fn, ms }); return timerId; },
    clearTimeout: (id) => { timers.delete(id); },
  };
  window.window = window;
  const ctx = vm.createContext(window);
  const src = fs.readFileSync(path.join(root, "preview_wasm", "js", "lvgl_preview_runtime.js"), "utf8");
  vm.runInContext(src, ctx, { filename: "lvgl_preview_runtime.js" });
  const rt = new window.LvglPreviewRuntime(null, {});
  const entered = [];
  rt.host = 7;
  rt.generation = 3;
  rt._idToHandle = { title: 11, card: 12, late: 13 };
  rt.module = {
    _js_preview_host_enter: (host, generation, handle, kind, ms) => { entered.push({ host, generation, handle, kind, ms }); return 0; },
    _js_preview_host_destroy: () => {},
  };
  return { rt, timers, entered, rafCount: () => rafCalls };
}

test("replay plays entries on the live WASM frame: immediate ones now, delayed ones at their start time", () => {
  const { rt, timers, entered, rafCount } = loadRuntime();
  const started = rt.replayEntries([
    { id: "title", entry: "fade", duration_ms: 300, delay_ms: 0 },
    { id: "card", entry: "slide_left", duration_ms: 200, delay_ms: 150 },
    { id: "ghost", entry: "fade", duration_ms: 200 },      // not in this page's program
    { id: "late", entry: "spin", duration_ms: 200 },       // unknown effect
  ]);
  assert.equal(started, 2);
  assert.deepEqual(entered, [{ host: 7, generation: 3, handle: 11, kind: 1, ms: 300 }]);
  assert.deepEqual([...timers.values()].map((t) => t.ms), [150]);
  assert.ok(rt._keepAliveUntil >= Date.now() + 350, "the frame loop stays awake until the last entry ends");
  assert.ok(rafCount() > 0, "the frame loop was woken");

  [...timers.values()][0].fn();
  assert.deepEqual(entered[1], { host: 7, generation: 3, handle: 12, kind: 2, ms: 200 });
});

test("a replay never touches a frame that was rebuilt, and a new replay cancels the old timers", () => {
  const { rt, timers, entered } = loadRuntime();
  rt.replayEntries([{ id: "card", entry: "fade", duration_ms: 200, delay_ms: 400 }]);
  const stale = [...timers.values()][0].fn;
  rt.generation = 4;  // the preview was rebuilt before the delay elapsed
  stale();
  assert.equal(entered.length, 0);

  rt.replayEntries([{ id: "card", entry: "fade", duration_ms: 200, delay_ms: 100 }]);
  assert.deepEqual([...timers.values()].map((t) => t.ms), [100], "the 400 ms timer was cleared");
  rt.cancelEntryReplay();
  assert.equal(timers.size, 0);
  assert.equal(rt.replayEntries(null), 0);
});

test("font families map to stable kernel codes: Latin 0, project subset 1, each named font 2+", () => {
  const { rt } = loadRuntime();
  const code = rt.constructor.fontFamilyCode;
  assert.equal(code(rt, "cjk"), 1);
  assert.equal(code(rt, undefined), 1);
  assert.equal(code(rt, "latin"), 0);
  assert.equal(code(rt, "font:"), 0);
  assert.equal(code(rt, "font:title"), 2);
  assert.equal(code(rt, "font:body"), 3);
  assert.equal(code(rt, "font:title"), 2, "the same font keeps its family across programs");
});

test("destroy cancels a pending replay", () => {
  const { rt, timers } = loadRuntime();
  rt.replayEntries([{ id: "card", entry: "fade", duration_ms: 200, delay_ms: 400 }]);
  assert.equal(timers.size, 1);
  rt.destroy();
  assert.equal(timers.size, 0);
});

const TRACKS = [
  { id: "title", animation: { entry: "fade", duration_ms: 300, delay_ms: 120, easing: "overshoot" } },
  { id: "card", animation: { entry: "slide_left" } },
  { id: "badge", animation: { entry: "slide_right", easing: "linear" } },
];

test("replay goes to the WASM frame when it is live and never animates the hidden DOM layer", () => {
  const received = [];
  const screen = { querySelector() { assert.fail("the DOM layer is hidden under the WASM frame"); } };
  const where = timeline.replayOnCanvas(TRACKS, { canvasApp: { replayEntries: (items) => { received.push(items); return items.length; } }, screen });
  assert.equal(where, "wasm");
  assert.deepEqual(received[0][0], { id: "title", entry: "fade", duration_ms: 300, delay_ms: 120, easing: "overshoot" });
  assert.deepEqual(received[0][1], { id: "card", entry: "slide_left", duration_ms: 250, delay_ms: 0, easing: "ease_out" });
});

test("the DOM fallback honours delay, direction and every easing the timeline offers", () => {
  const played = {};
  const screen = {
    querySelector(selector) {
      const id = /data-id="([^"]+)"/.exec(selector)[1];
      return { animate: (frames, options) => { played[id] = { frames, options }; } };
    },
  };
  // LVGL 8.4 or a WASM frame that is not painted: replayEntries reports 0.
  assert.equal(timeline.replayOnCanvas(TRACKS, { canvasApp: { replayEntries: () => 0 }, screen }), "dom");
  assert.deepEqual(played.title.frames, [{ opacity: 0 }, { opacity: 1 }]);
  assert.deepEqual(played.title.options, { delay: 120, duration: 300, easing: timeline.EASING_CSS.overshoot, fill: "backwards" });
  assert.equal(played.card.frames[0].transform, "translateX(24px)", "slide_left starts on the right, like ui_object_enter");
  assert.equal(played.badge.frames[0].transform, "translateX(-24px)");
  assert.equal(played.badge.options.easing, "linear");
  for (const option of timeline.EASING_OPTIONS) {
    assert.ok(timeline.EASING_CSS[option.value || option.id || option], `easing ${JSON.stringify(option)} has a CSS curve`);
  }
  assert.equal(timeline.replayOnCanvas(TRACKS, {}), "");
});

function previewController(script) {
  const label = { dataset: {} };
  const confirms = [];
  const commands = [];
  const toasts = [];
  const answers = (script && script.answers) || [];
  const results = (script && script.results) || [];
  const controller = createPreviewModeController({
    $: (id) => (id === "preview-operation-status" ? label : id === "btn-sim" ? {} : null),
    flushPendingEdits: async () => ({ ok: true, payload: {} }),
    commandAsync: async (name, payload) => {
      commands.push({ name, payload });
      return name === "install_native_sdk" ? (results.shift() || { ok: true }) : { ok: true };
    },
    showToast: (message, level) => toasts.push({ message, level }),
    askConfirm: async (title) => { confirms.push(title); return answers.shift() || null; },
  });
  return { controller, label, confirms, commands, toasts };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

test("a failed native validation offers the SDK install only when the SDK is what is missing", async () => {
  const missing = previewController({ answers: ["later"] });
  await missing.controller.performNativePreviewAction();
  missing.controller.updatePreviewOperation({ simulator_stage: "failed", native_sdk_missing: true });
  await settle();
  assert.deepEqual(missing.confirms, ["需要安装 Native SDK"]);
  assert.match(missing.label.textContent, /Native SDK/);
  assert.equal(missing.commands.filter((c) => c.name === "install_native_sdk").length, 0, "“以后再说” installs nothing");
  missing.controller.updatePreviewOperation({ simulator_stage: "failed", native_sdk_missing: true });
  await settle();
  assert.equal(missing.confirms.length, 1, "one prompt per attempt");

  const other = previewController();
  await other.controller.performNativePreviewAction();
  other.controller.updatePreviewOperation({ simulator_stage: "failed", native_sdk_missing: false });
  await settle();
  assert.equal(other.confirms.length, 0);
  assert.match(other.label.textContent, /查看日志/);
});

test("installing asks before using an archive without a checksum, then reports the outcome", async () => {
  const flow = previewController({
    answers: ["install"],
    results: [{ ok: false, checksum_missing: true, archive: "D:/sdk.zip", unverified_token: "grant-1", error: "no checksum" }, { ok: true }],
  });
  const result = await flow.controller.installNativeSdk();
  assert.equal(result.ok, true);
  assert.deepEqual(flow.confirms, ["未找到校验文件"]);
  // The retry carries only the kernel's grant: no page-chosen path and no allow flag.
  assert.deepEqual(flow.commands.map((c) => c.payload), [{}, { unverified_token: "grant-1" }]);
  assert.deepEqual(flow.toasts.map((t) => t.level), ["success"]);

  const declined = previewController({ answers: ["cancel"], results: [{ ok: false, checksum_missing: true, archive: "D:/sdk.zip" }] });
  assert.deepEqual(await declined.controller.installNativeSdk(), { ok: false, cancelled: true });
  assert.equal(declined.commands.length, 1);

  const failed = previewController({ results: [{ ok: false, error: "清单不匹配" }] });
  await failed.controller.installNativeSdk();
  assert.match(failed.toasts[0].message, /清单不匹配/);
  assert.equal(failed.toasts[0].level, "error");
});

test("installing the SDK is a no-deadline dialog command", () => {
  const dispatch = createCommandDispatch({
    commandClient: { commandAsync: () => Promise.resolve({ ok: true }) },
    getDesktopFileIo: () => true, getLastUiState: () => null, getAppElement: () => null,
  });
  assert.equal(dispatch.isFileDialogCommand("install_native_sdk", {}), true);
});

test("both theme dialogs offer the overwrite switch and every theme command sends it", () => {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  assert.equal(html.split("data-theme-overwrite").length - 1, 2);
  const templates = fs.readFileSync(path.join(web, "theme_templates.js"), "utf8");
  assert.match(templates, /apply_theme", \{ theme_id: themeId, scope: targetScope, overwrite_custom: overwriteCustomColors\(\) \}/);

  const { themeCommandPayload } = require(path.join(web, "theme_editor.js"));
  const checked = { querySelector: (selector) => (selector === "[data-theme-overwrite]:checked" ? {} : null) };
  const unchecked = { querySelector: () => null };
  assert.deepEqual(themeCommandPayload({ scope: "page" }, checked), { scope: "page", overwrite_custom: true });
  assert.deepEqual(themeCommandPayload({ scope: "project", tokens: { primary: "#112233" } }, unchecked),
    { scope: "project", tokens: { primary: "#112233" }, overwrite_custom: false });
});
