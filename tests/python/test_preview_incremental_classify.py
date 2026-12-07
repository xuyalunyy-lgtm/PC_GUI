#!/usr/bin/env python3
"""P0：PreviewProgram 更新分类器 — 增量 vs 整树重建判定（无需 WASM）。"""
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
    candidates = [
        ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe",
        ROOT / "runtime" / "font_tools" / "node-v24.11.1-win-x64" / "node.exe",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


SMOKE_JS = r"""
const fs = require("fs");
const vm = require("vm");
const runtimePath = process.argv[2];
const casesPath = process.argv[3];
if (!runtimePath || !casesPath) {
  console.error("usage: node smoke.js <runtime.js> <cases.json>");
  process.exit(2);
}
const code = fs.readFileSync(runtimePath, "utf8");
const sandbox = {
  console,
  TextEncoder: global.TextEncoder,
  AbortController: global.AbortController,
};
sandbox.globalThis = sandbox;
sandbox.window = undefined;
vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: "lvgl_preview_runtime.js" });
const Runtime = sandbox.LvglPreviewRuntime;
if (!Runtime || typeof Runtime.classifyProgramUpdate !== "function") {
  console.error("classifyProgramUpdate missing");
  process.exit(2);
}
const cases = JSON.parse(fs.readFileSync(casesPath, "utf8"));
const out = {};
for (const [name, item] of Object.entries(cases)) {
  out[name] = Runtime.classifyProgramUpdate(item.ops, item.screen || { width: 320, height: 240 });
}
process.stdout.write(JSON.stringify(out));
"""


class PreviewIncrementalClassifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.node = _find_node()
        if cls.node is None:
            raise RuntimeError("未找到 Node；请先运行 bootstrap_runtime.ps1")
        if not RUNTIME_JS.is_file():
            raise FileNotFoundError("缺少 lvgl_preview_runtime.js")

    def _classify_cases(self, cases: dict) -> dict:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            cases_path = Path(tmp) / "cases.json"
            smoke_path = Path(tmp) / "smoke.js"
            cases_path.write_text(json.dumps(cases), encoding="utf-8")
            smoke_path.write_text(SMOKE_JS, encoding="utf-8")
            result = subprocess.run(
                [str(self.node), str(smoke_path), str(RUNTIME_JS), str(cases_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if result.returncode != 0:
                self.fail(f"classify smoke failed: {result.stderr or result.stdout}")
            return json.loads(result.stdout)

    def test_hot_fields_share_structure_key(self) -> None:
        base_ops = [
            {"op": "reset"},
            {"op": "create", "handle": 1, "kind": "label", "kind_code": 0},
            {"op": "attach", "handle": 1, "parent": 0},
            {"op": "set_geometry", "handle": 1, "x": {"kind": "px", "value": 10}, "y": {"kind": "px", "value": 20}, "w": {"kind": "px", "value": 100}, "h": {"kind": "px", "value": 24}},
            {"op": "set_text", "handle": 1, "text": "你好"},
            {"op": "set_state", "handle": 2, "checked": False},
            {"op": "show", "handle": 1},
            {"op": "apply_style", "handle": 1, "name": "bg_color", "value": {"kind": "color", "rgb": 0x112233}},
            {"op": "load_font", "size": 14, "asset": "ui_project_font_14.bin", "family": "cjk", "digest": "aaa", "bpp": 4},
            {"op": "commit"},
        ]
        hot_ops = [
            {"op": "reset"},
            {"op": "create", "handle": 1, "kind": "label", "kind_code": 0},
            {"op": "attach", "handle": 1, "parent": 0},
            {"op": "set_geometry", "handle": 1, "x": {"kind": "px", "value": 40}, "y": {"kind": "px", "value": 50}, "w": {"kind": "px", "value": 120}, "h": {"kind": "px", "value": 28}},
            {"op": "set_text", "handle": 1, "text": "世界"},
            {"op": "set_state", "handle": 2, "checked": True},
            {"op": "hide", "handle": 1},
            {"op": "apply_style", "handle": 1, "name": "bg_color", "value": {"kind": "color", "rgb": 0x445566}},
            {"op": "load_font", "size": 14, "asset": "ui_project_font_14.bin", "family": "cjk", "digest": "aaa", "bpp": 4},
            {"op": "load_image", "handle": 3, "asset": "a.png"},
            {"op": "commit"},
        ]
        out = self._classify_cases({
            "base": {"ops": base_ops, "screen": {"width": 320, "height": 240}},
            "hot": {"ops": hot_ops, "screen": {"width": 320, "height": 240}},
        })
        self.assertEqual(out["base"]["structureKey"], out["hot"]["structureKey"])
        self.assertEqual(out["base"]["fontDigest"], out["hot"]["fontDigest"])
        self.assertNotIn("geometry_expr", ",".join(out["base"]["reasons"]))

    def test_flex_grid_pct_content_change_structure(self) -> None:
        tree = [
            {"op": "create", "handle": 1, "kind": "container", "kind_code": 4},
            {"op": "attach", "handle": 1, "parent": 0},
        ]
        flex_a = tree + [{"op": "configure_flex", "handle": 1, "flow": "row", "main_place": "start", "cross_place": "start", "track_place": "start", "row_gap": 0, "column_gap": 0}]
        flex_b = tree + [{"op": "configure_flex", "handle": 1, "flow": "column", "main_place": "start", "cross_place": "start", "track_place": "start", "row_gap": 0, "column_gap": 0}]
        grid = tree + [{"op": "configure_grid", "handle": 1, "columns": [{"kind": "fr", "value": 1}], "rows": [{"kind": "content"}], "column_gap": 4, "row_gap": 4}]
        pct = tree + [{"op": "set_geometry", "handle": 1, "x": {"kind": "px", "value": 0}, "y": {"kind": "px", "value": 0}, "w": {"kind": "pct", "value": 50}, "h": {"kind": "content"}}]
        px = tree + [{"op": "set_geometry", "handle": 1, "x": {"kind": "px", "value": 0}, "y": {"kind": "px", "value": 0}, "w": {"kind": "px", "value": 100}, "h": {"kind": "px", "value": 40}}]
        out = self._classify_cases({
            "flex_a": {"ops": flex_a},
            "flex_b": {"ops": flex_b},
            "grid": {"ops": grid},
            "pct": {"ops": pct},
            "px": {"ops": px},
        })
        self.assertNotEqual(out["flex_a"]["structureKey"], out["flex_b"]["structureKey"])
        self.assertNotEqual(out["flex_a"]["structureKey"], out["grid"]["structureKey"])
        self.assertNotEqual(out["pct"]["structureKey"], out["px"]["structureKey"])
        self.assertTrue(any(r.startswith("geometry_expr:") for r in out["pct"]["reasons"]))
        self.assertTrue(any(r.startswith("flex:") for r in out["flex_a"]["reasons"]))

    def test_duplicate_font_same_digest_stable(self) -> None:
        ops_a = [{"op": "load_font", "size": 14, "asset": "a.bin", "family": "cjk", "digest": "deadbeef", "bpp": 4}]
        ops_b = [
            {"op": "load_font", "size": 14, "asset": "a.bin", "family": "cjk", "digest": "deadbeef", "bpp": 4},
            {"op": "set_text", "handle": 1, "text": "x"},
        ]
        ops_c = [{"op": "load_font", "size": 14, "asset": "a.bin", "family": "cjk", "digest": "cafebabe", "bpp": 4}]
        out = self._classify_cases({
            "a": {"ops": ops_a},
            "b": {"ops": ops_b},
            "c": {"ops": ops_c},
        })
        self.assertEqual(out["a"]["structureKey"], out["b"]["structureKey"])
        self.assertEqual(out["a"]["fontDigest"], out["b"]["fontDigest"])
        self.assertEqual(out["a"]["structureKey"], out["c"]["structureKey"])
        self.assertNotEqual(out["a"]["fontDigest"], out["c"]["fontDigest"])

    def test_runtime_exports_diagnostics_api(self) -> None:
        text = RUNTIME_JS.read_text(encoding="utf-8")
        self.assertIn("classifyProgramUpdate", text)
        self.assertIn("getDiagnostics", text)
        self.assertIn("full_rebuild_count", text)
        self.assertIn("incremental_apply_count", text)
        self.assertIn("last_structural_reasons", text)
        self.assertNotIn("STRUCTURAL_OPS", text)


if __name__ == "__main__":
    unittest.main()
