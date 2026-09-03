import json
import tempfile
import unittest
from pathlib import Path

from ui_productivity import component_code, generate, lvgl_code, validate_spec


class ExtendedLvglDslTests(unittest.TestCase):
    def spec(self):
        return {
            "schema_version": 2, "project": "extended", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 320, "height": 240}, "initial_page": "main", "model": {"temperature": 22}, "translations": {"en": {"enabled": "Enabled"}, "zh-CN": {"enabled": "启用"}},
            "pages": [{"name": "main", "widgets": [
                {"id": "root", "type": "container", "x": 0, "y": 0, "width": "100%", "height": "100%", "layout": {"type": "flex", "flow": "row_wrap", "row_gap": 4}},
                {"id": "grid_root", "type": "container", "parent": "root", "x": 0, "y": 0, "width": 120, "height": 50, "layout": {"type": "grid", "columns": ["1fr", "1fr"], "rows": ["content", "1fr"]}},
                {"id": "grid_label", "type": "label", "parent": "grid_root", "text": "Grid", "x": 0, "y": 0, "width": "content", "height": 20, "grid": {"column": 0, "row": 0}},
                {"id": "enabled", "type": "switch", "parent": "root", "x": 0, "y": 0, "width": 56, "height": 32, "checked": True, "binding": {"checked": "feature_enabled"}, "events": {"value_changed": {"action": "callback", "name": "enabled_changed"}, "clicked": {"action": "set", "target": "progress", "property": "value", "value": 75}}},
                {"id": "choice", "type": "dropdown", "parent": "root", "text": "One\nTwo", "x": 0, "y": 0, "width": 100, "height": 36, "styles": [{"part": "main", "state": "pressed", "props": {"bg_color": "#112233", "shadow_width": 4}}]},
                {"id": "progress", "type": "bar", "parent": "root", "x": 0, "y": 0, "width": "50%", "height": 16, "min_value": 0, "max_value": 100, "value": 60},
                {"id": "gauge", "type": "arc", "parent": "root", "x": 0, "y": 0, "width": 48, "height": 48, "value": 42},
                {"id": "roller", "type": "roller", "parent": "root", "text": "One\nTwo", "x": 0, "y": 0, "width": 80, "height": 60},
                {"id": "input", "type": "textarea", "parent": "root", "text": "Text", "x": 0, "y": 0, "width": 100, "height": 40},
                {"id": "keys", "type": "keyboard", "parent": "root", "target": "input", "x": 0, "y": 0, "width": 200, "height": 70},
                {"id": "items", "type": "list", "parent": "root", "x": 0, "y": 0, "width": 100, "height": 60},
                {"id": "data", "type": "table", "parent": "root", "x": 0, "y": 0, "width": 100, "height": 60},
                {"id": "tabs", "type": "tabview", "parent": "root", "x": 0, "y": 0, "width": 100, "height": 60},
                {"id": "tiles", "type": "tileview", "parent": "root", "x": 0, "y": 0, "width": 100, "height": 60},
                {"id": "plot", "type": "chart", "parent": "root", "x": 0, "y": 0, "width": 100, "height": 60},
                {"id": "scale", "type": "scale", "parent": "root", "x": 0, "y": 0, "width": 100, "height": 40},
                {"id": "meter", "type": "meter", "parent": "root", "x": 0, "y": 0, "width": 60, "height": 60},
                {"id": "busy", "type": "spinner", "parent": "root", "x": 0, "y": 0, "width": 30, "height": 30},
                {"id": "status", "type": "led", "parent": "root", "x": 0, "y": 0, "width": 20, "height": 20},
                {"id": "card", "type": "component", "component": "status_card", "props": {"title": "Live status"}, "parent": "root", "x": 0, "y": 0, "width": 120, "height": 48},
            ]}],
            "components": [{"name": "status_card", "width": 120, "height": 48, "props": {"title": "Status"}, "widgets": [{"id": "caption", "type": "label", "text": "{{title}}", "x": 4, "y": 4, "width": "content", "height": 20}]}],
        }

    def test_validates_and_generates_extended_widgets(self):
        spec = self.spec()
        validate_spec(spec)
        _, source = lvgl_code({"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": spec["screen"], "components": spec["components"], "widgets": spec["pages"][0]["widgets"]}, with_router=True)
        self.assertIn("lv_switch_create", source)
        self.assertIn("lv_dropdown_create", source)
        self.assertIn("lv_bar_create", source)
        self.assertIn("LV_LAYOUT_FLEX", source)
        self.assertIn("lv_obj_set_grid_dsc_array", source)
        self.assertIn("lv_obj_set_grid_cell", source)
        self.assertIn("LV_STATE_PRESSED", source)
        self.assertIn("LV_EVENT_VALUE_CHANGED", source)
        self.assertIn("lv_bar_set_value(progress, 75", source)
        self.assertIn("main_view_t", source)
        self.assertIn("main_apply_value", source)
        self.assertIn('"feature_enabled"', source)
        self.assertIn("main_register_group", source)
        self.assertIn("lv_keyboard_create", source)
        self.assertIn("ui_keyboard_bind_event", source)
        self.assertIn("LV_OBJ_FLAG_HIDDEN", source)
        self.assertIn("lv_font_montserrat_14", source)

    def test_delivery_is_platform_neutral(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = generate(self.spec(), Path(directory))
            manifest = json.loads((Path(directory) / "ui_manifest.json").read_text(encoding="utf-8"))
            cmake = (Path(directory) / "CMakeLists.txt").read_text(encoding="utf-8")
            self.assertTrue(paths)
            self.assertTrue((Path(directory) / "ui_manifest.json").is_file())
            self.assertFalse(manifest["input"]["requires_driver"])
            self.assertEqual(manifest["languages"], ["en", "zh-CN"])
            self.assertTrue((Path(directory) / "ui_strings.json").is_file())
            self.assertIn("no display, input or board dependency", cmake)

    def test_component_can_own_visual_children(self):
        spec = self.spec()
        _, source = component_code(spec, spec["components"][0])
        self.assertIn("caption = lv_label_create(content)", source)
        self.assertIn("comp_status_card_create_with_props", source)
        self.assertIn("props->title", source)


if __name__ == "__main__":
    unittest.main()
