"""Production inputs, hand-copy upgrades, and independent delivery failures."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from application.editor_service import EditorService
from application.firmware_delivery import publish_firmware_delivery
from application.project_export import prepare_export
from codegen.api import generate
from infrastructure import publication
from infrastructure.lvgl_simulator import find_embedded_runtime
from infrastructure.project_assets import ProjectAssets


def _project(api=2, release="9.5.0", board="generic_cmake"):
    return {
        "project": "panel", "project_id": "abcabc1231230000", "framework": "lvgl",
        "generator_api_version": api, "lvgl_release": release, "lvgl_version": release[0],
        "board_target": board, "screen": {"width": 200, "height": 120}, "initial_page": "home",
        "pages": [
            {"name": "home", "widgets": [{"id": "power", "type": "slider", "width": 90, "height": 15}]},
            {"name": "details", "widgets": [{"id": "label", "type": "label", "text": "Details"}]},
        ],
    }


def _contents(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class FirmwareDeliveryTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.package = self.root / "out-delivery"
        self.resources = ProjectAssets(self.root / "images")
        self.enterContext(patch("infrastructure.publication._registry_path", return_value=self.root / "transactions"))
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", self.root / "settings.json"))

    def _export(self, spec, *, expect_success=True):
        def emit(stage):
            return generate(spec, stage, preserve=True, resources=self.resources)
        with prepare_export(self.out, spec, emit=emit) as prepared:
            publication.publish_files(prepared.files, output=self.out)
            result = publish_firmware_delivery(self.out, prepared)
            if expect_success:
                self.assertEqual(result, {"delivery_path": str(self.package)})
            return result

    def _copy(self, destination):
        shutil.copytree(self.package / "firmware", destination, dirs_exist_ok=True)
        shutil.copytree(self.package / "board", destination, dirs_exist_ok=True)
        (destination / "user").mkdir(exist_ok=True)
        for template in (self.package / "user_template").glob("*"):
            if not (destination / "user" / template.name).exists():
                shutil.copy(template, destination / "user")

    def test_four_board_packages_copy_exact_manifest_build_inputs(self):
        (self.root / "images").mkdir()
        Image.new("RGB", (6, 6), "teal").save(self.root / "images" / "badge.png")
        for board in ("generic_cmake", "esp_idf", "platformio", "stm32cubeide", "generic_cmake"):
            with self.subTest(board=board):
                spec = _project(board=board)
                spec["pages"][0]["widgets"].append({"id": "icon", "type": "image", "asset": "badge.png"})
                spec["translations"] = {"en": {"hello": "Hello"}}
                self._export(spec)
                manifest = json.loads((self.out / "ui_manifest.json").read_bytes())
                guide = (self.package / "更新清单.md").read_text("utf-8")
                sources = set(manifest["build"]["sources"])
                self.assertTrue(any(p.startswith("dependencies/lvgl_assets/") for p in sources))
                self.assertTrue(any(p.startswith("dependencies/fonts/") for p in sources))
                self.assertTrue({"ui_styles.c", "ui_i18n.c"} <= sources)
                self.assertIn("LV_USE_SLIDER=1", guide)
                self.assertIn("ui_generated.h", guide)
                self.assertFalse((self.package / "firmware/user").exists())
                firmware = self.root / ("firmware-" + board)
                self._copy(firmware)
                files = _contents(firmware)
                extra = {"stm32cubeide/ui_board_glue.c"} if board == "stm32cubeide" else set()
                self.assertEqual({n for n in files if n.endswith(".c")}, sources | extra)
                self.assertTrue(all(n.endswith((".c", ".h")) or n in {"CMakeLists.txt", "idf_component.yml", "library.json"}
                                    for n in files))
                self.assertTrue(all(not n.startswith(("preview/", "test_support/", "dependencies/images/")) for n in files))
                section = guide.split("### 源文件")[1].split("###")[0]
                for n in sources | extra:
                    self.assertEqual(section.count(f"`{n}`"), 1)
                    if n in sources:
                        self.assertEqual(files[n], (self.out / n).read_bytes())
                if board in ("generic_cmake", "esp_idf"):
                    cmake = files["CMakeLists.txt"].decode()
                    self.assertEqual("idf_component_register(" in cmake, board == "esp_idf")
                    for n in sources:
                        self.assertEqual(cmake.count(f'"{n}"'), 1)
                    if board == "esp_idf":
                        self.assertIn("idf_component.yml", files)
                        self.assertNotIn('"components"', cmake)
                elif board == "platformio":
                    filters = json.loads(files["library.json"])["build"]["srcFilter"]
                    self.assertCountEqual([f for f in filters if f.startswith("+")], [f"+<{n}>" for n in sources])

    def test_legacy_single_page_v2_reuses_its_delivery_but_v1_stays_unchanged(self):
        page = {"page": "panel", "framework": "lvgl", "lvgl_version": "8",
                "screen": {"width": 120, "height": 64},
                "widgets": [{"id": "power", "type": "button", "text": "Power"}]}
        self.assertEqual(self._export(page, expect_success=False), {})
        self.assertFalse(self.package.exists())
        page["generator_api_version"] = 2
        self._export(page)
        self._export(page)
        self.assertIn("panel", (self.package / "更新清单.md").read_text("utf-8"))
        with self.assertRaisesRegex(publication.PublicationConflict, "固件复制包"):
            with prepare_export(self.package, page, emit=lambda stage: generate(page, stage)):
                self.fail("copy package accepted as a full output")

    def test_skipped_export_preserves_resources_and_exposes_stale_page(self):
        (self.root / "images").mkdir()
        Image.new("RGBA", (12, 8), (30, 90, 150, 128)).save(self.root / "images/badge.png")
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                spec = _project(release=release)
                device = self.root / f"board-{release}"
                self._export(spec)
                self._copy(device)
                user = device / "user/ui_user_hooks.c"
                hand = user.read_bytes() + b"\n/* hand-written code */\n"
                user.write_bytes(hand)
                # B adds a font and image and deletes a page. Only A and C are copied.
                spec["pages"].pop()
                spec["pages"][0]["widgets"].extend([
                    {"id": "icon", "type": "image", "asset": "badge.png"},
                    {"id": "title", "type": "label", "text": "保存参数", "style": {"font_size": 20}},
                ])
                self._export(spec)
                spec["pages"][0]["widgets"][0]["width"] = 130
                self._export(spec)
                self._copy(device)
                guide = (self.package / "更新清单.md").read_text("utf-8")
                full, changes = guide.split("## 与上次成功生成交付目录相比")
                self.assertIn("dependencies/lvgl_assets/ui_img_badge.c", full)
                self.assertIn("dependencies/fonts/ui_project_font_20.c", full)
                self.assertNotIn("pages/ui_page_details.c", full)
                self.assertNotIn("pages/ui_page_details.c", changes)
                self.assertTrue((device / "pages/ui_page_details.c").exists())
                self.assertNotIn("pages/ui_page_details.c", (device / "CMakeLists.txt").read_text("utf-8"))
                self.assertEqual(user.read_bytes(), hand)
                sources = json.loads((self.out / "ui_manifest.json").read_bytes())["build"]["sources"]
                for name in sources:
                    self.assertTrue((device / name).is_file(), name)

    def test_upgrade_and_version_switch_preserve_handwritten_hooks(self):
        spec = _project(release="8.4.0")
        self._export(spec)
        first = (self.package / "更新清单.md").read_text("utf-8")
        self.assertNotIn("### 新增", first)
        device = self.root / "firmware"
        self._copy(device)
        user = device / "user/ui_user_hooks.c"
        hand = user.read_bytes() + b"\r\n/* real firmware code */\r\n"
        user.write_bytes(hand)
        full_user = self.out / "user/ui_user_hooks.c"
        full_user.write_bytes(hand)
        spec = _project()
        self._export(spec)
        self.assertFalse((self.package / "firmware/ui_lvgl8.h").exists())
        self.assertNotIn(b"real firmware code", (self.package / "user_template/ui_user_hooks.c").read_bytes())
        self._copy(device)
        self.assertEqual(user.read_bytes(), hand)
        for api in (3, 4):
            spec["generator_api_version"] = api
            spec["pages"] = spec["pages"][:1]
            spec["pages"][0]["widgets"][0]["width"] += 12
            self._export(spec)
            guide = (self.package / "更新清单.md").read_text("utf-8")
            self.assertIn("若跳过中间版本", guide)
            if api == 3:
                self.assertIn("user/ui_device_data_port.c", guide.split("### 新增")[1].split("### 变化")[0])
                self.assertIn("pages/ui_page_details.c", guide.split("### 建议移出构建")[1])
                self.assertIn("pages/ui_page_home.c", guide.split("### 变化")[1].split("### 建议")[0])
            self._copy(device)
            self.assertTrue((device / "pages/ui_page_details.c").exists())
            self.assertFalse((self.package / "firmware/pages/ui_page_details.c").exists())
            for rel in ("user/ui_device_data_port.c", "user/ui_data_port_v2_compat.h", "data/ui_data_bindings.c"):
                self.assertTrue((device / rel).is_file(), rel)
            self.assertEqual(user.read_bytes(), hand)
            self.assertEqual(full_user.read_bytes(), hand)
            self.assertFalse(any(n.startswith(("test_support/", "preview/")) for n in _contents(self.package / "firmware")))

    def test_collisions_wrong_owner_and_external_edits_abort_only_copy_package(self):
        spec = _project()
        target = self.package / "firmware/ui_generated.h"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"handwritten")
        self.assertIn("delivery_error", self._export(spec, expect_success=False))
        self.assertEqual(target.read_bytes(), b"handwritten")
        self.assertTrue((self.out / "ui_manifest.json").exists())
        target.unlink()
        self._export(spec)
        target.write_bytes(b"external edit")
        before = _contents(self.package)
        spec["pages"].pop()
        self.assertIn("delivery_error", self._export(spec, expect_success=False))
        self.assertEqual(_contents(self.package), before)
        self.assertFalse((self.out / "pages/ui_page_details.c").exists())
        self.out.rename(self.root / "first")
        spec["project_id"] = "other123456789ab"
        result = self._export(spec, expect_success=False)
        self.assertIn("其他工程", result["delivery_error"])
        self.assertEqual(_contents(self.package), before)

    def test_copy_package_rollback_and_retry_diff_against_last_success(self):
        spec = _project()
        self._export(spec)
        old = _contents(self.package)
        apply = publication._apply

        def busy(journal, entry, index, registry):
            if self.package in entry.target.parents and index == 2:
                raise PermissionError("busy")
            apply(journal, entry, index, registry)

        spec["pages"].pop()
        with patch.object(publication, "_apply", side_effect=busy):
            self.assertIn("busy", self._export(spec, expect_success=False)["delivery_error"])
        self.assertEqual(_contents(self.package), old)
        self.assertFalse((self.out / "pages/ui_page_details.c").exists())
        self._export(spec)
        report = (self.package / "更新清单.md").read_text("utf-8")
        self.assertIn("pages/ui_page_details.c", report.split("### 建议移出构建")[1])
        self.assertFalse((self.package / "firmware/pages/ui_page_details.c").exists())

    def test_editor_preflight_and_regenerate_use_different_config_sources(self):
        if not find_embedded_runtime("9.5.0"):
            self.skipTest("LVGL 9.5 runtime required")
        editor = EditorService()
        self.addCleanup(editor.shutdown_lifecycle)
        editor._load_text(json.dumps(_project()))
        self.out.mkdir()
        config = self.out / "lv_conf.h"
        config.write_text("#define LV_USE_SLIDER 1\n")
        initial = editor.handle_command({"name": "generate", "payload": {"folder": str(self.out), "compile_check": True}})
        self.assertTrue(initial["ok"], initial)
        self.assertEqual(initial["result"]["delivery_path"], str(self.package))
        self.assertEqual(initial["result"]["compile_scope"]["config"], "lv_conf.h")
        config.write_text("#define LV_USE_SLIDER 0\n")
        before = _contents(self.out), _contents(self.package)
        manual = editor._preflight_export({"compile_check": True})
        self.assertEqual(manual["compile_scope"]["config"], "required_lvgl_config")
        self.assertEqual(manual["compile_check"], "passed")
        failed = editor.handle_command({"name": "regenerate_last", "payload": {}})["result"]
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["compile_scope"]["config"], "lv_conf.h")
        self.assertTrue(any(i["widget_id"] == "power" and i["line"] > 0 and "LV_USE_SLIDER" in i["message"]
                            for i in failed["issues"]))
        self.assertEqual(before, (_contents(self.out), _contents(self.package)))
        config.unlink()
        (self.package / "firmware/ui_generated.h").write_bytes(b"external edit")
        recovered = editor.handle_command({"name": "regenerate_last", "payload": {}})["result"]
        self.assertTrue(recovered["ok"], recovered)
        self.assertIn("delivery_error", recovered)
        self.assertEqual(recovered["compile_scope"]["config"], "required_lvgl_config")
