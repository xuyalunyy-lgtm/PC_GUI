"""Phase D tests: non-destructive canvas state style preview and animation delay/easing codegen & timeline."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from codegen.api import generate
from domain.project import validate_spec


class PhaseDStatePreviewAndTimelineTests(unittest.TestCase):
    def test_state_preview_renders_pressed_style_without_mutating_saved_spec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "button", "x": 16, "y": 16}})
                    wid = svc.read_spec()["pages"][0]["widgets"][0]["id"]

                    # Give button distinct default vs pressed bg_color
                    spec = svc.read_spec()
                    spec["pages"][0]["widgets"][0]["style"] = {"bg_color": "#2196F3"}
                    spec["pages"][0]["widgets"][0]["styles"] = [{"part": "main", "state": "pressed", "props": {"bg_color": "#FF3300"}}]
                    svc._write_spec_to_editor(spec)
                    svc.selected_ids = [wid]
                    rev_before = svc._document.revision

                    # Enable pressed state preview on canvas
                    res = svc.handle_command({"name": "set_preview_state", "payload": {"state": "pressed"}})
                    self.assertTrue(res["ok"])
                    self.assertEqual(svc.preview_state_mode, "pressed")
                    # Document revision and stored style MUST NOT change!
                    self.assertEqual(svc._document.revision, rev_before)
                    self.assertEqual(svc.read_spec()["pages"][0]["widgets"][0]["style"]["bg_color"], "#2196F3")

                    # Preview scene node renders pressed bg_color!
                    scene = svc.build_preview_scene(include_program=False)
                    btn_node = next(n for n in scene["nodes"] if n["id"] == wid)
                    self.assertEqual(btn_node["style"]["bg_color"], "#FF3300")

                    # Returning to default restores default appearance
                    svc.handle_command({"name": "set_preview_state", "payload": {"state": "default"}})
                    scene_default = svc.build_preview_scene(include_program=False)
                    btn_default = next(n for n in scene_default["nodes"] if n["id"] == wid)
                    self.assertEqual(btn_default["style"]["bg_color"], "#2196F3")
                finally:
                    svc._closing = True

    def test_animation_delay_and_easing_validate_codegen_v2_v3_and_ui_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = {
                "project": "tl_demo",
                "framework": "lvgl",
                "lvgl_version": "9",
                "lvgl_release": "9.5.0",
                "screen": {"width": 320, "height": 240},
                "initial_page": "main",
                "pages": [{"name": "main", "widgets": [
                    {
                        "id": "card",
                        "type": "button",
                        "text": "启动",
                        "x": 24,
                        "y": 24,
                        "width": 120,
                        "height": 44,
                        "animation": {
                            "entry": "slide_left",
                            "delay_ms": 180,
                            "duration_ms": 360,
                            "easing": "overshoot",
                        },
                    }
                ]}],
            }
            validate_spec(spec)

            # v2 codegen emits ui_object_enter_ex with delay 180 and lv_anim_path_overshoot
            out_v2 = root / "gen_v2"
            generate({**spec, "generator_api_version": 2}, out_v2)
            c_v2 = (out_v2 / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("ui_object_enter_ex(page->card, UI_MOVE_LEFT, 360, 24, 180, lv_anim_path_overshoot);", c_v2)
            motion_h = (out_v2 / "ui_motion.h").read_text(encoding="utf-8")
            self.assertIn("ui_object_enter_ex", motion_h)

            # v3 codegen emits identical ui_object_enter_ex
            out_v3 = root / "gen_v3"
            generate({**spec, "generator_api_version": 3}, out_v3)
            c_v3 = (out_v3 / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("ui_object_enter_ex(page->widgets.card, UI_MOVE_LEFT, 360, 24, 180, lv_anim_path_overshoot);", c_v3)

            # Invalid easing rejected
            bad = {**spec, "pages": [{"name": "main", "widgets": [{**spec["pages"][0]["widgets"][0], "animation": {"entry": "fade", "easing": "invalid"}}]}]}
            with self.assertRaises(ValueError):
                validate_spec(bad)


if __name__ == "__main__":
    unittest.main()
