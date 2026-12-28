"""Batch 3: page snapshots keep only changeable text, C literals carry UTF-8 bytes, compat header is C++-safe."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from codegen.cwriter import CWriter
from codegen.runtime_state import _text_set_targets, runtime_text_tracked
from codegen.v3.emitters import events as event_emitter
from codegen.v3.emitters.data_compat import emit_v2_compat_adapter
from codegen.v3.emitters.data_port import _c_string
from codegen.v3.emitters.scenario import scenario_converter_script
from codegen.v3.enums import EventAction
from codegen.v3.lower import lower_project
from codegen.v3.types import EventActionCommand
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]
EMOJI_TEXT = "温度 🔥 OK"


def _v4_spec(**overrides) -> dict:
    spec = {
        "project": "snapshot_text", "framework": "lvgl", "lvgl_version": "9",
        "generator_api_version": 4, "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "title", "type": "label", "text": "Static title", "x": 0, "y": 0, "width": 120, "height": 20},
            {"id": "status", "type": "label", "text": "Idle", "x": 0, "y": 30, "width": 120, "height": 20,
             "external_control": {"properties": ["text"]}},
            {"id": "note", "type": "label", "text": "Note", "x": 0, "y": 60, "width": 120, "height": 20},
            {"id": "go", "type": "button", "text": "Go", "x": 0, "y": 90, "width": 80, "height": 30,
             "events": {"clicked": {"action": "set", "target": "note", "property": "text", "value": "Done"}}},
            {"id": "name", "type": "textarea", "text": "", "x": 0, "y": 130, "width": 160, "height": 40},
        ]}],
    }
    spec.update(overrides)
    return spec


class SnapshotTextTests(unittest.TestCase):
    def test_only_text_that_can_change_is_snapshotted(self) -> None:
        page = lower_project(_v4_spec()).pages[0]
        targets = _text_set_targets(page)
        tracked = {w.object_id for w in page.widgets if runtime_text_tracked(w, targets)}
        self.assertEqual(targets, {"note"})
        # title: static; go: a static button caption. status: external control;
        # note: a "set text" target; name: user input.
        self.assertEqual(tracked, {"status", "note", "name"})

    def test_generated_header_uses_the_project_capacity_and_drops_static_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            out = Path(tmp)
            generate(_v4_spec(control_text_capacity=64), out)
            header = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
        self.assertIn("#define UI_PAGE_RUNTIME_TEXT_CAPACITY 64", header)
        for kept in ("status_text", "note_text", "name_text"):
            self.assertIn(f"char {kept}[UI_PAGE_RUNTIME_TEXT_CAPACITY];", header)
        for dropped in ("title_text", "go_text"):
            self.assertNotIn(f"char {dropped}[", header)


class Utf8LiteralTests(unittest.TestCase):
    def test_c99_trigraphs_are_escaped_without_changing_other_question_marks(self) -> None:
        for suffix in "=/'()!<>-":
            with self.subTest(suffix=suffix):
                self.assertEqual(_c_string("??" + suffix), '"?\\?' + suffix + '"')
        self.assertEqual(_c_string("Ready? ?? OK???"), '"Ready? ?? OK???"')
        self.assertEqual(_c_string("中A???/??!"), r'"\xE4\xB8\xAD""A??\?/?\?!"')

    def test_c_literals_carry_utf8_bytes_instead_of_json_unicode_escapes(self) -> None:
        literal = _c_string(EMOJI_TEXT)
        self.assertNotIn("\\u", literal)
        self.assertNotIn("\\U", literal)
        self.assertIn("\\xF0\\x9F\\x94\\xA5", literal)  # the emoji, not a surrogate pair

    def test_command_payload_and_name_are_utf8_literals(self) -> None:
        payload = EventActionCommand(command="device.say", payload=EMOJI_TEXT)
        event = types.SimpleNamespace(action=EventAction.COMMAND, payload=payload, dsl_path="/pages/0/widgets/0/events/clicked")
        source = CWriter()
        event_emitter._emit_action(source, types.SimpleNamespace(widgets=()), event, {}, None)
        text = source.text()
        self.assertIn("\\xF0\\x9F\\x94\\xA5", text)
        self.assertNotIn("\\u", text)
        self.assertIn('"device.say"', text)

    def test_scenario_converter_writes_utf8_literals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scenario_to_c.py"
            script.write_text(scenario_converter_script(), encoding="utf-8")
            scenario = root / "demo.agscenario.json"
            scenario.write_text(json.dumps({"schema": "agent-gui-debug-scenario-v1", "actions": [
                {"type": "data", "at_ms": 0, "point": "sensor.label", "value": EMOJI_TEXT,
                 "target": {"page": "主页", "widget_id": "status"}},
                {"type": "data", "at_ms": 1, "point": "sensor.label", "value": "Ready???/??!"},
            ]}, ensure_ascii=False), encoding="utf-8")
            output = root / "demo_scenario.c"
            run = subprocess.run([sys.executable, "-I", str(script), str(scenario), str(output)],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            text = output.read_text(encoding="utf-8")
        self.assertIn('"\\xE4\\xB8\\xBB\\xE9\\xA1\\xB5"', text)  # 主页
        self.assertNotIn('"\\u', text)
        self.assertIn(r"Ready??\?/?\?!", text)


class MissingGlyphTests(unittest.TestCase):
    def test_codepoints_the_font_cannot_draw_are_left_out_of_the_conversion(self) -> None:
        from infrastructure.font_subset import _font_range_args, font_codepoints

        cjk = ROOT / "fonts" / "SourceHanSansSC-Regular.otf"
        codes = font_codepoints(cjk)
        self.assertIsNotNone(codes)
        self.assertIn(ord("中"), codes)
        self.assertNotIn(0x1F525, codes)
        self.assertEqual(_font_range_args("A中🔥", cjk), ["--range", "0x41-0x41", "--range", "0x4E2D-0x4E2D"])
        self.assertIn("0x1F525-0x1F525", _font_range_args("A中🔥"), "without a font nothing is filtered")
        self.assertIsNone(font_codepoints(ROOT / "README.md"), "an unreadable font disables filtering")

    def test_text_with_an_emoji_still_exports(self) -> None:
        from infrastructure.lvgl_simulator import find_font_converter

        if not find_font_converter().get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        spec = _v4_spec(lvgl_release="9.5.0")  # a release packages the converted fonts
        spec["pages"][0]["widgets"][0]["text"] = EMOJI_TEXT
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            out = Path(tmp)
            generate(spec, out)  # used to fail: lv_font_conv rejects a range without glyphs
            font_c = (out / "dependencies" / "fonts" / "ui_project_font_14.c").read_text(encoding="utf-8")
        self.assertIn("U+6E29", font_c.upper().replace("0X", "U+"))  # 温 is converted


class CompatHeaderTests(unittest.TestCase):
    def test_v2_compat_header_has_cpp_linkage_guard(self) -> None:
        header, _source = emit_v2_compat_adapter()
        self.assertIn('#ifdef __cplusplus\nextern "C" {\n#endif', header)
        self.assertTrue(header.rstrip().endswith("#endif"))


class GeneratedCodeCompileTests(unittest.TestCase):
    """The changed literals and snapshots compile as C99 and the headers as C++17."""

    TEST_SUITE = "integration"

    def test_v4_output_compiles_with_werror_and_headers_in_cpp(self) -> None:
        from application.compile_check import check_generated_c
        from domain.project import normalize_project

        profile = find_embedded_runtime("9.5.0")
        if not profile or not profile.get("compiler"):
            self.skipTest("LVGL 9.5.0 toolchain not installed")
        spec = _v4_spec()
        spec["pages"][0]["widgets"][3]["text"] = EMOJI_TEXT + "??/"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            out = Path(tmp)
            generate(spec, out, preserve=True)
            check_generated_c(out, normalize_project(spec, copy_data=False))
            clangxx = Path(profile["compiler"]).with_name("clang++.exe")
            if not clangxx.is_file():
                return
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
            probe = out / "cpp_probe.cpp"
            headers = ["ui_generated.h", "pages/ui_page_main.h"]
            if (out / "user" / "ui_data_port_v2_compat.h").is_file():
                headers.append("user/ui_data_port_v2_compat.h")
            probe.write_text("".join(f'#include "{h}"\n' for h in headers) + "int cpp_probe_ok;\n", encoding="utf-8")
            res = subprocess.run(
                [str(clangxx), "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
                 "-isystem", profile["lvgl_root"], "-DLV_CONF_SKIP",
                 *(f"-D{m}=1" for m in manifest["required_lvgl_config"]),
                 *(f"-I{d}" for d in manifest["build"]["include_dirs"]), str(probe)],
                cwd=out, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
