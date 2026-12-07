#!/usr/bin/env python3
"""Phase-2 IR / registry / writer regression tests."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codegen.cwriter import CWriter
from codegen.ir import PixelSize, PercentSize, ContentSize
from codegen.lower import lower_project, parse_size
from codegen.names import CNameRegistry, NameConflict
from ui_productivity import generate


class CodegenIrTests(unittest.TestCase):
    def test_parse_size_variants(self) -> None:
        self.assertEqual(parse_size(120), PixelSize(120))
        self.assertEqual(parse_size("50%"), PercentSize(50.0))
        self.assertIsInstance(parse_size("content"), ContentSize)
        self.assertIsInstance(parse_size("auto"), type(parse_size("auto")))

    def test_lower_project_assigns_stable_idents(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "switch", "type": "switch", "x": 0, "y": 0, "width": 40, "height": 20},
                    {"id": "title", "type": "label", "text": "Hi", "x": 0, "y": 24, "width": 40, "height": 20},
                ],
            }],
        }
        ir = lower_project(spec)
        self.assertEqual(ir.pages[0].name, "main")
        idents = {w.user_id: w.c_ident for w in ir.pages[0].widgets}
        self.assertEqual(idents["switch"], "switch_widget")
        self.assertEqual(idents["title"], "title")

    def test_name_registry_conflict(self) -> None:
        reg = CNameRegistry()
        reg.must_register("title", owner_id="a", dsl_path="/a")
        with self.assertRaises(NameConflict):
            reg.must_register("title", owner_id="b", dsl_path="/b")

    def test_cwriter_indent(self) -> None:
        w = CWriter()
        w.begin_block("void foo(void)")
        w.line("return;")
        w.end_block()
        text = w.text()
        self.assertIn("void foo(void) {", text)
        self.assertIn("    return;", text)

    def test_v1_api_still_matches_golden_shape(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [{"id": "ok", "type": "button", "text": "Go"}]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=1)
            self.assertTrue((out / "pages" / "page_main.c").is_file())
            text = (out / "pages" / "page_main.c").read_text(encoding="utf-8")
            self.assertIn("page_main_create", text)
            self.assertIn("static lv_obj_t *ok;", text)


if __name__ == "__main__":
    unittest.main()
