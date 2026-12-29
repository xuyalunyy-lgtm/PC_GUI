"""Public APIs and actual target layouts for compact LVGL routers."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codegen.generate_v2 import emit_page_files, emit_router_files, history_entry_bytes
from codegen.lower import lower_project as lower_v2
from codegen.resource_layout import resident_layout
from codegen.v3.lower import lower_project
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]


def _spec(release, api):
    widgets = [{"type": "label", "id": f"label{i}", "text": f"Title {i}"} for i in range(18)]
    widgets.insert(9, {"type": "slider", "id": "level", "value": 15})
    widgets += [{"type": "bar", "id": f"meter{i}", "value": i} for i in range(9)]
    return {
        "project": "storage", "framework": "lvgl", "generator_api_version": api,
        "lvgl_release": release, "lvgl_version": release[0],
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": widgets}, {"name": "other", "widgets": [
            {"type": "label", "id": "title", "text": "Other"},
        ]}],
    }


class RouterStorageTests(unittest.TestCase):
    def test_history_keeps_all_valid_page_ids_with_no_control_cache(self):
        self.assertEqual([history_entry_bytes(n) for n in (1, 256, 257, 65536, 65537)], [1, 1, 2, 2, 4])
        _, source = emit_router_files(lower_v2(_spec("8.4.0", 2)))
        self.assertIn("uint8_t history[UI_ROUTER_HISTORY];", source)
        self.assertNotIn("ui_router_apply_controls", source)
        self.assertNotIn("control_batch_dirty", source)
        self.assertIn("ui_controls_end_update(", source)

    def test_lvgl8_image_initialization_matches_router_despite_member_alias(self):
        spec = _spec("8.4.0", 2)
        spec["pages"][0]["widgets"] = [
            {"id": "identity", "type": "image", "asset": "placeholder.png",
             "external_control": {"properties": ["asset"]}},
        ]
        ir = lower_v2(spec)
        _, page = emit_page_files(ir, ir.pages[0])
        _, router = emit_router_files(ir)
        self.assertIn("page->identity_widget", page)
        self.assertIn("ui_router_init_main_identity_asset(page,", page)
        self.assertIn("bool ui_router_init_main_identity_asset(", router)
        self.assertNotIn("ui_control_record(", router)


class RouterStorageCompileTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def test_budget_matches_compiled_32bit_context(self):
        compiler = next((ROOT / "runtime/toolchain").glob("*/bin/i686-w64-mingw32-clang.exe"), None)
        if not compiler:
            self.skipTest("32-bit clang not installed")
        for release, api in (("8.4.0", 2), ("9.5.0", 2), ("9.5.0", 3), ("9.5.0", 4)):
            with self.subTest(release=release, api=api), tempfile.TemporaryDirectory() as tmp:
                spec = _spec(release, api)
                widgets = spec["pages"][0]["widgets"]
                for w in widgets:
                    props = ["visible", "text_color"] if w["type"] == "label" else ["value"]
                    w["external_control"] = {"properties": props}
                widgets.append({"type": "image", "id": "photo", "asset": "placeholder.png",
                                "external_control": {"properties": ["asset"]}})
                spec["pages"][1]["widgets"][0]["external_control"] = {"properties": ["text"]}
                out = Path(tmp)
                with patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                    generate(spec, out, embed_lvgl_font=False)
                ir = lower_v2(spec) if api == 2 else lower_project(spec, generator_api_version=api)
                manifest = json.loads((out / "ui_manifest.json").read_bytes())
                args = [str(compiler), "-x", "c", "-std=c11", "-fsyntax-only", "-DLV_CONF_SKIP",
                        "-isystem", str(ROOT / "runtime" / f"lvgl-{release}"),
                        *(f"-I{d}" for d in manifest["build"]["include_dirs"]),
                        *(f"-D{key}=1" for key in manifest["required_lvgl_config"])]
                for keep in ((False,) if api == 2 else (False, True)):
                    parts = resident_layout(ir, keep_page=keep)["parts"]
                    size = sum(parts.values())
                    if api == 2:
                        size -= parts["snapshots"]  # allocated separately when leaving the page
                    c_type = "ui_router_t" if api == 2 else "ui_project_t"
                    probe = (f'#define UI_ROUTER_KEEP_PAGE_DURING_SWITCH {int(keep)}\n'
                             '#include "ui_router.c"\n'
                             f'_Static_assert(sizeof({c_type}) == {size}, "resident layout");\n')
                    result = subprocess.run([*args, "-"], input=probe, cwd=out, text=True,
                                            capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_visibility_tables_and_numeric_fields_survive_navigation(self):
        profile = find_embedded_runtime("9.5.0")
        # verify_all_widgets_ssim builds the same preview configuration in
        # a release-specific directory. Retain the older local fixture too.
        lib = ROOT / "preview_wasm/native-build-fixtures/9.5.0/out/lvgl/lib/liblvgl.a"
        if not lib.is_file():
            lib = ROOT / "preview_wasm/native-build-all-widgets/out/lvgl/lib/liblvgl.a"
        if not lib.is_file() or not profile or not profile.get("compiler"):
            self.skipTest("native LVGL 9.5 fixture not installed")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            root = Path(tmp)
            out = root / "ui"
            generate(_spec("9.5.0", 4), out, embed_lvgl_font=False)
            source = (out / "pages/ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("ui_visibility_0[]", source)
            self.assertIn("ui_visibility_1[]", source)
            manifest = json.loads((out / "ui_manifest.json").read_bytes())
            harness = root / "nav.c"
            harness.write_text(_NAVIGATION, encoding="utf-8")
            exe = root / "nav.exe"
            cmd = [profile["compiler"], "-std=c99", "-Os", "-Wall", "-Wextra", "-Werror",
                   "-isystem", profile["lvgl_root"], f'-DLV_CONF_PATH="{(ROOT / "preview_wasm/lv_conf.h").as_posix()}"',
                   *(f"-I{d}" for d in manifest["build"]["include_dirs"]),
                   str(harness), *manifest["build"]["sources"], str(lib), "-o", str(exe)]
            for command in (cmd, [str(exe)]):
                result = subprocess.run(command, cwd=out, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


_NAVIGATION = r"""
#include "ui_generated.h"
int main(void) {
    lv_init();
    if (!lv_display_create(320, 240)) return 1;
    ui_project_t project = {0};
    if (!ui_project_init(&project, lv_screen_active(), NULL, NULL)) return 2;
    ui_page_main_t *p = ui_router_page_main(&project.router);
    if (!p) return 3;
    lv_obj_add_flag(p->widgets.label0, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(p->widgets.label17, LV_OBJ_FLAG_HIDDEN);
    lv_slider_set_value(p->widgets.level, 67, LV_ANIM_OFF);
    lv_bar_set_value(p->widgets.meter8, 43, LV_ANIM_OFF);
    if (!ui_project_navigate(&project, UI_PAGE_ID_OTHER) || !ui_project_back(&project)) return 4;
    p = ui_router_page_main(&project.router);
    if (!p || !lv_obj_has_flag(p->widgets.label0, LV_OBJ_FLAG_HIDDEN)) return 5;
    if (!lv_obj_has_flag(p->widgets.label17, LV_OBJ_FLAG_HIDDEN)) return 6;
    if (lv_obj_has_flag(p->widgets.label9, LV_OBJ_FLAG_HIDDEN)) return 7;
    if (lv_slider_get_value(p->widgets.level) != 67 || lv_bar_get_value(p->widgets.meter8) != 43) return 8;
    ui_project_deinit(&project);
    return 0;
}
"""
