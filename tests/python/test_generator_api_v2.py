#!/usr/bin/env python3
"""Phase-3 generator API v2 tests."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from ui_productivity import generate, normalize_project, validate_spec

ROOT = Path(__file__).resolve().parents[2]


class GeneratorApiV2Tests(unittest.TestCase):
    def test_lvgl8_keyboard_focus_preserves_the_requested_outline(self):
        spec = {"framework": "lvgl", "lvgl_release": "8.4.0", "generator_api_version": 2,
                "screen": {"width": 160, "height": 80}, "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "power", "type": "switch", "styles": [
                        {"part": "main", "state": "focused", "props": {"outline_color": "#FF00CC",
                         "outline_width": 4, "outline_opa": 255}}]}]}]}
        with tempfile.TemporaryDirectory() as folder:
            generate(spec, Path(folder))
            source = (Path(folder) / "pages/ui_page_home.c").read_text(encoding="utf-8")
            self.assertIn("LV_PART_MAIN | LV_STATE_FOCUSED)", source)
            self.assertIn("LV_PART_MAIN | LV_STATE_FOCUSED | LV_STATE_FOCUS_KEY)", source)

    def test_lvgl9_defaults_to_api_v2_tree(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 120, "height": 80},
            "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [
                    {"id": "go", "type": "button", "text": "Go", "events": {"clicked": {"action": "navigate", "page": "settings"}}},
                ]},
                {"name": "settings", "widgets": [
                    {"id": "back", "type": "button", "text": "Back", "events": {"clicked": {"action": "back"}}},
                ]},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            self.assertTrue((out / "ui_generated.h").is_file())
            self.assertTrue((out / "ui_hooks.h").is_file())
            self.assertTrue((out / "pages" / "ui_page_home.c").is_file())
            self.assertTrue((out / "user" / "ui_user_hooks.c").is_file())
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["generator_api_version"], 2)
            router = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
            self.assertIn("ui_page_home_init", router)
            self.assertIn("ui_router_create", router)
            self.assertNotIn("static lv_obj_t *go;", (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8"))
            home = (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
            self.assertIn("page->go", home)
            self.assertIn("UI_PAGE_ID_SETTINGS", home)

    def test_user_hooks_preserved_across_regenerate(self) -> None:
        spec = {
            "page": "main",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 80, "height": 80},
            "widgets": [{"id": "ok", "type": "button", "text": "A"}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            user = out / "user" / "ui_user_hooks.c"
            user.write_text(user.read_text(encoding="utf-8") + "\n/* KEEP_ME */\n", encoding="utf-8")
            generate(spec, out)
            self.assertIn("KEEP_ME", user.read_text(encoding="utf-8"))

    def test_external_control_selection_generates_ui_only_property_apis(self) -> None:
        spec = {
            "project": "external_api", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 120, "height": 80}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "title", "type": "label", "text": "Ready", "external_control": {"properties": ["text", "visible", "enabled"]}},
                {"id": "level", "type": "slider", "value": 10, "external_control": {"properties": ["value", "visible"]}},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            header = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
            source = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            router = (out / "router" / "ui_router.h").read_text(encoding="utf-8")
            router_source = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
            controls = (out / "ui_controls.h").read_text(encoding="utf-8")
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("UI_PAGE_MAIN_TEXT_TITLE", header)
        self.assertIn("UI_PAGE_MAIN_VALUE_LEVEL", header)
        self.assertIn("ui_page_main_set_visible", header)
        self.assertNotIn("ui_page_main_title_set_text", header)
        self.assertNotIn("ui_page_main_level_set_value", header)
        self.assertIn("lv_label_set_text(page->title, value)", source)
        self.assertIn("lv_slider_set_value(page->level, value, LV_ANIM_OFF)", source)
        self.assertIn("ui_router_page_main", router)
        self.assertIn("UI_PAGE_MAIN_IDENTITY", header)
        self.assertIn("uint32_t identity;", header)
        self.assertIn("page->identity != UI_PAGE_MAIN_IDENTITY", source)
        self.assertIn("page->initialized && page->identity == UI_PAGE_MAIN_IDENTITY", source)
        self.assertIn("ui_control_main_title_set_text(ui_router_t *router, const char * value)", controls)
        self.assertIn("ui_control_main_level_set_value(ui_router_t *router, int32_t value)", controls)
        self.assertIn("UI_CONTROL_QUEUED", controls)
        self.assertIn("UI_CONTROL_DEFERRED", controls)
        self.assertIn('extern "C"', controls)
        self.assertIn("ui_controls_begin_update(ui_router_t *router)", controls)
        self.assertIn("ui_controls_end_update(ui_router_t *router)", controls)
        self.assertIn("ui_control_result_name(ui_control_result_t result)", controls)
        self.assertIn("ui_controls.h", manifest["generated_files"])
        self.assertNotIn("device.", header + source)
        self.assertNotIn("device.", controls + router_source)
        self.assertEqual(manifest["generator_api_version"], 2)

    def test_external_control_inside_component_keeps_data_layer_out(self) -> None:
        spec = {
            "project": "component_api", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 120, "height": 80}, "initial_page": "main",
            "components": [{
                "name": "status_card", "width": 100, "height": 40,
                "widgets": [
                    {"id": "panel", "type": "container"},
                    {"id": "caption", "type": "label", "parent": "panel", "text": "Ready", "external_control": {"properties": ["text"]}},
                ],
            }],
            "pages": [{"name": "main", "widgets": [
                {"id": "card", "type": "component", "component": "status_card"},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            header = (out / "components" / "ui_component_status_card.h").read_text(encoding="utf-8")
            source = (out / "components" / "ui_component_status_card.c").read_text(encoding="utf-8")
        self.assertIn("ui_component_status_card_caption_set_text", header)
        self.assertIn("lv_obj_get_child(lv_obj_get_child(component, 0), 0)", source)
        self.assertIn("lv_label_set_text(widget, value)", source)
        self.assertIn("if (!root) return NULL;", source)
        self.assertIn("if (!caption) goto fail;", source)
        self.assertIn("fail:\n    lv_obj_delete(root);\n    return NULL;", source)
        self.assertNotIn("device.", header + source)

    def test_external_control_can_generate_only_selected_properties(self) -> None:
        spec = {
            "project": "selected_api", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 100, "height": 80}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [{
                "id": "title", "type": "label", "text": "Ready",
                "external_control": {"properties": ["text", "visible"]},
            }]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            controls = (out / "ui_controls.h").read_text(encoding="utf-8")
            header = (out / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
        self.assertIn("ui_control_main_title_set_text", controls)
        self.assertIn("ui_control_main_title_set_visible", controls)
        self.assertNotIn("ui_control_main_title_set_enabled", controls)
        self.assertNotIn("ui_control_main_title_set_bg_color", controls)
        self.assertNotIn("ui_page_main_title_set_text", header)
        self.assertNotIn("ui_page_main_title_set_enabled", header)

        spec["pages"][0]["widgets"][0]["external_control"] = {"properties": ["value"]}
        with self.assertRaisesRegex(ValueError, "not supported"):
            validate_spec(spec)

    def test_portable_output_includes_assets_and_safe_font_fallback(self) -> None:
        spec = {
            "project": "portable", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 120, "height": 80}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "title", "type": "label", "text": "Title", "style": {"font_size": 18}},
                {"id": "hero", "type": "image", "asset": "placeholder.png"},
                {"id": "dial", "type": "arc", "value": 7, "external_control": {"properties": ["value", "text_color"]}},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            source = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            router_src = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
            cmake = (out / "CMakeLists.txt").read_text(encoding="utf-8")
            manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("dependencies/lvgl_assets/ui_img_placeholder.c", cmake)
        self.assertIn("dependencies/lvgl_assets/ui_img_placeholder.c", manifest["generated_files"])
        self.assertIn("#if defined(LV_FONT_MONTSERRAT_18) && LV_FONT_MONTSERRAT_18", source)
        self.assertNotIn("&ui_project_font_18", source)
        self.assertIn("lv_snprintf(buf, sizeof(buf), \"%d\", (int)value)", source)
        self.assertIn("offsetof(ui_page_main_t, dial_label)", router_src)
        self.assertIn("lv_obj_set_style_text_color(page->dial_label", source)

    def test_legacy_slots_exported_before_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            pages = out / "pages"
            pages.mkdir(parents=True)
            (pages / "page_main.c").write_text(
                "/* === USER SLOTS BEGIN === */\ncustom();\n/* === USER SLOTS END === */\n",
                encoding="utf-8",
            )
            # A legacy slot can follow a large table, even outside pages/.
            (out / "driver.cpp").write_text(
                "// table row\n" * 4096
                + '/* === USER PAGE LIFECYCLE BEGIN === */\nupdate("电量");\n/* === USER PAGE LIFECYCLE END === */\n',
                encoding="utf-8", newline="\r\n",
            )
            generate({
                "page": "main", "framework": "lvgl", "lvgl_version": "9",
                "screen": {"width": 80, "height": 80},
                "widgets": [{"id": "ok", "type": "button"}],
            }, out)
            report = out / "user" / "legacy_slots" / "migration_report.json"
            self.assertTrue(report.is_file())
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(data)
            self.assertTrue(any(item.get("type") == "USER_SLOTS" for item in data))
            self.assertIn('update("电量");', (report.parent / "driver.cpp.txt").read_text(encoding="utf-8"))

    def test_qt_stays_on_v1_paths(self) -> None:
        spec = {
            "project": "demo", "framework": "qt",
            "screen": {"width": 100, "height": 80}, "initial_page": "home",
            "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button"}]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            self.assertTrue((out / "pages" / "page_home.cpp").is_file())
            self.assertFalse((out / "ui_generated.h").exists())

    def test_event_set_actions_emit_every_validated_property(self) -> None:
        spec = {
            "project": "event_set", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 120}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "show", "type": "button", "events": {"clicked": {"action": "set", "target": "title", "property": "visible", "value": True}}},
                {"id": "check", "type": "button", "events": {"clicked": {"action": "set", "target": "enabled", "property": "checked", "value": True}}},
                {"id": "range_set", "type": "button", "events": {"clicked": {"action": "set", "target": "level", "property": "value", "value": 42}}},
                {"id": "text_set", "type": "button", "events": {"clicked": {"action": "set", "target": "title", "property": "text", "value": "Done"}}},
                {"id": "fade", "type": "button", "events": {"clicked": {"action": "set", "target": "title", "property": "opa", "value": 128}}},
                {"id": "title", "type": "label", "text": "Before"},
                {"id": "enabled", "type": "switch"},
                {"id": "level", "type": "slider", "value": 0},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            source = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("lv_obj_remove_flag(page->title, LV_OBJ_FLAG_HIDDEN);", source)
            self.assertIn("lv_obj_add_state(page->enabled, LV_STATE_CHECKED);", source)
            self.assertIn("lv_slider_set_value(page->level, 42, LV_ANIM_OFF);", source)
            self.assertIn('lv_label_set_text_static(page->title, "Done");', source)
            self.assertIn("lv_obj_set_style_opa(page->title, 128, LV_PART_MAIN);", source)

    def test_event_set_rejects_values_with_the_wrong_type(self) -> None:
        spec = {
            "project": "invalid_event_set", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 80}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "trigger", "type": "button", "events": {"clicked": {"action": "set", "target": "target", "property": "visible", "value": "false"}}},
                {"id": "target", "type": "label"},
            ]}],
        }
        with self.assertRaisesRegex(ValueError, "requires a boolean"):
            validate_spec(spec)


class BoardHooksNativeTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_starter_callbacks_lvgl8(self):
        self._check_starters("8.4.0")

    def test_starter_callbacks_lvgl9(self):
        self._check_starters("9.5.0")

    def _check_starters(self, release):
        import shutil
        from application.firmware_delivery import publish_firmware_delivery
        from application.project_export import prepare_export
        from infrastructure.lvgl_simulator import find_embedded_runtime
        from infrastructure.publication import publish_files
        profile = find_embedded_runtime(release)
        if not profile:
            self.skipTest(f"Native LVGL {release} SDK required")
        button = {"id": "save", "type": "button", "text": "Save",
                  "events": {"clicked": {"action": "callback", "name": "on_save"}}}
        spec = {"project": "hooks", "framework": "lvgl", "lvgl_release": release,
                "generator_api_version": 2, "screen": {"width": 160, "height": 80}, "initial_page": "home",
                "pages": [{"name": "home", "widgets": [button]},
                          {"name": "settings", "widgets": [{"id": "title", "type": "label", "text": "Settings"}]}]}
        hooks = b"""#include "ui_user_hooks.h"
