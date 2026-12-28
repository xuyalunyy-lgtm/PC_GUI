"""Regression tests for codegen quality fixes #1-#8, LVGL 8.4/9.5 -Werror, C++ headers, and page roundtrip state."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.compile_check import check_generated_c, compile_scope
from application.project_diagnostics import diagnose_project
from codegen.device_requirements import required_lvgl_config
from domain.project import normalize_project
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate


ROOT = Path(__file__).resolve().parents[2]


def _roundtrip_project(release: str = "9.5.0", api_version: int = 2) -> dict:
    major = release.split(".")[0]
    return {
        "project": "roundtrip_demo",
        "framework": "lvgl",
        "lvgl_version": major,
        "lvgl_release": release,
        "generator_api_version": api_version,
        "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [
            {
                "name": "main",
                "widgets": [
                    {"id": "static_title", "type": "label", "x": 8, "y": 4, "width": 160, "height": 22, "text": "Static Title"},
                    {"id": "temp_arc", "type": "arc", "x": 16, "y": 32, "width": 110, "height": 110,
                     "min_value": 0, "max_value": 100, "value": 72, "text": "72°C"},
                    {"id": "level_slider", "type": "slider", "x": 140, "y": 40, "width": 150, "height": 18,
                     "min_value": 0, "max_value": 100, "value": 30},
                    {"id": "power_sw", "type": "switch", "x": 140, "y": 80, "width": 52, "height": 28, "checked": False},
                    {"id": "mode_dd", "type": "dropdown", "x": 140, "y": 120, "width": 120, "height": 32,
                     "text": "自动\n手动\n节能", "value": 0, "binding": {"options": "modes"}},
                    {"id": "mode_roll", "type": "roller", "x": 240, "y": 8, "width": 72, "height": 48,
                     "text": "A\nB\nC", "value": 0, "binding": {"options": "modes"}},
                    {"id": "note_ta", "type": "textarea", "x": 16, "y": 160, "width": 180, "height": 36, "text": "init"},
                    {"id": "go_detail", "type": "button", "x": 210, "y": 160, "width": 96, "height": 36, "text": "Detail",
                     "events": {"clicked": {"action": "navigate", "page": "detail"}}},
                ],
            },
            {
                "name": "detail",
                "widgets": [
                    {"id": "detail_title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24, "text": "Detail"},
                    {"id": "btn_back", "type": "button", "x": 10, "y": 50, "width": 80, "height": 32, "text": "Back",
                     "events": {"clicked": {"action": "back"}}},
                ],
            },
        ],
    }


class CodegenQualityAndRuntimeTests(unittest.TestCase):
    def test_v2_codegen_optimizations_and_cpp_guards_on_gallery(self) -> None:
        gallery = json.loads((ROOT / "examples/lvgl_control_gallery.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            out = Path(tmp)
            generate(gallery, out, preserve=True)

            # #2: Every public header carries extern "C"
            public_headers = [
                p for p in out.rglob("*.h")
                if p.name != "lv_conf_ui_requirements.h"
            ]
            self.assertGreaterEqual(len(public_headers), 8)
            for hdr in public_headers:
                txt = hdr.read_text(encoding="utf-8")
                self.assertIn('extern "C"', txt, f"Missing extern \"C\" guard in {hdr.relative_to(out)}")

            # #3: No redundant per-widget default font sets (only page->root and dropdown popup list)
            for page_c in sorted((out / "pages").glob("ui_page_*.c")):
                txt = page_c.read_text(encoding="utf-8")
                font_lines = [l.strip() for l in txt.splitlines() if "lv_obj_set_style_text_font(" in l and "&ui_project_font," in l]
                for line in font_lines:
                    self.assertTrue(
                        line.startswith("lv_obj_set_style_text_font(page->root,")
                        or "lv_dropdown_get_list(" in line,
                        f"Redundant per-widget default font set in {page_c.name}: {line}",
                    )

            # #4: No unused public page runtime state struct or capture/restore API in v2
            for page_h in sorted((out / "pages").glob("ui_page_*.h")):
                txt = page_h.read_text(encoding="utf-8")
                self.assertNotIn("_runtime_state_t", txt, page_h.name)
                self.assertNotIn("_capture_runtime_state", txt, page_h.name)
                self.assertNotIn("_restore_runtime_state", txt, page_h.name)
            for page_c in sorted((out / "pages").glob("ui_page_*.c")):
                txt = page_c.read_text(encoding="utf-8")
                self.assertNotIn("_capture_runtime_state", txt, page_c.name)

            # #5: Router snapshot table omits immutable static labels on basic page
            router_c = (out / "router/ui_router.c").read_text(encoding="utf-8")
            self.assertNotIn("title", router_c)
            self.assertNotIn("subtitle", router_c)
            self.assertIn("enable", router_c)

            # #6: Page init uses unified goto fail; cleanup
            basic_c = (out / "pages/ui_page_basic.c").read_text(encoding="utf-8")
            self.assertIn("goto fail;", basic_c)
            self.assertEqual(basic_c.count("ui_page_basic_deinit(page); return false;"), 0)

            # #7: Static string literals use lv_label_set_text_static
            self.assertIn("lv_label_set_text_static(", basic_c)

    def test_werror_compile_check_both_lvgl_9_5_and_8_4_plus_cpp_header_inclusion(self) -> None:
        for release in ("9.5.0", "8.4.0"):
            with self.subTest(release=release):
                profile = find_embedded_runtime(release)
                if not profile or not profile.get("compiler"):
                    self.skipTest(f"LVGL {release} toolchain not installed")
                spec = _roundtrip_project(release=release, api_version=2)
                spec["pages"][0]["widgets"][0]["text"] = "Ready??/Sales"
                spec["pages"][0]["widgets"][-1]["text"] = "详情???/??!"
                with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                    out = Path(tmp)
                    generate(spec, out, preserve=True)
                    # C99 -Wall -Wextra -Werror check for BOTH 9.5.0 and 8.4.0
                    check_generated_c(out, normalize_project(spec, copy_data=False))
                    scope = compile_scope(release, None)
                    self.assertEqual(scope["lvgl_release"], release)
                    self.assertEqual((scope["kind"], scope["link"], scope["device"]),
                                     ("clang_c99_syntax", "not_run", "not_run"))

                    # C++17 header compilation check via clang++
                    clangxx = Path(profile["compiler"]).with_name("clang++.exe")
                    if clangxx.is_file():
                        cpp_probe = out / "cpp_header_check.cpp"
                        cpp_probe.write_text(
                            '#include "ui_generated.h"\n'
                            '#include "ui_styles.h"\n'
                            '#include "dependencies/fonts/ui_project_font.h"\n'
                            'void check_cpp(lv_obj_t *parent) {\n'
                            '    ui_router_t *r = ui_router_create(parent, nullptr, nullptr);\n'
                            '    ui_router_destroy(r);\n'
                            '}\n',
                            encoding="utf-8",
                        )
                        manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
                        flags = [
                            "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
                            "-isystem", profile["lvgl_root"],
                            "-DLV_CONF_SKIP",
                            *(f"-D{m}=1" for m in manifest["required_lvgl_config"]),
                            *(f"-I{d}" for d in manifest["build"]["include_dirs"]),
                        ]
                        res = subprocess.run(
                            [str(clangxx), *flags, str(cpp_probe)],
                            cwd=out,
                            capture_output=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=30,
                        )
                        self.assertEqual(res.returncode, 0, res.stderr)

    def test_runtime_page_roundtrip_preserves_arc_label_unit_and_controls(self) -> None:
        profile = find_embedded_runtime("9.5.0")
        if not profile or not profile.get("compiler"):
            self.skipTest("LVGL 9.5.0 toolchain not installed")
        lib_lvgl = ROOT / "preview_wasm/native-build-all-widgets/out/lvgl/lib/liblvgl.a"
        spec = _roundtrip_project(release="9.5.0", api_version=2)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            root = Path(tmp)
            ui_dir = root / "ui"
            generate(spec, ui_dir, preserve=True)

            harness_c = root / "roundtrip_harness.c"
            harness_c.write_text(
                '#include <stdio.h>\n'
                '#include <string.h>\n'
                '#include "lvgl.h"\n'
                '#include "ui_generated.h"\n'
                'static uint8_t draw_buf[320 * 240 * 4];\n'
                'static void dummy_flush(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map) {\n'
                '    (void)area; (void)px_map;\n'
                '    lv_display_flush_ready(disp);\n'
                '}\n'
                'int main(void) {\n'
                '    lv_init();\n'
                '    lv_display_t *disp = lv_display_create(320, 240);\n'
                '    lv_display_set_flush_cb(disp, dummy_flush);\n'
                '    lv_display_set_buffers(disp, draw_buf, NULL, sizeof(draw_buf), LV_DISPLAY_RENDER_MODE_PARTIAL);\n'
                '    ui_router_t *router = ui_router_create(lv_screen_active(), NULL, NULL);\n'
                '    if (!router) return 10;\n'
                '    ui_page_main_t *p = ui_router_page_main(router);\n'
                '    if (!p) return 11;\n'
                '    const char *initial_arc = lv_label_get_text(p->temp_arc_label);\n'
                '    if (!initial_arc || strcmp(initial_arc, "72\\xC2\\xB0""C") != 0) {\n'
                '        fprintf(stderr, "initial arc label mismatch: %s\\n", initial_arc ? initial_arc : "(null)");\n'
                '        return 12;\n'
                '    }\n'
                '    lv_slider_set_value(p->level_slider, 88, LV_ANIM_OFF);\n'
                '    lv_obj_add_state(p->power_sw, LV_STATE_CHECKED);\n'
                '    lv_dropdown_set_selected(p->mode_dd, 2);\n'
                '    lv_roller_set_selected(p->mode_roll, 1, LV_ANIM_OFF);\n'
                '    if (ui_page_main_set_text(p, UI_PAGE_MAIN_TEXT_MODES, NULL)) return 23;\n'
                '    if (!ui_page_main_set_text(p, UI_PAGE_MAIN_TEXT_MODES, "a\\nb\\nc")) return 24;\n'
                '    if (lv_dropdown_get_selected(p->mode_dd) != 2 || lv_roller_get_selected(p->mode_roll) != 1) return 25;\n'
                '    if (!ui_page_main_set_text(p, UI_PAGE_MAIN_TEXT_MODES, "only")) return 26;\n'
                '    if (lv_dropdown_get_selected(p->mode_dd) != 0 || lv_roller_get_selected(p->mode_roll) != 0) return 27;\n'
                '    if (!ui_page_main_set_text(p, UI_PAGE_MAIN_TEXT_MODES, "a\\nb\\nc")) return 28;\n'
                '    lv_dropdown_set_selected(p->mode_dd, 2);\n'
                '    lv_textarea_set_text(p->note_ta, "edited-note");\n'
                '    if (!ui_router_navigate(router, UI_PAGE_ID_DETAIL)) return 13;\n'
                '    if (ui_router_current_page(router) != UI_PAGE_ID_DETAIL) return 14;\n'
                '    if (!ui_router_back(router)) return 15;\n'
                '    p = ui_router_page_main(router);\n'
                '    if (!p) return 16;\n'
                '    const char *after_arc = lv_label_get_text(p->temp_arc_label);\n'
                '    if (!after_arc || strcmp(after_arc, "72\\xC2\\xB0""C") != 0) {\n'
                '        fprintf(stderr, "arc label lost unit after roundtrip: %s\\n", after_arc ? after_arc : "(null)");\n'
                '        return 17;\n'
                '    }\n'
                '    if (lv_arc_get_value(p->temp_arc) != 72) return 18;\n'
                '    if (lv_slider_get_value(p->level_slider) != 88) return 19;\n'
                '    if (!lv_obj_has_state(p->power_sw, LV_STATE_CHECKED)) return 20;\n'
                '    if (lv_dropdown_get_selected(p->mode_dd) != 2) return 21;\n'
                '    if (strcmp(lv_textarea_get_text(p->note_ta), "edited-note") != 0) return 22;\n'
                '    ui_router_destroy(router);\n'
                '    return 0;\n'
                '}\n',
                encoding="utf-8",
            )

            manifest = json.loads((ui_dir / "ui_manifest.json").read_text(encoding="utf-8"))
            exe = root / "roundtrip_harness.exe"
            if lib_lvgl.is_file():
                conf = ROOT / "preview_wasm/lv_conf.h"
                sources = [str(ui_dir / src) for src in manifest["build"]["sources"]]
                inc_flags = [f"-I{(ui_dir / d).as_posix()}" for d in manifest["build"]["include_dirs"]]
                cmd = [
                    profile["compiler"], "-std=c99", "-O1", "-Wall", "-Wextra", "-Werror",
                    "-isystem", profile["lvgl_root"],
                    f'-DLV_CONF_PATH="{conf.as_posix()}"',
                    *inc_flags,
                    str(harness_c), *sources, str(lib_lvgl),
                    "-o", str(exe),
                ]
                res = subprocess.run(cmd, cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
                self.assertEqual(res.returncode, 0, res.stderr)
            else:
                conf = root / "lv_conf.h"
                conf.write_text("#define LV_MEM_SIZE (512 * 1024)\n", encoding="utf-8")
                (root / "CMakeLists.txt").write_text(
                    f'cmake_minimum_required(VERSION 3.20)\n'
                    f'project(rt C)\n'
                    f'add_subdirectory("{Path(profile["lvgl_root"]).as_posix()}" sdk)\n'
                    f'add_subdirectory(ui)\n'
                    f'add_executable(roundtrip_harness roundtrip_harness.c)\n'
                    f'target_link_libraries(roundtrip_harness PRIVATE ui_generated)\n',
                    encoding="utf-8",
                )
                for cmd in (
                    [profile["cmake"], "-S", ".", "-B", "build", "-G", "Ninja",
                     f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                     f"-DLV_BUILD_CONF_PATH={conf.as_posix()}", "-DCONFIG_LV_BUILD_EXAMPLES=OFF", "-DCONFIG_LV_BUILD_DEMOS=OFF"],
                    [profile["cmake"], "--build", "build", "--target", "roundtrip_harness", "--parallel", "8"],
                ):
                    res = subprocess.run(cmd, cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=240)
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                exe = root / "build/roundtrip_harness.exe"

            run_res = subprocess.run([str(exe)], cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(run_res.returncode, 0, run_res.stdout + run_res.stderr)

    def test_cjk_missing_font_diagnostic_and_montserrat_requirements_macro(self) -> None:
        legacy_cjk = {
            "project": "legacy_cn",
            "framework": "lvgl",
            "lvgl_version": "9",
            "generator_api_version": 2,
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24,
                 "text": "温度监控", "style": {"font_size": 18}},
            ]}],
        }
        issues = diagnose_project(legacy_cjk)
        codes = {issue.code for issue in issues}
        self.assertIn("font.cjk_missing_glyphs", codes)

        # Without lvgl_release/project_font, LV_FONT_MONTSERRAT_18 must be listed in required_lvgl_config & lv_conf_ui_requirements.h
        macros = required_lvgl_config(legacy_cjk)
        self.assertIn("LV_FONT_MONTSERRAT_18", macros)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            generate(legacy_cjk, out, preserve=True)
            req_h = (out / "lv_conf_ui_requirements.h").read_text(encoding="utf-8")
            self.assertIn("LV_FONT_MONTSERRAT_18", req_h)

        # Once lvgl_release is set, CJK font is packaged so neither warning nor Montserrat macro is emitted
        modern_cjk = {**legacy_cjk, "lvgl_release": "9.5.0"}
        modern_codes = {issue.code for issue in diagnose_project(modern_cjk)}
        self.assertNotIn("font.cjk_missing_glyphs", modern_codes)
        self.assertNotIn("LV_FONT_MONTSERRAT_18", required_lvgl_config(modern_cjk))


if __name__ == "__main__":
    unittest.main()
