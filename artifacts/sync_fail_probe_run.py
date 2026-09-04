#!/usr/bin/env python3
"""Reproduce PreviewProgram apply failures for gallery pages."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from lvgl_simulator import find_embedded_runtime, generate_preview_font_bins


def main() -> int:
    spec = json.loads((ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8"))
    page = sys.argv[1] if len(sys.argv) > 1 else "data"
    profile = find_embedded_runtime() or {}
    cache = ROOT / "artifacts" / "sync_fail_probe"
    fonts = generate_preview_font_bins(spec, cache, profile)
    print("fonts", [(f["size"], f["asset"], Path(f["path"]).stat().st_size) for f in fonts])
    program = emit_preview_program(
        lower_project(spec),
        generation=1,
        page_name=page,
        fonts=[{"size": f["size"], "asset": f["asset"], "family": "cjk"} for f in fonts],
    )
    payload = program.to_dict()
    ops = [op["op"] for op in payload["ops"]]
    print("page", page, "ops", len(payload["ops"]))
    print("op counts", {name: ops.count(name) for name in sorted(set(ops))})
    for op in payload["ops"]:
        if op["op"] in {"load_image", "load_font", "create"}:
            print(" ", op.get("op"), op.get("kind") or op.get("asset") or op.get("size"), op.get("object_id") or "")

    program_path = cache / f"{page}_program.json"
    program_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    rgba = cache / f"{page}.rgba"
    node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
    # Serve-less: use capture with font dir + monkeypatch fetch for images via custom script
    js = cache / "apply_probe.mjs"
    js.write_text(
        r"""
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");
const dist = path.join(root, "preview_wasm", "dist");
const programPath = process.argv[2];
const outPath = process.argv[3];
const fontDir = process.argv[4];
const imageDir = process.argv[5];

const require = createRequire(import.meta.url);
const createLvglPreview = require(path.join(dist, "lvgl_preview.js"));
globalThis.createLvglPreview = createLvglPreview;
require(path.join(dist, "lvgl_preview_runtime.js"));

function contentType(file) {
  if (file.endsWith(".bin")) return "application/octet-stream";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".gif")) return "image/gif";
  if (file.endsWith(".jpg") || file.endsWith(".jpeg")) return "image/jpeg";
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
  if (!fs.existsSync(file)) { res.writeHead(404); res.end("not found " + file); return; }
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
  onStatus: (status, detail) => console.error("status", status, JSON.stringify(detail || {})),
});
runtime.module = await createLvglPreview({ locateFile: (name) => path.join(dist, name) });
try {
  const result = await runtime.applyProgram(program);
  console.log("RESULT", JSON.stringify(result));
  runtime.module._js_preview_host_tick(runtime.host, 32);
  runtime.module._js_preview_host_commit(runtime.host, program.generation || 1);
  fs.writeFileSync(outPath, Buffer.from(runtime.copyFrame()));
  console.log("rgba_bytes", fs.statSync(outPath).size);
} catch (err) {
  console.error("APPLY_FAILED", err && err.stack || err);
  process.exitCode = 2;
} finally {
  runtime.destroy();
  server.close();
}
""",
        encoding="utf-8",
    )
    # Ensure dist runtime is current
    src = ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js"
    dst = ROOT / "preview_wasm" / "dist" / "lvgl_preview_runtime.js"
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [
            str(node),
            str(js),
            str(program_path),
            str(rgba),
            str(cache / "dependencies" / "fonts"),
            str(ROOT / "images"),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    print("rc", result.returncode)
    print(result.stdout)
    print(result.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
