"""Tests for drop-at-coordinates add_widget and New Project Wizard backend support."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from application.project_starters import starter_choices, starter_project


class PaletteDropAndProjectWizardTests(unittest.TestCase):
    def test_add_widget_with_drop_coordinates_places_on_canvas_and_nests_in_container(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                    # Drop a container at (40, 32)
                    res1 = svc.handle_command({
                        "name": "add_widget",
                        "payload": {"widget_type": "container", "x": 40, "y": 32},
                    })
                    self.assertTrue(res1["ok"])
                    widgets = svc.read_spec()["pages"][0]["widgets"]
                    self.assertEqual(len(widgets), 1)
                    cont = widgets[0]
                    self.assertEqual(cont["type"], "container")
                    self.assertEqual((cont["x"], cont["y"]), (40, 32))

                    # Drop a button inside the container bounds -> should nest with relative coordinates!
                    res2 = svc.handle_command({
                        "name": "add_widget",
                        "payload": {"widget_type": "button", "x": 64, "y": 56},
                    })
                    self.assertTrue(res2["ok"])
                    widgets = svc.read_spec()["pages"][0]["widgets"]
                    self.assertEqual(len(widgets), 2)
                    btn = widgets[1]
                    self.assertEqual(btn["type"], "button")
                    self.assertEqual(btn.get("parent"), cont["id"])
                    self.assertEqual((btn["x"], btn["y"]), (24, 24))
                finally:
                    svc._closing = True

    def test_starter_project_applies_custom_name_dimensions_and_lvgl_release(self) -> None:
        choices = starter_choices()
        self.assertTrue(all("width" in c and "height" in c for c in choices))

        spec = starter_project(
            "industrial",
            project_name="motor_hmi",
            width=800,
            height=480,
            lvgl_release="8.4.0",
        )
        self.assertEqual(spec["project"], "motor_hmi")
        self.assertEqual(spec["screen"]["width"], 800)
        self.assertEqual(spec["screen"]["height"], 480)
        self.assertEqual(spec["lvgl_release"], "8.4.0")
        self.assertEqual(spec["lvgl_version"], "8")

        blank = starter_project("blank", project_name="tiny_screen", width=160, height=128, lvgl_release="9.5.0")
        self.assertEqual(blank["project"], "tiny_screen")
        self.assertEqual((blank["screen"]["width"], blank["screen"]["height"]), (160, 128))
        self.assertEqual(blank["lvgl_release"], "9.5.0")

    def test_command_new_project_wizard_remembers_board_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    res = svc.handle_command({
                        "name": "new_project",
                        "payload": {
                            "discard": True,
                            "starter": "portable",
                            "project_name": "handheld_ui",
                            "width": 480,
                            "height": 320,
                            "lvgl_release": "8.4.0",
                            "board_target": "esp_idf",
                        },
                    })
                    self.assertTrue(res["ok"])
                    spec = svc.read_spec()
                    self.assertEqual(spec["project"], "handheld_ui")
                    self.assertEqual((spec["screen"]["width"], spec["screen"]["height"]), (480, 320))
                    self.assertEqual(spec["lvgl_release"], "8.4.0")
                    prefs = svc.last_export_settings
                    self.assertEqual(prefs.get("board_target"), "esp_idf")
                finally:
                    svc._closing = True


if __name__ == "__main__":
    unittest.main()
