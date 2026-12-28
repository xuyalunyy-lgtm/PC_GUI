"""ROM literals have static lifetimes, but user updates and shaped text need copies."""
from __future__ import annotations

import shutil
import subprocess
import unittest

from codegen.cwriter import CWriter
from codegen.generate_v2 import emit_component_files, emit_page_files
from codegen.lower import lower_project
from codegen.v3.emitters.components import emit_component_files as emit_typed_component
from codegen.v3.emitters.pages import emit_page_source
from codegen.v3.lower import lower_project as lower_typed
from codegen.widget_emit_shared import emit_text_options_widget, include_font_helpers


def _project(release, api):
    controls = [
        {"id": "agree", "type": "checkbox", "text": "Enabled", "external_control": {"properties": ["text"]}},
        {"id": "mode", "type": "dropdown", "text": "Low\nHigh", "value": 1,
         "external_control": {"properties": ["options"]}},
    ]
    return {
        "project": "literal_demo", "framework": "lvgl", "generator_api_version": api,
        "lvgl_release": release, "lvgl_version": release[0],
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "components": [{"name": "card", "width": 160, "height": 64, "widgets": controls}],
        "pages": [{"name": "main", "widgets": [*controls,
            {"id": "extra", "type": "dropdown", "text": "A\nB"},
            {"id": "choices", "type": "roller", "text": "One\nTwo"},
            {"id": "note", "type": "textarea", "text": "Edit me"},
            {"id": "c", "type": "component", "component": "card"},
        ]}],
    }


class StaticTextTests(unittest.TestCase):
    def test_only_design_literals_use_static_setters_on_pages_and_components(self):
        for release, api in (("8.4.0", 2), ("9.5.0", 2), ("9.5.0", 3), ("9.5.0", 4)):
            with self.subTest(release=release, api=api):
                spec = _project(release, api)
                if api == 2:
                    ir = lower_project(spec)
                    _, page = emit_page_files(ir, ir.pages[0])
                    _, component = emit_component_files(ir.components[0], version=ir.lvgl_version)
                else:
                    ir = lower_typed(spec, generator_api_version=api)
                    page = emit_page_source(ir, ir.pages[0])
                    _, component = emit_typed_component(ir, ir.components[0])
                for body in (page, component):
                    self.assertEqual(body.count("#if LV_USE_ARABIC_PERSIAN_CHARS"), 1)
                    self.assertRegex(body, r'UI_CHECKBOX_SET_LITERAL\([^,]+, "Enabled"\);')
                    self.assertRegex(body, r'UI_DROPDOWN_SET_LITERAL_OPTIONS\([^,]+, "Low\\nHigh"\);')
                    self.assertRegex(body, r"lv_checkbox_set_text\([^,]+, value\);")
                    self.assertRegex(body, r"lv_dropdown_set_options\([^,]+, value\);")
                self.assertIn("lv_roller_set_options(", page)
                self.assertIn("lv_textarea_set_text(", page)
                self.assertLess(page.index('"Low\\nHigh"'), page.index("lv_dropdown_set_selected("))

    def test_unused_helpers_are_omitted(self):
        writer = CWriter()
        emit_text_options_widget(writer, "checkbox", "check")
        emit_text_options_widget(writer, "dropdown", "dropdown", selected=1)
        include_font_helpers(writer, 0)
        self.assertEqual(writer.text().strip(), "lv_dropdown_set_selected(dropdown, 1);")

    def test_static_setters_are_disabled_when_arabic_persian_shaping_is_enabled(self):
        cc = shutil.which("clang") or shutil.which("gcc") or shutil.which("cc")
        if not cc:
            self.skipTest("C preprocessor unavailable")
        writer = CWriter()
        emit_text_options_widget(writer, "checkbox", "check", text="سلام")
        emit_text_options_widget(writer, "dropdown", "dropdown", text="低\n高")
        include_font_helpers(writer, 0)
        for shaping, suffix in ((0, "_static"), (1, "")):
            with self.subTest(shaping=shaping):
                result = subprocess.run(
                    [cc, "-std=c99", "-x", "c", "-E", "-P", f"-DLV_USE_ARABIC_PERSIAN_CHARS={shaping}", "-"],
                    input=writer.text(), text=True, capture_output=True, timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"lv_checkbox_set_text{suffix}(check,", result.stdout)
                self.assertIn(f"lv_dropdown_set_options{suffix}(dropdown,", result.stdout)
