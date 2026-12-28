#!/usr/bin/env python3
"""Layout engine + workspace persistence tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from domain.layout_engine import compare_geometry, resolve_page_layout
from application.canvas_scene import resolve_geometry


class LayoutEngineTests(unittest.TestCase):
    def test_fixed_page_geometry_matches_general_layout(self) -> None:
        widgets = [
            {"id": "b", "type": "button", "x": -7, "width": 80, "height": 24},
            {"id": "a", "type": "label", "y": 80, "width": -1, "height": 0},
        ]
        project = {"screen": {"width": 320, "height": 240}, "pages": [{"name": "main", "widgets": widgets}]}
        with mock.patch("domain.layout_engine._content_size", side_effect=AssertionError):
            fixed = resolve_page_layout(project)
        self.assertEqual(list(fixed.widgets), ["b", "a"])
        self.assertEqual(fixed.as_dict()["a"], {"x": 0, "y": 80, "w": 0, "h": 0})
        widgets[1]["y"] = "80"
        self.assertEqual(resolve_page_layout(project), fixed)
        widgets[1].update(parent="b", y="50%", width="50%", height="content")
        child = resolve_page_layout(project).widgets["a"]
        self.assertEqual((child.x, child.y, child.w, child.mode), (-7, 12, 40, "content"))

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

    def test_nested_layout_preserves_source_order_and_absolute_baseline(self) -> None:
        project = {
            "screen": {"width": 300, "height": 200},
            "pages": [{"name": "main", "widgets": [
                {"id": "leaf", "type": "label", "parent": "loose", "x": 4, "y": 6,
                 "width": "50%", "height": "content"},
                {"id": "z_first", "type": "label", "parent": "grid", "width": 10, "height": 10},
                {"id": "spacer", "type": "label", "parent": "outer", "width": 30, "height": 10},
                {"id": "outer", "type": "container", "x": 10, "y": 20, "width": 200, "height": 120,
                 "layout": {"type": "flex", "flow": "row"}},
                {"id": "loose", "type": "container", "parent": "outer", "x": 120, "y": 30,
                 "width": 40, "height": 50},
                {"id": "grid", "type": "container", "parent": "outer", "x": 55, "y": 9,
                 "width": "50%", "height": 50, "layout": {"type": "grid", "columns": [1, 3]}},
                {"id": "a_second", "type": "label", "parent": "grid", "width": 10, "height": 10,
                 "grid": {"row": 1}},
            ]}],
        }

        snap = resolve_page_layout(project)

        self.assertEqual(list(snap.widgets), ["outer", "spacer", "loose", "leaf", "grid", "z_first", "a_second"])
        self.assertEqual(snap.as_dict(), {
            "outer": {"x": 10, "y": 20, "w": 200, "h": 120},
            "spacer": {"x": 10, "y": 20, "w": 30, "h": 10},
            "loose": {"x": 40, "y": 20, "w": 40, "h": 50},
            "leaf": {"x": 134, "y": 56, "w": 20, "h": 26},
            "grid": {"x": 80, "y": 20, "w": 100, "h": 50},
            "z_first": {"x": 80, "y": 20, "w": 10, "h": 10},
            "a_second": {"x": 105, "y": 45, "w": 10, "h": 10},
        })
        self.assertEqual(snap.widgets["leaf"].mode, "content")
        self.assertEqual(snap.widgets["grid"].mode, "flex")
        self.assertEqual(snap.widgets["a_second"].mode, "grid")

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
        from application.editor_service import EditorService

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
            with mock.patch("application.editor_service.SETTINGS_PATH", settings):
                app = EditorService()
                self.assertEqual(app._workspace_layout["layout_version"], 2)
                self.assertEqual(app._workspace_layout["left_width"], 240)
                self.assertEqual(app._workspace_layout["right_width"], 300)
                self.assertFalse(app._workspace_layout["right_collapsed"])
                saved = json.loads(settings.read_text(encoding="utf-8"))
                self.assertFalse(saved["workspace_layout"]["right_collapsed"])

    def test_workspace_layout_persists(self) -> None:
        from application.editor_service import EditorService
        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            with mock.patch("application.editor_service.SETTINGS_PATH", settings):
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
