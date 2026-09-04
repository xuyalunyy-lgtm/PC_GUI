#!/usr/bin/env python3
"""Regression: gallery pages must apply in WASM without structural opcode failures.

Root cause that previously showed as「LVGL 同步失败 · 保留上一帧」on the data page:
PreviewProgram emitted set_text on tabview, and preview_host_set_text returned -6
(unsupported), aborting the whole apply. Soft-fail badges must not hide that class of bug.
"""
from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from lvgl_simulator import find_embedded_runtime, generate_preview_font_bins


ROOT = Path(__file__).resolve().parent
GALLERY = ROOT / "examples" / "lvgl_control_gallery.json"
PROBE_JS = """
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");
const dist = path.join(root, "preview_wasm", "dist");
const programPath = process.argv[2];
const fontDir = process.argv[3];
const imageDir = process.argv[4];

const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));

function contentType(file) {
  if (file.endsWith(".bin")) return "application/octet-stream";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".gif")) return "image/gif";
  return "application/octet-stream";
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://127.0.0.1");
  let file = null;
  if (url.pathname.startsWith("/assets/preview_fonts/")) {
    file = path.join(fontDir, decodeURIComponent(url.pathname.slice("/assets/preview_fonts/".length)));
  } else if (url.pathname.startsWith("/assets/project/")) {
    file = path.join(imageDir, decodeURIComponent(url.pathname.slice("/assets/project/".length)));
  } else {
    res.writeHead(404); res.end("missing"); return;
  }
  if (!fs.existsSync(file)) { res.writeHead(404); res.end("not found"); return; }
  const body = fs.readFileSync(file);
  res.writeHead(200, { "Content-Type": contentType(file), "Content-Length": body.length });
  res.end(body);
});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
const base = `http://127.0.0.1:${port}`;
const program = JSON.parse(fs.readFileSync(programPath, "utf8"));
const runtime = new globalThis.LvglPreviewRuntime({
  fontRoot: base + "/assets/preview_fonts/",
  assetRoot: base + "/assets/project/",
});
runtime.module = await createLvglPreview({ locateFile: (name) => path.join(dist, name) });
try {
  const result = await runtime.applyProgram(program);
  console.log("RESULT", JSON.stringify(result));
  if (result.mode === "error" || (result.warnings || []).some((w) => /set_text|\\(-6\\)/.test(String(w.message || "")))) {
    process.exitCode = 3;
  }
} catch (err) {
  console.error("APPLY_FAILED", err && err.stack || err);
  process.exitCode = 2;
} finally {
  runtime.destroy();
  server.close();
}
"""


class WasmGalleryApply(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        profile = find_embedded_runtime() or {}
        cls.node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
        if not cls.node.is_file():
            cls.node = Path(str(profile.get("font_node") or ""))
        cls.wasm = ROOT / "preview_wasm" / "dist" / "lvgl_preview.wasm"
        cls.cache = ROOT / "artifacts" / "wasm_gallery_apply"
        cls.cache.mkdir(parents=True, exist_ok=True)
        (cls.cache / "apply_probe.mjs").write_text(PROBE_JS, encoding="utf-8")
        src = ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js"
        dst = ROOT / "preview_wasm" / "dist" / "lvgl_preview_runtime.js"
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    def _apply_page(self, page: str) -> dict:
        if not self.node.is_file() or not self.wasm.is_file():
            self.skipTest("node/wasm runtime missing")
        if not GALLERY.is_file():
            self.skipTest("gallery example missing")
        profile = find_embedded_runtime() or {}
        spec = json.loads(GALLERY.read_text(encoding="utf-8"))
        fonts = generate_preview_font_bins(spec, self.cache, profile)
        program = emit_preview_program(
            lower_project(spec),
            generation=1,
            page_name=page,
            fonts=[{"size": f["size"], "asset": f["asset"], "family": "cjk"} for f in fonts],
        )
        program_path = self.cache / f"{page}_program.json"
        program_path.write_text(json.dumps(program.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        result = subprocess.run(
            [
                str(self.node),
                str(self.cache / "apply_probe.mjs"),
                str(program_path),
                str(self.cache / "dependencies" / "fonts"),
                str(ROOT / "images"),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr or result.stdout)
        line = next((ln for ln in result.stdout.splitlines() if ln.startswith("RESULT ")), "")
        self.assertTrue(line, msg=result.stdout)
        payload = json.loads(line[len("RESULT ") :])
        self.assertEqual(payload.get("mode"), "wasm", msg=payload)
        self.assertGreater(int(payload.get("applied") or 0), 0, msg=payload)
        return payload

    def test_data_page_tabview_set_text_applies(self) -> None:
        payload = self._apply_page("data")
        self.assertFalse(payload.get("warnings"), msg=payload)

    def test_extra_page_images_apply_without_abort(self) -> None:
        payload = self._apply_page("extra")
        # PNG/GIF should register via host; soft warnings must not be structural -6.
        for warning in payload.get("warnings") or []:
            message = str(warning.get("message") or "")
            self.assertNotIn("(-6)", message, msg=warning)


if __name__ == "__main__":
    unittest.main()
