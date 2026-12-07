#!/usr/bin/env python3
"""P1：预览资源 AssetCache 命中/未命中与诊断字段（无需 WASM）。"""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path


TEST_SUITE = "integration"
ROOT = Path(__file__).resolve().parents[2]
RUNTIME_JS = ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js"


def _find_node() -> Path | None:
    for path in (
        ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe",
        ROOT / "runtime" / "font_tools" / "node-v24.11.1-win-x64" / "node.exe",
    ):
        if path.is_file():
            return path
    return None


SMOKE_JS = r"""
const fs = require("fs");
const vm = require("vm");
const runtimePath = process.argv[2];
const code = fs.readFileSync(runtimePath, "utf8");
const sandbox = { console, TextEncoder: global.TextEncoder, AbortController: global.AbortController, performance: global.performance };
sandbox.globalThis = sandbox;
sandbox.window = undefined;
vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: "lvgl_preview_runtime.js" });
const AssetCache = sandbox.LvglPreviewRuntime.AssetCache;
if (typeof AssetCache !== "function") {
  console.error("AssetCache missing");
  process.exit(2);
}

(async () => {
  const cache = new AssetCache();
  let loads = 0;
  const key = AssetCache.makeKey("binfont", "ui.bin", "abc", "14:cjk:4");
  const first = await cache.getOrLoad(
    { key, type: "binfont", path: "ui.bin", digest: "abc", params: "14:cjk:4" },
    async () => { loads += 1; return { bytes: new Uint8Array([1, 2, 3, 4]) }; }
  );
  const second = await cache.getOrLoad(
    { key, type: "binfont", path: "ui.bin", digest: "abc", params: "14:cjk:4" },
    async () => { loads += 1; return { bytes: new Uint8Array([9]) }; }
  );
  try {
    await cache.getOrLoad(
      { key: "png|bad.png||contain", type: "png", path: "bad.png", digest: "", params: "contain" },
      async () => { const err = new Error("图片加载失败: bad.png (HTTP 404)"); err.stage = "fetch"; throw err; }
    );
  } catch (_err) {}
  const snap = cache.snapshot();
  process.stdout.write(JSON.stringify({
    loads,
    firstSize: first.size,
    secondHits: second.hits,
    snap,
    hasGetAsset: typeof sandbox.LvglPreviewRuntime.prototype.getAssetDiagnostics === "function",
  }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""


class PreviewAssetCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.node = _find_node()
        if cls.node is None:
            raise RuntimeError("未找到 Node；请先运行 bootstrap_runtime.ps1")
        if not RUNTIME_JS.is_file():
            raise FileNotFoundError("缺少 runtime js")

    def test_cache_hit_skips_loader_and_records_error(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            smoke = Path(tmp) / "smoke.js"
            smoke.write_text(SMOKE_JS, encoding="utf-8")
            result = subprocess.run(
                [str(self.node), str(smoke), str(RUNTIME_JS)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if result.returncode != 0:
                self.fail(result.stderr or result.stdout)
            data = json.loads(result.stdout)
        self.assertEqual(data["loads"], 1)
        self.assertEqual(data["firstSize"], 4)
        self.assertGreaterEqual(data["secondHits"], 1)
        snap = data["snap"]
        self.assertEqual(snap["hits"], 1)
        self.assertEqual(snap["misses"], 2)
        self.assertAlmostEqual(snap["hit_rate"], 1 / 3, places=5)
        self.assertEqual(snap["count"], 2)
        self.assertTrue(any(err.get("path") == "bad.png" for err in snap["errors"]))
        self.assertTrue(data["hasGetAsset"])

    def test_runtime_source_mentions_asset_cache(self) -> None:
        text = RUNTIME_JS.read_text(encoding="utf-8")
        self.assertIn("function AssetCache", text)
        self.assertIn("getAssetDiagnostics", text)
        self.assertIn("host_asset_bytes", text)
        self.assertIn("wasm_heap_bytes", text)


if __name__ == "__main__":
    unittest.main()
