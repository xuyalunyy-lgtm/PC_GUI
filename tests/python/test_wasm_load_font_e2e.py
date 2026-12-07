#!/usr/bin/env python3
"""End-to-end: subset bin → WASM load_font → non-empty framebuffer."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from infrastructure.lvgl_simulator import find_embedded_runtime, generate_preview_font_bins


TEST_SUITE = "e2e"
ROOT = Path(__file__).resolve().parents[2]


class WasmLoadFontE2E(unittest.TestCase):
    def test_chinese_subset_loads_in_wasm(self) -> None:
        profile = find_embedded_runtime() or {}
        node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
        if not node.is_file():
            node = Path(str(profile.get("font_node") or ""))
        wasm = ROOT / "preview_wasm" / "dist" / "lvgl_preview.wasm"
        if not node.is_file() or not wasm.is_file():
            self.skipTest("node/wasm runtime missing")

        spec = {
            "project": "font_probe",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 80},
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "t", "type": "label", "text": "基础交互控件", "x": 8, "y": 8, "width": 300, "height": 32},
                    {"id": "b", "type": "button", "text": "进入编辑", "x": 8, "y": 44, "width": 120, "height": 28},
                ],
            }],
        }
        with tempfile.TemporaryDirectory(prefix="preview_font_e2e_") as tmp:
            cache = Path(tmp)
            fonts = generate_preview_font_bins(spec, cache, profile)
            self.assertTrue(fonts)
            program = emit_preview_program(
                lower_project(spec),
                generation=1,
                fonts=[{"size": f["size"], "asset": f["asset"], "family": "cjk"} for f in fonts],
            )
            program_path = cache / "program.json"
            program_path.write_text(json.dumps(program.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            rgba_path = cache / "wasm.rgba"
            font_dir = (cache / "dependencies" / "fonts").resolve()
            js = ROOT / "preview_wasm" / "tests" / "capture_program_fonts.mjs"
            result = subprocess.run(
                [str(node), str(js), str(program_path), str(rgba_path), str(font_dir)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr or result.stdout)
            self.assertEqual(rgba_path.stat().st_size, 320 * 80 * 4)
            data = rgba_path.read_bytes()
            self.assertTrue(any(b != 0 for b in data[::4]))


if __name__ == "__main__":
    unittest.main()
