#!/usr/bin/env python3
"""工程子集字库 → PreviewProgram load_font 冒烟测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from infrastructure.lvgl_simulator import find_embedded_runtime, generate_preview_font_bins, project_text


class PreviewFontPipelineTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def test_generate_preview_bins_cover_gallery_glyphs(self) -> None:
        profile = find_embedded_runtime() or {}
        if not profile.get("font_node") or not Path(str(profile["font_node"])).is_file():
            self.skipTest("font converter runtime missing")
        spec = {
            "project": "font_probe",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 480, "height": 320},
            "pages": [{
                "name": "basic",
                "widgets": [
                    {"id": "t", "type": "label", "text": "基础交互控件"},
                    {"id": "b", "type": "button", "text": "进入编辑"},
                ],
            }],
        }
        chars = project_text(spec)
        self.assertIn("础", chars)
        self.assertIn("互", chars)
        with tempfile.TemporaryDirectory() as folder:
            fonts = generate_preview_font_bins(spec, Path(folder), profile)
            self.assertTrue(fonts)
            self.assertTrue(all(Path(item["path"]).is_file() for item in fonts))
            program = emit_preview_program(lower_project(spec), fonts=fonts)
            load_ops = [op for op in program.ops if op["op"] == "load_font"]
            self.assertEqual(len(load_ops), len(fonts))
            self.assertEqual(load_ops[0]["op"], "load_font")


if __name__ == "__main__":
    unittest.main()
