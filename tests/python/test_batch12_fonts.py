"""Project fonts hold every symbol the generated code names and every character the UI can draw."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from codegen.api import generate
from domain.project import project_default_font_size, project_font_sizes, project_named_font_pairs, validate_spec, widget_style_groups
from infrastructure.font_subset import font_text_by_size, project_text
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets
from tests.python.test_batch11_fonts import _runnable_converter

SYMBOL = re.compile(r"\bui_(?:font_[a-z0-9_]+_\d+|project_font(?:_\d+)?)\b")


def _project(*widgets: dict, **extra) -> dict:
    return {
        "project": "font_coverage", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": list(widgets)}],
        **extra,
    }


def _widget(wid: str, kind: str, **extra) -> dict:
    return {"id": wid, "type": kind, "x": 0, "y": 0, "width": 120, "height": 40, **extra}


def _named_font_project() -> dict:
    return _project(
        # style font_id and a main/default rule's font_size are one group: title at 30.
        _widget("heading", "label", text="Heading", style={"font_id": "title"},
                styles=[{"part": "main", "state": "default", "props": {"font_size": 30}}]),
        # Two rules of one state merge too: title at 22 while pressed.
        _widget("go", "button", text="Go", styles=[
            {"part": "main", "state": "pressed", "props": {"font_id": "title"}},
            {"part": "main", "state": "pressed", "props": {"font_size": 22}}]),
        # A later main/default font_id replaces the style's: body at the style's 20.
        _widget("sub", "label", text="Sub", style={"font_id": "title", "font_size": 20},
                styles=[{"part": "main", "state": "default", "props": {"font_id": "body"}}]),
        # 28 replaces 26 in the same selector; nothing references 26.
        _widget("big", "label", text="Big", style={"font_size": 26},
                styles=[{"part": "main", "state": "default", "props": {"font_size": 28}}]),
        project_fonts=[{"id": "title", "label": "Title", "source": "fonts/title.otf", "bpp": 2},
                       {"id": "body", "label": "Body", "source": "fonts/title.otf", "bpp": 2}],
    )


class MergedStyleGroupTests(unittest.TestCase):
    def test_named_fonts_and_sizes_come_from_the_groups_the_emitters_merge(self) -> None:
        spec = _named_font_project()
        validate_spec(spec)
        self.assertEqual(project_named_font_pairs(spec), {"body": [20], "title": [22, 30]})
        sizes = project_font_sizes(spec)
        self.assertIn(28, sizes)
        self.assertNotIn(26, sizes, "a size the same selector replaces is never referenced")
        # The WASM preview draws font_id groups with the project font at their size when it
        # cannot show the named font, so those sizes stay.
        self.assertLessEqual({20, 22, 30}, set(sizes))

    def test_groups_follow_part_state_and_declaration_order(self) -> None:
        widget = _widget("w", "slider", style={"font_size": 18, "indicator_color": "#112233"}, styles=[
            {"part": "main", "state": "default", "props": {"font_size": 20}},
            {"part": "knob", "state": "focused", "props": {"bg_color": "#445566"}},
            {"part": "main", "state": "default", "props": {"text_color": "#000000"}}])
        self.assertEqual(widget_style_groups(widget), {
            ("main", "default"): {"font_size": 20, "text_color": "#000000"},
            ("indicator", "default"): {"bg_color": "#112233"},
            ("knob", "focused"): {"bg_color": "#445566"}})

    def test_the_rejected_dict_form_of_styles_names_no_font(self) -> None:
        spec = _project(_widget("heading", "label", text="Heading",
                                styles={"main": {"pressed": {"font_id": "title", "font_size": 40}}}),
                        project_fonts=[{"id": "title", "label": "Title", "source": "fonts/title.otf"}])
        with self.assertRaises(ValueError):
            validate_spec(spec)
        self.assertEqual(project_named_font_pairs(spec), {})
        self.assertNotIn(40, project_font_sizes(spec))

    def test_a_size_drawn_with_a_named_font_gets_no_text_of_its_own(self) -> None:
        # The readout draws with ui_font_title_30, so ui_project_font_30 never shows it,
        # even though a binding would otherwise keep every character at its size.
        spec = _project(_widget("readout", "label", text="读数", style={"font_id": "title", "font_size": 30},
                                binding={"text": {"point": "sensor.value", "mode": "read"}}),
                        _widget("other", "label", text="其他"),
                        project_fonts=[{"id": "title", "label": "Title", "source": "fonts/title.otf"}])
        by_size = {size: set(text) for size, text in font_text_by_size(spec, project_font_sizes(spec)).items()}
        self.assertFalse(set("读数其他") & by_size[30])
        self.assertEqual(by_size[project_default_font_size(spec)], set(project_text(spec)))


class GeneratedSymbolTests(unittest.TestCase):
    def setUp(self) -> None:
        profile = _runnable_converter()
        if profile is None:
            self.skipTest("lv_font_conv not available")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "fonts").mkdir()
        shutil.copy2(FONT_DIR / "SourceHanSansSC-Regular.otf", self.root / "fonts" / "title.otf")
        self.assets = ProjectAssets(self.root / "images")
        for patch in (mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}),
                      mock.patch("infrastructure.font_tools.find_font_converter", return_value=profile)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_every_symbol_the_code_names_is_converted_and_declared_and_no_named_font_is_extra(self) -> None:
        for api in (2, 4):
            with self.subTest(generator_api_version=api):
                out = self.root / f"gen_v{api}"
                generate({**_named_font_project(), "generator_api_version": api}, out, resources=self.assets)
                fonts = out / "dependencies" / "fonts"
                header = (fonts / "ui_project_font.h").read_text(encoding="utf-8")
                self.assertIn("extern const lv_font_t", header, "fonts were converted")
                default = re.search(r"#define ui_project_font (\w+)", header).group(1)
                code = "\n".join(path.read_text(encoding="utf-8") for path in sorted(out.rglob("*.c")) if fonts not in path.parents)
                referenced = {default if symbol == "ui_project_font" else symbol for symbol in SYMBOL.findall(code)}
                self.assertLessEqual({"ui_font_title_30", "ui_font_title_22", "ui_font_body_20", "ui_project_font_28"}, referenced)
                declared = set(re.findall(r"extern const lv_font_t (\w+);", header))
                converted = {path.stem for path in fonts.glob("*.c")}
                self.assertEqual(referenced - declared, set())
                self.assertEqual(referenced - converted, set())
                self.assertEqual({name for name in converted if name.startswith("ui_font_")},
                                 {name for name in referenced if name.startswith("ui_font_")})


class GeneratedTextTests(unittest.TestCase):
    def _added(self, *widgets: dict, **extra) -> set[str]:
        """Characters the widgets add beyond their own spelled-out text."""
        return set(project_text(_project(*widgets, **extra))) - set(project_text(_project()))

    def test_format_transforms_add_their_template_and_what_they_print(self) -> None:
        contract = {"version": 1, "points": [
            {"id": "temp", "type": "number", "access": "read"}, {"id": "status", "type": "string", "access": "read"},
            {"id": "alarm", "type": "boolean", "access": "read"}, {"id": "tint", "type": "color", "access": "read"}]}

        def bound(point: str, *steps: dict) -> dict:
            return _widget(point, "label", text="", binding={"text": {"point": point, "mode": "read",
                                                                       "transform": {"read": list(steps)}}})

        cases = {
            # "%.*f" prints digits, a sign and "inf"/"nan" for values that are not finite.
            "number": (bound("temp", {"op": "scale", "factor": 0.1}, {"op": "format", "template": "{value} °C", "decimals": 1}),
                       set("0123456789-.infa°C")),
            "integer": (bound("temp", {"op": "format", "template": "{value}"}), set("0123456789-infa")),
            "string": (bound("status", {"op": "format", "template": "<{value}>"}), set("<>")),
            "boolean": (bound("alarm", {"op": "format", "template": "{value}!"}), set("truefalse!")),
            "color": (bound("tint", {"op": "format", "template": "{value}"}), set("#0123456789ABCDEF")),
            "map": (bound("status", {"op": "map", "entries": [{"from": "ok", "to": "正常"}, {"from": "bad", "to": "故障"}],
                                     "on_missing": "default", "default": "未知"}), set("正常故障未知")),
            "map then format": (bound("alarm", {"op": "map", "entries": [{"from": True, "to": "报警"}], "on_missing": "keep"},
                                      {"op": "format", "template": "[{value}]"}), set("报警[]truefalse")),
            # A number the route cannot show as text is rejected, never drawn.
            "number result": (bound("status", {"op": "map", "entries": [{"from": "ok", "to": 1}]}), set()),
        }
        for name, (widget, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self._added(widget, data_contract=contract), expected)

    def test_component_port_transforms_count(self) -> None:
        spec = _project(_widget("card1", "component", component="card",
                                data_bindings={"level": {"point": "tank.level", "transform": {
                                    "read": [{"op": "format", "template": "{value} L", "decimals": 0}]}}}),
                        data_contract={"version": 2, "points": [{"id": "tank.level", "type": "number", "access": "read"}]},
                        components=[{"name": "card", "width": 100, "height": 40,
                                     "data_ports": [{"id": "level", "type": "string", "direction": "in"}],
                                     "widgets": [_widget("value", "label", text="", binding={"text": {"port": "level"}})]}])
        self.assertLessEqual(set("0123456789- L"), set(project_text(spec)))

    def test_arc_labels_show_the_value_and_follow_a_bound_one(self) -> None:
        self.assertEqual(self._added(_widget("dial", "arc", value=73)), set("73"))
        self.assertEqual(self._added(_widget("dial", "arc", min_value=-5, max_value=5)), set("-5"))
        self.assertEqual(self._added(_widget("dial", "arc", text="", value=73)), set())
        self.assertEqual(self._added(_widget("dial", "arc", binding={"value": "sensor.level"})), set("0123456789-"))
        self.assertEqual(self._added(_widget("dial", "arc", external_control={"properties": ["value"]})), set("0123456789-"))

    def test_scale_labels_exist_on_lvgl_9_only(self) -> None:
        self.assertEqual(self._added(_widget("gauge", "scale")), set("0150"))
        self.assertEqual(self._added(_widget("gauge", "meter")), set("0150"))
        lvgl8 = {"lvgl_version": "8", "lvgl_release": "8.4.0"}
        self.assertEqual(set(project_text(_project(_widget("gauge", "meter"), **lvgl8))), {" "})

    def test_default_spans_and_lvgl_default_texts(self) -> None:
        self.assertEqual(self._added(_widget("ratio", "spangroup")), set("0%"))
        self.assertEqual(self._added(_widget("ratio", "spangroup", text="")), set("%"))
        self.assertEqual(self._added(_widget("ratio", "spangroup", spans=[{"text": "x"}])), set("x"))
        self.assertEqual(self._added(_widget("value", "label")), set("Text"))
        self.assertEqual(self._added(_widget("value", "label", text="")), set())
        self.assertEqual(self._added(_widget("pick", "dropdown")), set("Option123"))

    def test_keyboards_add_every_key_label_on_pages_and_in_components(self) -> None:
        keys = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" "_-.,:#+&/*=%!?<>\\@$(){}[];\"'")
        self.assertEqual(self._added(_widget("keys", "keyboard")), keys)
        in_component = _project(_widget("form1", "component", component="form"),
                                components=[{"name": "form", "width": 300, "height": 160,
                                             "widgets": [_widget("keys", "keyboard", width=300, height=120)]}])
        self.assertLessEqual(keys, set(project_text(in_component)))

    def test_sizes_that_show_generated_text_hold_it(self) -> None:
        contract = {"version": 1, "points": [{"id": "temp", "type": "number", "access": "read"}]}
        spec = _project(
            _widget("temp", "label", text="", style={"font_size": 20}, binding={"text": {
                "point": "temp", "mode": "read", "transform": {"read": [{"op": "format", "template": "{value} °C"}]}}}),
            _widget("dial", "arc", value=42, style={"font_size": 22}),
            _widget("gauge", "scale", style={"font_size": 24}),
            _widget("ratio", "spangroup", style={"font_size": 26}),
            _widget("empty", "label", style={"font_size": 28}),
            _widget("other", "label", text="其他", style={"font_size": 30}),
            data_contract=contract,
            components=[{"name": "form", "width": 300, "height": 160,
                         "widgets": [_widget("keys", "keyboard", style={"font_size": 18})]}])
        by_size = {size: set(text) for size, text in font_text_by_size(spec, project_font_sizes(spec)).items()}
        expected = {20: "0123456789- °C", 22: "42", 24: "0150", 26: "0 %", 28: "Text", 18: "qQ1#&%<>\\$()[]{}\"'"}
        for size, chars in expected.items():
            with self.subTest(size=size):
                self.assertLessEqual(set(chars), by_size[size])
        self.assertFalse(set("°C") & by_size[30], "text stays with the sizes that show it")


if __name__ == "__main__":
    unittest.main()
