"""Compile the same exported design with each installed device SDK."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from PIL import Image

from domain.lvgl_targets import TARGETS
from infrastructure.lvgl_simulator import find_embedded_runtime
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate


ROOT = Path(__file__).resolve().parents[2]


class DeviceSdkBuildTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_workbench_motion_and_multilingual_device_font(self):
        spec = {"framework": "lvgl", "initial_page": "home", "screen": {"width": 96, "height": 64},
                "translations": {"en": {"title": "Air", "shortcut": "Shortcut", "pages.other.caption.text": "Settings",
                    "pages.other.input.placeholder": "Name", "pages.other.flag.text": "Enabled",
                    "choices": "Low\nHigh", "components.badge.props.caption": "Default",
                    "pages.other.badge2.props.caption": "Override"}, "ja": {"title": "温かい"}},
                 "components": [{"name": "badge", "props": {"caption": "默认", "accent": "#223344", "icon": "left.png"},
                      "prop_bindings": {"accent": {"type": "color", "widget": "name", "property": "text_color"},
                                        "icon": {"type": "asset", "widget": "picture", "property": "asset"}},
                      "widgets": [{"id": "name", "type": "label", "text": "{{caption}}", "external_control": {"properties": ["text"]}},
                                  {"id": "picture", "type": "image", "asset": "left.png", "width": 4, "height": 4}]}],
                "pages": [{"name": "home", "widgets": [{"id": "go", "type": "button", "text_key": "title",
                           "text": "风速", "width": 80, "height": 30, "styles": [
                               {"state": "pressed", "part": "main", "props": {"transform_scale": 232}}],
                           "events": {"clicked": {"action": "navigate", "page": "other", "transition": "move_left", "duration_ms": 200}}}]},
                           {"name": "other", "widgets": [
                            {"id": "caption", "type": "label", "text": "设置", "external_control": {"properties": ["text"]}},
                            {"id": "shortcut", "type": "button", "text_key": "shortcut"},
                            {"id": "input", "type": "textarea", "placeholder": "名称"},
                            {"id": "flag", "type": "checkbox", "text": "开启"},
                            {"id": "modes", "type": "dropdown", "text_key": "choices", "text": "低\n高"},
                            {"id": "wheel", "type": "roller", "text_key": "choices", "text": "低\n高"},
                            {"id": "tabs", "type": "tabview", "text_key": "choices", "text": "低\n高"},
                            {"id": "badge1", "type": "component", "component": "badge"},
                             {"id": "badge2", "type": "component", "component": "badge",
                              "props": {"caption": "指定", "accent": "#aa5500", "icon": "right.png"}},
                            {"id": "level", "type": "slider", "width": 70, "height": 12,
                           "animation": {"entry": "slide_left", "duration_ms": 100, "value_ms": 120}},
                           {"id": "update", "type": "button", "events": {
                               "clicked": {"action": "set", "target": "level", "property": "value", "value": 80}}},
                           {"id": "again", "type": "button", "events": {
                               "clicked": {"action": "navigate", "page": "home", "transition": "fade"}}}]}]}
        for target in TARGETS.values():
            with self.subTest(release=target.release), tempfile.TemporaryDirectory() as tmp:
                profile = find_embedded_runtime(target.release)
                if not profile:
                    self.skipTest(f"LVGL {target.release} SDK/toolchain not installed")
                root = Path(tmp)
                design = {**spec, "lvgl_version": target.major, "lvgl_release": target.release,
                          "generator_api_version": target.max_generator_api}
                if target.max_generator_api >= 4:
                    points = [{"id": mode, "type": "string", "access": "read", "update": mode}
                              for mode in ("push", "poll")]
                    design["data_contract"] = {"version": 1, "points": points}
                    other = spec["pages"][1]
                    fields = [{"id": mode, "type": "label", "text": mode, "binding": {"text": mode}}
                              for mode in ("push", "poll")]
                    design["pages"] = [spec["pages"][0], {**other, "widgets": [*other["widgets"], *fields]}]
                for icon, color in (("left", "red"), ("right", "blue")):
                    Image.new("RGB", (4, 4), color).save(root / f"{icon}.png")
                generate(design, root / "ui", resources=ProjectAssets(root))
                self.assertEqual(json.loads((root / "ui/ui_strings.json").read_bytes()), spec["translations"])
                conf = root / "lv_conf.h"
                conf.write_text("#define LV_USE_SNAPSHOT 1\n#define LV_MEM_SIZE (1024 * 1024)\n")
                (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(motion C CXX)
add_subdirectory("{Path(profile['lvgl_root']).as_posix()}" sdk)
add_subdirectory(ui)
add_executable(motion "{(ROOT / 'tests/fixtures/workbench_motion.c').as_posix()}")
target_link_libraries(motion PRIVATE ui_generated)
""")
                conf_key = "LV_CONF_PATH" if target.major == "8" else "LV_BUILD_CONF_PATH"
                for command in ([profile["cmake"], "-S", ".", "-B", "build", "-G", "Ninja",
                                 f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                                 f"-DCMAKE_CXX_COMPILER={Path(profile['compiler']).with_name('clang++.exe')}",
                                 f"-D{conf_key}={conf.as_posix()}", "-DCONFIG_LV_BUILD_EXAMPLES=OFF", "-DCONFIG_LV_BUILD_DEMOS=OFF"],
                                [profile["cmake"], "--build", "build", "--target", "motion", "--parallel", "8"],
                                [root / "build/motion.exe"]):
                    result = subprocess.run(command, cwd=root, capture_output=True, timeout=240)
                    self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace")[-5000:])

    def test_v8_gif_advances_frames_or_runs_without_decoder_in_static_mode(self):
        profile = find_embedded_runtime("8.4.0")
        if not profile:
            self.skipTest("LVGL 8.4.0 SDK/toolchain not installed")
        spec = {"framework": "lvgl", "lvgl_release": "8.4.0", "screen": {"width": 96, "height": 72},
                "initial_page": "home", "pages": [{"name": "home", "widgets": [
                    {"id": "anim", "type": "image", "asset": "demo.gif", "width": 32, "height": 24,
                     "external_control": {"properties": ["asset"]}},
                    {"id": "still", "type": "image", "asset": "placeholder.png", "width": 8, "height": 8}]},
                    {"name": "other", "widgets": [{"id": name, "type": "image", "asset": "placeholder.png",
                                                   "binding": {"asset": "linked"}} for name in ("left", "right")]},
                    {"name": "large", "widgets": [{"id": "big", "type": "image", "asset": "large.gif"}]},
                    {"name": "saved", "widgets": [{"id": "icon", "type": "image", "width": 32, "height": 24, "asset": "first.gif",
                                                   "external_control": {"properties": ["asset"]}}]},
                    {"name": "alternate", "widgets": [{"id": "icon", "type": "image", "asset": "second.gif"}]}],
                "components": [{"name": "badge", "widgets": [{"id": "icon", "type": "image", "asset": "large.gif",
                                 "external_control": {"properties": ["asset"]}}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with Image.new("RGB", (128, 128), "red") as image:
                image.save(root / "large.gif")
            for name, size, color in (("first", 80, "red"), ("second", 76, "blue")):
                with Image.new("RGB", (size, size), color) as image:
                    image.save(root / f"{name}.gif", duration=100)
            resources = ProjectAssets(root, bundled_dir=ROOT / "images")
            sdk = Path(profile["lvgl_root"]).as_posix()
            fixture = (ROOT / "tests/fixtures/gif8_playback.c").as_posix()
            (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(playback C CXX)
add_subdirectory("{sdk}" sdk)
add_subdirectory(ui)
target_compile_options(ui_generated PRIVATE -Werror=unused-variable)
add_executable(playback "{fixture}")
target_link_libraries(playback PRIVATE ui_generated)
""", encoding="utf-8")
            build = root / "build"
            conf = root / "lv_conf.h"
            for mode, initial in (("animate", "home"), ("animate", "saved"), ("first_frame", "home")):
                with self.subTest(mode=mode, initial=initial):
                    generate({**spec, "lvgl8_gif_mode": mode, "initial_page": initial}, root / "ui", resources=resources)
                    manifest = json.loads((root / "ui/ui_manifest.json").read_bytes())
                    self.assertEqual("LV_USE_GIF" in manifest["required_lvgl_config"], mode == "animate")
                    conf.write_text(f"#define LV_USE_GIF {int(mode == 'animate')}\n#define LV_MEM_SIZE (48 * 1024)\n"
                                    "#define LV_COLOR_DEPTH 16\n#define LV_USE_LOG 1\n"
                                    "#define LV_USE_FS_STDIO 1\n#define LV_FS_STDIO_LETTER 'S'\n")
                    for command in ([profile["cmake"], "-S", root, "-B", build, "-G", "Ninja",
                                     f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                                     f"-DCMAKE_CXX_COMPILER={Path(profile['compiler']).with_name('clang++.exe')}",
                                     f"-DLV_CONF_PATH={conf.as_posix()}"],
                                    [profile["cmake"], "--build", build, "--target", "playback", "--parallel", "8"],
                                    [build / "playback.exe", initial]):
                        result = subprocess.run(command, cwd=root, capture_output=True, timeout=240)
                        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace")[-5000:])

    def test_gallery_navigation_preserves_input_and_uses_delivered_font(self):
        profile = find_embedded_runtime("9.5.0")
        if not profile:
            self.skipTest("LVGL 9.5.0 SDK/toolchain not installed")
        spec = json.loads((ROOT / "examples/lvgl_control_gallery.json").read_text("utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "lv_conf.h").write_text("#define LV_USE_GIF 1\n#define LV_MEM_SIZE (1024 * 1024)\n"
                                            "#define LV_FONT_SOURCE_HAN_SANS_SC_14_CJK 1\n"
                                            "#define LV_FONT_DEFAULT &lv_font_source_han_sans_sc_14_cjk\n")
            (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(gallery_navigation C CXX)
add_subdirectory("{Path(profile['lvgl_root']).as_posix()}" sdk)
add_subdirectory(ui)
set_property(SOURCE ui/router/ui_router.c TARGET_DIRECTORY ui_generated
    APPEND PROPERTY COMPILE_DEFINITIONS lv_malloc=test_router_malloc)
add_executable(navigation "{(ROOT / 'tests/fixtures/gallery_navigation.c').as_posix()}")
target_link_libraries(navigation PRIVATE ui_generated)
""", encoding="utf-8")
            build = root / "build"
            configure = [profile["cmake"], "-S", root, "-B", build, "-G", "Ninja",
                 f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                 f"-DCMAKE_CXX_COMPILER={Path(profile['compiler']).with_name('clang++.exe')}",
                 f"-DLV_BUILD_CONF_PATH={(root / 'lv_conf.h').as_posix()}",
                 "-DCONFIG_LV_BUILD_EXAMPLES=OFF", "-DCONFIG_LV_BUILD_DEMOS=OFF"]
            for small in (False, True):
                target = {"width": 320, "height": 240} if small else spec["screen"]
                export = {**spec, "lvgl_release": "9.5.0", "display_target": target}
                generate(export, root / "ui", resources=ProjectAssets(ROOT / "images"))
                manifest = json.loads((root / "ui/ui_manifest.json").read_bytes())
                self.assertEqual(manifest["design_screen"], {"width": 480, "height": 320})
                self.assertEqual(manifest["target_screen"], target)
                self.assertEqual(manifest["screen"], target)
                self.assertIn("LV_USE_GIF", manifest["required_lvgl_config"])
                for command in (configure, [profile["cmake"], "--build", build, "--target", "navigation", "--parallel", "8"],
                                [build / "navigation.exe", "small" if small else "original"]):
                    result = subprocess.run(command, capture_output=True, timeout=240)
                    self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace")[-5000:])
            conf = root / "lv_conf.h"
            conf.write_text(conf.read_text().replace("LV_USE_GIF 1", "LV_USE_GIF 0"))
            result = subprocess.run([profile["cmake"], "--build", build, "--target", "ui/CMakeFiles/ui_generated.dir/router/ui_router.c.obj"],
                                    capture_output=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"UI requires LV_USE_GIF=1 in lv_conf.h", result.stdout + result.stderr)

    def test_gallery_compiles_with_selected_sdk_headers(self):
        source = json.loads((ROOT / "examples/lvgl_control_gallery.json").read_text("utf-8"))
        # The gallery also demonstrates V9's scale widget; use the common subset.
        for page in source["pages"]:
            page["widgets"] = [w for w in page["widgets"] if w["type"] != "scale"]
        # Exercise the component emitter and external setter lookup through a
        # tab's first page as well as multi-cell and sampled page widgets.
        source["components"].append({"name": "readout", "width": 240, "height": 160, "widgets": [
            {"id": "tabs", "type": "tabview", "text": "A\nB", "value": 1, "width": 240, "height": 160},
            {"id": "trend", "type": "chart", "parent": "tabs", "samples": [24, -5, 87], "width": 120, "height": 80},
            {"id": "cells", "type": "table", "parent": "tabs", "text": "a|b\n1|2", "width": 90, "height": 80,
             "external_control": {"properties": ["visible"]}},
        ]})
        source["pages"][0]["widgets"].append({"id": "readout_instance", "type": "component", "component": "readout"})
        for target in TARGETS.values():
            with self.subTest(release=target.release), tempfile.TemporaryDirectory() as tmp:
                profile = find_embedded_runtime(target.release)
                if not profile:
                    self.skipTest(f"LVGL {target.release} SDK/toolchain not installed")
                out = Path(tmp)
                spec = {**source, "lvgl_release": target.release, "lvgl_version": target.major,
                        "display_target": {"width": 800, "height": 480}}
                generate(spec, out, resources=ProjectAssets(ROOT / "images"))
                manifest = json.loads((out / "ui_manifest.json").read_text("utf-8"))
                self.assertEqual(manifest["lvgl_release"], target.release)
                macros = manifest["required_lvgl_config"]
                self.assertIn("LV_USE_IMG" if target.major == "8" else "LV_USE_IMAGE", macros)
                self.assertIn("LV_USE_GIF", macros)
                build = manifest["build"]
                includes = [Path(profile["lvgl_root"]), *(out / name for name in build["include_dirs"])]
                config = (["-DLV_CONF_INCLUDE_SIMPLE", f"-I{ROOT / 'preview_wasm'}"]
                          if target.major == "9" else ["-DLV_CONF_SKIP", "-DLV_USE_GIF=1"])
                result = subprocess.run(
                    [profile["compiler"], "-std=c11", "-Werror", "-fsyntax-only", *config,
                     *(f"-I{p}" for p in includes), *(out / name for name in build["sources"])],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
