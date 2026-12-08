#!/usr/bin/env python3
"""Tests for pure-offline assistant, target-board export scaffolds, and Encoder focus group editor."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import application.ai_design as ai_design
from application.editor_service import EditorService
from application.project_export import prepare_export
from codegen.board_scaffolds import board_targets_catalog
from infrastructure.publication import publish_files
from ui_productivity import generate, verify_source


def _sample_project(lvgl_version: str = "9") -> dict:
    return {
        "schema_version": 2,
        "project": "hmi_panel",
        "framework": "lvgl",
        "lvgl_version": lvgl_version,
        "lvgl_release": "8.4.0" if lvgl_version == "8" else "9.5.0",
        "screen": {"width": 480, "height": 320},
        "initial_page": "main",
        "pages": [
            {
                "name": "main",
                "widgets": [
                    {"id": "title", "type": "label", "text": "工控面板", "x": 16, "y": 12, "width": 160, "height": 28},
                    {"id": "btn_bottom", "type": "button", "text": "底部按钮", "x": 200, "y": 220, "width": 110, "height": 36},
                    {"id": "btn_top_right", "type": "button", "text": "右上按钮", "x": 320, "y": 48, "width": 110, "height": 36},
                    {"id": "sld_top_left", "type": "slider", "x": 24, "y": 54, "width": 180, "height": 12, "min_value": 0, "max_value": 100, "value": 50},
                    {"id": "sw_mid", "type": "switch", "x": 24, "y": 120, "width": 50, "height": 26, "checked": True},
                ],
            },
            {
                "name": "settings",
                "widgets": [
                    {"id": "back", "type": "button", "text": "返回", "x": 16, "y": 16, "width": 88, "height": 32},
                ],
            },
        ],
    }


class PureOfflineAndBoardFocusTests(unittest.TestCase):
    def test_assistant_is_pure_offline_with_no_ollama_hooks(self):
        self.assertFalse(hasattr(ai_design, "_ollama"))
        self.assertFalse(hasattr(ai_design, "local_models"))
        with self.assertRaisesRegex(ValueError, "纯离线"):
            ai_design.propose(_sample_project(), "main", [], {"model": "qwen2.5", "prompt": "生成页面"})

    def test_board_scaffolds_export_verify_and_switch_cleanly_for_v8_and_v9(self):
        self.assertEqual([item["id"] for item in board_targets_catalog()],
                         ["generic_cmake", "esp_idf", "platformio", "stm32cubeide"])
        for lvgl_ver, api_ver in (("9", 3), ("9", 2), ("8", 2)):
            base_spec = {**_sample_project(lvgl_ver), "generator_api_version": api_ver}
            with tempfile.TemporaryDirectory() as td:
                out = Path(td)
                # 1. Default generic_cmake adds no board scaffold files
                with prepare_export(out, base_spec,
                                    emit=lambda stage: generate(base_spec, stage, preserve=True),
                                    verify=verify_source) as delivery:
                    publish_files(delivery.files, output=out)
                self.assertFalse((out / "idf_component.yml").exists())
                self.assertFalse((out / "library.json").exists())
                self.assertFalse((out / "board").exists())

                # 2. ESP-IDF component scaffold
                esp_spec = {**base_spec, "board_target": "esp_idf"}
                with prepare_export(out, esp_spec,
                                    emit=lambda stage: generate(esp_spec, stage, preserve=True),
                                    verify=verify_source) as delivery:
                    publish_files(delivery.files, output=out)
                yml = (out / "idf_component.yml").read_text(encoding="utf-8")
                idf_cmake = (out / "board/esp_idf/CMakeLists.txt").read_text(encoding="utf-8")
                manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
                self.assertIn("^8.3.0" if lvgl_ver == "8" else "^9.0.0", yml)
                self.assertIn("idf_component_register(", idf_cmake)
                self.assertIn("pages/ui_page_main.c", idf_cmake)
                self.assertEqual(manifest.get("board_target"), "esp_idf")

                # 3. Switch to PlatformIO cleanly removes previous ESP-IDF scaffold files
                pio_spec = {**base_spec, "board_target": "platformio"}
                with prepare_export(out, pio_spec,
                                    emit=lambda stage: generate(pio_spec, stage, preserve=True),
                                    verify=verify_source) as delivery:
                    publish_files(delivery.files, output=out)
                self.assertFalse((out / "idf_component.yml").exists())
                lib = json.loads((out / "library.json").read_text(encoding="utf-8"))
                self.assertEqual(lib["name"], "hmi_panel")
                self.assertIn("-<test_support/>", lib["build"]["srcFilter"])

                # 4. Switch to STM32CubeIDE emits verified C glue matching API v2/v3
                stm_spec = {**base_spec, "board_target": "stm32cubeide"}
                with prepare_export(out, stm_spec,
                                    emit=lambda stage: generate(stm_spec, stage, preserve=True),
                                    verify=verify_source) as delivery:
                    publish_files(delivery.files, output=out)
                self.assertFalse((out / "library.json").exists())
                glue_h = (out / "board/stm32cubeide/ui_board_glue.h").read_text(encoding="utf-8")
                glue_c = (out / "board/stm32cubeide/ui_board_glue.c").read_text(encoding="utf-8")
                self.assertIn("ui_board_start", glue_h)
                self.assertIn("ui_board_sync_focus_group", glue_c)
                if api_ver == 2:
                    self.assertIn("ui_router_create(", glue_c)
                else:
                    self.assertIn("ui_project_init(", glue_c)

    def test_focus_group_editor_auto_sort_toggle_undo_and_v8_v9_codegen_order(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        service._load_text(json.dumps(_sample_project("9")))

        initial = service.handle_command({"name": "get_focus_group"})["result"]
        self.assertTrue(initial["ok"])
        self.assertEqual(initial["focusable_count"], 4)
        self.assertEqual([item["id"] for item in initial["items"] if item["focusable"]],
                         ["btn_bottom", "btn_top_right", "sld_top_left", "sw_mid"])

        # Auto-sort by visual reading order: top row (sld_top_left y=54 x=24, btn_top_right y=48 x=320) -> sw_mid -> btn_bottom
        sorted_res = service.handle_command({"name": "set_focus_order", "auto_layout": True})["result"]
        self.assertTrue(sorted_res["ok"])
        self.assertEqual([item["id"] for item in sorted_res["items"] if item["focusable"]],
                         ["sld_top_left", "btn_top_right", "sw_mid", "btn_bottom"])

        # Exclude sw_mid from lv_group and manually reorder remaining
        toggled = service.handle_command({"name": "set_widget_focusable", "id": "sw_mid", "focusable": False})["result"]
        self.assertTrue(toggled["ok"])
        self.assertEqual(toggled["focusable_count"], 3)
        reordered = service.handle_command({"name": "set_focus_order", "order": ["btn_top_right", "btn_bottom", "sld_top_left"]})["result"]
        self.assertEqual([item["id"] for item in reordered["items"] if item["focusable"]],
                         ["btn_top_right", "btn_bottom", "sld_top_left"])

        # Verify BOTH LVGL 9 (v3) and LVGL 8 (v2) emit lv_group_add_obj in this exact order and omit sw_mid
        spec = service.read_spec()
        for lvgl_ver, api_ver in (("9", 3), ("8", 2)):
            target_spec = {**spec, "lvgl_version": lvgl_ver, "lvgl_release": "8.4.0" if lvgl_ver == "8" else "9.5.0", "generator_api_version": api_ver}
            with tempfile.TemporaryDirectory() as td:
                out = Path(td)
                generate(target_spec, out)
                page_c = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                idx_tr = page_c.index("lv_group_add_obj(group, page->widgets.btn_top_right)" if lvgl_ver == "9" else "lv_group_add_obj(group, page->btn_top_right)")
                idx_bt = page_c.index("lv_group_add_obj(group, page->widgets.btn_bottom)" if lvgl_ver == "9" else "lv_group_add_obj(group, page->btn_bottom)")
                idx_sl = page_c.index("lv_group_add_obj(group, page->widgets.sld_top_left)" if lvgl_ver == "9" else "lv_group_add_obj(group, page->sld_top_left)")
                self.assertTrue(idx_tr < idx_bt < idx_sl, f"LVGL {lvgl_ver} focus order mismatch")
                self.assertNotIn("lv_group_add_obj(group, page->widgets.sw_mid)" if lvgl_ver == "9" else "lv_group_add_obj(group, page->sw_mid)", page_c)

        # Undo restores previous manual order and focusable state
        service.handle_command({"name": "undo"})
        service.handle_command({"name": "undo"})
        after_undo = service.handle_command({"name": "get_focus_group"})["result"]
        self.assertEqual(after_undo["focusable_count"], 4)


if __name__ == "__main__":
    unittest.main()
