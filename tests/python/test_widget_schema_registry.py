"""Cross-layer parity tests for the declarative widget schema registry."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import WidgetKind
from domain.focus import DEFAULT_FOCUSABLE
from domain.project import WIDGET_TYPES, external_control_properties
from domain.widget_schema import ALL_WIDGET_TYPES, WIDGET_SCHEMAS


ROOT = Path(__file__).resolve().parents[2]


class WidgetSchemaRegistryTests(unittest.TestCase):
    def test_schema_matches_domain_and_v3_capabilities(self) -> None:
        self.assertEqual(ALL_WIDGET_TYPES, WIDGET_TYPES)
        self.assertEqual(ALL_WIDGET_TYPES, {kind.value for kind in WidgetKind})
        self.assertEqual(ALL_WIDGET_TYPES, {kind.value for kind in DEFAULT_REGISTRY.kinds()})
        for kind in DEFAULT_REGISTRY.kinds():
            cap = DEFAULT_REGISTRY.get(kind)
            schema = WIDGET_SCHEMAS[kind.value]
            self.assertEqual(cap.focusable_default, schema.focusable_default, kind.value)
            self.assertEqual(cap.allows_children, schema.allows_children, kind.value)
            self.assertEqual(cap.supports_layout, schema.supports_layout, kind.value)
            if kind != WidgetKind.COMPONENT:
                self.assertEqual(cap.creator, schema.creator_v9, kind.value)

    def test_focusable_and_external_controls_driven_by_schema(self) -> None:
        self.assertEqual(
            DEFAULT_FOCUSABLE,
            {s.type_name for s in WIDGET_SCHEMAS.values() if s.focusable_default},
        )
        self.assertIn("text", external_control_properties("label"))
        self.assertIn("options", external_control_properties("dropdown"))
        self.assertIn("value", external_control_properties("slider"))
        self.assertIn("checked", external_control_properties("switch"))
        self.assertIn("asset", external_control_properties("image"))

    def test_js_widget_catalog_covers_every_schema_widget(self) -> None:
        catalog_js = (ROOT / "canvas_web" / "widget_catalog.js").read_text(encoding="utf-8")
        block = re.search(r"const WIDGET_TYPE_LABELS = \{(.*?)\};", catalog_js, re.S)
        self.assertIsNotNone(block)
        js_types = set(re.findall(r"\b([a-z_]+)\s*:", block.group(1)))
        missing = ALL_WIDGET_TYPES - js_types
        self.assertEqual(missing, set(), f"Missing in canvas_web/widget_catalog.js: {missing}")

    def test_editor_capabilities_cover_every_schema_widget(self) -> None:
        from application.editor_capabilities import build_capability_catalog

        catalog = build_capability_catalog()
        cap_widgets = catalog["widgets"]
        self.assertEqual(set(cap_widgets), ALL_WIDGET_TYPES)
        for type_name, schema in WIDGET_SCHEMAS.items():
            self.assertEqual(cap_widgets[type_name]["allows_children"], schema.allows_children, type_name)

    def test_wasm_preview_host_and_runtime_cover_every_schema_widget(self) -> None:
        host_h = (ROOT / "preview_wasm" / "kernel" / "preview_host.h").read_text(encoding="utf-8")
        enum_block = re.search(r"typedef enum \{(.*?)\} preview_widget_kind_t;", host_h, re.S)
        self.assertIsNotNone(enum_block)
        header_kinds = {name.lower() for name in re.findall(r"PREVIEW_WIDGET_([A-Z0-9_]+)", enum_block.group(1))}
        self.assertEqual(ALL_WIDGET_TYPES - header_kinds, set(), f"Missing in preview_host.h: {ALL_WIDGET_TYPES - header_kinds}")

        host_c = (ROOT / "preview_wasm" / "kernel" / "preview_host.c").read_text(encoding="utf-8")
        c_cases = {name.lower() for name in re.findall(r"case PREVIEW_WIDGET_([A-Z0-9_]+):", host_c)}
        self.assertEqual(ALL_WIDGET_TYPES - c_cases, set(), f"Missing in preview_host.c: {ALL_WIDGET_TYPES - c_cases}")

        runtime_js = (ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js").read_text(encoding="utf-8")
        kind_block = re.search(r"const WIDGET = Object\.freeze\(\{(.*?)\}\);", runtime_js, re.S)
        self.assertIsNotNone(kind_block)
        runtime_kinds = set(re.findall(r"\b([a-z_]+)\s*:\s*\d+", kind_block.group(1)))
        self.assertEqual(ALL_WIDGET_TYPES - runtime_kinds, set(), f"Missing in lvgl_preview_runtime.js: {ALL_WIDGET_TYPES - runtime_kinds}")

    def test_canvas_renderer_covers_specialized_widgets(self) -> None:
        renderer_js = (ROOT / "canvas_web" / "renderer.js").read_text(encoding="utf-8")
        handled = set(re.findall(r'\bt\s*===\s*"([a-z_]+)"', renderer_js))
        handled.update(re.findall(r'node\.type\s*===\s*"([a-z_]+)"', renderer_js))
        expected_specialized = {
            "button", "slider", "bar", "arc", "switch", "checkbox", "led",
            "dropdown", "roller", "textarea", "keyboard", "spinbox", "spangroup",
            "image", "chart", "tabview", "table", "line", "spinner",
        }
        missing = expected_specialized - handled
        self.assertEqual(missing, set(), f"Missing specialized renderer branches: {missing}")


if __name__ == "__main__":
    unittest.main()