unsigned calls[2];
const ui_page_home_hooks_t *expected[2];
static void count(ui_page_home_t *page, lv_event_t *event, void *context) {
    if (lv_event_get_code(event) != LV_EVENT_CLICKED) return;
    for (int n = 0; n < 2; n++) if (page->hooks == expected[n]) calls[n]++;
}
void ui_user_hooks_configure(ui_project_hooks_t *hooks) { hooks->home.on_save = count; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "ui"
            conf = root / "lv_conf.h"
            conf.write_text("#define LV_MEM_SIZE (1024 * 1024)\n")
            key = "LV_CONF_PATH" if release.startswith("8.") else "LV_BUILD_CONF_PATH"
            (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(hooks C CXX)
add_subdirectory("{Path(profile['lvgl_root']).as_posix()}" sdk)
add_subdirectory(ui)
add_executable(probe "{(ROOT / 'tests/fixtures/board_hooks.c').as_posix()}" esp_start.c ui/stm32cubeide/ui_board_glue.c)
target_include_directories(probe PRIVATE ui/stm32cubeide)
target_link_libraries(probe PRIVATE ui_generated)
""", encoding="utf-8")
            for width in (104, 140):
                button["width"] = width
                generate({**spec, "board_target": "esp_idf"}, root / "esp")
                guide = (root / "esp/board/esp_idf/README_ESP_IDF.md").read_text("utf-8")
                (root / "esp_start.c").write_text(guide.split("```c\n", 1)[1].split("```", 1)[0], encoding="utf-8")
                stm = {**spec, "board_target": "stm32cubeide"}
                full = root / "full"
                with prepare_export(full, stm, emit=lambda stage: generate(stm, stage, preserve=True)) as prepared:
                    publish_files(prepared.files, output=full)
                    delivery = publish_firmware_delivery(full, prepared)
                    self.assertIn("delivery_path", delivery, delivery)
                package = Path(delivery["delivery_path"])
                shutil.copytree(package / "firmware", out, dirs_exist_ok=True)
                shutil.copytree(package / "board", out, dirs_exist_ok=True)
                # Drive a host-side build of only the copied firmware sources.
                shutil.copy(full / "CMakeLists.txt", out)
                user = out / "user/ui_user_hooks.c"
                if width == 104:
                    shutil.copytree(package / "user_template", out / "user")
                    user.write_bytes(hooks)
                self.assertEqual(user.read_bytes(), hooks)
                for command in (
                    [profile["cmake"], "-S", ".", "-B", "build", "-G", "Ninja",
                     f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                     f"-DCMAKE_CXX_COMPILER={Path(profile['compiler']).with_name('clang++.exe')}",
                     f"-D{key}={conf.as_posix()}", "-DCONFIG_LV_BUILD_EXAMPLES=OFF", "-DCONFIG_LV_BUILD_DEMOS=OFF"],
                    [profile["cmake"], "--build", "build", "--target", "probe", "--parallel", "4"],
                    [root / "build/probe.exe"],
                ):
                    result = subprocess.run(command, cwd=root, capture_output=True, timeout=420)
                    self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace")[-5000:])
                self.assertEqual(result.stdout.strip(), b"STM32=4 ESP=4")


class GeneratorApiV2NativeTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_router_retention_and_control_batches(self) -> None:
        from infrastructure.lvgl_simulator import find_embedded_runtime

        profile = find_embedded_runtime()
        if not profile:
            self.skipTest("Native LVGL runtime required; run bootstrap_runtime.ps1")
        spec = {
            "project": "runtime_state", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 120}, "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [
                    {"id": "panel", "type": "container", "width": 160, "height": 120},
                    {"id": "enabled", "type": "switch"},
                    {"id": "caption", "type": "label", "text": "Default", "parent": "panel",
                     "external_control": {"properties": ["text", "visible"]}},
                    {"id": "level", "type": "slider", "value": 25,
                     "external_control": {"properties": ["value"]}},
                    {"id": "entry", "type": "textarea", "text": "draft",
                     "external_control": {"properties": ["text"]},
                     "events": {"value_changed": {"action": "callback", "name": "entry_changed"}}},
                    {"id": "go", "type": "button", "text": "Next",
                     "external_control": {"properties": ["text"]},
                     "events": {"clicked": {"action": "navigate", "page": "details"}}},
                ]},
                {"name": "details", "widgets": [
                    {"id": "caption", "type": "label", "text": "Details",
                     "external_control": {"properties": ["text"]}},
                ]},
                {"name": "empty", "widgets": []},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="lvgl-v2-router-") as folder:
            root = Path(folder)
            generated, build = root / "generated", root / "build"
            generate(spec, generated)
            cmake = profile["cmake"]
            for command in (
                [cmake, "-S", ROOT / "preview_wasm" / "tests", "-B", build, "-G", "Ninja",
                 f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                 f"-DLVGL_DIR={profile['lvgl_root']}", f"-DGENERATED_V2_DIR={generated}",
                 "-DCMAKE_BUILD_TYPE=Release"],
                [cmake, "--build", build, "--target", "test_generated_v2_router", "--parallel", "4"],
                [build / "test_generated_v2_router.exe"],
            ):
                result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                        errors="replace", timeout=180)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
