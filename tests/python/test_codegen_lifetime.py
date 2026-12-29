"""Exercise real LVGL destruction, navigation and independent delivery paths."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codegen.cwriter import CWriter
from codegen.pipeline import DeliveryCollector
from codegen.widget_emit_shared import emit_range_widget
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate


def design(release, api):
    return {
        "framework": "lvgl", "project": "lifetime", "initial_page": "home",
        "screen": {"width": 320, "height": 240}, "control_text_capacity": 64,
        "generator_api_version": api, "lvgl_version": release[0], "lvgl_release": release,
        "pages": [{"name": "home", "widgets": [
            {"id": "keys", "type": "keyboard", "target": "field"},
            {"id": "card", "type": "container", "style": {"border_width": 2},
             "styles": [{"part": "main", "state": "focused", "props": {"bg_color": "#ff5500"}}]},
            {"id": "caption", "type": "label", "parent": "card", "text": "你好123" * 55,
             "binding": {"visible": "shown"}},
            {"id": "field", "type": "textarea"},
            {"id": "second", "type": "textarea"},
        ]}, {"name": "other", "widgets": [{"id": "ok", "type": "button"}]}],
    }


class GenerationSafetyTests(unittest.TestCase):
    def test_emit_rejects_invalid_ranges_before_writing(self):
        for kind, maximum in (("arc", 100000), ("arc", 0), ("bar", 0), ("slider", 0)):
            writer = CWriter()
            with self.assertRaises(ValueError):
                emit_range_widget(writer, kind, "obj", min_value=0, max_value=maximum,
                                  value=0, lvgl_version="8")
            self.assertFalse(writer.text().strip())

    def test_names_cannot_collide_in_the_page_enum(self):
        for api in (2, 3, 4):
            spec = design("9.5.0", api)
            spec["pages"][1]["name"] = "HOME"
            with self.subTest(api=api), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaisesRegex(ValueError, "折叠后冲突"):
                    generate(spec, Path(tmp))
                self.assertFalse((Path(tmp) / "pages").exists())

    def test_cli_migration_inside_an_ancestor_named_user(self):
        for api in (2, 3, 4):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                out = Path(tmp) / "user" / "firmware"
                old = out / "pages/page_home.c"
                old.parent.mkdir(parents=True)
                old.write_text("/* === USER SLOTS BEGIN === */\ncustom();\n/* === USER SLOTS END === */\n")
                generate(design("9.5.0", api), out)
                self.assertIn("custom();", (out / "user/legacy_slots/page_home.c.txt").read_text())
                self.assertFalse(old.exists())

    def test_cleanup_cannot_escape_or_delete_user_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "firmware"
            delivery = DeliveryCollector(out)
            external = out.parent / "outside.c"
            external.touch()
            delivery.write("user/keep.c", "user")
            delivery.write("pages/ui_page_home.c", "keep")
            delivery.write("stale.c", "old")
            (out / "ui_manifest.json").write_text(json.dumps({"generated_files": [
                "../outside.c", "..\\outside.c", str(external), external.as_posix(), "User/keep.c",
                "user/keep.c", "pages/../user/keep.c", "pages/ui_page_HOME.c", "stale.c", None,
            ]}))
            delivery.cleanup_stale(keep_rel={"pages/ui_page_home.c"}, keep_pages={"ui_page_home"},
                                   keep_components=set())
            self.assertTrue(external.exists())
            self.assertTrue((out / "user/keep.c").exists())
            self.assertTrue((out / "pages/ui_page_home.c").exists())
            self.assertFalse((out / "stale.c").exists())


class GeneratedLifetimeTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_focus_navigation_and_long_text(self):
        probe = (Path(__file__).resolve().parents[1] / "fixtures/generated_lifetime.c").as_posix()
        for release, apis in (("8.4.0", (2,)), ("9.5.0", (2, 3, 4))):
            profile = find_embedded_runtime(release)
            if not profile:
                self.skipTest(f"LVGL {release} toolchain not installed")
            compiler = Path(profile["compiler"])
            env = {**os.environ, "PATH": str(compiler.parent) + os.pathsep + os.environ["PATH"],
                   "AGENT_GUI_EXPORT_CACHE_DIR": "0"}
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
                root = Path(tmp)
                conf = root / "lv_conf.h"
                conf.write_text("#define LV_MEM_CUSTOM 1\n" if release.startswith("8") else
                                "#define LV_USE_STDLIB_MALLOC LV_STDLIB_CLIB\n")
                conf_key = "LV_CONF_PATH" if release.startswith("8") else "LV_BUILD_CONF_PATH"
                (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(lifetime C CXX)
add_subdirectory("{Path(profile['lvgl_root']).as_posix()}" sdk)
add_subdirectory(ui)
if(TEST_MAJOR EQUAL 9)
    target_compile_definitions(ui_generated PRIVATE lv_malloc=test_page_malloc)
endif()
add_executable(lifetime "{probe}")
target_compile_definitions(lifetime PRIVATE TEST_API=${{TEST_API}})
target_link_libraries(lifetime PRIVATE ui_generated)
""")
                for api in apis:
                    with self.subTest(release=release, api=api):
                        generate(design(release, api), root / "ui")
                        for command in (
                            [profile["cmake"], "-S", ".", "-B", "build", "-G", "Ninja",
                             f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={compiler}",
                             f"-DCMAKE_CXX_COMPILER={compiler.with_name('clang++.exe')}",
                             "-DCMAKE_C_FLAGS=-fsanitize=address -fno-omit-frame-pointer -g",
                             "-DCMAKE_CXX_FLAGS=-fsanitize=address -fno-omit-frame-pointer -g",
                             "-DCMAKE_EXE_LINKER_FLAGS=-fsanitize=address",
                             f"-D{conf_key}={conf.as_posix()}", "-DCONFIG_LV_BUILD_EXAMPLES=OFF",
                             "-DCONFIG_LV_BUILD_DEMOS=OFF", f"-DTEST_API={api}", f"-DTEST_MAJOR={release[0]}"],
                            [profile["cmake"], "--build", "build", "--target", "lifetime", "--parallel", "6"],
                            [root / "build/lifetime.exe"],
                        ):
                            result = subprocess.run(command, cwd=root, capture_output=True, timeout=300)
                            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace")[-5000:])
