#!/usr/bin/env python3
"""Manual probe: PreviewProgram apply for gallery pages (writes under temp or ARTIFACTS_DIR)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from infrastructure.lvgl_simulator import find_embedded_runtime, generate_preview_font_bins


PROBE_JS = r"""
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import { createRequire } from "node:module";

const dist = process.argv[2];
const programPath = process.argv[3];
const outPath = process.argv[4];
const fontDir = process.argv[5];
const imageDir = process.argv[6];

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
"""


def main() -> int:
    spec = json.loads((ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8"))
    page = sys.argv[1] if len(sys.argv) > 1 else "data"
    profile = find_embedded_runtime() or {}
    cache_root = Path(os.environ["ARTIFACTS_DIR"]) if os.environ.get("ARTIFACTS_DIR") else None
    tmp: tempfile.TemporaryDirectory[str] | None = None
    if cache_root is None:
        tmp = tempfile.TemporaryDirectory(prefix="sync_fail_probe_")
        cache = Path(tmp.name)
    else:
        cache = cache_root
        cache.mkdir(parents=True, exist_ok=True)
    try:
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
        program_path = cache / f"{page}_program.json"
        program_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        rgba = cache / f"{page}.rgba"
        node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
        js = cache / "apply_probe.mjs"
        js.write_text(PROBE_JS, encoding="utf-8")
        dist = ROOT / "preview_wasm" / "dist"
        result = subprocess.run(
            [
                str(node),
                str(js),
                str(dist),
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
    finally:
        if tmp is not None:
            tmp.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
