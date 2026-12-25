"""Project fonts never fall back to themselves, and the export suggests the LVGL features the UI leaves unused."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from codegen.device_requirements import device_manifest, lv_conf_suggestions, unused_lvgl_features
from domain.project import normalize_project
from infrastructure.font_subset import _patch_converted_font_c, _project_font_header_text
from infrastructure.font_tools import find_font_converter, generate_project_font
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate

# The tail of an lv_font_conv 1.5.3 lvgl-format font.
CONVERTED = """#ifdef LV_LVGL_H_INCLUDE_SIMPLE
#include "lvgl.h"
#else
#include "lvgl/lvgl.h"
#endif

const lv_font_t ui_project_font_16 = {
    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */
#if LV_VERSION_CHECK(8, 2, 0) || LVGL_VERSION_MAJOR >= 9
    .fallback = NULL,
#endif
    .user_data = NULL,
};
"""

# Just enough of lv_font_t to compile the patched initializer without LVGL.
STUB = """#include <stddef.h>
typedef struct lv_font_t { const struct lv_font_t *fallback; int id; } lv_font_t;
extern const lv_font_t ui_project_font_14, ui_project_font_16, other_font;
#ifndef LV_FONT_DEFAULT
#define LV_FONT_DEFAULT &other_font
#endif
const lv_font_t other_font = {NULL, 0};
const lv_font_t ui_project_font_14 = {
FALLBACK_14
    .id = 14,
};
const lv_font_t ui_project_font_16 = {
FALLBACK_16
    .id = 16,
};
int main(void) {
    const lv_font_t *f14 = ui_project_font_14.fallback, *f16 = ui_project_font_16.fallback;
    return (f14 ? f14->id + 1 : 0) * 100 + (f16 ? f16->id + 1 : 0);
}
"""


def _label(wid: str, text: str, size: int | None = None, **extra) -> dict:
    widget = {"id": wid, "type": "label", "x": 0, "y": 0, "width": 120, "height": 24, "text": text, **extra}
    if size is not None:
        widget["style"] = {"font_size": size}
    return widget


def _spec(*widgets: dict, **extra) -> dict:
    return {
        "project": "fallback", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": list(widgets)}],
        **extra,
    }


def _fallback_block(font_c: str) -> str:
    return re.search(r"\n(\s*/\* Characters missing here.*?\n#endif)", font_c, re.S).group(1)


class FontFallbackTests(unittest.TestCase):
    def test_converted_font_falls_back_to_lv_font_default_but_never_to_itself(self) -> None:
        text = _patch_converted_font_c(CONVERTED, Path("/fonts/x.otf"), Path("/out/ui_project_font_16.c"))
        self.assertIn("    .fallback = LV_FONT_DEFAULT == &ui_project_font_16 ? NULL : LV_FONT_DEFAULT,", text)
        self.assertIn("#if defined(UI_PROJECT_FONT_FALLBACK)\n    .fallback = UI_PROJECT_FONT_FALLBACK,", text)
        self.assertNotIn(".fallback = NULL", text)
        self.assertNotIn("built-in CJK", text)
        self.assertEqual(text.count(".fallback ="), 3)
        self.assertIn('#include "lvgl.h"\n#endif', text)

    def test_header_explains_the_fallback_and_how_to_leave_montserrat_out(self) -> None:
        spec = normalize_project(_spec(_label("a", "文字"), screen={"width": 320, "height": 240, "font_size": 16}))
        header = _project_font_header_text(spec, converted=True)
        self.assertIn("UI_PROJECT_FONT_FALLBACK", header)
        self.assertIn("LV_SYMBOL_*", header)
        self.assertIn("#define LV_FONT_CUSTOM_DECLARE LV_FONT_DECLARE(ui_project_font_16)", header)
        self.assertIn("#define LV_FONT_DEFAULT &ui_project_font_16", header)
        self.assertNotIn("#define UI_PROJECT_FONT_FALLBACK", header.replace("define UI_PROJECT_FONT_FALLBACK as", ""))

    def _compile_and_run(self, defines: list[str]) -> int:
        compiler = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")
        if not compiler:
            self.skipTest("no C compiler")
        source = STUB
        for size in (14, 16):
            patched = _patch_converted_font_c(CONVERTED.replace("ui_project_font_16", f"ui_project_font_{size}"),
                                              Path("x.otf"), Path(f"ui_project_font_{size}.c"))
            source = source.replace(f"FALLBACK_{size}", _fallback_block(patched))
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder) / "fallback.c"
            program.write_text(source, encoding="utf-8")
            build = subprocess.run([compiler, "-std=c99", "-Wall", "-Wextra", "-Werror", *defines, str(program),
                                    "-o", str(Path(folder) / "fallback")], capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            return subprocess.run([str(Path(folder) / "fallback")], capture_output=True).returncode

    def test_a_project_font_made_lv_font_default_ends_the_fallback_chain(self) -> None:
        # Exit code: (fallback id + 1) * 100 for 14 px plus fallback id + 1 for 16 px; 0 means NULL.
        self.assertEqual(self._compile_and_run([]), 101, "both fall back to LV_FONT_DEFAULT")
        self.assertEqual(self._compile_and_run(["-DLV_FONT_DEFAULT=&ui_project_font_14"]), 15,
                         "14 px is LV_FONT_DEFAULT: no fallback; 16 px falls back to 14 px")
        self.assertEqual(self._compile_and_run(["-DLV_FONT_DEFAULT=&ui_project_font_14",
                                                "-DUI_PROJECT_FONT_FALLBACK=NULL"]), 0)

    def test_project_and_named_fonts_get_the_guarded_fallback(self) -> None:
        profile = find_font_converter()
        if not profile.get("font_node") or not profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "fonts").mkdir()
            shutil.copy2(FONT_DIR / "SourceHanSansSC-Regular.otf", root / "fonts" / "brand.otf")
            spec = normalize_project(_spec(
                _label("a", "正文"), _label("b", "标题", style={"font_id": "brand", "font_size": 20}),
                project_fonts=[{"id": "brand", "source": "fonts/brand.otf"}]))
            with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                generate_project_font(spec, root / "out", profile, resources=ProjectAssets(root / "images"))
            fonts = root / "out" / "dependencies" / "fonts"
            for name in ("ui_project_font_14", "ui_font_brand_20"):
                text = (fonts / f"{name}.c").read_text(encoding="utf-8")
                self.assertIn(f".fallback = LV_FONT_DEFAULT == &{name} ? NULL : LV_FONT_DEFAULT,", text)
                self.assertEqual(text.count(".fallback ="), 3, name)


class LvConfAdviceTests(unittest.TestCase):
    def _device(self, *widgets: dict, **extra) -> dict:
        spec = normalize_project(_spec(*widgets, **extra))
        return device_manifest(spec, spec)

    def test_unused_features_are_suggested_and_used_ones_with_their_dependencies_are_not(self) -> None:
        device = self._device(_label("a", "文字"), {"id": "kb", "type": "keyboard", "x": 0, "y": 40},
                              {"id": "sp", "type": "spinner", "x": 0, "y": 120})
        unused = unused_lvgl_features(device)
        for option in ("LV_USE_CALENDAR", "LV_USE_MENU", "LV_USE_MSGBOX", "LV_USE_WIN", "LV_USE_GRID",
                       "LV_USE_OBSERVER", "LV_USE_THEME_SIMPLE", "LV_USE_CHART", "LV_USE_CANVAS"):
            self.assertIn(option, unused)
        for option in ("LV_USE_LABEL", "LV_USE_KEYBOARD", "LV_USE_BUTTONMATRIX", "LV_USE_TEXTAREA",
                       "LV_USE_SPINNER", "LV_USE_ARC", "LV_USE_THEME_DEFAULT"):
            self.assertNotIn(option, unused)
        self.assertFalse(set(unused) & set(device["required_lvgl_config"]))

    def test_lvgl8_names(self) -> None:
        device = self._device(_label("a", "文字"), lvgl_version="8", lvgl_release="8.4.0")
        unused = unused_lvgl_features(device)
        self.assertIn("LV_USE_BTNMATRIX", unused)
        self.assertIn("LV_USE_THEME_BASIC", unused)
        self.assertIn("LV_USE_METER", unused)
        self.assertNotIn("LV_USE_BUTTONMATRIX", unused)

    def test_suggestions_are_advice_inside_one_comment(self) -> None:
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            spec = _spec(_label("a", "Text"), {"id": "b", "type": "button", "x": 0, "y": 40, "text": "OK"})
            del spec["lvgl_release"]  # Montserrat, no project fonts
            generate(spec, Path(folder))
            header = (Path(folder) / "lv_conf_ui_requirements.h").read_text(encoding="utf-8")
        advice = header[header.index("/*"):]
        self.assertTrue(advice.rstrip().endswith("*/"))
        self.assertEqual(advice.count("*/"), 1)
        self.assertNotIn("#error", advice)
        self.assertIn("suggestions only", advice)
        self.assertIn("other firmware code", advice)
        self.assertIn(" *     #define LV_USE_CALENDAR 0", advice)
        self.assertIn(" *     #define LV_USE_CANVAS 0", advice.split("other LVGL modules build on them")[1])
        self.assertNotIn("LV_USE_CANVAS", advice.split("other LVGL modules build on them")[0])
        self.assertNotIn("LV_USE_LABEL 0", advice)
        self.assertNotIn("LV_USE_BUTTON 0", advice)
        self.assertIn("#if !LV_USE_LABEL", header[:header.index("/*")])
        self.assertIn("LV_FONT_DEFAULT", lv_conf_suggestions({"lvgl_release": "9.5.0", "required_lvgl_config": []}))

    def test_features_the_system_monitor_needs_are_only_in_the_caveated_list(self) -> None:
        # LVGL 9.5 lv_sysmon.h stops the build with #error when LV_USE_SYSMON is on
        # without LV_USE_LABEL or LV_USE_OBSERVER; 8.4's monitors create labels.
        for release, monitors, blocks in (("9.5.0", ("LV_USE_SYSMON",), ("LV_USE_LABEL", "LV_USE_OBSERVER")),
                                          ("8.4.0", ("LV_USE_PERF_MONITOR", "LV_USE_MEM_MONITOR"), ("LV_USE_LABEL",))):
            with self.subTest(release=release):
                advice = lv_conf_suggestions({"lvgl_release": release, "required_lvgl_config": []})
                main, caveated = advice.split("other LVGL modules build on them")
                caveat = caveated.split("#define")[0]
                for block in blocks:
                    self.assertNotIn(block, main)
                    self.assertIn(f" *     #define {block} 0", caveated)
                for monitor in monitors:
                    self.assertIn(monitor, caveat)
        self.assertNotIn("LV_USE_BARCODE", lv_conf_suggestions({"lvgl_release": "8.4.0", "required_lvgl_config": []}),
                         "LVGL 8.4 has no barcode widget")


if __name__ == "__main__":
    unittest.main()
