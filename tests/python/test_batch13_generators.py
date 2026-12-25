#!/usr/bin/env python3
"""Batch 13 generator fixes: preview program, v1/v2/v4 emitters and validation."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from ui_productivity import generate


def _project(widgets, **extra):
    spec = {
        "project": "demo", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": widgets}],
    }
    spec.update(extra)
    return spec


def _ops(program, name):
    return [op for op in program.ops if op["op"] == name]


class KeyboardBeforeTextareaTests(unittest.TestCase):
    """A keyboard placed before its textarea (add keyboard, then textarea)."""

    SPEC = _project([
        {"id": "kb", "type": "keyboard", "target": "ta", "x": 0, "y": 140, "width": 320, "height": 100},
        {"id": "ta", "type": "textarea", "x": 10, "y": 10, "width": 200, "height": 40},
    ])

    def test_preview_program_binds_the_later_textarea(self) -> None:
        program = emit_preview_program(lower_project(copy.deepcopy(self.SPEC)))
        target = _ops(program, "set_keyboard_target")
        self.assertEqual(len(target), 1)
        creates = {op["object_id"]: op["handle"] for op in _ops(program, "create")}
        self.assertEqual((target[0]["handle"], target[0]["target"]), (creates["kb"], creates["ta"]))
        index = program.ops.index(target[0])
        last_create = max(i for i, op in enumerate(program.ops) if op["op"] == "create")
        self.assertGreater(index, last_create)
        self.assertEqual(program.ops[index + 1]["op"], "end_page")

    def test_v4_export_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            generate(copy.deepcopy(self.SPEC), Path(folder), generator_api_version=4)
            program = json.loads((Path(folder) / "preview" / "preview_program.json").read_text(encoding="utf-8"))
            self.assertTrue(any(op["op"] == "set_keyboard_target" for op in program["ops"]))

    def test_unknown_keyboard_target_still_fails_loudly(self) -> None:
        spec = copy.deepcopy(self.SPEC)
        ir = lower_project(spec)
        from dataclasses import replace
        page = ir.pages[0]
        widgets = tuple(replace(w, target="missing") if w.object_id == "kb" else w for w in page.widgets)
        ir = replace(ir, pages=(replace(page, widgets=widgets),))
        with self.assertRaisesRegex(ValueError, "keyboard target 'missing'"):
            emit_preview_program(ir)


def _generate(spec, api, release=None):
    spec = copy.deepcopy(spec)
    if release:
        spec["lvgl_release"] = release
        spec["lvgl_version"] = release.split(".")[0]
    folder = tempfile.TemporaryDirectory()
    generate(spec, Path(folder.name), generator_api_version=api)
    return folder


def _read(folder, name):
    return (Path(folder.name) / name).read_text(encoding="utf-8")


class V2ScrollableTests(unittest.TestCase):
    """v2 keeps LVGL scrolling for list, table, tabview and tileview (as v4 and the preview)."""

    SPEC = _project([
        {"id": "lst", "type": "list", "x": 0, "y": 0, "width": 150, "height": 100},
        {"id": "row", "type": "button", "parent": "lst", "text": "a", "x": 0, "y": 0, "width": 120, "height": 36},
        {"id": "tbl", "type": "table", "text": "a|b\nc|d", "x": 160, "y": 0, "width": 150, "height": 100},
        {"id": "tabs", "type": "tabview", "text": "A", "x": 0, "y": 110, "width": 150, "height": 100},
        {"id": "tiles", "type": "tileview", "x": 160, "y": 110, "width": 150, "height": 60},
        {"id": "box", "type": "container", "x": 160, "y": 180, "width": 60, "height": 40},
    ])

    def test_only_plain_containers_drop_the_scrollable_flag(self) -> None:
        for release in ("9.5.0", "8.4.0"):
            with self.subTest(release=release):
                folder = _generate(self.SPEC, 2, release)
                with folder:
                    page = _read(folder, "pages/ui_page_main.c")
                for ident in ("lst", "tbl", "tabs", "tiles"):
                    self.assertNotIn(f"lv_obj_remove_flag(page->{ident}, LV_OBJ_FLAG_SCROLLABLE)", page)
                self.assertIn("lv_obj_remove_flag(page->box, LV_OBJ_FLAG_SCROLLABLE);", page)


class ReservedNameTests(unittest.TestCase):
    """Page, callback and component property names are emitted as written."""

    def _spec(self, page="main", callback="on_go", prop="title", widget="btn"):
        return {
            "project": "kw", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
            "screen": {"width": 320, "height": 240}, "initial_page": page,
            "components": [{"name": "card", "width": 80, "height": 40, "props": {prop: "x"},
                            "widgets": [{"id": "cap", "type": "label", "text": "{{%s}}" % prop,
                                         "x": 0, "y": 0, "width": 60, "height": 20}]}],
            "pages": [{"name": page, "widgets": [
                {"id": widget, "type": "button", "text": "Go", "x": 0, "y": 0, "width": 60, "height": 30,
                 "events": {"clicked": {"action": "callback", "name": callback}}},
            ]}],
        }

    def test_one_reserved_list_is_shared(self) -> None:
        from codegen.names import C_RESERVED, CNameRegistry
        from domain.identifiers import C_RESERVED_IDENTIFIERS, c_ident

        self.assertIs(C_RESERVED, C_RESERVED_IDENTIFIERS)
        for name in ("hooks", "user_data", "NULL", "EOF", "switch", "root"):
            self.assertEqual(c_ident(name), CNameRegistry().sanitize(name))
            self.assertEqual(c_ident(name), f"{name}_widget")

    def test_validator_rejects_keyword_page_callback_and_prop_names(self) -> None:
        from domain.project import validate_project

        validate_project(self._spec())
        for kwargs, fragment in (
            ({"page": "default"}, "page name 'default'"),
            ({"page": "NULL"}, "page name 'NULL'"),
            ({"page": "int"}, "page name 'int'"),
            ({"callback": "int"}, "callback 'int'"),
            ({"callback": "on_lifecycle"}, "callback 'on_lifecycle'"),
            ({"prop": "switch"}, "component property 'switch'"),
        ):
            with self.subTest(**kwargs):
                with self.assertRaisesRegex(ValueError, fragment):
                    validate_project(self._spec(**kwargs))

    def test_generator_names_and_widget_keywords_stay_valid(self) -> None:
        from domain.project import validate_project

        # Widget ids are renamed by the shared list; pages such as "root" compile.
        validate_project(self._spec(page="root", widget="switch", callback="hooks"))
        folder = _generate(self._spec(widget="NULL"), 4)
        with folder:
            header = _read(folder, "pages/ui_page_main.h")
        self.assertIn("lv_obj_t *NULL_widget;", header)
        self.assertNotIn("lv_obj_t *NULL;", header)

    def test_diagnostics_locate_reserved_names(self) -> None:
        from application.project_diagnostics import diagnose_project

        issues = diagnose_project(self._spec(page="default", callback="int", prop="char"))
        reserved = {(issue.dsl_path, issue.page_id) for issue in issues if issue.code == "codegen.reserved_name"}
        self.assertIn(("/pages/default", "default"), reserved)
        self.assertIn(("/pages/default/widgets/0/events/clicked/name", "default"), reserved)
        self.assertIn(("/components/card/props/char", "component:card"), reserved)
        self.assertFalse([issue for issue in issues if issue.code == "codegen.reserved_name" and not issue.dsl_path])


class V1Lvgl8Tests(unittest.TestCase):
    """Flat LVGL 8 specs (no lvgl_release) resolve to the v1 emitter."""

    STYLE = {"pad_top": 4, "pad_left": 6, "text_align": "center", "text_letter_space": 1, "text_line_space": 2,
             "shadow_width": 3, "shadow_opa": 100, "outline_width": 2, "outline_opa": 150,
             "transform_rotation": 50, "transform_scale_x": 300, "transform_scale_y": 300}

    def _spec(self, version="8"):
        return {
            "page": "flat", "framework": "lvgl", "lvgl_version": version, "screen": {"width": 320, "height": 240},
            "components": [{"name": "meter", "width": 160, "height": 48}],
            "widgets": [
                {"id": "title", "type": "label", "text": "T", "x": 0, "y": 0, "width": 100, "height": 20, "style": dict(self.STYLE),
                 "styles": [{"part": "main", "state": "pressed", "props": {"transform_rotation": 10, "text_align": "right"}}]},
                {"id": "go", "type": "button", "text": "Go", "x": 0, "y": 30, "width": 60, "height": 30,
                 "events": {"clicked": {"action": "set", "target": "title", "property": "visible", "value": True}}},
                {"id": "gauge", "type": "component", "component": "meter", "x": 0, "y": 70, "width": 160, "height": 48},
            ],
        }

    def _sources(self, spec, api=None):
        folder = tempfile.TemporaryDirectory()
        kwargs = {} if api is None else {"generator_api_version": api}
        generate(copy.deepcopy(spec), Path(folder.name), **kwargs)
        with folder:
            return {path.name: path.read_text(encoding="utf-8") for path in Path(folder.name).glob("*.c")}

    def test_lvgl8_uses_lvgl8_flag_and_style_apis(self) -> None:
        from domain.generation import resolve_generation_target

        self.assertEqual(resolve_generation_target(self._spec()), 1)
        sources = self._sources(self._spec())
        text = "\n".join(sources.values())
        self.assertNotIn("lv_obj_remove_flag", text)
        self.assertIn("lv_obj_clear_flag(title, LV_OBJ_FLAG_HIDDEN);", sources["flat.c"])
        self.assertIn("lv_obj_clear_flag(root, LV_OBJ_FLAG_SCROLLABLE);", sources["comp_meter.c"])
        page = sources["flat.c"]
        for line in ("lv_obj_set_style_pad_top(title, 4, LV_PART_MAIN);",
                     "lv_obj_set_style_pad_left(title, 6, LV_PART_MAIN);",
                     "lv_obj_set_style_text_align(title, LV_TEXT_ALIGN_CENTER, LV_PART_MAIN);",
                     "lv_obj_set_style_text_letter_space(title, 1, LV_PART_MAIN);",
                     "lv_obj_set_style_text_line_space(title, 2, LV_PART_MAIN);",
                     "lv_obj_set_style_shadow_width(title, 3, LV_PART_MAIN);",
                     "lv_obj_set_style_outline_opa(title, 150, LV_PART_MAIN);",
                     "lv_obj_set_style_transform_angle(title, 50, LV_PART_MAIN);",
                     "lv_obj_set_style_transform_zoom(title, 300, LV_PART_MAIN);",
                     "lv_obj_set_style_transform_angle(title, 10, LV_PART_MAIN | LV_STATE_PRESSED);"):
            self.assertIn(line, page)
        self.assertNotIn("transform_rotation", page)
        self.assertNotIn("transform_scale", page)
        # A flat page has no router type.
        self.assertNotIn("ui_router_t", page)

    def test_lvgl9_v1_keeps_lvgl9_names(self) -> None:
        page = self._sources(self._spec("9"), api=1)["flat.c"]
        self.assertIn("lv_obj_remove_flag(title, LV_OBJ_FLAG_HIDDEN);", page)
        self.assertIn("lv_obj_set_style_transform_rotation(title, 50, LV_PART_MAIN);", page)
        self.assertIn("lv_obj_set_style_transform_scale_x(title, 300, LV_PART_MAIN);", page)

    def test_readme_dashboard_example_has_no_lvgl9_only_calls(self) -> None:
        spec = json.loads((Path(__file__).resolve().parents[2] / "examples" / "lvgl_dashboard.json").read_text(encoding="utf-8"))
        text = "\n".join(self._sources(spec).values())
        self.assertIn("lv_obj_clear_flag(", text)
        self.assertNotIn("lv_obj_remove_flag(", text)

    def test_named_fonts_resolve_to_v2(self) -> None:
        from domain.generation import resolve_generation_target

        spec = self._spec()
        spec["widgets"][0]["style"] = {"font_id": "brand"}
        self.assertEqual(resolve_generation_target(spec), 2)


class ValidatorLoweringAgreementTests(unittest.TestCase):
    """The validator and the export agree; diagnostics locate what export would reject."""

    def _spec(self, mutate, release="9.5.0"):
        spec = _project([
            {"id": "lbl", "type": "label", "text": "x", "x": 0, "y": 0, "width": 80, "height": 20},
            {"id": "sw", "type": "switch", "x": 0, "y": 30, "width": 50, "height": 24},
        ], lvgl_release=release, lvgl_version=release[0])
        mutate({w["id"]: w for w in spec["pages"][0]["widgets"]})
        return spec

    CASES = {
        "style text_align bogus": (lambda w: w["lbl"].update(style={"text_align": "bogus"}), "/style/text_align"),
        "style letter space string": (lambda w: w["lbl"].update(style={"text_letter_space": "x"}), "/style/text_letter_space"),
        "style pad_top float": (lambda w: w["lbl"].update(style={"pad_top": 1.5}), "/style/pad_top"),
        "style pad_all bool": (lambda w: w["lbl"].update(style={"pad_all": True}), "/style/pad_all"),
        "styles pad_top bool": (lambda w: w["lbl"].update(styles=[{"part": "main", "state": "default", "props": {"pad_top": True}}]),
                                "/styles/0/props/pad_top"),
        "style font_id number": (lambda w: w["lbl"].update(style={"font_id": 3}), "/style/font_id"),
        "checked string": (lambda w: w["sw"].update(checked="false"), "/checked"),
        "percent size": (lambda w: w["lbl"].update(width="abc%"), "/width"),
    }

    def test_rejected_values_are_rejected_by_both_and_located(self) -> None:
        from application.project_diagnostics import diagnose_project
        from domain.project import validate_project

        for name, (mutate, suffix) in self.CASES.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    validate_project(self._spec(mutate))
                for api in (2, 4):
                    with self.assertRaises(ValueError):
                        _generate(self._spec(mutate), api).cleanup()
                errors = [i for i in diagnose_project(self._spec(mutate)) if i.level == "error"]
                self.assertTrue(errors)
                self.assertTrue(all(i.dsl_path for i in errors), [(i.code, i.message) for i in errors])
                self.assertTrue(any(i.dsl_path.endswith(suffix) for i in errors), [i.dsl_path for i in errors])

    def test_blank_font_id_means_no_named_font_everywhere(self) -> None:
        from domain.project import validate_project

        for mutate in (lambda w: w["lbl"].update(style={"font_id": ""}),
                       lambda w: w["lbl"].update(styles=[{"part": "main", "state": "pressed", "props": {"font_id": ""}}]),
                       lambda w: w["lbl"].update(styles=[{"part": "main", "state": "default", "props": {"font_id": "", "font_size": 20}}])):
            validate_project(self._spec(mutate))
            for api in (2, 4):
                _generate(self._spec(mutate), api).cleanup()

    def test_valid_edge_values_still_generate(self) -> None:
        from domain.project import validate_project

        for mutate in (lambda w: w["lbl"].update(width="50.5%"),
                       lambda w: w["lbl"].update(style={"text_letter_space": -3, "font_size": 20}),
                       lambda w: w["lbl"].update(styles=[{"part": "main", "state": "default", "props": {"font_size": "20"}}])):
            validate_project(self._spec(mutate))
            for api in (2, 4):
                _generate(self._spec(mutate), api).cleanup()

    def test_lvgl8_rejects_non_uniform_scale_like_the_generator(self) -> None:
        from application.project_diagnostics import diagnose_project
        from domain.project import validate_project

        mutate = lambda w: w["lbl"].update(style={"transform_scale_x": 300})
        validate_project(self._spec(mutate))  # LVGL 9 scales each axis
        with self.assertRaisesRegex(ValueError, "等比缩放"):
            validate_project(self._spec(mutate, "8.4.0"))
        paths = [i.dsl_path for i in diagnose_project(self._spec(mutate, "8.4.0")) if i.level == "error"]
        self.assertIn("/pages/main/widgets/0/style/transform_scale_x", paths)

    def test_lvgl8_scale_rule_follows_the_generation_target(self) -> None:
        from domain.project import validate_spec

        label = {"id": "lbl", "type": "label", "text": "x", "x": 0, "y": 0, "width": 80, "height": 20,
                 "style": {"transform_scale_x": 300, "transform_scale_y": 200}}
        project = _project([label])
        for name, drop in (("no version keys", ("lvgl_version", "lvgl_release")), ("release only", ("lvgl_version",))):
            with self.subTest(name):
                spec = {k: v for k, v in project.items() if k not in drop}  # targets LVGL 9.5
                validate_spec(spec)
                _generate(spec, None).cleanup()
        page = {"page": "main", "framework": "lvgl", "screen": {"width": 320, "height": 240}, "widgets": [label]}
        with self.assertRaisesRegex(ValueError, "等比缩放"):
            validate_spec(page)  # a legacy page spec without a version still means LVGL 8
        validate_spec({**page, "lvgl_release": "9.5.0"})

    def test_kind_rules_are_located_without_lowering_the_project(self) -> None:
        from unittest import mock
        from application.project_diagnostics import diagnose_project

        spec = self._spec(lambda w: w["lbl"].update(
            events={"value_changed": {"action": "back"}},
            styles=[{"part": "knob", "state": "default", "props": {"bg_color": "#FF0000"}}],
            binding={"value": "level"},
        ))
        for api in (2, 4):
            with self.assertRaisesRegex(ValueError, "does not support"):
                _generate(spec, api).cleanup()
        with mock.patch("codegen.v3.lower.lower_project", side_effect=AssertionError("diagnostics lowered the project")):
            issues = diagnose_project(spec)
        located = {(i.code, i.dsl_path) for i in issues if i.level == "error"}
        self.assertIn(("event.unsupported_for_widget", "/pages/main/widgets/0/events/value_changed"), located)
        self.assertIn(("style.part.unsupported", "/pages/main/widgets/0/styles/0/part"), located)
        self.assertIn(("binding.unsupported", "/pages/main/widgets/0/binding/value"), located)


class TextAlignCodeTests(unittest.TestCase):
    """The preview receives lv_text_align_t codes from the one Python table."""

    ROOT = Path(__file__).resolve().parents[2]

    def test_table_is_lv_text_align_t(self) -> None:
        import re
        from codegen.pipeline import TEXT_ALIGN_CODES, text_align_token

        self.assertEqual(TEXT_ALIGN_CODES, {"auto": 0, "left": 1, "center": 2, "right": 3})
        self.assertEqual(text_align_token("center"), "LV_TEXT_ALIGN_CENTER")
        # The kernel asserts the same codes against the LVGL headers it is built with.
        kernel = (self.ROOT / "preview_wasm/kernel/preview_host.c").read_text(encoding="utf-8")
        asserted = dict(re.findall(r"LV_TEXT_ALIGN_([A-Z]+) == (\d+)", kernel))
        self.assertEqual({name.lower(): int(code) for name, code in asserted.items()}, TEXT_ALIGN_CODES)
        # Any LVGL source tree next to the app must declare the enum in this order.
        from infrastructure.paths import runtime_search_roots
        headers = [header for root in runtime_search_roots() if root.is_dir()
                   for pattern in ("lvgl-*/src/misc/lv_text.h", "lvgl-*/src/misc/lv_txt.h") for header in root.glob(pattern)]
        for header in headers:
            names = re.findall(r"^\s*LV_TEXT_ALIGN_([A-Z]+)\s*,", header.read_text(encoding="utf-8"), re.M)
            self.assertEqual({name.lower(): index for index, name in enumerate(names)}, TEXT_ALIGN_CODES, header)

    def test_preview_program_js_and_native_fixture_use_the_codes(self) -> None:
        import re
        from codegen.pipeline import TEXT_ALIGN_CODES

        spec = _project([{"id": f"t_{name}", "type": "label", "text": name, "x": 0, "y": 20 * i, "width": 200, "height": 20,
                          "style": {"text_align": name}} for i, name in enumerate(TEXT_ALIGN_CODES)])
        program = emit_preview_program(lower_project(spec))
        codes = {op["value"]: op["value_code"] for op in _ops(program, "apply_style") if op["name"] == "text_align"}
        self.assertEqual(codes, TEXT_ALIGN_CODES)
        runtime = (self.ROOT / "preview_wasm/js/lvgl_preview_runtime.js").read_text(encoding="utf-8")
        table = re.search(r"const TEXT_ALIGN = Object\.freeze\(\{([^}]*)\}\)", runtime).group(1)
        self.assertEqual({k: int(v) for k, v in re.findall(r"(\w+): (\d+)", table)}, TEXT_ALIGN_CODES)
        self.assertIn("op.value_code", runtime)
        from preview_wasm.fixtures import all_widgets
        source = Path(all_widgets.__file__).read_text(encoding="utf-8")
        self.assertNotIn('{"left": 0', source)
        self.assertIn("value_code", source)


FRAMED_CARD = {
    "id": "card", "type": "container", "x": 20, "y": 20, "width": 140, "height": 100,
    "style": {"bg_color": "#FFFFFF", "border_width": 2, "pad_left": 12, "text_color": "#FF0000",
              "bg_grad_color": "#00FF00", "bg_grad_dir": "ver", "shadow_width": 8, "outline_width": 3,
              "transform_rotation": 10},
    "styles": [{"part": "main", "state": "pressed", "props": {"bg_color": "#FFFF00"}}],
    "external_control": {"properties": ["visible", "bg_color"]},
}
FRAMED_PAGE = [
    FRAMED_CARD,
    {"id": "title", "type": "label", "parent": "card", "text": "Hi", "x": 0, "y": 0, "width": 80, "height": 20},
    {"id": "hide", "type": "button", "text": "H", "x": 200, "y": 20, "width": 50, "height": 30,
     "events": {"clicked": {"action": "hide", "target": "card"}}},
    {"id": "fade", "type": "button", "text": "F", "x": 200, "y": 60, "width": 50, "height": 30,
     "events": {"clicked": {"action": "set", "target": "card", "property": "opa", "value": 100}}},
    {"id": "box", "type": "container", "x": 20, "y": 140, "width": 140, "height": 60, "style": {"border_width": 1}},
    {"id": "inner", "type": "label", "parent": "box", "text": "x", "x": 0, "y": 0, "width": 40, "height": 20},
    {"id": "roll", "type": "container", "x": 170, "y": 140, "width": 140, "height": 60, "scrollable": True,
     "style": {"border_width": 1}},
    {"id": "inner2", "type": "label", "parent": "roll", "text": "y", "x": 0, "y": 0, "width": 40, "height": 20},
]


class FramedContainerTests(unittest.TestCase):
    """Framed containers: the frame draws the card, the content object holds the children (codegen.framed)."""

    def test_split_keeps_text_and_side_padding_on_the_content(self) -> None:
        from codegen.framed import split_frame_props

        frame, content = split_frame_props([("bg_color", 1), ("pad_left", 4), ("text_color", 2), ("opa", 9),
                                            ("pad_all", 3), ("pad_top", 5)])
        self.assertEqual(frame, {"bg_color": 1, "opa": 9, "pad_all": 3})
        # pad_all after pad_left replaces it, as on one object; opacity reaches both objects.
        self.assertEqual(content, {"text_color": 2, "opa": 9, "pad_top": 5})

    def test_sides_before_pad_all_follows_dsl_order(self) -> None:
        from codegen.framed import sides_before_pad_all

        self.assertEqual(sides_before_pad_all(["pad_left", "pad_all", "pad_top"]), {0})
        self.assertEqual(sides_before_pad_all(["pad_all", "pad_left", "pad_all", "pad_right"]), {1})
        self.assertEqual(sides_before_pad_all(["pad_left", "border_width"]), frozenset())
        self.assertEqual(sides_before_pad_all([]), frozenset())

    def test_preview_program_leaves_out_the_sides_a_later_pad_all_replaces(self) -> None:
        spec = _project([
            {"id": "card", "type": "container", "x": 0, "y": 0, "width": 150, "height": 90,
             "style": {"pad_left": 40, "pad_all": 10, "pad_right": 5, "border_width": 2},
             "styles": [{"part": "main", "state": "pressed", "props": {"pad_top": 3, "pad_all": 5}}]},
            {"id": "c1", "type": "label", "parent": "card", "text": "c", "x": 0, "y": 0, "width": 40, "height": 20},
            {"id": "lbl", "type": "label", "text": "x", "x": 0, "y": 100, "width": 80, "height": 20,
             "style": {"pad_left": 40, "pad_all": 10}},
        ])
        program = emit_preview_program(lower_project(spec))
        handles = {op["object_id"]: op["handle"] for op in _ops(program, "create")}

        def styles(widget_id):
            return [(op["name"], op["state"]) for op in _ops(program, "apply_style") if op["handle"] == handles[widget_id]]

        # The preview kernel puts pad_all on the frame only, like the device's split.
        self.assertEqual(styles("card"), [("pad_all", "default"), ("pad_right", "default"), ("border_width", "default"),
                                          ("pad_all", "pressed")])
        # One object: the kernel applies the ops in order, so both stay.
        self.assertEqual(styles("lbl"), [("pad_left", "default"), ("pad_all", "default")])

    def _v2(self, release):
        folder = _generate(_project(FRAMED_PAGE), 2, release)
        with folder:
            return _read(folder, "pages/ui_page_main.c"), _read(folder, "ui_styles.c"), _read(folder, "router/ui_router.c")

    def test_v2_routes_styles_events_and_setters_like_v4(self) -> None:
        for release in ("9.5.0", "8.4.0"):
            with self.subTest(release=release):
                page, _styles, router = self._v2(release)
                frame, card = "page->card__visual", "page->card"
                for prop in ("bg_grad_color", "bg_grad_dir", "shadow_width", "outline_width"):
                    self.assertIn(f"lv_obj_set_style_{prop}({frame}, ", page)
                    self.assertNotIn(f"lv_obj_set_style_{prop}({card}, ", page)
                self.assertIn(f"lv_obj_set_style_pad_left({card}, 12, LV_PART_MAIN);", page)
                rotation = "transform_angle" if release.startswith("8") else "transform_rotation"
                self.assertIn(f"lv_obj_set_style_{rotation}({frame}, 10, LV_PART_MAIN);", page)
                self.assertIn(f"lv_obj_set_style_{rotation}({card}, 10, LV_PART_MAIN);", page)
                self.assertNotIn(f"lv_obj_set_style_pad_all({card}, 0", page)
                self.assertRegex(page, rf"lv_obj_add_style\({frame}, [^;]*LV_PART_MAIN \| LV_STATE_PRESSED\);")
                self.assertIn("ui_frame_follow_state", page)
                self.assertIn(f"if ({frame}) lv_obj_add_flag({frame}, LV_OBJ_FLAG_HIDDEN);", page)
                self.assertIn(f"lv_obj_set_style_opa({frame}, 100, LV_PART_MAIN);", page)
                self.assertIn(f"if ({frame}) lv_obj_set_style_bg_color({frame}, lv_color_hex(value)", page)
                self.assertIn(f"if ({frame}) {{ if (value) lv_obj_remove_flag({frame}, LV_OBJ_FLAG_HIDDEN);", page)
                self.assertIn("lv_obj_remove_flag(page->box, LV_OBJ_FLAG_SCROLLABLE);", page)
                self.assertIn("lv_obj_add_flag(page->roll, LV_OBJ_FLAG_SCROLLABLE);", page)
                # Page re-creation restores the frame's visibility with the container's.
                self.assertIn("case UI_ROUTE_FRAMED:", router)
                self.assertIn("offsetof(ui_page_main_t, card__visual)", router)

    def test_v2_a_later_pad_all_overrides_per_side_padding_like_v4(self) -> None:
        child = {"type": "label", "text": "c", "x": 0, "y": 0, "width": 40, "height": 20}
        spec = _project([
            {"id": "card", "type": "container", "x": 0, "y": 0, "width": 150, "height": 90,
             "style": {"pad_left": 40, "pad_all": 10, "border_width": 2},
             "styles": [{"part": "main", "state": "pressed", "props": {"pad_right": 30, "pad_all": 5}}]},
            {**child, "id": "c1", "parent": "card"},
            {"id": "plain", "type": "container", "x": 160, "y": 0, "width": 150, "height": 90,
             "style": {"border_width": 0, "pad_left": 40, "pad_all": 0}},
            {**child, "id": "c2", "parent": "plain"},
            {"id": "lbl", "type": "label", "text": "x", "x": 0, "y": 100, "width": 80, "height": 20,
             "style": {"pad_all": 4, "pad_left": 9}},
        ])
        for release in ("9.5.0", "8.4.0"):
            with self.subTest(release=release):
                folder = _generate(spec, 2, release)
                with folder:
                    page = _read(folder, "pages/ui_page_main.c")
                self.assertNotIn("lv_obj_set_style_pad_left(page->card, 40", page)
                self.assertNotIn("lv_obj_set_style_pad_right(page->card, 30", page)
                self.assertNotIn("lv_obj_set_style_pad_left(page->plain, 40", page)
                self.assertIn("lv_obj_set_style_pad_left(page->lbl, 9, LV_PART_MAIN);", page)

    def test_v4_null_checks_each_object_and_routes_to_the_frame(self) -> None:
        folder = _generate(_project(FRAMED_PAGE), 4)
        with folder:
            page = _read(folder, "pages/ui_page_main.c")
        lines = [line.strip() for line in page.splitlines()]
        for obj in ("page->internal.card__visual", "page->widgets.card"):
            index = lines.index(f"{obj} = lv_obj_create(page->root);")
            self.assertEqual(lines[index + 1], f"if (!{obj}) {{ ui_page_main_deinit(page); return false; }}")
        self.assertNotIn("lv_obj_set_style_pad_all(page->widgets.card, 0", page)
        self.assertIn("lv_obj_add_event_cb(page->widgets.card, ui_frame_follow_state, LV_EVENT_STATE_CHANGED, "
                      "page->internal.card__visual);", page)
        self.assertNotIn("ui_frame_follow_state, LV_EVENT_STATE_CHANGED, page->internal.box__visual", page)
        self.assertIn("if (page->internal.card__visual) lv_obj_add_flag(page->internal.card__visual, LV_OBJ_FLAG_HIDDEN);", page)
        self.assertIn("lv_obj_set_style_opa(page->internal.card__visual, 100, LV_PART_MAIN);", page)
        self.assertIn("if (page->internal.card__visual) lv_obj_set_style_bg_color(page->internal.card__visual", page)
        self.assertIn("ui_restore_visible(page->internal.card__visual, state->card_visible);", page)
        self.assertIn("lv_obj_remove_flag(page->widgets.box, LV_OBJ_FLAG_SCROLLABLE);", page)
        self.assertIn("lv_obj_add_flag(page->widgets.roll, LV_OBJ_FLAG_SCROLLABLE);", page)

    def test_v4_shared_only_groups_reach_the_frame_and_the_content(self) -> None:
        import re

        card = {"id": "card", "type": "container", "x": 20, "y": 20, "width": 140, "height": 100,
                "style": {"opa": 100, "transform_rotation": 150},
                "styles": [{"part": "main", "state": "pressed", "props": {"opa": 200}}]}
        child = {"id": "title", "type": "label", "parent": "card", "text": "Hi", "x": 0, "y": 0, "width": 80, "height": 20}
        component = {"name": "panel", "width": 160, "height": 120, "widgets": [card, child]}
        spec = _project([card, child, {"id": "inst", "type": "component", "component": "panel",
                                       "x": 0, "y": 120, "width": 160, "height": 120}], components=[component])
        folder = _generate(spec, 4)
        with folder:
            sources = {"page": (_read(folder, "pages/ui_page_main.c"), "page->internal.card__visual", "page->widgets.card"),
                       "component": (_read(folder, "components/ui_component_panel.c"),
                                     "comp->internal.card__visual", "comp->widgets.card")}
        for scope, (source, frame, content) in sources.items():
            with self.subTest(scope):
                for selector in ("LV_PART_MAIN", "LV_PART_MAIN | LV_STATE_PRESSED"):
                    pattern = r"lv_obj_add_style\(%s, &(ui_style_\w+), " + re.escape(selector) + r"\);"
                    on_frame = re.findall(pattern % re.escape(frame), source)
                    on_content = re.findall(pattern % re.escape(content), source)
                    self.assertEqual(len(on_frame), 1, selector)
                    self.assertEqual(on_frame, on_content, selector)
                self.assertIn(f"lv_obj_add_event_cb({content}, ui_frame_follow_state, LV_EVENT_STATE_CHANGED, {frame});",
                              source)

    def test_v4_component_frames_get_null_checks_and_scroll_flags(self) -> None:
        component = {"name": "panel", "width": 160, "height": 100, "widgets": [
            {"id": "frame", "type": "container", "x": 0, "y": 0, "width": 150, "height": 90, "style": {"border_width": 2}},
            {"id": "cap", "type": "label", "parent": "frame", "text": "c", "x": 0, "y": 0, "width": 40, "height": 20}]}
        spec = _project([{"id": "inst", "type": "component", "component": "panel", "x": 0, "y": 0, "width": 160, "height": 100}],
                        components=[component])
        folder = _generate(spec, 4)
        with folder:
            source = _read(folder, "components/ui_component_panel.c")
        lines = [line.strip() for line in source.splitlines()]
        index = lines.index("comp->internal.frame__visual = lv_obj_create(comp->root);")
        self.assertEqual(lines[index + 1], "if (!comp->internal.frame__visual) { ui_component_panel_deinit(comp); return false; }")
        self.assertIn("lv_obj_remove_flag(comp->widgets.frame, LV_OBJ_FLAG_SCROLLABLE);", source)


class PreviewInheritanceProgramTests(unittest.TestCase):
    """The preview program models the device's font inheritance and arc label."""

    def test_page_font_is_inherited_instead_of_set_on_every_widget(self) -> None:
        spec = _project([
            {"id": "plain", "type": "label", "text": "a", "x": 0, "y": 0, "width": 80, "height": 20},
            {"id": "big", "type": "label", "text": "b", "x": 0, "y": 30, "width": 80, "height": 20, "style": {"font_size": 28}},
            {"id": "tabs", "type": "tabview", "text": "A", "x": 0, "y": 60, "width": 150, "height": 100},
        ])
        spec["screen"]["font_size"] = 20
        program = emit_preview_program(lower_project(spec))
        self.assertEqual([(op["size"], op["family"], op["code"]) for op in _ops(program, "set_default_font")], [(20, "cjk", 32)])
        fonts = [(op["handle"], op["name"], op["value"]) for op in _ops(program, "apply_style") if op["name"].startswith("font")]
        handles = {op["object_id"]: op["handle"] for op in _ops(program, "create")}
        self.assertEqual(fonts, [(handles["big"], "font_size", 28)])

    def test_arc_without_text_shows_its_value_like_the_device(self) -> None:
        spec = _project([
            {"id": "gauge", "type": "arc", "x": 0, "y": 0, "width": 90, "height": 90, "value": 60},
            {"id": "named", "type": "arc", "x": 100, "y": 0, "width": 90, "height": 90, "value": 60, "text": "温度"},
            {"id": "empty", "type": "arc", "x": 200, "y": 0, "width": 90, "height": 90, "min_value": 5, "max_value": 50},
        ])
        program = emit_preview_program(lower_project(spec))
        handles = {op["object_id"]: op["handle"] for op in _ops(program, "create")}
        texts = {op["handle"]: (op["text"], op.get("role")) for op in _ops(program, "set_text")}
        self.assertEqual(texts[handles["gauge"]], ("60", "arc_value"))
        self.assertEqual(texts[handles["named"]], ("温度", None))
        self.assertEqual(texts[handles["empty"]], ("5", "arc_value"))

    def test_component_instances_are_one_object_like_the_device_root(self) -> None:
        spec = _project([{"id": "inst", "type": "component", "component": "card", "x": 0, "y": 0, "width": 80, "height": 40}],
                        components=[{"name": "card", "width": 80, "height": 40, "widgets": [
                            {"id": "cap", "type": "label", "text": "c", "x": 0, "y": 0, "width": 60, "height": 20}]}])
        program = emit_preview_program(lower_project(spec))
        create = next(op for op in _ops(program, "create") if op["object_id"] == "inst")
        self.assertEqual(create["kind"], "component")


if __name__ == "__main__":
    unittest.main()
