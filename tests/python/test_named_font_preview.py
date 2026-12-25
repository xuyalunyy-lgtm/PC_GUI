"""Named project fonts (font_id) reach the WASM canvas: program ops, preview bins, and rendered pixels."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from application.project_diagnostics import diagnose_project
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from infrastructure.lvgl_simulator import find_embedded_runtime, find_font_converter, generate_preview_font_bins
from infrastructure.project_assets import ProjectAssets

ROOT = Path(__file__).resolve().parents[2]
MONTSERRAT = ROOT / "runtime/lvgl-8.4.0/scripts/built_in_font/Montserrat-Medium.ttf"


def _spec(*, label_style: dict | None = None, rules: list | None = None, fonts: bool = True) -> dict:
    label = {"id": "readout", "type": "label", "text": "Hello 123", "x": 4, "y": 4, "width": 150, "height": 40}
    if label_style is not None:
        label["style"] = label_style
    if rules is not None:
        label["styles"] = rules
    spec = {
        "project": "named_preview", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 160, "height": 48, "font_size": 18}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [label]}],
    }
    if fonts:
        spec["project_fonts"] = [{"id": "title", "label": "Title", "source": "fonts/title.ttf", "bpp": 4}]
    return spec


def _font_ops(program) -> list[dict]:
    return [op for op in program.to_dict()["ops"]
            if op.get("op") == "apply_style" and op.get("name") in {"font_family", "font_size"}]


class NamedFontPreviewProgramTests(unittest.TestCase):
    def test_base_style_font_id_selects_the_font_at_the_device_size(self) -> None:
        program = emit_preview_program(lower_project(_spec(label_style={"font_id": "title"})))
        ops = _font_ops(program)
        self.assertEqual([(op["name"], op["value"]) for op in ops],
                         [("font_size", 18), ("font_family", "font:title")])
        self.assertEqual(ops[-1]["dsl_path"], "/pages/0/widgets/readout/style/font_id")

    def test_an_explicit_size_is_kept(self) -> None:
        program = emit_preview_program(lower_project(_spec(label_style={"font_id": "title", "font_size": 24})))
        self.assertEqual([(op["name"], op["value"]) for op in _font_ops(program)],
                         [("font_size", 24), ("font_family", "font:title")])

    def test_unregistered_ids_and_state_rules_do_not_switch_the_preview_font(self) -> None:
        ghost = emit_preview_program(lower_project(_spec(label_style={"font_id": "title"}, fonts=False)))
        # Without a usable named font the label inherits the page's CJK font (set_default_font).
        self.assertEqual([op["value"] for op in _font_ops(ghost)], [])
        pressed = [{"part": "main", "state": "pressed", "props": {"font_id": "title"}}]
        rule_only = emit_preview_program(lower_project(_spec(rules=pressed)))
        self.assertEqual([op["value"] for op in _font_ops(rule_only)], [])

    def test_preview_notice_only_for_fonts_used_in_state_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fonts").mkdir()
            (root / "fonts" / "title.ttf").write_bytes(b"placeholder")
            assets = ProjectAssets(root / "images")
            base_only = [i.code for i in diagnose_project(_spec(label_style={"font_id": "title"}), resources=assets)]
            self.assertNotIn("font.named_preview_fallback", base_only)
            pressed = [{"part": "main", "state": "pressed", "props": {"font_id": "title"}}]
            in_rule = [i for i in diagnose_project(_spec(rules=pressed), resources=assets)
                       if i.code == "font.named_preview_fallback"]
            self.assertEqual(len(in_rule), 1)
            self.assertIn("title", in_rule[0].message)


class NamedFontPreviewRenderTests(unittest.TestCase):
    """Real lv_font_conv bins rendered by the published WASM kernel."""

    TEST_SUITE = "e2e"

    def setUp(self) -> None:
        self.profile = find_embedded_runtime("9.5.0") or find_font_converter()
        if not self.profile.get("font_node") or not self.profile.get("font_converter") or not MONTSERRAT.is_file():
            self.skipTest("requires lv_font_conv, Node and the LVGL font fixtures")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "fonts").mkdir()
        shutil.copyfile(MONTSERRAT, self.root / "fonts" / "title.ttf")
        self.assets = ProjectAssets(self.root / "images")

    def _render(self, name: str, spec: dict, *, drop_named_bins: bool = False) -> tuple[bytes, list[dict]]:
        out = self.root / name
        bins = generate_preview_font_bins(spec, out, self.profile, resources=self.assets)
        if drop_named_bins:
            bins = [item for item in bins if item["family"] == "cjk"]
        program = emit_preview_program(lower_project(spec), fonts=bins)
        program_path = out / "program.json"
        program_path.write_text(program.to_json(), "utf-8")
        frame = out / "frame.rgba"
        run = subprocess.run([self.profile["font_node"], ROOT / "preview_wasm/tests/capture_program_fonts.mjs",
                              program_path, frame, out / "dependencies" / "fonts"],
                             capture_output=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
        data = frame.read_bytes()
        self.assertEqual(len(data), 160 * 48 * 4)
        return data, bins

    def test_named_font_renders_different_glyphs_and_falls_back_cleanly(self) -> None:
        default_frame, default_bins = self._render("default", _spec())
        self.assertEqual({item["family"] for item in default_bins}, {"cjk"})

        named_frame, named_bins = self._render("named", _spec(label_style={"font_id": "title"}))
        self.assertIn(("font:title", 18), {(item["family"], item["size"]) for item in named_bins})
        self.assertTrue(all(item["path"].is_file() for item in named_bins))
        self.assertNotEqual(hashlib.sha256(named_frame).digest(), hashlib.sha256(default_frame).digest(),
                            "the label must be drawn with the named font, not the default one")

        # The same widget at the project size with the default font, for comparison.
        sized_default, _ = self._render("sized", _spec(label_style={"font_size": 18}))
        self.assertNotEqual(named_frame, sized_default, "same size, different typeface")

        # Without the named bins the kernel falls back to the project subset at that size.
        fallback, _ = self._render("fallback", _spec(label_style={"font_id": "title"}), drop_named_bins=True)
        self.assertEqual(fallback, sized_default)


if __name__ == "__main__":
    unittest.main()
