/* Real WASM regression: focused widgets must not outlive their loaded fonts. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(here, "..", "dist");
const require = createRequire(import.meta.url);
const createModule = require(path.join(dist, "lvgl_preview.js"));
const module = await createModule({ locateFile: (name) => path.join(dist, name) });
const bytes = fs.readFileSync(process.argv[2]);
const mode = process.argv[3] || "destroy";
const count = 12;
const check = (rc) => assert.equal(rc, 0);
const input = module._malloc(bytes.length);
module.HEAPU8.set(bytes, input);
const text = Buffer.from("Font lifecycle ABC 123\0");
const textPtr = module._malloc(text.length);
module.HEAPU8.set(text, textPtr);

function loadFont(host) {
  check(module._js_preview_host_load_font(host, 1, 14, 1, input, bytes.length));
}

function create() {
  const host = module._js_preview_host_create(240, 100);
  assert.ok(host);
  check(module._js_preview_host_reset(host, 1));
  loadFont(host);
  // The first textarea joins the input group and receives focus automatically.
  check(module._js_preview_host_create_object(host, 1, 1, 13));
  check(module._js_preview_host_attach(host, 1, 1, 0));
  check(module._js_preview_host_set_geometry(host, 1, 1, 0, 2, 0, 2, 0, 210, 0, 70));
  check(module._js_preview_host_set_style(host, 1, 1, 21, 14, 0, 0, 0));
  check(module._js_preview_host_set_text(host, 1, 1, textPtr, 0));
  check(module._js_preview_host_commit(host, 1));
  module._js_preview_host_tick(host, 32);
  return host;
}

for (let i = 0; i < count; i += 1) {
  const host = create();
  if (mode === "reload") {
    loadFont(host);
    // No style mutation should be necessary to keep the existing font alive.
    check(module._js_preview_host_set_text(host, 1, 1, textPtr, 0));
    check(module._js_preview_host_commit(host, 1));
    module._js_preview_host_tick(host, 32);
  } else if (mode === "reset") {
    check(module._js_preview_host_reset(host, 1));
    check(module._js_preview_host_commit(host, 1));
    module._js_preview_host_tick(host, 32);
  } else {
    // Page switching builds a candidate display before destroying the old one.
    const candidate = create();
    module._js_preview_host_destroy(host);
    check(module._js_preview_host_commit(candidate, 1));
    module._js_preview_host_tick(candidate, 32);
    module._js_preview_host_destroy(candidate);
    continue;
  }
  module._js_preview_host_destroy(host);
}
module._free(textPtr);
module._free(input);
console.log(JSON.stringify({ ok: true, mode, cycles: count }));
