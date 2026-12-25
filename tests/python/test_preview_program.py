#!/usr/bin/env python3
"""PreviewProgram emitter + protocol tests (no emsdk required)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import PREVIEW_PROGRAM_VERSION, emit_preview_program
from ui_productivity import generate


ROOT = Path(__file__).resolve().parents[2]
GOLDEN_EXTENDED = ROOT / "tests" / "golden" / "v1" / "lvgl_extended" / "_dsl.json"


class PreviewProgramTests(unittest.TestCase):
    def test_protocol_v2_has_stable_numeric_codes(self) -> None:
        from codegen.v3.preview_program import PREVIEW_OPCODE_CODES, PREVIEW_WIDGET_CODES

        self.assertEqual(PREVIEW_PROGRAM_VERSION, 2)
        self.assertEqual(PREVIEW_OPCODE_CODES["create"], 3)
        self.assertEqual(PREVIEW_WIDGET_CODES["button"], 1)

    def test_emit_contains_capability_backed_opcodes(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 160, "height": 80},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "title", "type": "label", "text": "Hi", "x": 8, "y": 8, "width": 80, "height": 20},
                    {"id": "go", "type": "button", "text": "OK", "x": 8, "y": 40, "width": 64, "height": 28},
                ],
            }],
        }
        ir = lower_project(spec)
        program = emit_preview_program(ir, generation=3)
        self.assertEqual(program.version, PREVIEW_PROGRAM_VERSION)
        self.assertEqual(program.generation, 3)
        ops = [item["op"] for item in program.ops]
        self.assertEqual(ops[0], "reset")
        self.assertEqual(ops[-1], "commit")
        self.assertIn("create", ops)
        self.assertIn("attach", ops)
        self.assertIn("set_geometry", ops)
        self.assertIn("set_text", ops)
        create_kinds = {item["kind"] for item in program.ops if item["op"] == "create"}
        self.assertEqual(create_kinds, {"label", "button"})
        # CJK by default, as on the device: one page font that every widget inherits.
        default_fonts = [item for item in program.ops if item["op"] == "set_default_font"]
        self.assertEqual([(item["size"], item["family"]) for item in default_fonts], [(14, "cjk")])
        font_family_ops = [
            item for item in program.ops
            if item["op"] == "apply_style" and item.get("name") == "font_family"
        ]
        self.assertEqual(font_family_ops, [])

    def test_toggles_emit_only_checked_state_including_runtime_and_value_only_inputs(self) -> None:
        for kind in ("switch", "checkbox", "led"):
            for fields, expected in (({"value": 0}, False), ({"value": 1}, True),
                                     ({"checked": False, "value": 1}, False),
                                     ({"checked": True, "value": 1}, True)):
                with self.subTest(kind=kind, fields=fields):
                    spec = {"framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
                            "pages": [{"name": "main", "widgets": [{"id": "toggle", "type": kind, **fields}]}]}
                    ops = emit_preview_program(lower_project(spec)).ops
                    self.assertFalse(any(op["op"] == "set_value" for op in ops))
                    self.assertEqual([op["checked"] for op in ops if op["op"] == "set_state"], [expected])

    def test_page_and_component_leds_use_brightness_in_preview_and_native_exports(self) -> None:
        leds = [{"type": "led", "id": "lit", "checked": True, "value": 0},
                {"type": "led", "id": "unlit", "checked": False, "value": 1},
                {"type": "led", "id": "numeric", "value": 1}, {"type": "led", "id": "unset"}]
        spec = {"project": "lights", "framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
                "screen": {"width": 160, "height": 80},
                "components": [{"name": "panel", "width": 80, "height": 20, "widgets": leds}],
                "pages": [{"name": "main", "widgets": [*leds, {"type": "component", "id": "copy", "component": "panel"}]}]}
        expected = {"lit": True, "unlit": False, "numeric": True, "unset": False}
        program = emit_preview_program(lower_project(spec))
        states = {op["handle"]: op["checked"] for op in program.ops if op["op"] == "set_state"}
        for scope in ("", "copy."):
            self.assertEqual({name: states[program.handles[scope + name]] for name in expected}, expected)

        for sdk, api in (("8", 1), ("8", 2), ("9", 2), ("9", 3), ("9", 4)):
            with self.subTest(sdk=sdk, api=api), tempfile.TemporaryDirectory() as folder:
                out = Path(folder)
                generate({**spec, "lvgl_version": sdk}, out, generator_api_version=api)
                for directory in ("pages", "components"):
                    source = next((out / directory).glob("*.c")).read_text("utf-8")
                    for name, on in expected.items():
                        if api == 1 and name == "unset":
                            # Frozen v1 keeps LVGL's own default when the DSL supplies no state.
                            self.assertNotRegex(source, r"lv_led_(?:on|off)\([^;\n]*\bunset\)")
                        else:
                            setter = "lv_led_on" if on else "lv_led_off"
                            self.assertRegex(source, rf"{setter}\([^;\n]*\b{name}\);")

    def test_options_delta_restores_only_the_affected_selection(self) -> None:
        from codegen.v3.preview_delta import build_preview_delta

        for kind in ("dropdown", "roller"):
            with self.subTest(kind=kind):
                widgets = [{"id": name, "type": kind, "text": "A\nB\nC", "value": 2}
                           for name in ("first", "second")]
                spec = {"framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
                        "pages": [{"name": "main", "widgets": widgets}]}
                before = emit_preview_program(lower_project(spec), generation=1).to_dict()
                widgets[0]["text"] = "X\nY\nZ"
                after = emit_preview_program(lower_project(spec), generation=2).to_dict()
                delta = build_preview_delta(before, after)
                self.assertEqual(delta["kind"], "hot")
                self.assertEqual([op["op"] for op in delta["ops"]], ["set_options", "set_value"])
                options, selection = delta["ops"]
                self.assertEqual(selection["handle"], options["handle"])
                self.assertEqual(selection["value"], 2)

    def test_page_scoped_lowering_preserves_the_requested_program(self) -> None:
        spec = {
            "framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
            "pages": [{"name": name, "widgets": [{"id": "title", "type": "label", "text": name}]}
                      for name in ("main", "settings", "help")],
        }
        full = lower_project(spec)
        scoped = lower_project(spec, preview_page="settings")
        expected = emit_preview_program(full, page_name="settings", generation=17)
        actual = emit_preview_program(scoped, page_name="settings", generation=17)
        self.assertEqual(actual.to_dict(), expected.to_dict())

    def test_load_font_ops_emitted_when_fonts_provided(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 160, "height": 80},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "title", "type": "label", "text": "基础交互"},
            ]}],
        }
        fonts = [{"size": 14, "asset": "ui_project_font_14.bin", "family": "cjk"}]
        program = emit_preview_program(lower_project(spec), fonts=fonts)
        ops = program.ops
        self.assertEqual(ops[0]["op"], "reset")
        self.assertEqual(ops[1]["op"], "load_font")
        self.assertEqual(ops[1]["asset"], "ui_project_font_14.bin")
        self.assertEqual(ops[1]["size"], 14)

    def test_explicit_latin_font_family_not_overridden(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 160, "height": 80},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "title", "type": "label", "text": "Hi", "style": {"font_family": "latin"}},
                ],
            }],
        }
        program = emit_preview_program(lower_project(spec))
        families = [
            item["value"] for item in program.ops
            if item["op"] == "apply_style" and item.get("name") == "font_family"
        ]
        self.assertEqual(families, ["latin"])

    def test_parent_before_child_handles(self) -> None:
        spec = json.loads(GOLDEN_EXTENDED.read_text(encoding="utf-8"))
        ir = lower_project(spec)
        program = emit_preview_program(ir)
        handles = {0}
        for op in program.ops:
            if op["op"] == "create":
                self.assertNotIn(op["handle"], handles)
                handles.add(op["handle"])
            if op["op"] == "attach":
                self.assertIn(op["parent"], handles)
                self.assertIn(op["handle"], handles)
        self.assertTrue(any(op["op"] == "configure_flex" for op in program.ops))

    def test_generate_v3_writes_preview_program(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 100, "height": 80},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [{"id": "t", "type": "label", "text": "A", "x": 0, "y": 0, "width": 20, "height": 20}]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out, generator_api_version=3)
            program_path = out / "preview" / "preview_program.json"
            self.assertTrue(program_path.is_file())
            payload = json.loads(program_path.read_text(encoding="utf-8"))
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["version"], 2)
            self.assertGreaterEqual(len(payload["ops"]), 3)
            self.assertEqual(manifest["wasm_preview"]["status"], "emitter_ready")
            self.assertEqual(manifest["wasm_preview"]["program_ops"], len(payload["ops"]))

    def test_component_is_expanded_with_scoped_handles(self) -> None:
        spec = {
            "project": "demo", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 80}, "initial_page": "main",
            "components": [{
                "name": "card", "width": 80, "height": 40,
                "props": {"title": "默认"},
                "widgets": [{"id": "caption", "type": "label", "text": "{{title}}", "x": 2, "y": 2, "width": 70, "height": 20}],
            }],
            "pages": [{"name": "main", "widgets": [{
                "id": "left", "type": "component", "component": "card",
                "props": {"title": "实时组件"}, "x": 0, "y": 0, "width": 80, "height": 40,
            }]}],
        }
        program = emit_preview_program(lower_project(spec))
        creates = {op.get("object_id"): op for op in program.ops if op["op"] == "create"}
        self.assertIn("left", creates)
        self.assertIn("left.caption", creates)
        text = next(op for op in program.ops if op["op"] == "set_text" and op["handle"] == creates["left.caption"]["handle"])
        self.assertEqual(text["text"], "实时组件")


if __name__ == "__main__":
    unittest.main()
