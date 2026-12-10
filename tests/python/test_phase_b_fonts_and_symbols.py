"""Phase B tests: multi-font management (project_fonts + style.font_id) and LVGL built-in symbols."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from application.resource_budget import resource_report
from codegen.api import generate
from domain.lvgl_symbols import LVGL_SYMBOLS, LVGL_SYMBOL_BY_MACRO, LVGL_SYMBOL_CHARS
from domain.project import project_named_font_pairs, validate_spec
from infrastructure.font_subset import project_text
from infrastructure.lvgl_simulator import find_font_converter, generate_project_font
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets


class PhaseBMultiFontAndSymbolsTests(unittest.TestCase):
    def test_lvgl_symbols_excluded_from_cjk_subset_so_default_fallback_renders_them(self) -> None:
        self.assertGreaterEqual(len(LVGL_SYMBOLS), 35)
        wifi_ch = LVGL_SYMBOL_BY_MACRO["LV_SYMBOL_WIFI"]["char"]
        ok_ch = LVGL_SYMBOL_BY_MACRO["LV_SYMBOL_OK"]["char"]
        spec = {
            "project": "sym_demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "lvgl_release": "9.5.0",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "hdr", "type": "label", "text": f"{wifi_ch} 状态 {ok_ch}", "x": 8, "y": 8, "width": 160, "height": 28},
            ]}],
        }
        chars = project_text(spec)
        self.assertIn("状", chars)
        self.assertIn("态", chars)
        self.assertNotIn(wifi_ch, chars)
        self.assertNotIn(ok_ch, chars)
        self.assertEqual(set(chars) & LVGL_SYMBOL_CHARS, set())

    def test_named_project_fonts_validate_codegen_v2_v3_convert_and_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fonts_dir = root / "fonts"
            fonts_dir.mkdir()
            src_font = FONT_DIR / "SourceHanSansSC-Regular.otf"
            custom_font = fonts_dir / "display_bold.otf"
            shutil.copy2(src_font, custom_font)
            assets = ProjectAssets(root / "images")

            spec = {
                "project": "multi_font_demo",
                "framework": "lvgl",
                "lvgl_version": "9",
                "lvgl_release": "9.5.0",
                "screen": {"width": 320, "height": 240},
                "initial_page": "main",
                "project_fonts": [
                    {"id": "display_bold", "label": "大号标题", "source": "fonts/display_bold.otf", "bpp": 2},
                ],
                "pages": [{"name": "main", "widgets": [
                    {"id": "kpi", "type": "label", "text": "98.6°C", "x": 16, "y": 16, "width": 160, "height": 40,
                     "style": {"font_id": "display_bold", "font_size": 24}},
                    {"id": "sub", "type": "label", "text": "正常", "x": 16, "y": 72, "width": 100, "height": 24},
                ]}],
            }
            validate_spec(spec)
            self.assertEqual(project_named_font_pairs(spec), {"display_bold": [24]})

            # v2 codegen emits &ui_font_display_bold_24
            out_v2 = root / "gen_v2"
            generate({**spec, "generator_api_version": 2}, out_v2, resources=assets)
            page_v2 = (out_v2 / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("&ui_font_display_bold_24", page_v2)

            # v3 codegen emits &ui_font_display_bold_24 in const style table
            out_v3 = root / "gen_v3"
            generate({**spec, "generator_api_version": 3}, out_v3, resources=assets)
            styles_v3 = (out_v3 / "ui_styles.c").read_text(encoding="utf-8")
            self.assertIn("&ui_font_display_bold_24", styles_v3)

            # Real lv_font_conv produces ui_font_display_bold_24.c and declares it in ui_project_font.h
            profile = find_font_converter()
            if profile:
                generate_project_font(spec, out_v2, profile, resources=assets)
                hdr = (out_v2 / "dependencies" / "fonts" / "ui_project_font.h").read_text(encoding="utf-8")
                self.assertIn("extern const lv_font_t ui_font_display_bold_24;", hdr)
                self.assertTrue((out_v2 / "dependencies" / "fonts" / "ui_font_display_bold_24.c").is_file())

            # Resource budget accounts for named font Flash cost
            budget = resource_report(spec, assets)
            font_ids = {f.get("font_id") for f in budget["fonts"]}
            self.assertIn("default", font_ids)
            self.assertIn("display_bold", font_ids)

    def test_editor_service_add_assign_and_remove_project_font(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj_dir = root / "proj"
            proj_dir.mkdir()
            proj_path = proj_dir / "demo.json"
            settings_path = root / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                    svc.handle_command({"name": "save_as", "payload": {"_picked_save_path": str(proj_path)}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "label", "x": 16, "y": 16}})
                    wid = svc.read_spec()["pages"][0]["widgets"][0]["id"]

                    res_add = svc.handle_command({
                        "name": "add_project_font",
                        "payload": {"_picked_font": str(FONT_DIR / "SourceHanSansSC-Regular.otf"), "id": "title_font", "label": "标题体", "bpp": 2},
                    })
                    self.assertTrue(res_add["ok"], res_add)
                    self.assertEqual(len(svc.read_spec().get("project_fonts") or []), 1)
                    self.assertEqual(svc.read_spec()["project_fonts"][0]["id"], "title_font")

                    # Assign font_id to label
                    res_prop = svc.handle_command({
                        "name": "apply_properties",
                        "payload": {"ids": [wid], "patch": {"font_id": "title_font", "font_size": 20}},
                    })
                    self.assertTrue(res_prop["ok"], res_prop)
                    self.assertEqual(svc.read_spec()["pages"][0]["widgets"][0]["style"].get("font_id"), "title_font")

                    # Remove font -> clears dangling widget reference cleanly
                    res_rm = svc.handle_command({"name": "remove_project_font", "payload": {"id": "title_font"}})
                    self.assertTrue(res_rm["ok"], res_rm)
                    self.assertNotIn("project_fonts", svc.read_spec())
                    self.assertNotIn("font_id", svc.read_spec()["pages"][0]["widgets"][0].get("style", {}))
                finally:
                    svc._closing = True


if __name__ == "__main__":
    unittest.main()
