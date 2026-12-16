"""Memory, batch 1: centered labels without local styles, measured RAM estimates, smaller editor caches."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from application.resource_budget import resource_report
from codegen.board_scaffolds import _emit_esp_idf
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]


def _project(**overrides) -> dict:
    spec = {
        "project": "memory", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "ok", "type": "button", "text": "OK", "x": 0, "y": 0, "width": 80, "height": 30},
            {"id": "gauge", "type": "arc", "x": 0, "y": 40, "width": 100, "height": 100, "value": 40},
        ]}, {"name": "next", "widgets": [
            {"id": "title", "type": "label", "text": "Next", "x": 0, "y": 0, "width": 80, "height": 20},
        ]}],
    }
    spec.update(overrides)
    return spec


class CenteredLabelTests(unittest.TestCase):
    def test_button_and_arc_labels_use_the_shared_const_style_on_every_target(self) -> None:
        for api, version in ((2, "9"), (2, "8"), (4, "9")):
            with self.subTest(api=api, lvgl=version), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                out = Path(tmp)
                generate({**_project(lvgl_version=version), "generator_api_version": api}, out)
                page = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                self.assertNotIn("lv_obj_center(", page, "three local style properties per label on the heap")
                self.assertEqual(page.count("(lv_style_t *)&ui_style_center, LV_PART_MAIN);"), 2)
                # No style pool on this page, yet the declaration must be reachable.
                self.assertIn('#include "ui_styles.h"', page)
                self.assertIn("extern const lv_style_t ui_style_center;", (out / "ui_styles.h").read_text(encoding="utf-8"))
                styles = (out / "ui_styles.c").read_text(encoding="utf-8")
                self.assertIn("{ UI_STYLE_PROPERTY(LV_STYLE_ALIGN), { .num = LV_ALIGN_CENTER } },", styles)
                self.assertIn("LV_STYLE_CONST_INIT(ui_style_center,", styles)
                # LVGL 8 counts const properties by array size; LVGL 9 needs the terminator.
                self.assertEqual("LV_STYLE_CONST_PROPS_END" in styles.split("ui_style_center_props")[1], version == "9")


    def test_files_without_pooled_or_centered_labels_do_not_include_the_styles_header(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"] = [{"id": "title", "type": "label", "x": 0, "y": 0, "text": "hi"}]
        for api in (2, 4):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                out = Path(tmp)
                generate({**spec, "generator_api_version": api}, out)
                page = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                # A consumer may build a page alone; no dependency on ui_styles.c unless needed.
                self.assertNotIn('#include "ui_styles.h"', page)
                self.assertNotIn("ui_style_center", page)

class EspIdfScaffoldTests(unittest.TestCase):
    def test_project_hooks_outlive_the_init_function(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = _emit_esp_idf(Path(tmp), "demo", "9", "main", 4, ["ui.c"], ["."])
            text = "\n".join(path.read_text(encoding="utf-8") for path in paths if path.is_file())
        # ui_project_init stores the pointer; a local would dangle once the caller returns.
        self.assertIn("static ui_project_hooks_t hooks;", text)
        self.assertNotIn("\nui_project_hooks_t hooks;", text)


if __name__ == "__main__":
    unittest.main()
