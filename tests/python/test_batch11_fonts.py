"""Device fonts per size: each project font size holds only the characters that can render at it."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.resource_budget import resource_report
from domain.project import project_font_sizes
from infrastructure.font_subset import font_text_by_size, project_font_manifest, project_text
from infrastructure.font_tools import find_font_converter, generate_preview_font_bins, generate_project_font
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate


def _label(wid: str, text: str, size: int | None = None, **extra) -> dict:
    widget = {"id": wid, "type": "label", "x": 0, "y": 0, "width": 120, "height": 24, "text": text, **extra}
    if size is not None:
        widget["style"] = {"font_size": size}
    return widget


def _project(*widgets: dict, **extra) -> dict:
    return {
        "project": "per_size_fonts", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": list(widgets)}],
        **extra,
    }


def _sets(spec: dict) -> dict[int, set[str]]:
    return {size: set(text) for size, text in font_text_by_size(spec, project_font_sizes(spec)).items()}


class PerSizeCharacterTests(unittest.TestCase):
    def test_each_size_gets_the_text_rendered_at_it_and_the_default_keeps_all(self) -> None:
        spec = _project(_label("body", "正文"), _label("title", "标题", 24), _label("note", "注释", 18))
        sets = _sets(spec)
        self.assertEqual(sets[14], set(project_text(spec)), "the default size is every page root's font")
        self.assertEqual(sets[24], set("标题 "))
        self.assertEqual(sets[18], set("注释 "))

    def test_children_take_their_ancestors_sizes_in_every_state(self) -> None:
        box = {"id": "box", "type": "container", "x": 0, "y": 0, "width": 200, "height": 100,
               "style": {"font_size": 24}, "styles": [{"part": "main", "state": "pressed", "props": {"font_size": 30}}]}
        child = _label("child", "继承", parent="box")
        own = _label("own", "自有", 18, parent="box")
        sets = _sets(_project(box, child, own))
        # LVGL inherits the text font from the parent, in the parent's current state.
        self.assertLessEqual(set("继承"), sets[24])
        self.assertLessEqual(set("继承"), sets[30])
        # A main font of its own stops inheritance.
        self.assertLessEqual(set("自有"), sets[18])
        self.assertFalse(set("自有") & (sets[24] | sets[30]))

    def test_state_rules_add_sizes(self) -> None:
        button = {"id": "ok", "type": "button", "text": "确定", "x": 0, "y": 0, "width": 80, "height": 30,
                  "style": {"font_size": 20}, "styles": [{"part": "main", "state": "pressed", "props": {"font_size": 24}}]}
        sets = _sets(_project(button))
        self.assertLessEqual(set("确定"), sets[20])
        self.assertLessEqual(set("确定"), sets[24])

    def test_component_text_follows_its_instances_sizes(self) -> None:
        spec = _project({"id": "card1", "type": "component", "component": "card", "x": 0, "y": 0,
                         "style": {"font_size": 22}})
        spec["components"] = [{"name": "card", "width": 100, "height": 40, "widgets": [_label("caption", "卡片")]}]
        self.assertLessEqual(set("卡片"), _sets(spec)[22])

    def test_translations_follow_their_widget(self) -> None:
        spec = _project(_label("title", "标题", 24, text_key="headline"), _label("note", "注释", 18),
                        translations={"en": {"headline": "Big", "pages.main.note.text": "Small"}})
        sets = _sets(spec)
        self.assertLessEqual(set("Big"), sets[24])
        self.assertLessEqual(set("Small"), sets[18])
        self.assertFalse(set("Big") & sets[18], "a translation renders only where its widget does")
        self.assertFalse(set("Small") & sets[24])

    def test_a_shared_text_key_brings_its_source_text_to_every_widget_size(self) -> None:
        # Both labels show the key's source text (the first owner's) and its translations.
        spec = _project(_label("greet", "你好世界", text_key="greet"),
                        {"id": "big", "type": "label", "x": 0, "y": 30, "width": 200, "height": 40,
                         "text_key": "greet", "style": {"font_size": 30}},
                        translations={"en": {"greet": "Hello"}})
        self.assertLessEqual(set("你好世界Hello"), _sets(spec)[30])

    def test_widgets_without_text_keep_lvgls_default_text(self) -> None:
        widgets = [
            {"id": "box", "type": "checkbox", "x": 0, "y": 0, "width": 120, "height": 30, "style": {"font_size": 24}},
            {"id": "pick", "type": "dropdown", "x": 0, "y": 40, "width": 120, "height": 30, "style": {"font_size": 20}},
            {"id": "empty", "type": "label", "x": 0, "y": 80, "width": 120, "height": 30, "style": {"font_size": 26}},
            _label("source", "Check box Option 12345 Text"),
        ]
        sets = _sets(_project(*widgets))
        self.assertLessEqual(set("Check box"), sets[24])
        self.assertLessEqual(set("Option 123"), sets[20])
        self.assertLessEqual(set("Text"), sets[26])

    def test_spans_count_only_on_span_groups(self) -> None:
        # A label left with a span list (from an earlier spangroup) must not break the export.
        stale = _label("stale", "标题", 24, spans=[{"text": "x", "font_size": 400}])
        self.assertEqual(_sets(_project(stale))[24], set("标题 "))

    def test_text_the_project_does_not_spell_out_keeps_every_character(self) -> None:
        cases = {
            "binding": _label("value", "温度", 26, binding={"text": "sensor.temperature"}),
            "external control": _label("value", "温度", 26, external_control={"properties": ["text"]}),
            "text input": {"id": "entry", "type": "textarea", "x": 0, "y": 0, "width": 120, "height": 40,
                           "style": {"font_size": 26}},
            "keyboard keys": {"id": "keys", "type": "keyboard", "x": 0, "y": 0, "width": 300, "height": 120,
                              "style": {"font_size": 26}},
            "scale ticks": {"id": "dial", "type": "scale", "x": 0, "y": 0, "width": 120, "height": 120,
                            "style": {"font_size": 26}},
        }
        for name, widget in cases.items():
            with self.subTest(name):
                spec = _project(widget, _label("other", "其他字符"))
                self.assertEqual(_sets(spec)[26], set(project_text(spec)))

    def test_text_no_widget_owns_reaches_every_size(self) -> None:
        button = {"id": "go", "type": "button", "text": "开始", "x": 0, "y": 0, "width": 80, "height": 30,
                  "events": {"clicked": {"action": "set", "target": "status", "property": "text", "value": "运行中"}}}
        sets = _sets(_project(button, _label("status", "待机", 24)))
        # The event writes "运行中" into another widget at runtime.
        self.assertLessEqual(set("运行中"), sets[24])

    def test_spinbox_sizes_get_its_digits(self) -> None:
        spinbox = {"id": "count", "type": "spinbox", "x": 0, "y": 0, "width": 120, "height": 40,
                   "style": {"font_size": 28}}
        self.assertLessEqual(set("0123456789.-+"), _sets(_project(spinbox, _label("other", "其他")))[28])

    def test_explicit_characters_keep_one_set_for_every_size(self) -> None:
        spec = _project(_label("title", "标题", 24), project_font={"characters": "0-9"})
        sets = _sets(spec)
        self.assertEqual(sets[24], sets[14])
        self.assertEqual(sets[24], set("0123456789"))

    def test_every_set_is_part_of_the_union(self) -> None:
        spec = _project(_label("title", "标题", 24), _label("emoji", "符号\n", 24))
        union = set(project_text(spec))
        for size, chars in _sets(spec).items():
            self.assertLessEqual(chars, union, size)


class ManifestAndBudgetTests(unittest.TestCase):
    def test_the_manifest_lists_per_size_digests_only_when_sets_differ(self) -> None:
        spec = _project(_label("body", "正文"), _label("title", "标题", 24))
        sizes = project_font_sizes(spec)
        plain = project_font_manifest(spec, sizes)
        self.assertNotIn("# charset", plain)
        per_size = project_font_manifest(spec, sizes, font_text_by_size(spec, sizes))
        self.assertIn("# charset: per_size", per_size)
        self.assertIn("# size 24: 3 U+0020,U+6807,U+9898\n", per_size)
        self.assertRegex(per_size, r"# size 14: \d+ all\n")
        # Codepoint lines (read by other tools) stay the union.
        self.assertEqual(re.findall(r"(?m)^U\+.*$", plain), re.findall(r"(?m)^U\+.*$", per_size))
        # Moving text between existing sizes changes the manifest, and so every cache key.
        moved = _project(_label("body", "标题"), _label("title", "正文", 24))
        self.assertNotEqual(per_size, project_font_manifest(moved, sizes, font_text_by_size(moved, sizes)))

    def test_budget_rows_count_each_sizes_own_characters(self) -> None:
        spec = _project(_label("body", "正文内容很多很多"), _label("title", "标题", 24))
        rows = {row["size"]: row for row in resource_report(spec, ProjectAssets())["fonts"] if row["font_id"] == "default"}
        self.assertEqual(rows[24]["glyphs"], 3)
        self.assertEqual(rows[14]["glyphs"], len(project_text(spec)))


def _runnable_converter() -> dict[str, str] | None:
    """lv_font_conv with a node that runs here (the bundled one, else node on PATH)."""
    profile = dict(find_font_converter())
    converter = profile.get("font_converter")
    if not converter or not Path(converter).is_file():
        return None
    for node in (profile.get("font_node"), shutil.which("node")):
        if not node:
            continue
        try:
            subprocess.run([node, "--version"], capture_output=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError):
            continue
        return {"font_node": node, "font_converter": converter}
    return None


class DeviceFontConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = _runnable_converter()
        if self.profile is None:
            self.skipTest("lv_font_conv not available")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _glyphs(self, out: Path, size: int) -> set[str]:
        text = (out / "dependencies" / "fonts" / f"ui_project_font_{size}.c").read_text(encoding="utf-8")
        return {chr(int(code, 16)) for code in re.findall(r"/\* U\+([0-9A-F]+) ", text)}

    def test_each_converted_size_holds_exactly_its_characters(self) -> None:
        spec = _project(_label("body", "正文内容"), _label("title", "标题", 24))
        sizes = project_font_sizes(spec)
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            self.assertIsNotNone(generate_project_font(spec, self.root, self.profile, sizes=sizes, per_size=True))
        expected = font_text_by_size(spec, sizes)
        for size in sizes:
            self.assertEqual(self._glyphs(self.root, size), set(expected[size]), size)

    def test_text_moving_between_sizes_is_converted_again(self) -> None:
        cache = self.root / "cache"
        before = _project(_label("body", "正文"), _label("title", "标题", 24))
        after = _project(_label("body", "标题"), _label("title", "正文", 24))
        sizes = project_font_sizes(before)
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(cache)}):
            generate_project_font(before, self.root / "a", self.profile, sizes=sizes, per_size=True)
            # Same union and sizes; a stale cache hit would keep "标题" at 24px.
            generate_project_font(after, self.root / "a", self.profile, sizes=sizes, per_size=True)
            generate_project_font(after, self.root / "b", self.profile, sizes=sizes, per_size=True)
        for out in (self.root / "a", self.root / "b"):
            self.assertEqual(self._glyphs(out, 24), set("正文 "), out.name)

    def _generate(self, out: Path, **kwargs) -> None:
        spec = _project(_label("body", "正文"), _label("title", "标题", 24))
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}), \
                mock.patch("infrastructure.font_tools.find_font_converter", return_value=self.profile):
            generate(spec, out, **kwargs)

    def test_device_export_converts_each_size_with_its_own_characters(self) -> None:
        self._generate(self.root)
        self.assertEqual(self._glyphs(self.root, 24), set("标题 "))
        self.assertEqual(self._glyphs(self.root, 14), set(project_text(_project(_label("body", "正文"), _label("title", "标题", 24)))))

    def test_per_size_fonts_off_keeps_every_character(self) -> None:
        self._generate(self.root, per_size_fonts=False)
        self.assertEqual(self._glyphs(self.root, 24), set(" 正文标题"))

    def test_preview_font_bins_keep_every_character(self) -> None:
        spec = _project(_label("body", "正文"), _label("title", "标题", 24))
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            bins = generate_preview_font_bins(spec, self.root, self.profile)
        self.assertEqual(sorted(row["size"] for row in bins), [14, 24])
        manifest = (self.root / "dependencies" / "fonts" / "ui_project_font.chars.txt").read_text(encoding="utf-8")
        self.assertNotIn("# charset", manifest)


class SimulatorFontModeTests(unittest.TestCase):
    def test_the_simulator_asks_generate_for_per_size_fonts_like_the_device(self) -> None:
        # Live UDP edits, which could move text between sizes, no longer exist.
        import infrastructure.lvgl_simulator as simulator

        class Stop(Exception):
            pass

        calls = []

        def record(*args, **kwargs):
            calls.append(kwargs)
            raise Stop

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(simulator, "preflight", return_value=[]), \
                mock.patch.object(simulator, "generate", side_effect=record):
            with self.assertRaises(Stop):
                simulator.create_project(_project(_label("title", "标题", 24)), Path(tmp), {})
        self.assertIs(calls[0].get("per_size_fonts"), True)


if __name__ == "__main__":
    unittest.main()
