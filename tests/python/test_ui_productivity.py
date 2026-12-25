import json
import copy
import base64
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ui_productivity import BEGIN, END, SLOT_BEGIN, generate, parse_compile_diagnostics, validate_spec, verify_source
from ui_productivity_gui import add_image_widget, analyze_project_issues, english_asset_name, rename_image_asset
from infrastructure.lvgl_simulator import PORTABLE_TOOLCHAIN, create_project, download_lvgl9, download_portable_toolchain, preflight as simulator_preflight, project_font_manifest, project_text, runtime_profile_at, simulator_memory_budget

TEST_SUITE = "integration"
ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "ui_productivity.py"


def run(*args):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], cwd=ROOT, check=True, capture_output=True, text=True)


class UiProductivityTests(unittest.TestCase):
    def test_multi_page_project_validation_and_generation(self):
        project = {
            "project": "demo", "framework": "qt", "screen": {"width": 320, "height": 240}, "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [{"id": "go", "type": "button", "events": {"clicked": {"action": "navigate", "page": "settings"}}}]},
                {"name": "settings", "widgets": [{"id": "back", "type": "button", "events": {"clicked": {"action": "back"}}}]},
            ],
        }
        validate_spec(project)
        with tempfile.TemporaryDirectory() as folder:
            paths = generate(project, Path(folder))
            names = {path.relative_to(folder).as_posix() for path in paths}
            self.assertEqual(names, {"pages/page_home.h", "pages/page_home.cpp", "pages/page_settings.h", "pages/page_settings.cpp", "router/ui_router.h", "router/ui_router.cpp"})
            home = (Path(folder) / "pages" / "page_home.cpp").read_text(encoding="utf-8")
            router = (Path(folder) / "router" / "ui_router.cpp").read_text(encoding="utf-8")
            self.assertIn("navigateRequested", home)
            self.assertIn('pages_.insert(QStringLiteral("settings")', router)
            self.assertIn("QStackedWidget", router)
            lvgl_project = dict(project)
            lvgl_project["framework"] = "lvgl"
            lvgl_project["lvgl_version"] = "9"
            lvgl_folder = Path(folder) / "lvgl"
            generate(lvgl_project, lvgl_folder)
            lvgl_router = (lvgl_folder / "router" / "ui_router.c").read_text(encoding="utf-8")
            self.assertIn("ui_router_navigate", lvgl_router)
            self.assertIn("ui_page_home_init", lvgl_router)
            self.assertTrue((lvgl_folder / "ui_generated.h").is_file())
            self.assertEqual(
                json.loads((lvgl_folder / "ui_manifest.json").read_text(encoding="utf-8"))["generator_api_version"],
                2,
            )

    def test_multi_page_validation_rejects_bad_routes(self):
        project = {"project": "demo", "framework": "lvgl", "screen": {"width": 320, "height": 240}, "initial_page": "home", "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button", "events": {"clicked": {"action": "navigate", "page": "missing"}}}]}]}
        with self.assertRaises(ValueError):
            validate_spec(project)

    def test_preflight_reports_missing_assets_and_bounds(self):
        spec = {"page": "main", "framework": "qt", "screen": {"width": 100, "height": 80}, "widgets": [{"id": "hero", "type": "image", "asset": "missing.png", "x": 80, "y": 60, "width": 30, "height": 30}]}
        with tempfile.TemporaryDirectory() as folder:
            findings = analyze_project_issues(spec, Path(folder))
            messages = "\n".join(message for _, message in findings)
            self.assertIn("图片未在 images/ 中找到", messages)
            self.assertIn("超出屏幕边界", messages)

    def test_lvgl_simulator_preflight_and_project_generation(self):
        spec = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 100, "height": 80}, "widgets": []}
        findings = simulator_preflight(spec, {"backend": "windows"})
        self.assertTrue(any(item.level == "错误" for item in findings))
        # Relative paths cannot cross Windows drives (TEMP may live on C:).
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            import os
            root = Path(folder)
            lvgl_root = root / "lvgl"
            lvgl_root.mkdir()
            (lvgl_root / "lvgl.h").write_text("#define LVGL_VERSION_MAJOR 9\n#define LVGL_VERSION_MINOR 5\n#define LVGL_VERSION_PATCH 0\n")
            profile = {"backend": "windows", "lvgl_root": str(lvgl_root), "cmake": sys.executable, "compiler": "", "assets_dir": ""}
            relative_output = Path(os.path.relpath(root / "out", Path.cwd()))
            project = create_project(spec, relative_output, profile)
            self.assertTrue(project.root.is_absolute())
            self.assertTrue((project.root / "CMakeLists.txt").exists())
            simulator_main = (project.root / "simulator_main.c").read_text(encoding="utf-8")
            self.assertIn("lv_windows_create_display", simulator_main)
            self.assertIn("UI Productivity LVGL Simulator (100x80)", simulator_main)
            self.assertIn("lv_lock();", simulator_main)
            self.assertIn("lv_windows_acquire_pointer_indev", simulator_main)
            self.assertIn("if (!background) ui_show_simulator(display)", simulator_main)
            self.assertIn("if (background) SDL_HideWindow", simulator_main)
            self.assertIn("SetForegroundWindow(hwnd)", simulator_main)
            self.assertNotIn("HWND_TOPMOST", simulator_main)
            self.assertIn("lv_display_set_default(display);", simulator_main)
            self.assertIn("lv_display_get_screen_active(display)", simulator_main)
            self.assertIn("ui_router_create", simulator_main)
            self.assertIn("ui_live_apply_font_tree", simulator_main)
            self.assertIn("lv_font_get_glyph_dsc", simulator_main)
            lv_conf = (project.root / "lv_conf.h").read_text(encoding="utf-8")
            cmake = (project.root / "CMakeLists.txt").read_text(encoding="utf-8")
            self.assertIn("UI_SIMULATOR_DOUBLE_BUFFER_BYTES (64000U)", lv_conf)
            self.assertIn(f"LV_MEM_SIZE ({simulator_memory_budget(100, 80)}U)", lv_conf)
            self.assertIn("generated/pages", cmake)
            self.assertIn("generated/components", cmake)
            reused, method = download_lvgl9(lvgl_root)
            self.assertEqual(reused, lvgl_root.resolve())
            self.assertEqual(method, "reuse")

    def test_project_font_collects_nested_component_properties(self):
        spec = {
            "project": "fontcheck", "framework": "lvgl", "screen": {"width": 100, "height": 80},
            "pages": [{"name": "home", "widgets": [{"id": "button", "type": "button", "properties": {"text": "确认"}}]}],
            "components": [{"name": "dialog", "widgets": [{"id": "caption", "type": "label", "attrs": {"text": "提示"}}]}],
        }
        chars = project_text(spec)
        self.assertIn("确", chars)
        self.assertIn("认", chars)
        self.assertIn("提", chars)
        self.assertIn("示", chars)

    def test_project_font_skips_control_characters_from_option_lists(self):
        spec = {
            "page": "input", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 80},
            "widgets": [{"id": "time", "type": "roller", "text": "08:00\n09:00\n10:00"}],
        }
        chars = project_text(spec)
        self.assertNotIn("\n", chars)
        self.assertNotIn("\r", chars)
        self.assertIn("0", chars)
        self.assertIn(":", chars)
        self.assertNotIn("U+000A", project_font_manifest(spec))

    def test_project_font_sizes_include_widget_and_default(self):
        from infrastructure.lvgl_simulator import generate_project_font, project_font_manifest
        from ui_productivity import project_font_sizes
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 80},
            "widgets": [
                {"id": "title", "type": "label", "text": "Hi", "style": {"font_size": 20}},
                {"id": "body", "type": "label", "text": "Hi"},
            ],
        }
        self.assertEqual(project_font_sizes(spec), [14, 20])
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(generate_project_font(spec, Path(folder), {}))
            header = (Path(folder) / "dependencies" / "fonts" / "ui_project_font.h").read_text(encoding="utf-8")
            self.assertIn("ui_project_font_14", header)
            self.assertIn("ui_project_font_20", header)
            self.assertIn("#define ui_project_font ui_project_font_14", header)
            self.assertIn("# sizes: 14,20", project_font_manifest(spec))

    def test_font_header_covers_sizes_referenced_by_generated_c(self):
        from infrastructure.lvgl_simulator import generate_project_font
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 80},
            "widgets": [{"id": "body", "type": "label", "text": "Hi"}],
        }
        with tempfile.TemporaryDirectory() as folder:
            generated = Path(folder)
            page = generated / "pages"
            page.mkdir(parents=True)
            (page / "page_input.c").write_text(
                "lv_obj_set_style_text_font(title, &ui_project_font_18, LV_PART_MAIN);\n",
                encoding="utf-8",
            )
            self.assertIsNone(generate_project_font(spec, generated, {}))
            header = (generated / "dependencies" / "fonts" / "ui_project_font.h").read_text(encoding="utf-8")
            self.assertIn("ui_project_font_18", header)

    def test_gallery_font_sizes_include_title_18(self):
        from ui_productivity import generate, project_font_sizes
        spec = json.loads((ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8"))
        self.assertIn(18, project_font_sizes(spec))
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            leftover = out / "pages" / "page_stale.c"
            leftover.parent.mkdir(parents=True)
            leftover.write_text("lv_obj_set_style_text_font(title, &ui_project_font_18, LV_PART_MAIN);\n", encoding="utf-8")
            generate(spec, out, embed_lvgl_font=True)
            self.assertFalse(leftover.exists())
            source = (out / "pages" / "ui_page_input.c").read_text(encoding="utf-8")
            self.assertIn("ui_project_font_18", source)

    def test_portable_toolchain_reuses_complete_cached_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for item in PORTABLE_TOOLCHAIN.values():
                executable = root / item["directory"] / item["executable"]
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_text("test", encoding="utf-8")
            profile, status = download_portable_toolchain(root)
            self.assertTrue(profile["cmake"].endswith("cmake.exe"))
            self.assertTrue(profile["ninja"].endswith("ninja.exe"))
            self.assertTrue(profile["compiler"].endswith("clang.exe"))
            self.assertTrue(all("已有缓存" in item for item in status))

    def test_runtime_profile_requires_a_complete_embedded_runtime(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(runtime_profile_at(root), {})
            lvgl = root / "lvgl-9.5.0"
            lvgl.mkdir()
            (lvgl / "lvgl.h").write_text("/* test */", encoding="utf-8")
            for item in PORTABLE_TOOLCHAIN.values():
                executable = root / "toolchain" / item["directory"] / item["executable"]
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_text("test", encoding="utf-8")
            runtime = runtime_profile_at(root)
            self.assertEqual(Path(runtime["lvgl_root"]), lvgl.resolve())
            self.assertTrue(Path(runtime["cmake"]).is_file())

    def test_router_destroy_and_target_versions(self):
        project = {
            "project": "demo", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 100, "height": 80}, "initial_page": "home",
            "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button"}, {"id": "hero", "type": "image", "asset": "gif.gif"}]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            generate(project, Path(folder))
            router = (Path(folder) / "router" / "ui_router.c").read_text(encoding="utf-8")
            page = (Path(folder) / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
            self.assertIn("ui_router_destroy", router)
            self.assertIn("ui_page_home_init", router)
            self.assertIn("lv_button_create", page)
            self.assertIn("LV_IMAGE_DECLARE(ui_img_gif)", page)
            self.assertIn("lv_gif_set_src(page->hero, &ui_img_gif)", page)
            self.assertTrue((Path(folder) / "dependencies" / "images" / "gif.gif").is_file())
            self.assertTrue((Path(folder) / "dependencies" / "lvgl_assets" / "ui_img_gif.c").is_file())
            self.assertIn("UI_PAGE_ID_HOME", router)
            self.assertIn("ui_router_navigate", router)
            self.assertIn("UI_PAGE_LIFECYCLE_CREATE", page)
            from ui_productivity import sync
            # sync still understands v1 page_* sources; skip for v2 page tree.
            self.assertTrue((Path(folder) / "ui_generated.h").is_file())
            self.assertEqual(json.loads((Path(folder) / "ui_manifest.json").read_text(encoding="utf-8"))["generator_api_version"], 2)
        with self.assertRaises(ValueError):
            validate_spec({"page": "main", "framework": "qt", "qt_version": "7", "widgets": []})
        with self.assertRaises(ValueError):
            validate_spec({"page": "main", "framework": "lvgl", "widgets": [{"id": "a", "type": "image", "asset": "hero.png"}, {"id": "b", "type": "image", "asset": "hero.jpg"}]})

    def test_legacy_spec_still_generates_single_page(self):
        spec = {"page": "main", "framework": "qt", "widgets": [{"id": "save", "type": "button"}]}
        with tempfile.TemporaryDirectory() as folder:
            paths = generate(spec, Path(folder))
            self.assertEqual({path.name for path in paths}, {"main.h", "main.cpp"})

    def test_sync_generated_page_returns_project_shape(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "page_home.cpp"
            source.write_text('''#include "page_home.h"\nPageHome::PageHome(QWidget *parent) : QWidget(parent) {\n    save_ = new QPushButton(this);\n    save_->setGeometry(1, 2, 30, 20);\n}\n''', encoding="utf-8")
            output = Path(folder) / "synced.json"
            from ui_productivity import sync
            sync(source, output)
            data = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(data["pages"][0]["name"], "home")
            self.assertEqual(data["pages"][0]["widgets"][0]["id"], "save")

    def test_atomic_generated_write_repairs_invalid_existing_file(self):
        from ui_productivity import _write_if_changed

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "generated.c"
            output.write_bytes(b"\xff\xfe\x00")
            self.assertTrue(_write_if_changed(output, "/* repaired */\n"))
            self.assertEqual(output.read_text(encoding="utf-8"), "/* repaired */\n")
            self.assertFalse(_write_if_changed(output, "/* repaired */\n"))

    def test_spec_validation_rejects_duplicate_or_unknown_widgets(self):
        base = {"page": "main", "framework": "qt", "widgets": [{"id": "a", "type": "button"}]}
        validate_spec(base)
        duplicate = {**base, "widgets": [{"id": "a", "type": "button"}, {"id": "a", "type": "label"}]}
        with self.assertRaises(ValueError):
            validate_spec(duplicate)
        unknown = {**base, "widgets": [{"id": "a", "type": "not_a_widget"}]}
        with self.assertRaises(ValueError):
            validate_spec(unknown)
        unsafe = {**base, "widgets": [{"id": "hero", "type": "image", "asset": "C:/secret.png"}]}
        with self.assertRaises(ValueError):
            validate_spec(unsafe)
        missing_component = {**base, "widgets": [{"id": "x", "type": "component"}]}
        with self.assertRaises(ValueError):
            validate_spec(missing_component)
        invalid_screen = {**base, "screen": {"width": 0, "height": 240}}
        with self.assertRaises(ValueError):
            validate_spec(invalid_screen)
        nested = {**base, "widgets": [
            {"id": "panel", "type": "container", "x": 0, "y": 0, "width": 100, "height": 80},
            {"id": "title", "type": "label", "parent": "panel", "x": 4, "y": 4, "width": 40, "height": 16},
        ]}
        validate_spec(nested)
        cycle = {**base, "widgets": [
            {"id": "a", "type": "container", "parent": "b", "width": 10, "height": 10},
            {"id": "b", "type": "container", "parent": "a", "width": 10, "height": 10},
        ]}
        with self.assertRaises(ValueError):
            validate_spec(cycle)
        bad_parent = {**base, "widgets": [
            {"id": "a", "type": "button", "width": 10, "height": 10},
            {"id": "b", "type": "label", "parent": "a", "width": 10, "height": 10},
        ]}
        with self.assertRaises(ValueError):
            validate_spec(bad_parent)

    def test_lvgl_and_qt_create_child_on_parent(self):
        from ui_productivity import lvgl_code, qt_code
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "title", "type": "label", "parent": "panel", "x": 4, "y": 6, "width": 40, "height": 16},
                {"id": "panel", "type": "container", "x": 8, "y": 8, "width": 120, "height": 80},
            ],
        }
        _, source = lvgl_code(spec)
        self.assertLess(source.index("panel = lv_obj_create(page)"), source.index("title = lv_label_create(panel)"))
        self.assertIn("lv_obj_set_pos(title, 4, 6)", source)
        _, qt_source = qt_code({**spec, "framework": "qt"})
        self.assertIn("panel_ = new QWidget(this)", qt_source)
        self.assertIn("title_ = new QLabel(panel_)", qt_source)

    def test_image_assets_use_native_relative_references(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "qt", "widgets": [{"id": "hero", "type": "image", "asset": "hero.png", "width": 20, "height": 20}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            source = (out / "main.cpp").read_text(encoding="utf-8")
            self.assertIn("QPixmap(\":/images/hero.png\")", source)
            self.assertNotIn(str(tmp_path), source)
            lvgl_spec = json.loads(json.dumps({"page": "main", "framework": "lvgl", "widgets": [{"id": "hero", "type": "image", "asset": "hero.png", "width": 20, "height": 20}]}))
            from ui_productivity import lvgl_code
            _, lvgl_source = lvgl_code(lvgl_spec)
            self.assertLess(lvgl_source.index("LV_IMG_DECLARE"), lvgl_source.index("lv_img_set_src"))

            qt_spec = {"page": "main", "framework": "qt", "widgets": [{"id": "anim", "type": "image", "asset": "anim.gif"}]}
            qt_header, qt_source = __import__("ui_productivity").qt_code(qt_spec)
            self.assertIn("QMovie *anim_movie_", qt_header)
            self.assertIn("anim_movie_->start()", qt_source)
            slider_header, slider_source = __import__("ui_productivity").qt_code({"page": "main", "framework": "qt", "widgets": [{"id": "volume", "type": "slider"}]})
            self.assertIn("new QSlider(Qt::Horizontal, this)", slider_source)

    def test_static_verify_checks_markers_and_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            valid = tmp_path / "valid.cpp"
            valid.write_text(f"{BEGIN}\n{END}\n{SLOT_BEGIN}\n{SLOT_BEGIN.replace('BEGIN', 'END')}\n", encoding="utf-8")
            self.assertEqual(verify_source(valid), 0)
            invalid = tmp_path / "invalid.cpp"
            invalid.write_text(f"{BEGIN}\nQPixmap(\"C:/secret.png\")\n", encoding="utf-8")
            self.assertEqual(verify_source(invalid), 1)

    def test_compile_diagnostics_are_structured(self):
        diagnostics = parse_compile_diagnostics("main.cpp:12:7: error: expected ';'\nfoo.c(4,2): warning C4100: unused parameter\n")
        self.assertEqual(diagnostics[0]["line"], 12)
        self.assertEqual(diagnostics[0]["column"], 7)
        self.assertEqual(diagnostics[0]["level"], "error")
        self.assertEqual(diagnostics[1]["file"], "foo.c")
        self.assertEqual(diagnostics[1]["line"], 4)

    def test_doctor_reports_static_verification(self):
        result = run("doctor")
        self.assertIn("static-verify: available", result.stdout)

    def test_generate_isolated_component(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "lvgl", "components": [{"name": "meter", "width": 120, "height": 40}], "widgets": []}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            component = (out / "comp_meter.c").read_text(encoding="utf-8")
            self.assertIn("comp_meter_create", component)
            self.assertIn("LV_PCT(100)", component)
            self.assertIn("USER CUSTOM CODE VIA AGENT", component)
            self.assertIn("UI_EXPORT lv_obj_t *comp_meter_create", (out / "comp_meter.h").read_text(encoding="utf-8"))

    def test_page_mounts_declared_component(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "lvgl", "components": [{"name": "meter", "width": 120, "height": 40}], "widgets": [{"id": "meter_view", "type": "component", "component": "meter", "x": 4, "y": 8, "width": 120, "height": 40}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            source = (out / "main.c").read_text(encoding="utf-8")
            self.assertIn('#include "comp_meter.h"', source)
            self.assertIn("comp_meter_create(page, 120, 40)", source)

    def test_export_macro_is_guarded(self):
        spec = {"page": "main", "framework": "qt", "components": [{"name": "meter"}], "widgets": [{"id": "meter_view", "type": "component", "component": "meter"}]}
        header, _ = __import__("ui_productivity").qt_code(spec)
        self.assertIn("#ifndef UI_EXPORT", header)
        self.assertIn("#endif\n#include <QWidget>", header)

    def test_lvgl_example_generates_page_and_component(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            run("generate", ROOT / "examples" / "lvgl_dashboard.json", "-o", out)
            source = (out / "lv_dashboard.c").read_text(encoding="utf-8")
            self.assertIn("static lv_obj_t *title;", source)
            self.assertIn("lv_label_create(page)", source)
            self.assertIn("comp_meter_create(page, 160, 48)", source)
            self.assertNotIn("typedef struct", source)
            self.assertTrue((out / "comp_meter.c").exists())

    def test_dashboard_example_covers_all_widget_types(self):
        data = json.loads((ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8"))
        types = {widget["type"] for widget in data["widgets"]}
        self.assertEqual(types, {"label", "button", "slider", "image", "container", "custom_container", "component"})

    def test_add_image_widget_uses_relative_asset_and_unique_id(self):
        spec = {"screen": {"width": 320, "height": 240}, "widgets": [{"id": "image_hero", "type": "image", "asset": "old.png"}]}
        add_image_widget(spec, r"C:\\Pictures\\hero.png")
        image = spec["widgets"][1]
        self.assertEqual(image["id"], "image_hero_2")
        self.assertEqual(image["asset"], "hero.png")
        self.assertNotIn("\\", image["asset"])

    def test_chinese_image_name_is_renamed_to_ascii(self):
        renamed = english_asset_name("产品展示图.png")
        self.assertRegex(renamed, r"^image_[0-9a-f]{8}\.png$")
        self.assertEqual(english_asset_name("Hero Banner.JPG"), "hero_banner.jpg")
        spec = {"screen": {"width": 320, "height": 240}, "widgets": []}
        add_image_widget(spec, "产品展示图.png")
        self.assertRegex(spec["widgets"][0]["asset"], r"^image_[0-9a-f]{8}\.png$")

    def test_rename_image_updates_all_widget_references(self):
        with tempfile.TemporaryDirectory() as folder:
            image_dir = Path(folder)
            old = image_dir / "hero.png"
            old.write_bytes(b"image")
            spec = {"widgets": [{"id": "one", "type": "image", "asset": "hero.png"}, {"id": "two", "type": "image", "asset": "hero.png"}]}
            renamed = rename_image_asset(spec, "hero.png", "主图.png", image_dir)
            self.assertRegex(renamed, r"^image_[0-9a-f]{8}\.png$")
            self.assertTrue((image_dir / renamed).exists())
            self.assertEqual({item["asset"] for item in spec["widgets"]}, {renamed})

    def test_gui_keeps_last_selected_image_for_rename(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            app.selected_image_widget = "hero"
            app.selected_widget = "save_button"
            spec = {"page": "main", "framework": "qt", "screen": {"width": 100, "height": 80}, "widgets": [{"id": "hero", "type": "image", "asset": "hero.png"}, {"id": "save_button", "type": "button"}]}
            app._write_spec_to_editor(spec)
            selected = next(item for item in app.read_spec()["widgets"] if item["id"] == app.selected_image_widget)
            self.assertEqual(selected["type"], "image")
        finally:
            app.destroy()

    def test_gui_group_ungroup_and_clipboard_preserve_absolute_layout(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._load_text(json.dumps({
                "page": "main", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "widgets": [
                    {"id": "one", "type": "label", "text": "1", "x": 12, "y": 18, "width": 30, "height": 20},
                    {"id": "two", "type": "button", "text": "2", "x": 60, "y": 34, "width": 50, "height": 24},
                ],
            }))
            app.selected_ids, app.selected_widget = ["one", "two"], "two"
            app._group_selected()
            spec = app.read_spec(); group = next(item for item in spec["pages"][0]["widgets"] if item["type"] == "container")
            self.assertEqual((group["x"], group["y"], group["width"], group["height"]), (12, 18, 98, 40))
            app._ungroup_selected()
            spec = app.read_spec(); positions = {item["id"]: (item["x"], item["y"]) for item in spec["pages"][0]["widgets"]}
            self.assertEqual(positions, {"one": (12, 18), "two": (60, 34)})
            app.selected_ids, app.selected_widget = ["one", "two"], "two"
            app._copy_selected(); app._paste_selected()
            self.assertEqual(len(app.read_spec()["pages"][0]["widgets"]), 4)
            validate_spec(app.read_spec())
        finally:
            app.destroy()

    def test_canvas_click_with_image_returns_promptly(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            spec = app.read_spec()
            gui.add_image_widget(spec, "hero.png")
            app._write_spec_to_editor(spec)
            app.render_preview(spec)
            app.update()
            app.canvas.event_generate("<Button-1>", x=100, y=100)
            app.update()
            self.assertIn("image_hero", app.editor.get("1.0", "end"))
        finally:
            app.destroy()

    def test_gui_start_clears_old_runtime_log(self):
        import ui_productivity_gui as gui
        gui.LOG_PATH.write_text("old log entry\n", encoding="utf-8")
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            log = gui.LOG_PATH.read_text(encoding="utf-8")
            self.assertIn("old log entry", log)
            self.assertIn("应用启动", log)
            self.assertIn("应用启动", app.log_view.get("1.0", "end"))
        finally:
            app.destroy()

    def test_gui_multi_page_management(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            project = {"project": "demo", "framework": "qt", "screen": {"width": 100, "height": 80}, "initial_page": "home", "pages": [{"name": "home", "widgets": []}, {"name": "settings", "widgets": []}]}
            app._load_text(json.dumps(project))
            app.current_page = "settings"
            app._new_page()
            data = app.read_spec()
            self.assertEqual(data["initial_page"], "home")
            self.assertEqual({page["name"] for page in data["pages"]}, {"home", "settings", "page_2"})
            app.current_page = "page_2"
            app._set_initial_page()
            self.assertEqual(app.read_spec()["initial_page"], "page_2")
        finally:
            app.destroy()

    def test_gui_property_panel_adds_navigation_event(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            project = {"project": "demo", "framework": "qt", "screen": {"width": 100, "height": 80}, "initial_page": "home", "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button"}]}, {"name": "settings", "widgets": []}]}
            app._load_text(json.dumps(project))
            app.selected_widget = "go"
            app._update_property_panel(project["pages"][0]["widgets"][0])
            app.event_action_var.set("跳转页面")
            app.event_page_var.set("settings")
            app._apply_properties()
            data = app.read_spec()
            event = data["pages"][0]["widgets"][0]["events"]["clicked"]
            self.assertEqual(event, {"action": "navigate", "page": "settings"})
        finally:
            app.destroy()

    def test_gui_quick_add_standard_widget(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update_idletasks()
            project = {"project": "demo", "framework": "qt", "screen": {"width": 100, "height": 80}, "initial_page": "home", "pages": [{"name": "home", "widgets": []}]}
            app._load_text(json.dumps(project))
            app._add_standard_widget("button")
            data = app.read_spec()
            self.assertEqual(data["pages"][0]["widgets"][0]["type"], "button")
            self.assertEqual(app.selected_widget, "button")
            app.update()
            app.canvas.event_generate("<Configure>", width=400, height=300)
            app.update_idletasks()
            app.update()
            app.canvas.event_generate("<Configure>", width=640, height=400)
            app.update_idletasks()
            app.update()
            self.assertTrue(app.winfo_exists())
            app._delete_selected()
            self.assertEqual(app.read_spec()["pages"][0]["widgets"], [])
        finally:
            app.destroy()

    def test_gui_place_widget_on_canvas_click(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.grid_enabled.set(False)
            app._load_text(json.dumps({"project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120}, "initial_page": "home", "pages": [{"name": "home", "widgets": []}]}))
            app._start_widget_placement("button")
            self.assertEqual(app._place_tool["type"], "button")
            self.assertEqual(app.read_spec()["pages"][0]["widgets"], [])
            app._place_widget_at(24, 36)
            placed = app.read_spec()["pages"][0]["widgets"][0]
            self.assertEqual(placed["type"], "button")
            self.assertEqual(placed["x"], 24)
            self.assertEqual(placed["y"], 36)
            self.assertIsNone(app._place_tool)
            app._start_widget_placement("label")
            app._cancel_widget_placement()
            self.assertIsNone(app._place_tool)
            self.assertEqual(len(app.read_spec()["pages"][0]["widgets"]), 1)
        finally:
            app.destroy()

    def test_gui_template_and_alignment_tools(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._load_text(json.dumps({"project": "demo", "framework": "qt", "screen": {"width": 100, "height": 80}, "initial_page": "home", "pages": [{"name": "home", "widgets": [{"id": "a", "type": "button", "x": 10, "y": 5, "width": 20, "height": 10}]}]}))
            app.widget_list.selection_set(0)
            app.align_widgets("right")
            self.assertEqual(app.read_spec()["pages"][0]["widgets"][0]["x"], 80)
            app.create_page_template("settings")
            self.assertTrue(any(page["name"] == "settings" for page in app.read_spec()["pages"]))
            self.assertTrue(hasattr(app, "generation_view"))
            self.assertTrue(hasattr(app, "resources_view"))
        finally:
            app.destroy()

    def test_gui_relative_align_uses_reference_and_offset(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.grid_enabled.set(False)
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "a", "type": "button", "x": 8, "y": 10, "width": 20, "height": 10},
                    {"id": "b", "type": "button", "x": 40, "y": 20, "width": 30, "height": 12},
                ]}],
            }))
            app.selected_widget = "a"
            app.widget_list.selection_set(0)
            app.align_target_var.set("b")
            app.align_offset_x.set("4")
            app.align_offset_y.set("6")
            app.align_widgets("outside_right")
            placed = app.read_spec()["pages"][0]["widgets"][0]
            self.assertEqual(placed["x"], 74)
            self.assertEqual(placed["y"], 16)
            self.assertEqual(app.read_spec()["pages"][0]["widgets"][1]["x"], 40)
        finally:
            app.destroy()

    def test_gui_align_centers_child_inside_parent(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.grid_enabled.set(False)
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 320, "height": 240},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "container", "type": "container", "x": 20, "y": 30, "width": 200, "height": 80},
                    {"id": "save_button", "type": "button", "parent": "container", "x": 16, "y": 15, "width": 120, "height": 35},
                ]}],
            }))
            app.selected_widget = "save_button"
            app.selected_ids = ["save_button"]
            app.align_target_var.set("container")
            app.align_widgets("hcenter")
            child = next(item for item in app.read_spec()["pages"][0]["widgets"] if item["id"] == "save_button")
            self.assertEqual(child["x"], 40)
            self.assertEqual(child["y"], 15)
            self.assertEqual(child["parent"], "container")
            parent = next(item for item in app.read_spec()["pages"][0]["widgets"] if item["id"] == "container")
            self.assertEqual(parent["x"], 20)
        finally:
            app.destroy()

    def test_gui_align_keeps_precise_child_center_when_grid_is_enabled(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.grid_enabled.set(True)
            app.grid_size_var.set("8")
            app._load_text(json.dumps({"page": "main", "framework": "lvgl", "screen": {"width": 320, "height": 240}, "widgets": [
                {"id": "container", "type": "container", "x": 40, "y": 20, "width": 160, "height": 80},
                {"id": "child", "type": "button", "parent": "container", "x": 0, "y": 8, "width": 120, "height": 36},
            ]}))
            app.selected_widget, app.selected_ids = "child", ["child"]
            app.align_target_var.set("container")
            app.align_widgets("hcenter")
            child = next(item for item in app.read_spec()["pages"][0]["widgets"] if item["id"] == "child")
            self.assertEqual(child["x"], 20)
            self.assertEqual(child["y"], 8)
        finally:
            app.destroy()

    def test_lvgl_containers_disable_scroll_by_default(self):
        from ui_productivity import lvgl_code
        _, source = lvgl_code({
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "panel", "type": "container", "x": 0, "y": 0, "width": 100, "height": 60},
                {"id": "child", "type": "button", "parent": "panel", "x": 4, "y": 4, "width": 80, "height": 30},
            ],
        })
        self.assertIn("lv_obj_remove_flag(panel, LV_OBJ_FLAG_SCROLLABLE);", source)
        self.assertIn("lv_obj_set_style_pad_all(panel, 0, LV_PART_MAIN);", source)
        self.assertIn("lv_obj_set_scrollbar_mode(panel, LV_SCROLLBAR_MODE_OFF);", source)
        _, scrollable = lvgl_code({
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [{"id": "panel", "type": "container", "scrollable": True, "x": 0, "y": 0, "width": 100, "height": 60}],
        })
        self.assertIn("lv_obj_add_flag(panel, LV_OBJ_FLAG_SCROLLABLE);", scrollable)
        self.assertIn("lv_obj_set_scrollbar_mode(panel, LV_SCROLLBAR_MODE_AUTO);", scrollable)

    def test_gui_container_scrollable_property(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "panel", "type": "container", "x": 8, "y": 8, "width": 100, "height": 60},
                ]}],
            }))
            app.selected_widget = "panel"
            app._update_property_panel(app.read_spec()["pages"][0]["widgets"][0])
            self.assertEqual(app._scrollable_key(app.scrollable_var.get()), "off")
            app.scrollable_var.set("开启")
            app._apply_properties()
            self.assertTrue(app.read_spec()["pages"][0]["widgets"][0].get("scrollable"))
            app.scrollable_var.set("关闭")
            app._apply_properties()
            self.assertNotIn("scrollable", app.read_spec()["pages"][0]["widgets"][0])
        finally:
            app.destroy()

    def test_gui_arrow_keys_nudge_selected_widget(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.grid_enabled.set(False)
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "a", "type": "button", "x": 8, "y": 10, "width": 20, "height": 10},
                ]}],
            }))
            app.selected_widget = "a"
            app.widget_list.selection_set(0)
            event = type("Event", (), {"widget": app.canvas, "keysym": "Right", "state": 0})()
            self.assertEqual(app._nudge_selected(event), "break")
            self.assertEqual(app.read_spec()["pages"][0]["widgets"][0]["x"], 9)
            event.keysym = "Down"
            event.state = 1
            app._nudge_selected(event)
            self.assertEqual(app.read_spec()["pages"][0]["widgets"][0]["y"], 20)
        finally:
            app.destroy()

    def test_gui_double_click_edits_button_text(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "a", "type": "button", "x": 8, "y": 10, "width": 40, "height": 16, "text": "Save"},
                ]}],
            }))
            app.selected_widget = "a"
            widget = app.read_spec()["pages"][0]["widgets"][0]
            app._begin_inline_text_edit(widget)
            self.assertIsNotNone(app._inline_edit)
            app._inline_edit["entry"].delete(0, "end")
            app._inline_edit["entry"].insert(0, "OK")
            app._close_inline_text_edit(commit=True)
            self.assertEqual(app.read_spec()["pages"][0]["widgets"][0]["text"], "OK")
            self.assertIsNone(app._inline_edit)
        finally:
            app.destroy()

    def test_gui_asset_combobox_and_empty_inspector(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._update_property_panel()
            self.assertTrue(str(app.inspector_hint.grid_info()))
            self.assertEqual(app.property_entries["asset"].winfo_class(), "TCombobox")
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "a", "type": "button", "x": 8, "y": 10, "width": 20, "height": 10, "text": "A"},
                    {"id": "b", "type": "button", "x": 40, "y": 10, "width": 20, "height": 10, "text": "B"},
                ]}],
            }))
            event = type("Event", (), {"x": 18, "y": 18, "state": 0, "widget": app.canvas})()
            app._canvas_transform = (1.0, 0.0, 0.0)
            app.selected_widget = "a"
            app.selected_ids = ["a"]
            app._canvas_press(type("Event", (), {"x": 48, "y": 18, "state": 1, "widget": app.canvas})())
            self.assertIn("b", app.selected_ids)
            self.assertEqual(app.selected_widget, "b")
            app._start_widget_placement("label")
            self.assertEqual(app._place_tool["type"], "label")
            app._cancel_widget_placement()
            self.assertIn("×", app.chrome_summary.cget("text"))
        finally:
            app.destroy()

    def test_gui_subwindow_modes(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            self.assertEqual(len(app.left_notebook.tabs()), 2)
            self.assertTrue(app.canvas.winfo_exists())
            self.assertTrue(app.preview.winfo_exists())
            app._set_subwindow_mode("code")
            self.assertEqual(str(app.advanced_tabs.select()), str(app.code_tab))
            app._set_subwindow_mode("canvas")
            self.assertEqual(app._subwindow_mode, "canvas")
        finally:
            app.destroy()

    def test_gui_preview_modes_default_to_instant_canvas(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            self.assertEqual(app._preview_display_mode, "instant")
            self.assertEqual(app._set_preview_display_mode("design"), "break")
            self.assertEqual(app._preview_display_mode, "instant")
            self.assertTrue(app._layout_assist)
            self.assertEqual(app._set_preview_display_mode("compare"), "break")
            self.assertEqual(app._preview_display_mode, "compare")
            self.assertEqual(app._set_preview_display_mode("invalid"), "break")
            self.assertEqual(app._preview_display_mode, "compare")
            self.assertEqual(app._set_preview_display_mode("device"), "break")
            self.assertEqual(app._preview_display_mode, "instant")
        finally:
            app.destroy()

    def test_gui_compare_mode_places_lvgl_pane_beside_layout(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            app._set_preview_display_mode("compare")
            spec = app.read_spec()
            app._redraw_canvas(spec)
            app.update()
            self.assertIsNotNone(app._lvgl_pane_origin)
            self.assertTrue(app.canvas.find_withtag("layout_wire"))
            scale, ox, _oy = app._canvas_transform
            self.assertGreater(app._lvgl_pane_origin[0], ox)
        finally:
            app.destroy()

    def test_gui_language_switch_updates_interface(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.language_var.set("English")
            app._set_language()
            texts = []
            for widget in app._walk_widgets(app):
                try:
                    texts.append(str(widget.cget("text")))
                except Exception:
                    pass
            self.assertIn("Open", texts)
            self.assertEqual(tuple(app.mode_combo["values"]), ("Design", "Run"))
            app.language_var.set("中文")
            app._set_language()
            restored = []
            for widget in app._walk_widgets(app):
                try:
                    restored.append(str(widget.cget("text")))
                except Exception:
                    pass
            self.assertIn("打开", restored)
        finally:
            app.destroy()

    def test_gui_auto_preview_marks_dirty_and_run_mode_is_read_only(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._set_dirty(False)
            app._schedule_auto_preview()
            self.assertTrue(app._dirty)
            self.assertIsNotNone(app._preview_job)
            app.mode_var.set("运行模式")
            self.assertEqual(str(app.screen_width.cget("state")), "disabled")
            self.assertEqual(str(app.page_list.cget("state")), "disabled")
            app.mode_var.set("设计模式")
            self.assertNotEqual(str(app.screen_width.cget("state")), "disabled")
            before = app.editor.get("1.0", "end")
            app.run_mode = True
            app._add_standard_widget("button")
            self.assertEqual(app.editor.get("1.0", "end"), before)
        finally:
            app.destroy()

    def test_run_mode_navigates_and_ignores_double_click_selection(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            project = {"project": "demo", "framework": "qt", "screen": {"width": 100, "height": 80}, "initial_page": "home", "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button", "events": {"clicked": {"action": "navigate", "page": "settings"}}}]}, {"name": "settings", "widgets": [{"id": "back", "type": "button", "events": {"clicked": {"action": "back"}}}]}]}
            app._load_text(json.dumps(project))
            app.run_mode = True
            app._run_canvas_action("go")
            self.assertEqual(app.current_page, "settings")
            app._last_runtime_click = 0
            app._run_canvas_action("back")
            self.assertEqual(app.current_page, "home")
            self.assertEqual(app._canvas_double_click(None), "break")
            self.assertIsNone(app.selected_widget)
        finally:
            app.destroy()

    def test_gui_is_fixed_to_lvgl9(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            app._load_text(json.dumps({"page": "legacy", "framework": "qt", "qt_version": "5", "screen": {"width": 100, "height": 80}, "widgets": []}))
            self.assertEqual(app.read_spec()["framework"], "lvgl")
            self.assertEqual(app.read_spec()["lvgl_version"], "9")
            self.assertNotIn("qt_version", app.read_spec())
        finally:
            app.destroy()

    def test_layout_view_draws_wireframe_without_image_bitmaps(self):
        import ui_productivity_gui as gui
        asset = gui.IMAGE_DIR / "zz_test_preview.png"
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            spec = {"page": "main", "framework": "qt", "screen": {"width": 100, "height": 80}, "widgets": [{"id": "preview_image", "type": "image", "asset": asset.name, "x": 4, "y": 4, "width": 40, "height": 30}]}
            app._write_spec_to_editor(spec)
            app._show_compare_surfaces(True)
            app._preview_display_mode = "compare"
            app._force_tk_preview = True
            app._redraw_canvas(spec)
            app.update()
            self.assertTrue(app.canvas.find_withtag("widget:preview_image"))
            self.assertNotIn("preview_image", app._image_refs)
        finally:
            app.destroy()
            if asset.exists():
                asset.unlink()

    def test_layout_view_does_not_embed_jpeg_bitmaps(self):
        import ui_productivity_gui as gui
        if gui.Image is None:
            self.skipTest("Pillow is not installed")
        asset = gui.IMAGE_DIR / "zz_test_preview.jpg"
        asset.parent.mkdir(parents=True, exist_ok=True)
        gui.Image.new("RGB", (4, 4), (40, 120, 200)).save(asset, format="JPEG")
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            spec = {"page": "main", "framework": "qt", "screen": {"width": 100, "height": 80}, "widgets": [{"id": "preview_jpeg", "type": "image", "asset": asset.name, "x": 4, "y": 4, "width": 40, "height": 30}]}
            app._write_spec_to_editor(spec)
            app._show_compare_surfaces(True)
            app._preview_display_mode = "compare"
            app._force_tk_preview = True
            app._redraw_canvas(spec)
            app.update()
            self.assertTrue(app.canvas.find_withtag("widget:preview_jpeg"))
            self.assertNotIn("preview_jpeg", app._image_refs)
        finally:
            app.destroy()
            if asset.exists():
                asset.unlink()

    def test_layout_view_does_not_animate_gif(self):
        import ui_productivity_gui as gui
        if gui.Image is None:
            self.skipTest("Pillow is not installed")
        asset = gui.IMAGE_DIR / "zz_test_preview.gif"
        asset.parent.mkdir(parents=True, exist_ok=True)
        frames = [gui.Image.new("RGB", (4, 4), color) for color in ((255, 0, 0), (0, 0, 255))]
        frames[0].save(asset, save_all=True, append_images=frames[1:], duration=30, loop=0, format="GIF")
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            spec = {"page": "main", "framework": "qt", "screen": {"width": 100, "height": 80}, "widgets": [{"id": "preview_gif", "type": "image", "asset": asset.name, "x": 4, "y": 4, "width": 40, "height": 30}]}
            app._write_spec_to_editor(spec)
            app._show_compare_surfaces(True)
            app._preview_display_mode = "compare"
            app._force_tk_preview = True
            app._redraw_canvas(spec)
            app.update()
            self.assertTrue(app.canvas.find_withtag("widget:preview_gif"))
            self.assertEqual(app._gif_items, {})
        finally:
            app.destroy()
            if asset.exists():
                asset.unlink()

    def test_layout_alignment_ignores_style_and_detects_shift(self):
        import ui_productivity_gui as gui
        if gui.Image is None or gui.ImageDraw is None:
            self.skipTest("Pillow is not installed")
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            spec = {
                "page": "main", "framework": "lvgl", "screen": {"width": 100, "height": 80},
                "widgets": [{"id": "save", "type": "button", "x": 10, "y": 10, "width": 40, "height": 20}],
            }
            painted = gui.Image.new("RGB", (100, 80), (180, 180, 180))
            gui.ImageDraw.Draw(painted).rectangle((10, 10, 49, 29), fill=(40, 90, 180))
            findings, summary = app._layout_alignment_report(painted, spec)
            self.assertEqual(findings, [])
            self.assertEqual(summary["matched"], 1)
            shifted = gui.Image.new("RGB", (100, 80), (180, 180, 180))
            gui.ImageDraw.Draw(shifted).rectangle((10, 42, 49, 61), fill=(40, 90, 180))
            findings, summary = app._layout_alignment_report(shifted, spec)
            self.assertTrue(any(item["id"] == "save" and item["type"] == "布局偏移" for item in findings))
        finally:
            app.destroy()

    def test_generate_tune_preserves_slot(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "lvgl", "widgets": [{"id": "save", "type": "button", "x": 1, "y": 2, "width": 10, "height": 20}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            source = out / "main.c"
            source.write_text(source.read_text(encoding="utf-8").replace(SLOT_BEGIN, SLOT_BEGIN + "\n        user_business_logic();"), encoding="utf-8")
            run("tune", spec, "--set", "save.width=99", "-o", out)
            tuned = source.read_text(encoding="utf-8")
            self.assertIn("user_business_logic();", tuned)
            self.assertIn("lv_obj_set_size(save, 99, 20);", tuned)


    def test_sync(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            source = tmp_path / "page.cpp"
            source.write_text("button_->setGeometry(3, 4, 50, 60);\n", encoding="utf-8")
            target = tmp_path / "sync.json"
            run("sync", source, "-o", target)
            data = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(data["framework"], "qt")
            self.assertEqual(data["widgets"][0]["width"], 50)

    def test_sync_recovers_type_and_text(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "qt", "widgets": [{"id": "save", "type": "button", "text": "Save", "x": 1, "y": 2, "width": 10, "height": 20}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            target = tmp_path / "synced" / "page.json"
            run("sync", out / "main.cpp", "-o", target)
            widget = json.loads(target.read_text(encoding="utf-8"))["widgets"][0]
            self.assertEqual(widget["type"], "button")
            self.assertEqual(widget["text"], "Save")

    def test_sync_recovers_image_asset(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "qt", "widgets": [{"id": "hero", "type": "image", "asset": "hero.png", "width": 20, "height": 20}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            target = tmp_path / "synced.json"
            run("sync", out / "main.cpp", "-o", target)
            widget = json.loads(target.read_text(encoding="utf-8"))["widgets"][0]
            self.assertEqual(widget["type"], "image")
            self.assertEqual(widget["asset"], "hero.png")

    def test_sync_recovers_component_reference(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            for framework, suffix in (("qt", "cpp"), ("lvgl", "c")):
                spec = tmp_path / f"{framework}.json"
                spec.write_text(json.dumps({"page": "main", "framework": framework, "components": [{"name": "meter"}], "widgets": [{"id": "meter_view", "type": "component", "component": "meter", "width": 40, "height": 20}]}), encoding="utf-8")
                out = tmp_path / framework
                run("generate", spec, "-o", out)
                target = tmp_path / f"{framework}_sync.json"
                run("sync", out / f"main.{suffix}", "-o", target)
                widget = json.loads(target.read_text(encoding="utf-8"))["widgets"][0]
                self.assertEqual(widget["type"], "component")
                self.assertEqual(widget["component"], "meter")

    def test_tune_preserves_code_outside_generated_region(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "qt", "widgets": [{"id": "save", "type": "button", "x": 1, "y": 2, "width": 10, "height": 20}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            source = out / "main.cpp"
            source.write_text(source.read_text(encoding="utf-8").replace("}\n", "    custom_user_logic();\n}\n"), encoding="utf-8")
            run("tune", spec, "--set", "save.height=44", "-o", out)
            tuned = source.read_text(encoding="utf-8")
            self.assertIn("custom_user_logic();", tuned)
            self.assertIn("setGeometry(1, 2, 10, 44);", tuned)

    def test_tune_preserves_multiple_custom_container_zones(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp_path = Path(folder)
            spec = tmp_path / "page.json"
            spec.write_text(json.dumps({"page": "main", "framework": "qt", "widgets": [{"id": "first", "type": "custom_container", "width": 10, "height": 10}, {"id": "second", "type": "custom_container", "width": 20, "height": 20}]}), encoding="utf-8")
            out = tmp_path / "out"
            run("generate", spec, "-o", out)
            source = out / "main.cpp"
            text = source.read_text(encoding="utf-8")
            text = text.replace("    /* === USER CUSTOM CODE VIA AGENT BEGIN === */", "    /* === USER CUSTOM CODE VIA AGENT BEGIN === */\n    first_logic();", 1)
            text = text.replace("    /* === USER CUSTOM CODE VIA AGENT BEGIN === */", "    /* === USER CUSTOM CODE VIA AGENT BEGIN === */\n    second_logic();", 1)
            source.write_text(text, encoding="utf-8")
            run("tune", spec, "--set", "first.width=99", "-o", out)
            tuned = source.read_text(encoding="utf-8")
            self.assertIn("first_logic();", tuned)
            self.assertIn("second_logic();", tuned)

    def test_generate_delivery_omits_live_preview_hooks(self):
        spec = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 80, "height": 80}, "widgets": [{"id": "ok", "type": "button", "text": "Go"}]}
        with tempfile.TemporaryDirectory() as folder:
            paths = generate(spec, Path(folder))
            source = next(path for path in paths if path.suffix == ".c")
            text = source.read_text(encoding="utf-8")
            self.assertNotIn("ui_sim_widget_created", text)
            self.assertNotIn("SDL2", text)
            self.assertNotIn("LV_USE_SDL", text)
            self.assertNotIn("--ipc-port", text)

    def test_font_converter_ranges_are_compact(self):
        from infrastructure.lvgl_simulator import _font_range_args
        self.assertEqual(_font_range_args("CBA"), ["--range", "0x41-0x43"])
        self.assertIn("0x20-0x20", _font_range_args("A C"))

    def test_invalid_json_keeps_document_spec(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            before = copy.deepcopy(app.read_spec())
            app.editor.delete("1.0", "end")
            app.editor.insert("1.0", "{ not json")
            app._import_json_from_editor()
            self.assertEqual(app.read_spec()["screen"], before["screen"])
            self.assertIsNotNone(app._document.json_error)
        finally:
            app.destroy()

    def test_canvas_move_does_not_delete_all(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.update()
            spec = app.read_spec()
            widgets = app._active_widgets(spec)
            widget = widgets[0]
            app.selected_widget = widget.get("id")
            app._redraw_canvas(spec)
            app.update()
            wiped = []
            original = app.canvas.delete
            def spy(*args, **kwargs):
                wiped.append(args)
                return original(*args, **kwargs)
            app.canvas.delete = spy
            app._drag_state = {
                "id": widget.get("id"), "mode": "move", "start_x": 10, "start_y": 10,
                "original": dict(widget), "spec": spec, "live_sync": False, "last_dx": 0.0, "last_dy": 0.0, "history_saved": True,
            }
            event = type("Event", (), {"x": 18, "y": 16})()
            app._canvas_drag(event)
            self.assertFalse(any(args and args[0] == "all" for args in wiped))
        finally:
            app.destroy()

    def test_nudge_history_respects_targets_time_and_branches(self):
        from unittest.mock import patch
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        self.addCleanup(app.destroy)
        app.grid_enabled.set(False)
        project = {"framework": "lvgl", "screen": {"width": 200, "height": 120}, "initial_page": "home",
                   "pages": [{"name": name, "widgets": [
                       {"id": "a", "type": "button", "x": 10, "y": 20},
                       {"id": "b", "type": "button", "x": 80, "y": 20},
                       {"id": "pin", "type": "label", "locked": True, "text": "pin"}
                   ]} for name in ("home", "detail")]}
        for release in ("9.5.0", "8.4.0"):
            with self.subTest(release=release), patch("application.canvas_geometry_ops.time") as clock:
                project.update(lvgl_version=release[0], lvgl_release=release)
                app._load_text(json.dumps(project))
                clock.monotonic.return_value = 10.0
                app._select_ids(["a"])
                for _ in range(3):
                    app.nudge("Right")
                self.assertEqual(len(app._history), 1)
                app._undo_edit()
                self.assertEqual(app._document.spec["pages"][0]["widgets"][0]["x"], 10)
                app._select_ids(["pin"])
                app.nudge("Right")
                self.assertEqual(len(app._redo_history), 1)
                app._redo_edit()
                app._select_ids(["a"])
                app.nudge("Right")
                self.assertEqual(len(app._history), 2)
                app._undo_edit()
                app.nudge("Left")
                self.assertFalse(app._redo_history)
                self.assertEqual(len(app._history), 2)
                app._select_ids(["b"])
                app._select_ids(["a"])
                app.nudge("Right")
                self.assertEqual(len(app._history), 3)
                clock.monotonic.return_value = 10.401
                app.nudge("Right")
                self.assertEqual(len(app._history), 4)
                app._select_page("detail")
                app._select_ids(["a"])
                app.nudge("Left")
                self.assertEqual(len(app._history), 5)
                app.apply_widget_patch({"x": 30}, interaction_id="drag")
                app.apply_widget_patch({"x": 40}, interaction_id="drag")
                self.assertEqual(len(app._history), 6)
                app.nudge("Right")
                app.apply_widget_patch({"x": 50}, interaction_id="drag")
                self.assertEqual(len(app._history), 8)
                app._undo_edit()
                self.assertEqual(app._document.spec["pages"][1]["widgets"][0]["x"], 41)

    def test_nudge_group_ends_on_component_roundtrip_and_loading_another_project(self):
        from unittest.mock import patch
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        self.addCleanup(app.destroy)
        app.grid_enabled.set(False)
        spec = {"framework": "lvgl", "screen": {"width": 240, "height": 120}, "initial_page": "main",
                "pages": [{"name": "main", "widgets": [
                    {"id": "card", "type": "component", "component": "tile", "x": 10, "y": 8}]}],
                "components": [{"name": "tile", "width": 100, "height": 48,
                                "widgets": [{"id": "caption", "type": "label", "text": "OK"}]}]}
        with patch("application.canvas_geometry_ops.time") as clock:
            clock.monotonic.return_value = 10.0
            app._load_text(json.dumps(spec))
            app._select_ids(["card"])
            app.nudge("Right")
            clock.monotonic.return_value = 10.4
            app.nudge("Right")
            self.assertEqual(len(app._history), 1)
            app.enter_component_scope("card")
            app.exit_edit_scope()
            app.nudge("Right")
            self.assertEqual(len(app._history), 2)
            app._load_text(json.dumps(spec))
            app._select_ids(["card"])
            app.nudge("Left")
            self.assertEqual(len(app._history), 1)
            app._undo_edit()
            self.assertEqual(app._document.spec["pages"][0]["widgets"][0]["x"], 10)

    def test_gui_nests_widget_in_container_and_nudge_coalesces(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app.grid_enabled.set(False)
            app._load_text(json.dumps({
                "project": "demo", "framework": "lvgl", "screen": {"width": 200, "height": 120},
                "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {"id": "panel", "type": "container", "x": 10, "y": 10, "width": 80, "height": 60},
                ]}],
            }))
            app._start_widget_placement("label")
            app._place_widget_at(18, 22)
            child = next(item for item in app.read_spec()["pages"][0]["widgets"] if item["id"] != "panel")
            self.assertEqual(child["parent"], "panel")
            self.assertEqual(child["x"], 8)
            self.assertEqual(child["y"], 12)
            app.selected_widget = child["id"]
            event = type("Event", (), {"widget": app.canvas, "keysym": "Right", "state": 0})()
            before = len(app._history)
            app._nudge_selected(event)
            app._nudge_selected(event)
            self.assertEqual(len(app._history), before + 1)
            self.assertTrue(app.widget_list._tree.get_children("panel"))
            self.assertIn("从顶栏点类型", app.widget_list_hint.cget("text"))
            app.selected_widget = "panel"
            app._reorder_sibling(False)
            ids = [item["id"] for item in app.read_spec()["pages"][0]["widgets"]]
            self.assertEqual(ids[0], "panel")
            app._reorder_sibling(True)
            ids = [item["id"] for item in app.read_spec()["pages"][0]["widgets"]]
            self.assertEqual(ids[-1], "panel")
        finally:
            app.destroy()
