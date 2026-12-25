"use strict";

// The installed font toolchain includes Node. Run the shipped kernels offline,
// even for --skip-ui, without installing a browser driver or developer SDK.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");

async function check() {
  const fixture = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const { release, program, fonts } = fixture;
  const legacy = release === "8.4.0";
  const dist = path.resolve(__dirname, "../preview_wasm/dist", legacy ? "lvgl8" : ".");
  const factory = legacy ? "createLvglPreview8" : "createLvglPreview";
  const create = require(path.join(dist, "lvgl_preview.js"));
  require(path.join(dist, "lvgl_preview_runtime.js"));
  const wasm = path.join(dist, "lvgl_preview.wasm");
  const runtime = new globalThis.LvglPreviewRuntime({
    lvglRelease: release, wasmUrl: wasm,
    readFontBytes: asset => fs.readFileSync(fonts[asset]),
  });
  try {
    // Fail the first load without moving or corrupting any installed file.
    globalThis[factory] = async () => { throw new Error("simulated missing kernel"); };
    assert.equal(await runtime.load(), false);
    globalThis[factory] = create;
    assert.ok(await runtime.load(), "kernel retry failed");
    assert.equal(runtime.lvglRelease, release);
    const result = await runtime.applyProgram(program, { interactive: true, runEpoch: 1 });
    assert.equal(result.mode, "wasm");
    assert.deepEqual(result.warnings, []);
    const frame = Buffer.from(runtime.copyFrame());
    assert.equal(frame.length, 320 * 240 * 4);
    const at = (80 * 320 + 28) * 4;
    const pixel = [...frame.subarray(at, at + 3)];
    assert.ok(pixel[2] > 140 && pixel[0] < 90, "expected a blue button on the first frame: " + pixel);
    for (const pressed of [true, false]) {
      runtime.setPointer(28, 80, pressed);
      for (let i = 0; i < 3; i++) runtime.module._js_preview_host_tick(runtime.host, 16);
      runtime.module._js_preview_host_commit(runtime.host, runtime.generation);
    }
    const clicks = runtime.pollEvents().filter(e => e.id === "save" && e.code === 10).length;
    assert.equal(clicks, 1, "the first click must be delivered exactly once");
    return { release: runtime.lvglRelease, mode: result.mode, clicks, pixel, retry: true,
      frame_sha256: createHash("sha256").update(frame).digest("hex") };
  } finally {
    runtime.destroy();
  }
}
check().then(report => console.log(JSON.stringify(report))).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
