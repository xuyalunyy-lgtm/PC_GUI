"""Opt-in RLE compression of device fonts: off by default, .c only, with its lv_conf requirement and budget."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.resource_budget import resource_report
from codegen.device_requirements import required_lvgl_config
from domain.asset_settings import compressed_bitmap_ratio, uses_compressed_fonts
from domain.project import normalize_project, validate_spec
from infrastructure.font_tools import find_font_converter, generate_preview_font_bins, generate_project_font
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate


def _spec(project_font: dict | None = None, **extra) -> dict:
    spec = {
        "project": "font_compression", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "body", "type": "label", "x": 0, "y": 0, "width": 200, "height": 24, "text": "压缩字库 Flash 0123"},
            {"id": "title", "type": "label", "x": 0, "y": 40, "width": 200, "height": 40, "text": "标题",
             "style": {"font_size": 32}},
        ]}],
        **extra,
    }
    if project_font is not None:
        spec["project_font"] = project_font
    return spec


def _bitmap_format(path: Path) -> int:
    return int(re.search(r"\.bitmap_format = (\d+)", path.read_text(encoding="utf-8")).group(1))


def _bitmap_bytes(path: Path) -> int:
    array = re.search(r"glyph_bitmap\[\] = \{(.*?)\};", path.read_text(encoding="utf-8"), re.S).group(1)
    return len(re.findall(r"0x[0-9a-fA-F]+", array))


class FontCompressionSettingTests(unittest.TestCase):
    def test_setting_is_validated_and_off_by_default(self) -> None:
        validate_spec(_spec({"compress": True}))
        with self.assertRaisesRegex(ValueError, "project_font.compress"):
            validate_spec(_spec({"compress": "yes"}))
        self.assertFalse(uses_compressed_fonts(_spec()))
        self.assertFalse(uses_compressed_fonts(_spec({"bpp": 4})))
        self.assertTrue(uses_compressed_fonts(_spec({"compress": True})))
        # lv_font_conv never compresses 1 bpp glyphs: no decoder needed.
        self.assertFalse(uses_compressed_fonts(_spec({"compress": True, "bpp": 1})))

    def test_requirements_demand_the_decoder_only_for_compressed_fonts(self) -> None:
        self.assertNotIn("LV_USE_FONT_COMPRESSED", required_lvgl_config(normalize_project(_spec())))
        self.assertIn("LV_USE_FONT_COMPRESSED", required_lvgl_config(normalize_project(_spec({"compress": True}))))
        self.assertNotIn("LV_USE_FONT_COMPRESSED",
                         required_lvgl_config(normalize_project(_spec({"compress": True, "bpp": 1}))))
        v8 = normalize_project(_spec({"compress": True}, lvgl_version="8", lvgl_release="8.4.0"))
        self.assertIn("LV_USE_FONT_COMPRESSED", required_lvgl_config(v8))

    def test_budget_counts_compressed_bitmaps(self) -> None:
        plain = {row["size"]: row for row in resource_report(_spec(), ProjectAssets())["fonts"]}
        packed = {row["size"]: row for row in resource_report(_spec({"compress": True}), ProjectAssets())["fonts"]}
        self.assertEqual(plain.keys(), packed.keys())
        for size, row in plain.items():
            self.assertLess(packed[size]["bytes"], row["bytes"], size)
        # Larger glyphs compress better.
        self.assertLess(packed[32]["bytes"] / plain[32]["bytes"], packed[14]["bytes"] / plain[14]["bytes"])
        one_bpp = {row["size"]: row["bytes"] for row in resource_report(_spec({"bpp": 1}), ProjectAssets())["fonts"]}
        one_bpp_packed = {row["size"]: row["bytes"]
                          for row in resource_report(_spec({"bpp": 1, "compress": True}), ProjectAssets())["fonts"]}
        self.assertEqual(one_bpp, one_bpp_packed)
        self.assertAlmostEqual(compressed_bitmap_ratio(18, 4), .75)
        self.assertEqual(compressed_bitmap_ratio(60, 4), compressed_bitmap_ratio(48, 4))
        self.assertEqual(compressed_bitmap_ratio(20, 1), 1.0)


class FontCompressionConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = find_font_converter()
        if not self.profile.get("font_node") or not self.profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_device_fonts_compress_and_preview_bins_do_not(self) -> None:
        fonts_dir = self.root / "project" / "fonts"
        fonts_dir.mkdir(parents=True)
        shutil.copy2(FONT_DIR / "SourceHanSansSC-Regular.otf", fonts_dir / "brand.otf")
        assets = ProjectAssets(self.root / "project" / "images")
        named = {"project_fonts": [{"id": "brand", "source": "fonts/brand.otf", "bpp": 2}]}
        plain, packed = _spec(**named), _spec({"compress": True}, **named)
        for spec in (plain, packed):
            spec["pages"][0]["widgets"][1]["style"]["font_id"] = "brand"
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(self.root / "cache")}):
            generate_project_font(normalize_project(plain), self.root / "plain", self.profile, resources=assets)
            # A cache filled by uncompressed conversions must not answer for compressed ones.
            generate_project_font(normalize_project(packed), self.root / "packed", self.profile, resources=assets)
            plain_bins = generate_preview_font_bins(plain, self.root / "plain_bin", self.profile, resources=assets)
            packed_bins = generate_preview_font_bins(packed, self.root / "packed_bin", self.profile, resources=assets)
        plain_dir = self.root / "plain" / "dependencies" / "fonts"
        packed_dir = self.root / "packed" / "dependencies" / "fonts"
        for name in ("ui_project_font_14.c", "ui_project_font_32.c", "ui_font_brand_32.c"):
            self.assertEqual(_bitmap_format(plain_dir / name), 0, name)
            self.assertEqual(_bitmap_format(packed_dir / name), 1, name)
            self.assertIn("--no-compress", (plain_dir / name).read_text(encoding="utf-8"))
            self.assertNotIn("--no-compress", (packed_dir / name).read_text(encoding="utf-8"))
            self.assertLess(_bitmap_bytes(packed_dir / name), _bitmap_bytes(plain_dir / name), name)
        self.assertNotIn("compress", (plain_dir / "ui_project_font.chars.txt").read_text(encoding="utf-8"))
        self.assertIn("# compress: rle", (packed_dir / "ui_project_font.chars.txt").read_text(encoding="utf-8"))
        self.assertEqual([item["path"].read_bytes() for item in plain_bins],
                         [item["path"].read_bytes() for item in packed_bins])

    def test_export_lists_the_decoder_in_the_requirements_header(self) -> None:
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            generate(_spec({"compress": True}), self.root / "out")
        header = (self.root / "out" / "lv_conf_ui_requirements.h").read_text(encoding="utf-8")
        self.assertIn('#error "UI requires LV_USE_FONT_COMPRESSED=1 in lv_conf.h"', header)
        manifest = json.loads((self.root / "out" / "ui_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("LV_USE_FONT_COMPRESSED", manifest["required_lvgl_config"])
        self.assertEqual(_bitmap_format(self.root / "out" / "dependencies" / "fonts" / "ui_project_font_14.c"), 1)

    def test_compile_check_points_a_missing_decoder_at_the_font_setting(self) -> None:
        from types import SimpleNamespace

        from application import compile_check

        spec = _spec({"compress": True})
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            generate(spec, self.root / "out")
        failed = SimpleNamespace(returncode=1, stdout="", stderr=(
            'lv_conf_ui_requirements.h:5:2: error: "UI requires LV_USE_FONT_COMPRESSED=1 in lv_conf.h"\n'))
        with mock.patch.object(compile_check, "find_embedded_runtime", return_value={"compiler": "clang", "lvgl_root": "."}), \
                mock.patch.object(compile_check.subprocess, "run", return_value=failed), \
                self.assertRaises(compile_check.CompileCheckError) as failure:
            compile_check.check_generated_c(self.root / "out", normalize_project(spec), config=self.root / "lv_conf.h")
        issue = failure.exception.issues[0]
        self.assertEqual((issue["dsl_path"], issue["widget_id"]), ("/project_font", ""))


if __name__ == "__main__":
    unittest.main()
