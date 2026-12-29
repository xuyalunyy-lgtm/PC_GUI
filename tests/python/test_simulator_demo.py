"""Native demo selection and isolation from ordinary LVGL generation."""
from __future__ import annotations

import copy
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codegen.api import generate
from codegen.preview_hooks import PreviewHooks
from domain.project import normalize_project
from domain.widget_content import DEFAULT_SAMPLES, DEFAULT_TABLE
from infrastructure.simulator_demo import demo_hooks


def _project(api: int, release: str = "9.5.0") -> dict:
    # Reuse IDs across pages and a same-named component, with different data owners.
    return normalize_project({
        "project": "demo", "framework": "lvgl", "lvgl_version": release[0],
        **({"lvgl_release": release} if api != 1 else {}),
        "generator_api_version": api, "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [
            {"name": "main", "widgets": [
                {"id": "readings", "type": "list", "width": 256, "height": 224},
                {"id": "load", "type": "bar", "value": 17},
                {"id": "instance", "type": "component", "component": "main"},
            ]},
            {"name": "details", "widgets": [
                {"id": "readings", "type": "list"},
                {"id": "row", "type": "label", "parent": "readings", "text": "First"},
                {"id": "load", "type": "chart"},
            ]},
        ],
        "components": [{"name": "main", "width": 200, "height": 150, "widgets": [
            {"id": "readings", "type": "bar", "binding": {"value": "telemetry"}},
            {"id": "load", "type": "table"},
            {"id": "light", "type": "led", "external_control": {"properties": ["visible"]}},
        ]}],
    })


def _calls(source: str) -> list[str]:
    return re.findall(r"\bui_sim_demo_attach\((?!lv_obj_t\b)([^()]+)\);", source)


class SimulatorDemoTests(unittest.TestCase):
    def test_empty_and_factory_content_only(self):
        defaults = [
            {"type": "chart", "samples": list(DEFAULT_SAMPLES)}, {"type": "chart", "samples": []},
            {"type": "table", "text": DEFAULT_TABLE}, {"type": "table", "text": " \n"},
            {"type": "bar", "value": 50}, {"type": "arc", "value": 65},
            {"type": "led", "checked": True}, {"type": "meter"}, {"type": "scale"}, {"type": "list"},
        ]
        widgets = [dict(widget, id=f"demo_{i}") for i, widget in enumerate(defaults)]
        project = {"pages": [{"name": "main", "widgets": widgets}]}
        self.assertEqual(demo_hooks(project).demo_widgets,
                         {("pages", "main", w["id"]) for w in widgets})

        custom = [
            {"type": "chart", "samples": [11, 29]}, {"type": "table", "text": "Sensor|42"},
            {"type": "bar", "value": 0}, {"type": "arc", "text": "42%"}, {"type": "led", "checked": False},
            {"type": "led", "value": 0}, {"type": "slider"}, {"type": "container"},
            {"type": "bar", "binding": {"value": {"point": "level"}}},
            {"type": "list", "events": {"clicked": {"action": "back"}}},
            {"type": "arc", "animation": {"duration_ms": 200}},
        ]
        widgets[:] = [dict(widget, id=f"user_{i}") for i, widget in enumerate(custom)]
        self.assertIsNone(demo_hooks(project))

    def test_indirect_value_updates_and_component_props_are_protected(self):
        project = _project(4)
        page = project["pages"][0]
        page["widgets"] = [
            {"id": "gauge", "type": "arc"},
            {"id": "progress", "type": "bar"},
            {"id": "trigger", "type": "button", "events": {"clicked": {
                "action": "set", "property": "value", "target": "progress", "value": 33}}},
        ]
        page["timelines"] = [{"name": "start", "tracks": [
            {"widget": "gauge", "property": "value", "from": 0, "to": 80}]}]
        component = project["components"][0]
        component["props"] = {"accent": "#124578"}
        component["prop_bindings"] = {"accent": {"type": "color", "widget": "load", "property": "text_color"}}
        self.assertEqual(demo_hooks(project).demo_widgets, {("pages", "details", "load")})

    @patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"})
    def test_qualified_calls_and_clean_firmware_on_both_lvgl_versions(self):
        for api, release in ((1, "9.5.0"), (2, "8.4.0"), (2, "9.5.0"), (3, "9.5.0"), (4, "9.5.0")):
            with self.subTest(api=api, release=release), tempfile.TemporaryDirectory() as folder:
                project = _project(api, release)
                original = copy.deepcopy(project)
                out = Path(folder)
                generate(project, out, live_preview=demo_hooks(project))
                prefix = "" if api == 1 else "ui_"
                component = "comp" if api == 1 else "ui_component"
                for file, target in ((f"pages/{prefix}page_main.c", "readings"),
                                     (f"pages/{prefix}page_details.c", "load"),
                                     (f"components/{component}_main.c", "load")):
                    calls = _calls((out / file).read_text(encoding="utf-8"))
                    self.assertEqual([re.split(r"->|\.", arg)[-1] for arg in calls], [target], file)
                generate(project, out)
                for path in out.rglob("*.[ch]"):
                    self.assertNotIn(b"ui_sim_demo_attach", path.read_bytes(), path.name)
                self.assertEqual(project, original)

    @patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"})
    def test_same_page_cache_distinguishes_demo_targets_font_hook_and_firmware(self):
        project = _project(4)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)

            def emit(preview):
                generate(project, out, live_preview=preview)
                return (out / "pages/ui_page_main.c").read_text(encoding="utf-8")

            baseline = emit(False)
            self.assertNotIn("ui_sim_", baseline)
            demo = emit(demo_hooks(project))
            self.assertEqual(_calls(demo), ["page->widgets.readings"])
            other_page_only = PreviewHooks(frozenset({("pages", "details", "load")}))
            font_only = emit(True)
            self.assertIn("ui_sim_widget_created", font_only)
            self.assertNotIn("ui_sim_demo_attach", font_only)
            self.assertEqual(emit(other_page_only), font_only)
            self.assertEqual(emit(demo_hooks(project)), demo)
            self.assertEqual(emit(False), baseline)


if __name__ == "__main__":
    unittest.main()
