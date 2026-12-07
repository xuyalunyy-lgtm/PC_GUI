#!/usr/bin/env python3
"""Tests for instant canvas scene generation."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from application.canvas_scene import build_scene


ROOT = Path(__file__).resolve().parents[2]


class CanvasSceneTests(unittest.TestCase):
    def test_dashboard_nodes(self) -> None:
        spec = json.loads((ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8"))
        scene = build_scene(spec, selected_ids=["temperature"] if False else [])
        self.assertGreaterEqual(scene["screen"]["width"], 1)
        self.assertGreaterEqual(len(scene["nodes"]), 1)
        ids = {node["id"] for node in scene["nodes"]}
        self.assertTrue(ids)

    def test_styles_and_selection(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 200, "height": 120, "bg_color": "#112233"},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "title", "type": "label", "text": "Hi", "x": 4, "y": 4, "width": 80, "height": 24,
                     "style": {"bg_color": "#ff0000", "text_color": "#ffffff", "font_size": 18, "radius": 6, "opa": 200}},
                    {"id": "knob", "type": "slider", "x": 10, "y": 40, "width": 120, "height": 20, "min_value": 0, "max_value": 100, "value": 40,
                     "style": {"indicator_color": "#00ff00", "knob_color": "#ffffff"}},
                    {"id": "sw", "type": "switch", "x": 10, "y": 70, "width": 48, "height": 24, "checked": True},
                    {"id": "arc", "type": "arc", "x": 80, "y": 60, "width": 60, "height": 60, "value": 70},
                ],
            }],
        }
        scene = build_scene(spec, selected_ids=["title"], layout_assist=True, grid_enabled=True, grid_size=8)
        self.assertEqual(scene["screen"]["bg_color"], "#112233")
        by_id = {node["id"]: node for node in scene["nodes"]}
        self.assertTrue(by_id["title"]["selected"])
        self.assertEqual(by_id["title"]["style"]["bg_color"], "#ff0000")
        self.assertAlmostEqual(by_id["title"]["style"]["opa"], 200 / 255, places=3)
        self.assertEqual(by_id["knob"]["type"], "slider")
        self.assertEqual(by_id["sw"]["checked"], True)
        self.assertTrue(scene["layout_assist"])
        self.assertTrue(scene["grid"]["enabled"])

    def test_percent_and_content_size(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 200, "height": 100},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "box", "type": "container", "x": 0, "y": 0, "width": "50%", "height": "content"},
                    {"id": "child", "type": "label", "parent": "box", "text": "abc", "x": 2, "y": 2, "width": "content", "height": 20},
                ],
            }],
        }
        scene = build_scene(spec)
        by_id = {node["id"]: node for node in scene["nodes"]}
        self.assertEqual(by_id["box"]["w"], 100)
        self.assertGreaterEqual(by_id["child"]["w"], 24)
        self.assertEqual(by_id["child"]["x"], 2)
        self.assertEqual(by_id["child"]["y"], 2)

    def test_flex_layout_metadata_preserved(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 200, "height": 100},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [{
                    "id": "row",
                    "type": "container",
                    "x": 0,
                    "y": 0,
                    "width": 180,
                    "height": 80,
                    "layout": {"type": "flex", "flow": "row", "main_place": "start"},
                }],
            }],
        }
        scene = build_scene(spec)
        self.assertEqual(scene["nodes"][0]["layout"]["type"], "flex")


if __name__ == "__main__":
    unittest.main()
