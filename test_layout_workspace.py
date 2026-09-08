#!/usr/bin/env python3
"""Layout engine + workspace persistence tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from layout_engine import compare_geometry, resolve_page_layout
from canvas_scene import resolve_geometry


class LayoutEngineTests(unittest.TestCase):
    def test_absolute_and_percent(self) -> None:
        project = {
            "framework": "lvgl",
            "screen": {"width": 200, "height": 100},
            "pages": [{"name": "main", "widgets": [
                {"id": "a", "type": "label", "x": 10, "y": 20, "width": "50%", "height": 30, "text": "A"},
            ]}],
            "initial_page": "main",
        }
        snap = resolve_page_layout(project)
        self.assertEqual(snap.widgets["a"].w, 100)
        self.assertEqual(snap.widgets["a"].x, 10)
        geom = resolve_geometry(project["pages"][0], 200, 100)
        self.assertEqual(geom["a"]["w"], 100)

    def test_flex_places_children(self) -> None:
        project = {
            "framework": "lvgl",
            "screen": {"width": 300, "height": 200},
            "pages": [{"name": "main", "widgets": [
                {"id": "box", "type": "container", "x": 0, "y": 0, "width": 200, "height": 80,
                 "layout": {"type": "flex", "flow": "row"}},
                {"id": "c1", "type": "button", "parent": "box", "x": 0, "y": 0, "width": 40, "height": 20, "text": "1"},
                {"id": "c2", "type": "button", "parent": "box", "x": 0, "y": 0, "width": 40, "height": 20, "text": "2"},
            ]}],
            "initial_page": "main",
        }
        snap = resolve_page_layout(project)
        self.assertEqual(snap.widgets["c1"].mode, "flex")
        self.assertEqual(snap.widgets["c1"].x, 0)
        self.assertEqual(snap.widgets["c2"].x, 40)

    def test_compare_geometry_tolerance(self) -> None:
        project = {
            "framework": "lvgl",
            "screen": {"width": 100, "height": 80},
            "pages": [{"name": "main", "widgets": [
                {"id": "a", "type": "label", "x": 1, "y": 2, "width": 10, "height": 10, "text": "A"},
            ]}],
            "initial_page": "main",
        }
        snap = resolve_page_layout(project)
        findings = compare_geometry(snap, {"a": {"x": 1, "y": 2, "w": 10, "h": 20}})
        self.assertTrue(findings)


class WorkspacePersistTests(unittest.TestCase):
    def test_legacy_layout_migrates_with_visible_inspector(self) -> None:
        from editor_service import EditorService

        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            settings.write_text(json.dumps({
                "workspace_layout": {
                    "left_width": 480,
                    "right_width": 300,
                    "left_collapsed": False,
                    "right_collapsed": True,
                    "zoom": 120,
                    "zoom_mode": "fit",
                }
            }), encoding="utf-8")
            with mock.patch("editor_service.SETTINGS_PATH", settings):
                app = EditorService()
                self.assertEqual(app._workspace_layout["layout_version"], 2)
                self.assertEqual(app._workspace_layout["left_width"], 240)
                self.assertEqual(app._workspace_layout["right_width"], 300)
                self.assertFalse(app._workspace_layout["right_collapsed"])
                saved = json.loads(settings.read_text(encoding="utf-8"))
                self.assertFalse(saved["workspace_layout"]["right_collapsed"])

    def test_workspace_layout_persists(self) -> None:
        from editor_service import EditorService
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            with mock.patch("editor_service.SETTINGS_PATH", settings):
                app = EditorService()
                result = app.handle_command({
                    "name": "set_workspace_layout",
                    "payload": {"left_width": 320, "right_collapsed": True, "zoom": 150, "zoom_mode": "manual"},
                })
                self.assertTrue(result["ok"], result)
                saved = json.loads(settings.read_text(encoding="utf-8"))
                self.assertEqual(saved["workspace_layout"]["left_width"], 320)
                self.assertTrue(saved["workspace_layout"]["right_collapsed"])
                app2 = EditorService()
                self.assertEqual(app2._workspace_layout["left_width"], 320)


if __name__ == "__main__":
    unittest.main()
