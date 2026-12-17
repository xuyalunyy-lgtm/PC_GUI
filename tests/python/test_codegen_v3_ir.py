#!/usr/bin/env python3
"""Generator API v3 typed IR + capability registry tests (default generate path unchanged)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import BindingKind, EventAction, EventKind, LayoutKind, PreviewOpcode, StylePart, WidgetKind
from codegen.v3.lower import lower_project, parse_size
from codegen.v3.types import Color, ContentSize, EventActionSet, PercentSize, PixelSize
from ui_productivity import generate


ROOT = Path(__file__).resolve().parents[2]
GOLDEN_EXTENDED = ROOT / "tests" / "golden" / "v1" / "lvgl_extended" / "_dsl.json"


class CodegenV3IrTests(unittest.TestCase):
    def test_registry_covers_create_and_preview(self) -> None:
        DEFAULT_REGISTRY.ensure_c_and_preview()
        label = DEFAULT_REGISTRY.get(WidgetKind.LABEL)
        self.assertEqual(label.creator, "lv_label_create")
        self.assertIn(PreviewOpcode.CREATE, label.preview_opcodes)
        self.assertIn(PreviewOpcode.SET_TEXT, label.preview_opcodes)
        self.assertIn(BindingKind.TEXT, label.supported_bindings)

    def test_parse_size_variants(self) -> None:
        self.assertEqual(parse_size(120), PixelSize(120))
        self.assertEqual(parse_size("50%"), PercentSize(50.0))
        self.assertIsInstance(parse_size("content"), ContentSize)

    def test_lower_rejects_unknown_widget_type(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [{"id": "x", "type": "not_a_widget", "x": 0, "y": 0, "width": 10, "height": 10}]}],
        }
        with self.assertRaises(ValueError) as ctx:
            lower_project(spec)
        self.assertIn("unsupported widget type", str(ctx.exception))

    def test_lower_rejects_unsupported_event(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [{
                    "id": "title",
                    "type": "label",
                    "text": "Hi",
                    "x": 0, "y": 0, "width": 40, "height": 20,
                    "events": {"pressed": {"action": "callback", "name": "on_press"}},
                }],
            }],
        }
        with self.assertRaises(ValueError) as ctx:
            lower_project(spec)
        self.assertIn("does not support event", str(ctx.exception))

    def test_lower_rejects_unsupported_binding(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [{
                    "id": "title",
                    "type": "label",
                    "text": "Hi",
                    "x": 0, "y": 0, "width": 40, "height": 20,
                    "binding": {"value": "progress"},
                }],
            }],
        }
        with self.assertRaises(ValueError) as ctx:
            lower_project(spec)
        self.assertIn("does not support binding", str(ctx.exception))

    def test_lower_typed_ir_has_no_mutable_dicts(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "model": {"progress": "60"},
            "pages": [{
                "name": "main",
                "widgets": [
                    {
                        "id": "switch",
                        "type": "switch",
                        "x": 0, "y": 0, "width": 40, "height": 20,
                        "checked": True,
                        "binding": {"checked": "feature_enabled"},
                        "events": {
                            "clicked": {
                                "action": "set",
                                "target": "progress",
                                "property": "value",
                                "value": 75,
                            }
                        },
                    },
                    {
                        "id": "progress",
                        "type": "bar",
                        "x": 0, "y": 24, "width": "80%", "height": 18,
                        "value": 60,
                        "styles": [{"part": "indicator", "state": "default", "props": {"bg_color": "#3478C9"}}],
                    },
                    {
                        "id": "go",
                        "type": "button",
                        "text": "OK",
                        "x": 0, "y": 48, "width": 64, "height": 28,
                    },
                ],
            }],
        }
        ir = lower_project(spec)
        self.assertEqual(ir.generator_api_version, 3)
        self.assertIsInstance(ir.model, tuple)
        page = ir.pages[0]
        by_id = {w.object_id: w for w in page.widgets}
        self.assertEqual(by_id["switch"].c_ident, "switch_widget")
        self.assertEqual(by_id["switch"].kind, WidgetKind.SWITCH)
        self.assertEqual(by_id["switch"].events[0].kind, EventKind.CLICKED)
        self.assertEqual(by_id["switch"].events[0].action, EventAction.SET)
        self.assertIsInstance(by_id["switch"].events[0].payload, EventActionSet)
        self.assertEqual(by_id["progress"].width, PercentSize(80.0))
        style = by_id["progress"].style_props[0]
        self.assertEqual(style.part, StylePart.INDICATOR)
        self.assertIsInstance(style.value, Color)
        self.assertEqual(style.value.rgb, 0x3478C9)
        self.assertIsNotNone(by_id["go"].button_label_ident)
        # Mutating nested structures must fail (frozen dataclasses).
        with self.assertRaises(Exception):
            by_id["switch"].events = ()  # type: ignore[misc]

    def test_lower_extended_golden_dsl(self) -> None:
        if not GOLDEN_EXTENDED.is_file():
            self.skipTest("extended golden missing")
        spec = json.loads(GOLDEN_EXTENDED.read_text(encoding="utf-8"))
        ir = lower_project(spec)
        root = next(w for w in ir.pages[0].widgets if w.object_id == "root")
        self.assertEqual(root.layout_kind, LayoutKind.FLEX)
        self.assertIsNotNone(root.layout)

    def test_default_generate_still_uses_v2_tree(self) -> None:
        import tempfile

        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [{"id": "title", "type": "label", "text": "Hi", "x": 0, "y": 0, "width": 40, "height": 20}]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            # Default LVGL 9 path remains Generator API v2 filenames.
            self.assertTrue((out / "pages" / "ui_page_main.c").is_file())
            self.assertTrue((out / "ui_generated.h").is_file())
            text = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
            self.assertNotIn("struct {\n    lv_obj_t *title;\n} widgets;", text)

    def test_external_control_v3_emits_direct_ui_api_without_data_point(self) -> None:
        import tempfile

        spec = {
            "project": "external_api", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 100, "height": 80}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "title", "type": "label", "text": "Hi", "style": {"font_size": 18},
                 "external_control": {"properties": ["text"]}},
                {"id": "hero", "type": "image", "asset": "placeholder.png"},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=3)
            header = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
            source = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            styles = (out / "ui_styles.c").read_text(encoding="utf-8")
            cmake = (out / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("ui_page_main_title_set_text", header)
        self.assertNotIn("ui_page_main_title_set_visible", header)
        self.assertIn("lv_label_set_text(page->widgets.title, value)", source)
        self.assertIn("#if defined(LV_FONT_MONTSERRAT_18) && LV_FONT_MONTSERRAT_18", styles)
        self.assertNotIn("&ui_project_font_18", styles)
        self.assertIn("dependencies/lvgl_assets/ui_img_placeholder.c", cmake)
        self.assertNotIn("device.", header + source)

    def test_generate_v3_emits_nested_widgets_and_lifecycle(self) -> None:
        import tempfile

        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "title", "type": "label", "text": "Hi", "x": 0, "y": 0, "width": 40, "height": 20},
                    {
                        "id": "go",
                        "type": "button",
                        "text": "OK",
                        "x": 0, "y": 30, "width": 64, "height": 28,
                        "events": {"clicked": {"action": "set", "target": "title", "property": "text", "value": "Done"}},
                    },
                ],
            }],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=3)
            header = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
            source = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            router = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
            router_h = (out / "router" / "ui_router.h").read_text(encoding="utf-8")
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["generator_api_version"], 3)
            self.assertIn("} widgets;", header)
            self.assertIn("} internal;", header)
            self.assertIn("bool initialized;", header)
            self.assertIn("ui_page_main_show", header)
            self.assertIn("page->widgets.title", source)
            self.assertIn("page->internal.go_label", source)
            self.assertIn("lv_label_set_text(page->widgets.title", source)
            self.assertIn("LV_OBJ_FLAG_HIDDEN", source)
            self.assertIn("UI_PAGE_LIFECYCLE_CREATE", source)
            self.assertNotIn("UI_PAGE_LIFECYCLE_SHOW", source.split("ui_page_main_show")[0])
            self.assertIn("ui_project_init", router_h)
            self.assertIn("slots[UI_ROUTER_PAGE_SLOTS]", router_h)
            self.assertNotIn("calloc", router)
            self.assertNotIn("malloc", router)
            self.assertNotIn("free(", router)
            self.assertIn("pending", router)
            self.assertIn("ui_router_show_page", router)
            self.assertIn("context_budget", manifest)
            self.assertEqual(manifest["wasm_preview"]["status"], "emitter_ready")
            self.assertTrue((out / "user" / "v2_to_v3_migration_report.json").is_file())
            self.assertTrue((out / "preview" / "preview_program.json").is_file())

    def test_generate_v3_emits_every_validated_set_property(self) -> None:
        import tempfile

        spec = {
            "project": "event_set", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 120}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "show", "type": "button", "events": {"clicked": {"action": "set", "target": "title", "property": "visible", "value": True}}},
                {"id": "check", "type": "button", "events": {"clicked": {"action": "set", "target": "enabled", "property": "checked", "value": True}}},
                {"id": "range_set", "type": "button", "events": {"clicked": {"action": "set", "target": "level", "property": "value", "value": 42}}},
                {"id": "text_set", "type": "button", "events": {"clicked": {"action": "set", "target": "title", "property": "text", "value": "Done"}}},
                {"id": "fade", "type": "button", "events": {"clicked": {"action": "set", "target": "title", "property": "opa", "value": 128}}},
                {"id": "title", "type": "label", "text": "Before"},
                {"id": "enabled", "type": "switch"},
                {"id": "level", "type": "slider", "value": 0},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=3)
            source = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("lv_obj_remove_flag(page->widgets.title, LV_OBJ_FLAG_HIDDEN);", source)
            self.assertIn("lv_obj_add_state(page->widgets.enabled, LV_STATE_CHECKED);", source)
            self.assertIn("lv_slider_set_value(page->widgets.level, 42, LV_ANIM_OFF);", source)
            self.assertIn('lv_label_set_text_static(page->widgets.title, "Done");', source)
            self.assertIn("lv_obj_set_style_opa(page->widgets.title, 128, LV_PART_MAIN);", source)

    def test_generate_v3_preserves_runtime_state_when_router_rebuilds_a_page(self) -> None:
        import tempfile

        spec = {
            "project": "runtime_state", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 120}, "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [
                    {"id": "enabled", "type": "switch"},
                    {"id": "level", "type": "slider", "value": 25},
                    {"id": "entry", "type": "textarea", "text": "draft"},
                    {"id": "go", "type": "button", "text": "Next",
                     "events": {"clicked": {"action": "navigate", "page": "details"}}},
                ]},
                {"name": "details", "widgets": [
                    {"id": "back", "type": "button", "text": "Back",
                     "events": {"clicked": {"action": "back"}}},
                ]},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=3)
            header = (out / "pages" / "ui_page_home.h").read_text(encoding="utf-8")
            page_source = (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
            router = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
            router_header = (out / "router" / "ui_router.h").read_text(encoding="utf-8")
            self.assertIn("ui_page_home_runtime_state_t", header)
            self.assertIn("bool restoring_runtime_state;", header)
            self.assertIn("ui_page_home_capture_runtime_state", page_source)
            self.assertIn("lv_slider_get_value(page->widgets.level)", page_source)
            self.assertIn("lv_textarea_get_text(page->widgets.entry)", page_source)
            self.assertIn("page->restoring_runtime_state", page_source)
            self.assertIn("struct {\n        ui_page_home_runtime_state_t home;", router_header)
            self.assertIn("} runtime;", router_header)
            self.assertIn("ui_router_capture_active(router);", router)
            self.assertIn("ui_router_restore_page(router, page, slot);", router)


    def test_generate_v3_embeds_component_context(self) -> None:
        import tempfile

        spec = json.loads(GOLDEN_EXTENDED.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=3)
            page_h = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
            page_c = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            comp_h = (out / "components" / "ui_component_status_card.h").read_text(encoding="utf-8")
            self.assertIn("} components;", page_h)
            self.assertIn("ui_component_status_card_t card;", page_h)
            self.assertIn("ui_component_status_card_init(&page->components.card", page_c)
            self.assertIn("ui_component_status_card_t", comp_h)
            self.assertIn("ui_component_status_card_init", comp_h)
            self.assertIn("comp->widgets.", (out / "components" / "ui_component_status_card.c").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
