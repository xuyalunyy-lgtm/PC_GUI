#!/usr/bin/env python3
"""Static checks for the offline canvas renderer package."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from canvas_scene import build_scene


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "canvas_web"


class CanvasWebRendererTests(unittest.TestCase):
    def test_renderer_covers_gallery_types(self) -> None:
        renderer = (WEB / "renderer.js").read_text(encoding="utf-8")
        for widget_type in (
            "slider", "bar", "switch", "arc", "checkbox", "dropdown", "roller",
            "textarea", "keyboard", "chart", "spinner", "button", "led",
        ):
            self.assertIn(widget_type, renderer)

    def test_interact_has_run_mode(self) -> None:
        interact = (WEB / "interact.js").read_text(encoding="utf-8")
        self.assertIn("run_mode", interact)
        self.assertIn("type: \"toggle\"", interact)

    def test_indicator_styles_flow_into_scene(self) -> None:
        spec = {
            "framework": "lvgl",
            "screen": {"width": 200, "height": 80},
            "pages": [{"name": "main", "widgets": [{
                "id": "vol", "type": "slider", "x": 0, "y": 0, "width": 120, "height": 20, "value": 40,
                "styles": [
                    {"part": "indicator", "props": {"bg_color": "#00aa00"}},
                    {"part": "knob", "props": {"bg_color": "#eeeeee"}},
                ],
            }]}],
        }
        scene = build_scene(spec)
        node = scene["nodes"][0]
        self.assertEqual(node["style"]["indicator_color"], "#00aa00")
        self.assertEqual(node["style"]["knob_color"], "#eeeeee")

    def test_editor_shell_exists(self) -> None:
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "editor.css").read_text(encoding="utf-8")
        js = (WEB / "editor.js").read_text(encoding="utf-8")
        renderer = (WEB / "renderer.js").read_text(encoding="utf-8")
        self.assertIn("id=\"toolbar\"", html)
        self.assertIn("editor.js", html)
        self.assertIn("id=\"stage-slot\"", html)
        self.assertIn("id=\"page-list\"", html)
        self.assertIn("id=\"widget-list\"", html)
        self.assertIn("id=\"props\"", html)
        self.assertIn("id=\"dsl\"", html)
        self.assertIn("side-tabs", html)
        self.assertIn("id=\"props-pane\"", html)
        self.assertIn(".side-panel.is-open", css)
        self.assertIn("minmax(0, 1fr)", css)
        self.assertIn("bindLayerTabs", js)
        self.assertNotIn("max-height: 140px", css)
        self.assertIn("stage-slot", renderer)
        self.assertIn("onUiState", js)
        self.assertIn("open_example", js)
        self.assertIn("start_simulator", js)


if __name__ == "__main__":
    unittest.main()
