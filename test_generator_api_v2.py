#!/usr/bin/env python3
"""Phase-3 generator API v2 tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ui_productivity import generate, normalize_project


class GeneratorApiV2Tests(unittest.TestCase):
    def test_lvgl9_defaults_to_api_v2_tree(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 120, "height": 80},
            "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [
                    {"id": "go", "type": "button", "text": "Go", "events": {"clicked": {"action": "navigate", "page": "settings"}}},
                ]},
                {"name": "settings", "widgets": [
                    {"id": "back", "type": "button", "text": "Back", "events": {"clicked": {"action": "back"}}},
                ]},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            self.assertTrue((out / "ui_generated.h").is_file())
            self.assertTrue((out / "ui_hooks.h").is_file())
            self.assertTrue((out / "pages" / "ui_page_home.c").is_file())
            self.assertTrue((out / "user" / "ui_user_hooks.c").is_file())
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["generator_api_version"], 2)
            router = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
            self.assertIn("ui_page_home_init", router)
            self.assertIn("ui_router_create", router)
            self.assertNotIn("static lv_obj_t *go;", (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8"))
            home = (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
            self.assertIn("page->go", home)
            self.assertIn("UI_PAGE_ID_SETTINGS", home)

    def test_user_hooks_preserved_across_regenerate(self) -> None:
        spec = {
            "page": "main",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 80, "height": 80},
            "widgets": [{"id": "ok", "type": "button", "text": "A"}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            user = out / "user" / "ui_user_hooks.c"
            user.write_text(user.read_text(encoding="utf-8") + "\n/* KEEP_ME */\n", encoding="utf-8")
            generate(spec, out)
            self.assertIn("KEEP_ME", user.read_text(encoding="utf-8"))

    def test_legacy_slots_exported_before_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            pages = out / "pages"
            pages.mkdir(parents=True)
            (pages / "page_main.c").write_text(
                "/* === USER SLOTS BEGIN === */\ncustom();\n/* === USER SLOTS END === */\n",
                encoding="utf-8",
            )
            generate({
                "page": "main", "framework": "lvgl", "lvgl_version": "9",
                "screen": {"width": 80, "height": 80},
                "widgets": [{"id": "ok", "type": "button"}],
            }, out)
            report = out / "user" / "legacy_slots" / "migration_report.json"
            self.assertTrue(report.is_file())
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(data)
            self.assertTrue(any(item.get("type") == "USER_SLOTS" for item in data))

    def test_qt_stays_on_v1_paths(self) -> None:
        spec = {
            "project": "demo", "framework": "qt",
            "screen": {"width": 100, "height": 80}, "initial_page": "home",
            "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button"}]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            self.assertTrue((out / "pages" / "page_home.cpp").is_file())
            self.assertFalse((out / "ui_generated.h").exists())


if __name__ == "__main__":
    unittest.main()
