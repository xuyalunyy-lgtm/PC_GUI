#!/usr/bin/env python3
"""专业编辑能力：组件作用域、多选属性、吸附/穿透相关契约。"""
from __future__ import annotations

import unittest
from pathlib import Path

from application.canvas_scene import build_scene
from application.editor_service import EditorService


ROOT = Path(__file__).resolve().parents[2]


class ProfessionalEditTests(unittest.TestCase):
    def test_component_edit_scope_scene(self) -> None:
        spec = {
            "schema_version": 2,
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "components": [{
                "name": "status_card",
                "width": 130,
                "height": 42,
                "widgets": [
                    {"id": "caption", "type": "label", "text": "Hi", "x": 8, "y": 10, "width": 80, "height": 20},
                ],
            }],
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "card", "type": "component", "component": "status_card", "x": 10, "y": 10, "width": 130, "height": 42},
                ],
            }],
        }
        scene = build_scene(
            spec,
            edit_scope={"kind": "component", "name": "status_card", "instance_id": "card", "label": "组件 status_card"},
        )
        self.assertEqual(scene["page"], "组件 status_card")
        self.assertEqual(len(scene["nodes"]), 1)
        self.assertEqual(scene["nodes"][0]["id"], "caption")
        self.assertEqual(scene["edit_scope"]["name"], "status_card")

    def test_enter_exit_component_scope(self) -> None:
        service = EditorService.__new__(EditorService)
        # 最小化构造：只初始化作用域相关字段。
        service._edit_scope = None
        service.selected_ids = ["card"]
        service.selected_widget = "card"
        service.current_page = "main"
        service.run_mode = False
        service.status = type("S", (), {"configure": lambda self, **kw: None, "cget": lambda self, *_: ""})()
        service._document = type("D", (), {"spec": {
            "schema_version": 2,
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "components": [{
                "name": "status_card",
                "width": 130,
                "height": 42,
                "widgets": [{"id": "caption", "type": "label", "text": "Hi", "x": 0, "y": 0, "width": 40, "height": 20}],
            }],
            "pages": [{"name": "main", "widgets": [
                {"id": "card", "type": "component", "component": "status_card", "x": 0, "y": 0, "width": 130, "height": 42},
            ]}],
        }, "revision": 1, "replace": lambda self, spec: setattr(self, "spec", spec)})()
        service.editor = type("E", (), {"delete": lambda *a, **k: None, "insert": lambda *a, **k: None})()
        service.grid_enabled = type("B", (), {"get": lambda self: False})()
        service.grid_size_var = type("V", (), {"get": lambda self: "8"})()
        service.screen_width = type("E", (), {"get": lambda self: "320"})()
        service.screen_height = type("E", (), {"get": lambda self: "240"})()
        service._layout_assist = False
        service._preview_display_mode = "wasm"
        service._run_focus_id = None
        service._canvas_host = None
        service._dirty = False
        service._set_dirty = lambda *_: None
        service.render_preview = lambda *a, **k: None
        service._push_history = lambda: None
        service._update_property_panel = lambda: None

        service.enter_component_scope("card")
        self.assertEqual(service._edit_scope["name"], "status_card")
        widgets = service._active_widgets(service._document.spec)
        self.assertEqual(widgets[0]["id"], "caption")
        self.assertTrue(service.exit_edit_scope())
        self.assertIsNone(service._edit_scope)
        self.assertEqual(service.selected_widget, "card")

    def test_property_sources_and_mixed(self) -> None:
        service = EditorService.__new__(EditorService)
        widget = {
            "id": "a",
            "type": "label",
            "text": "hello",
            "x": 1,
            "style": {"bg_color": "#112233", "radius": 4},
        }
        sources = EditorService._property_sources_for(service, widget)
        self.assertEqual(sources["text"], "DSL")
        self.assertEqual(sources["bg_color"], "style")
        self.assertEqual(sources["radius"], "style")
        self.assertEqual(sources["visible"], "默认")

        service.selected_ids = ["a", "b"]
        service.selected_widget = "a"
        service._active_widgets = lambda spec: [
            {"id": "a", "type": "label", "text": "one", "x": 1},
            {"id": "b", "type": "label", "text": "two", "x": 1},
        ]
        mixed = service._mixed_property_fields({})
        self.assertIn("text", mixed)
        self.assertNotIn("x", mixed)

    def test_interact_contracts(self) -> None:
        interact = (ROOT / "canvas_web" / "interact.js").read_text(encoding="utf-8")
        renderer = (ROOT / "canvas_web" / "renderer.js").read_text(encoding="utf-8")
        inspector = (ROOT / "canvas_web" / "inspector_panel.js").read_text(encoding="utf-8")
        self.assertIn("pierceSelect", interact)
        self.assertIn("enter_component", interact)
        self.assertIn("applySmartSnap", interact)
        self.assertIn("updateTransformHud", interact)
        self.assertIn("exit_scope", interact)
        self.assertIn("updateSnapGuides", renderer)
        self.assertIn("updateEditScope", renderer)
        self.assertIn("is-mixed", inspector)
        self.assertIn("dataset.valueSource", inspector)
        self.assertIn("component-props", inspector)


if __name__ == "__main__":
    unittest.main()
