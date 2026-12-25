"""The native simulator keeps its per-widget font hook without the removed live-edit IPC, and uses per-size fonts."""
from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import infrastructure.lvgl_simulator as simulator
from infrastructure.font_tools import find_font_converter


def _project(api: int) -> dict:
    return {
        "project": "sim_hook", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "generator_api_version": api, "screen": {"width": 240, "height": 160}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "body", "type": "label", "x": 0, "y": 0, "width": 200, "height": 24, "text": "正文"},
            {"id": "title", "type": "label", "x": 0, "y": 30, "width": 200, "height": 40, "text": "标题",
             "style": {"font_size": 24}},
            {"id": "panel", "type": "container", "x": 0, "y": 80, "width": 120, "height": 60,
             "style": {"bg_color": "#FFFFFF", "pad_all": 4}},
            {"id": "pick", "type": "dropdown", "parent": "panel", "x": 0, "y": 0, "width": 100, "height": 30,
             "options": "甲\n乙"},
        ]}],
    }


class SimulatorWidgetHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = find_font_converter()
        if not self.profile.get("font_node") or not self.profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")

    def _create(self, api: int, root: Path):
        profile = {**self.profile, "backend": "windows", "lvgl_root": str(root / "lvgl"), "cmake": "cmake"}
        with mock.patch.object(simulator, "preflight", return_value=[]), \
                mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            return simulator.create_project(_project(api), root / "out", profile)

    def test_pages_call_the_font_hook_for_every_widget_and_main_defines_it(self) -> None:
        for api in (2, 3):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as folder:
                project = self._create(api, Path(folder))
                main = (project.root / "simulator_main.c").read_text(encoding="utf-8")
                pages = "\n".join(path.read_text(encoding="utf-8")
                                  for path in (project.generated_dir / "pages").glob("*.c"))
                calls = re.findall(r"ui_sim_widget_created\((?!lv_obj_t )([^;]*)\);", pages)
                # Four widgets plus the container's separate visual frame.
                self.assertEqual(len(calls), 5, calls)
                self.assertIn("void ui_sim_widget_created(lv_obj_t *obj);", pages)
                self.assertIn("void ui_sim_widget_created(lv_obj_t *obj) {", main)
                self.assertIn("ui_live_fill_font_tree(obj, &ui_project_font);", main)
                self.assertIn("lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_ITEMS);", main)
                for gone in ("ui_live_register", "recvfrom", "ws2_32", "--ipc-port", "UI_DSL_FINGERPRINT",
                             "ui_live_set_style", "ui_live_apply_job", "geometry_snapshot.json"):
                    self.assertNotIn(gone, main + pages)
                cmake = (project.root / "CMakeLists.txt").read_text(encoding="utf-8")
                self.assertNotIn("ws2_32", cmake)
                self.assertNotIn("UI_LIVE_PREVIEW", cmake)

    def test_simulator_fonts_hold_per_size_characters_like_the_device(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            project = self._create(3, Path(folder))
            fonts = project.generated_dir / "dependencies" / "fonts"
            title = (fonts / "ui_project_font_24.c").read_text(encoding="utf-8")
            body = (fonts / "ui_project_font_14.c").read_text(encoding="utf-8")
        codes = lambda text: set(re.findall(r"/\* U\+([0-9A-F]{4,6}) ", text))  # noqa: E731
        self.assertEqual(codes(title), {"0020", f"{ord('标'):04X}", f"{ord('题'):04X}"})
        self.assertLessEqual({f"{ord(char):04X}" for char in "正文标题甲乙"}, codes(body))


if __name__ == "__main__":
    unittest.main()
