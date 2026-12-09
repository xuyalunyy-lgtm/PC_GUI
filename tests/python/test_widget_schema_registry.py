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


if __name__ == "__main__":
    unittest.main()
