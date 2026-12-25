"""Portable image generation through the CLI, diagnostics and native delivery."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from application.project_changes import plan_change
from codegen.v3.lower import lower_project
from codegen.v3.quality import build_warning_report
from application.editor_core import ProjectDocument
from infrastructure.project_assets import ProjectAssets
from infrastructure.lvgl_assets import Image
import infrastructure.lvgl_simulator as simulator
from infrastructure.lvgl_simulator import create_project, preflight
from application.project_diagnostics import diagnose_project, diagnose_project_incremental
from ui_productivity import CUSTOM_BEGIN, generate


# This LVGL test double records object relationships and the exact source pointer.
# Its const void * setter deliberately has the production signature: a type check
# alone would not detect a descriptor name shadowed by a widget pointer.
_MINIMAL_LVGL = '''\
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

typedef struct lv_obj_t {
    const void *src;
    const char *text;
    struct lv_obj_t *children[4];
    unsigned count;
} lv_obj_t;
typedef int lv_group_t;
typedef int lv_event_t;
typedef struct {
    struct { unsigned magic, cf, flags, w, h, stride; } header;
    size_t data_size;
    const uint8_t *data;
} lv_image_dsc_t;
typedef lv_image_dsc_t lv_img_dsc_t;

#define LV_IMAGE_DECLARE(name) extern const lv_image_dsc_t name
#define LV_IMG_DECLARE LV_IMAGE_DECLARE
#define LV_COLOR_DEPTH 32
#define LV_ATTRIBUTE_MEM_ALIGN
#define LV_IMG_CF_TRUE_COLOR 16
#define LV_IMG_CF_TRUE_COLOR_ALPHA LV_COLOR_FORMAT_ARGB8888
enum { LV_IMAGE_HEADER_MAGIC, LV_COLOR_FORMAT_ARGB8888, LV_IMAGE_ALIGN_CONTAIN,
       LV_EVENT_CLICKED, LV_OBJ_FLAG_SCROLLABLE, LV_SCROLLBAR_MODE_OFF, LV_PART_MAIN };
#define LV_PCT(x) (x)

static inline lv_obj_t *lv_obj_create(lv_obj_t *parent) {
    lv_obj_t *obj = calloc(1, sizeof(*obj));
    parent->children[parent->count++] = obj;
    return obj;
}
static inline lv_obj_t *lv_obj_get_child(lv_obj_t *obj, unsigned index) { return obj->children[index]; }
#define lv_image_create lv_obj_create
#define lv_label_create lv_obj_create
static inline void lv_image_set_src(lv_obj_t *obj, const void *src) { obj->src = src; }
#define lv_img_create lv_image_create
#define lv_img_set_src lv_image_set_src
static inline void lv_label_set_text(lv_obj_t *obj, const char *text) { obj->text = text; }
static inline void lv_label_set_text_static(lv_obj_t *obj, const char *text) { obj->text = text; }
static inline int lv_event_get_code(lv_event_t *event) { return *event; }
static inline void lv_obj_delete(lv_obj_t *obj) { free(obj); }
#define lv_malloc malloc
#define lv_free free
#define lv_obj_remove_style_all(...) ((void)0)
#define lv_obj_set_size(...) ((void)0)
#define lv_obj_set_pos(...) ((void)0)
#define lv_obj_remove_flag(...) ((void)0)
#define lv_obj_clear_flag lv_obj_remove_flag
#define lv_obj_set_scrollbar_mode(...) ((void)0)
#define lv_obj_add_event_cb(...) ((void)0)
#define lv_obj_set_style_pad_all(...) ((void)0)
#define lv_image_set_inner_align(...) ((void)0)
'''

_CONSUMER_PREAMBLE = '''\
#include <assert.h>
#include <string.h>
LV_IMAGE_DECLARE(ui_img_logo);
LV_IMAGE_DECLARE(ui_img_other);
extern const uint8_t ui_img_logo_map[];

static void check_children(lv_obj_t *host, lv_obj_t *logo, lv_obj_t *other) {
    assert(host->children[0] == logo && host->children[1] == other);
    assert(logo->src == &ui_img_logo && other->src == &ui_img_other);
    assert(ui_img_logo.data == ui_img_logo_map);
}

static void check_card(lv_obj_t *card) {
    lv_obj_t *host = card->children[0];
    check_children(host, host->children[0], host->children[1]);
    assert(!strcmp(card->children[1]->text, "page ui_img_logo ui_img_logo_map"));
    assert(!strcmp(card->children[2]->text, "page ui_img_logo ui_img_logo_map"));
}

int main(void) {
    lv_obj_t display = {0};
'''

_CONSUMER_EPILOGUE = '''\
    check_card(card);
    return 0;
}
'''


CLI = Path(__file__).resolve().parents[2] / "ui_productivity.py"


def picture(widget_id: str, asset: str) -> dict:
    return {"id": widget_id, "type": "image", "asset": asset, "width": 12, "height": 8}


def project(version: int = 4) -> dict:
    return {
        "project": "pictures", "framework": "lvgl", "lvgl_version": "9",
        "generator_api_version": version, "screen": {"width": 80, "height": 60}, "initial_page": "home",
        "pages": [{"name": "home", "widgets": [picture("hero", "placeholder.png"),
                    picture("duplicate", "placeholder.png"),
                    {"id": "panel", "type": "component", "component": "card", "width": 20, "height": 20}]}],
        "components": [{"name": "card", "width": 20, "height": 20,
                        "widgets": [picture("indicator", "图标/徽章.png")]}],
    }


@unittest.skipIf(Image is None, "Pillow is required for generating real C image resources")
class ProjectGenerationAssetsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cwd = self.root / "third"
        self.cwd.mkdir()
        self.shared = self.root / "shared"
        self.images = self.root / "original" / "images"
        self.bundled = self.root / "builtin"
        self.builtin = self.png(self.bundled / "placeholder.png", (1, 2, 3, 255))
        self.hero = self.png(self.images / "placeholder.png", (12, 34, 56, 255))
        self.indicator = self.png(self.images / "图标" / "徽章.png", (200, 100, 50, 255))
        self.decoy = self.png(self.cwd / "images" / "placeholder.png", (3, 2, 1, 255))
        self.png(self.cwd / "图标" / "徽章.png", (9, 8, 7, 255))
        self.resources = ProjectAssets(self.images, bundled_dir=self.bundled, legacy_dir=self.shared,
                                       builtin_names=frozenset({"placeholder.png"}))

    @staticmethod
    def png(path: Path, color: tuple[int, int, int, int]) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        with Image.new("RGBA", (2, 1), color) as image:
            image.save(path)
        return path.read_bytes()

    def cli(self, *args: object) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLI), *map(str, args)], cwd=self.cwd,
                              env={**os.environ, "AGENT_GUI_DATA_DIR": str(self.shared), "PYTHONUTF8": "1"},
                              capture_output=True, encoding="utf-8", timeout=30)

    def assert_delivery(self, out: Path) -> None:
        self.assertEqual((out / "dependencies/images/placeholder.png").read_bytes(), self.hero)
        self.assertEqual((out / "dependencies/images/图标/徽章.png").read_bytes(), self.indicator)
        assets = out / "dependencies/lvgl_assets"
        for stem, raw in (("placeholder", self.hero), ("__", self.indicator)):
            data = json.loads((assets / f"ui_img_{stem}.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(data["source_hash"], hashlib.sha256(raw).hexdigest())
        c_text = (assets / "ui_img_placeholder.c").read_text(encoding="utf-8")
        self.assertIn("0x38, 0x22, 0x0C, 0xFF", c_text)

    def test_cli_generation_uses_moved_project_from_third_directory(self) -> None:
        source = self.images.parent / "project.json"
        source.write_text(json.dumps(project(), ensure_ascii=False), encoding="utf-8")
        moved = self.root / "移动后的工程"
        source.parent.rename(moved)
        document = moved / source.name
        out = self.root / "输出"
        generated = self.cli("generate", document, "-o", out, "--strict")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assert_delivery(out)
        warnings = json.loads((out / "ui_warnings.json").read_text(encoding="utf-8"))
        self.assertFalse({"missing_asset", "unused_asset"} & {row["code"] for row in warnings["items"]})
        # Repeat through the R1 ownership receipt; changing the spec's root does not re-parent the images.
        tuned = self.cli("tune", document, "--set", "home.hero.width=16", "-o", out, "--strict")
        self.assertEqual(tuned.returncode, 0, tuned.stderr)
        self.assert_delivery(out)
        self.assertEqual(json.loads(document.read_text(encoding="utf-8"))["pages"][0]["widgets"][0]["width"], 16)
        (moved / "images/图标/徽章.png").unlink()
        rejected = self.cli("generate", document, "-o", out, "--strict")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("component:card.indicator.asset", rejected.stderr)
        self.assert_delivery(out)
        self.assertFalse(source.parent.exists())

    def test_cli_paths_with_parent_segments(self) -> None:
        document = self.images.parent / "project.json"
        document.write_text(json.dumps(project(), ensure_ascii=False), encoding="utf-8")
        spec, out = "../original/project.json", "../delivered/out"
        generated = self.cli("generate", spec, "-o", out, "--strict")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assert_delivery(self.root / "delivered/out")
        self.assertIn(str(Path(out) / "ui_manifest.json"), generated.stdout.splitlines())
        tuned = self.cli("tune", spec, "--set", "home.hero.width=16", "-o", out, "--strict")
        self.assertEqual(tuned.returncode, 0, tuned.stderr)
        self.assertEqual(json.loads(document.read_text(encoding="utf-8"))["pages"][0]["widgets"][0]["width"], 16)
        migrated = self.cli("migrate-assets", spec)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        packed = self.cli("pack", spec, "-o", "../archive/project.lvglproj.zip")
        self.assertEqual(packed.returncode, 0, packed.stderr)
        unpacked = self.cli("unpack", "../archive/project.lvglproj.zip", "-o", "../unpacked")
        self.assertEqual(unpacked.returncode, 0, unpacked.stderr)
        self.assertEqual((self.root / "unpacked/images/图标/徽章.png").read_bytes(), self.indicator)

    def test_cli_reads_project_json_with_utf8_bom(self) -> None:
        document = self.images.parent / "project.json"
        document.write_bytes(b"\xef\xbb\xbf" + json.dumps(project(), ensure_ascii=False).encode("utf-8"))
        out = self.root / "bom-out"
        generated = self.cli("generate", document, "-o", out, "--strict")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assert_delivery(out)
        migrated = self.cli("migrate-assets", document)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        tuned = self.cli("tune", document, "--set", "home.hero.width=16", "-o", out, "--strict")
        self.assertEqual(tuned.returncode, 0, tuned.stderr)
        raw = document.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(json.loads(raw)["pages"][0]["widgets"][0]["width"], 16)

    def test_strict_cli_qt_nested_resource_and_path_verification(self) -> None:
        asset = "icons/home/logo.png"
        image = self.png(self.images / asset, (25, 50, 75, 255))
        self.png(self.cwd / "images" / asset, (75, 50, 25, 255))
        spec = {"page": "home", "framework": "qt", "widgets": [
            picture("hero", asset), {"id": "host", "type": "custom_container"},
            {"id": "caption", "type": "label", "text": "Browse icons/home/logo.png"},
        ]}
        document = self.images.parent / "project.json"
        document.write_text(json.dumps(spec), encoding="utf-8")
        out = self.root / "qt-export"
        generated = self.cli("generate", document, "-o", out, "--strict")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertEqual((out / "dependencies/images" / asset).read_bytes(), image)
        source = out / "home.cpp"
        text = source.read_bytes()
        self.assertIn(b'QPixmap(":/images/icons/home/logo.png")', text)
        keep = CUSTOM_BEGIN.encode() + b'\n    /* Old paths: "/home/developer/logo.png", "C:/private/logo.png". */'
        source.write_bytes(text.replace(CUSTOM_BEGIN.encode(), keep, 1))
        tuned = self.cli("tune", document, "--set", "hero.width=16", "-o", out, "--strict")
        self.assertEqual(tuned.returncode, 0, tuned.stderr)
        published, original = source.read_bytes(), document.read_bytes()
        self.assertIn(keep, published)
        self.assertEqual(json.loads(original)["widgets"][0]["width"], 16)
        for absolute in ("/tmp/logo.png", "/opt/share/logo.png", "C:/private/logo.png", r"D:\private\logo.png"):
            with self.subTest(absolute=absolute):
                rejected = self.cli("tune", document, "--set", f"caption.text={absolute}", "-o", out, "--strict")
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("absolute filesystem path found in generated source", rejected.stderr)
                self.assertEqual(source.read_bytes(), published)
                self.assertEqual(document.read_bytes(), original)

    def test_v1_image_tune_preserves_manually_edited_preamble(self) -> None:
        spec = project(1)
        document = self.images.parent / "project.json"
        document.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        self.png(self.images / "replacement.png", (100, 110, 120, 255))
        out = self.root / "legacy-export"
        first = self.cli("generate", document, "-o", out, "--strict")
        self.assertEqual(first.returncode, 0, first.stderr)
        page = out / "pages/page_home.c"
        modified = page.read_bytes() + b"\n/* Hand-written firmware integration. */\n"
        page.write_bytes(modified)
        original = document.read_bytes()
        tuned = self.cli("tune", document, "--set", "home.hero.asset=replacement.png", "-o", out, "--strict")
        self.assertNotEqual(tuned.returncode, 0)
        self.assertIn("Cannot add generated image declarations", tuned.stderr)
        self.assertIn("pages/page_home.c", tuned.stderr)
        self.assertEqual(page.read_bytes(), modified)
        self.assertEqual(document.read_bytes(), original)
        self.assertFalse((out / "dependencies/images/replacement.png").exists())

    def test_c_consumer_uses_exported_image_descriptor_despite_widget_ids(self) -> None:
        compiler = (simulator.find_embedded_runtime().get("compiler") or shutil.which("cc")
                    or shutil.which("clang") or shutil.which("gcc"))
        if not compiler:
            self.skipTest("a GCC-compatible C compiler is required")
        self.png(self.images / "logo.png", (12, 34, 56, 255))
        self.png(self.images / "other.png", (23, 45, 67, 255))
        (self.cwd / "lvgl.h").write_text(_MINIMAL_LVGL, encoding="utf-8")
        for api, lvgl in ((1, "8"), (1, "9"), (2, "9")):
            with self.subTest(api=api, lvgl=lvgl):
                spec = project(api)
                spec["lvgl_version"] = lvgl
                widgets = [
                    {"id": "ui_img_logo_map", "type": "custom_container", "width": 18, "height": 16},
                    {**picture("ui_img_logo", "logo.png"), "parent": "ui_img_logo_map"},
                    {**picture("ui_img_other", "other.png"), "parent": "ui_img_logo_map"},
                    {"id": "ui_img_logo_widget", "type": "label", "text": "page ui_img_logo ui_img_logo_map"},
                ]
                if api == 2:
                    widgets[1]["external_control"] = {"properties": ["asset"]}
                spec["components"][0]["props"] = {"caption": widgets[-1]["text"]}
                spec["components"][0]["widgets"] = [
                    *widgets, {"id": "property_caption", "type": "label", "text": "{{caption}}"},
                ]
                spec["pages"][0]["widgets"] = widgets if api == 1 else []
                document = self.images.parent / "project.json"
                document.write_text(json.dumps(spec), encoding="utf-8")
                out = self.root / f"linked-v{api}-lv{lvgl}"
                generated = self.cli("generate", document, "-o", out, "--strict")
                self.assertEqual(generated.returncode, 0, generated.stderr)
                sources = [out / "dependencies/lvgl_assets" / f"ui_img_{name}.c" for name in ("logo", "other")]
                if api == 1:
                    sources += [out / "pages/page_home.c", out / "components/comp_card.c"]
                    if lvgl == "9":
                        component = sources[-1]
                        marker = CUSTOM_BEGIN.encode()
                        protected = marker + b"\n    /* Keep ui_img_logo and ui_img_logo_map verbatim. */"
                        component.write_bytes(component.read_bytes().replace(marker, protected, 1))
                        tuned = self.cli("tune", document, "--set", "home.ui_img_logo.width=15", "-o", out, "--strict")
                        self.assertEqual(tuned.returncode, 0, tuned.stderr)
                        self.assertIn(protected, component.read_bytes())
                    synced = self.root / "synced.json"
                    result = self.cli("sync", sources[-2], "-o", synced)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("ui_img_logo", {w["id"] for w in json.loads(synced.read_bytes())["pages"][0]["widgets"]})
                    consumer = '\n'.join((
                        '#include "page_home.h"', '#include "comp_card.h"', _CONSUMER_PREAMBLE,
                        '    page_home_view_t view = {0};',
                        '    assert(page_home_create_view(&display, NULL, &view));',
                        '    check_children(view.ui_img_logo_map, view.ui_img_logo, view.ui_img_other);',
                        '    assert(!strcmp(view.ui_img_logo_widget->text, "page ui_img_logo ui_img_logo_map"));',
                        '    lv_obj_t *card = comp_card_create(&display, 20, 20)->children[0];',  # v1 layout host
                        _CONSUMER_EPILOGUE,
                    ))
                else:
                    sources += [out / "components/ui_component_card.c"]
                    consumer = '\n'.join((
                        '#include "ui_component_card.h"', _CONSUMER_PREAMBLE,
                        '    lv_obj_t *card = ui_component_card_create(&display, 20, 20);',
                        '    check_card(card);',
                        '    assert(ui_component_card_ui_img_logo_set_asset(card, &ui_img_other));',
                        '    assert(card->children[0]->children[0]->src == &ui_img_other);',
                        '    assert(ui_component_card_ui_img_logo_set_asset(card, &ui_img_logo));',
                        _CONSUMER_EPILOGUE,
                    ))
                main = self.cwd / "consumer.c"
                main.write_text(consumer, encoding="utf-8")
                executable = self.cwd / f"consumer-v{api}.exe"
                includes = [self.cwd, out / "pages", out / "components", out / "router"]
                compiled = subprocess.run([compiler, "-std=c99", "-Werror=implicit-function-declaration",
                                           *(f"-I{path}" for path in includes), str(main), *map(str, sources),
                                           "-o", str(executable)], cwd=self.cwd, capture_output=True,
                                          encoding="utf-8", errors="replace", timeout=30)
                self.assertEqual(compiled.returncode, 0, compiled.stderr)
                linked = subprocess.run([str(executable)], cwd=self.cwd, capture_output=True,
                                        encoding="utf-8", errors="replace", timeout=30)
                self.assertEqual(linked.returncode, 0, linked.stderr)

    def test_every_generator_links_its_component_image(self) -> None:
        for version in (1, 2, 3, 4):
            with self.subTest(version=version):
                out = self.root / f"out-{version}"
                paths = generate(project(version), out, resources=self.resources)
                self.assert_delivery(out)
                page = out / ("pages/page_home.c" if version == 1 else "pages/ui_page_home.c")
                self.assertEqual(page.read_text(encoding="utf-8").count("LV_IMAGE_DECLARE(ui_img_placeholder)"), 1)
                component = out / ("components/comp_card.c" if version == 1 else "components/ui_component_card.c")
                content = component.read_text(encoding="utf-8")
                self.assertIn("LV_IMAGE_DECLARE(ui_img___);", content)
                self.assertRegex(content, r"lv_image_set_src\([^,]+, &ui_img___\);")
                self.assertIn("dependencies/lvgl_assets/ui_img___.c", (out / "CMakeLists.txt").read_text(encoding="utf-8"))
                self.assertEqual(len(paths), len(set(paths)))

    def test_device_build_lists_only_firmware_inputs_and_inventories_the_entire_export(self) -> None:
        for api in (2, 3, 4):
            with self.subTest(api=api):
                spec = project(api)
                spec["translations"] = {"en": {"title": "Settings"}}
                out = self.root / f"board UI {api}"
                generate(spec, out, resources=self.resources)
                manifest = json.loads((out / "ui_manifest.json").read_bytes())
                build = manifest["build"]
                self.assertEqual(build["target"], "ui_generated")
                self.assertTrue((out / build["entry_header"]).is_file())
                expected = {"ui_i18n.c", "pages/ui_page_home.c", "components/ui_component_card.c", "router/ui_router.c",
                            "user/ui_user_hooks.c", "dependencies/lvgl_assets/ui_img_placeholder.c",
                            "dependencies/lvgl_assets/ui_img___.c"}
                includes = {".", "pages", "components", "router", "user"}
                expected.add("ui_styles.c")
                if api >= 3:
                    expected.update(("data/ui_data_bindings.c", "user/ui_device_data_port.c", "user/ui_data_port_v2_compat.c"))
                    includes.add("data")
                self.assertCountEqual(build["sources"], expected)
                self.assertCountEqual(build["include_dirs"], includes)
                inventory = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
                self.assertCountEqual(manifest["generated_files"], inventory)
                cmake = (out / "CMakeLists.txt").read_text("utf-8")
                self.assertEqual({line.strip().strip('"') for line in cmake.splitlines() if line.endswith('.c"')}, expected)

    def test_diagnostics_incremental_and_quality_use_explicit_roots(self) -> None:
        spec = project()
        issues = diagnose_project(spec, resources=self.resources, revision=1)
        self.assertFalse([row for row in issues if row.stage == "resource"])
        self.assertEqual(self.resources.resolve("placeholder.png").read_bytes(), self.hero)
        (self.images / "placeholder.png").unlink()
        self.assertEqual(self.resources.resolve("placeholder.png").read_bytes(), self.builtin)
        shared_source = self.shared / "图标/徽章.png"
        shared_source.parent.mkdir(parents=True)
        (self.images / "图标/徽章.png").replace(shared_source)
        candidate = copy.deepcopy(spec)
        candidate["components"][0]["widgets"][0]["width"] = 16
        change = {"kinds": ["property"], "pages": ["component:card"], "widget_ids": ["indicator"]}
        next_issues = diagnose_project_incremental(candidate, previous_spec=spec, previous_issues=issues,
                                                  change_set=change, resources=self.resources, revision=2)
        missing, = [row for row in next_issues if row.code == "image.missing_file"]
        self.assertEqual((missing.page_id, missing.widget_id, missing.property, missing.revision), ("component:card", "indicator", "asset", 2))
        self.assertIn(str(shared_source), missing.message)
        planned = plan_change(ProjectDocument(spec), candidate, resources=self.resources, missing_asset_level="warning")
        self.assertIn(("image.missing_file", "warning"), {(row.code, row.level) for row in planned.issues})
        report = build_warning_report(lower_project(candidate), resources=self.resources)
        warning, = [row for row in report["items"] if row["code"] == "missing_asset"]
        self.assertIn("component:card.indicator.asset", warning["message"])
        self.assertTrue(warning["dsl_path"].endswith("/asset"))

    def test_native_preflight_and_cmake_use_only_actual_project_inputs(self) -> None:
        fake_lvgl = self.root / "lvgl"
        fake_lvgl.mkdir()
        (fake_lvgl / "lvgl.h").write_text("#define LVGL_VERSION_MAJOR 9\n#define LVGL_VERSION_MINOR 5\n#define LVGL_VERSION_PATCH 0\n")
        stale = self.root / "converted-elsewhere"
        stale.mkdir()
        (stale / "ui_img___.c").write_text("not the project's image", encoding="utf-8")
        profile = {"backend": "windows_legacy", "cmake": sys.executable, "lvgl_root": str(fake_lvgl), "assets_dir": str(stale)}
        profile.update(font_node="", font_converter="")  # Asset generation needs no font tools.
        spec = project(4)
        self.assertFalse([item for item in preflight(spec, profile, resources=self.resources) if item.level == "错误"])
        output = self.root / "模拟器"
        for version in (1, 2, 3, 4):
            with self.subTest(version=version):
                native = create_project(project(version), output, profile, resources=self.resources)
                self.assert_delivery(native.generated_dir)
                cmake = (native.root / "CMakeLists.txt").read_text(encoding="utf-8")
                self.assertIn('"generated/dependencies/lvgl_assets/ui_img___.c"', cmake)
                self.assertNotIn(stale.name, cmake)
                main = (native.root / "simulator_main.c").read_text(encoding="utf-8")
                if version >= 3:
                    self.assertIn("ui_project_init(&project", main)
                if version == 1:
                    self.assertIn("ui_router_create(lv_display_get_screen_active(display));", main)
                else:
                    self.assertNotIn("generated/pages/page_home.c", cmake)
        (native.generated_dir / "dependencies/lvgl_assets/ui_img_stale.c").touch()
        font_dir = native.generated_dir / "dependencies/fonts"
        (font_dir / "unused.c").write_text("/* ui_project_font_99 */", encoding="utf-8")
        (native.generated_dir / "user/unrelated.c").write_text("/* ui_project_font_88 */", encoding="utf-8")
        create_project(spec, output, profile, resources=self.resources)
        cmake = (native.root / "CMakeLists.txt").read_text(encoding="utf-8")
        build = json.loads((native.generated_dir / "ui_manifest.json").read_bytes())["build"]
        self.assertCountEqual([line.strip().strip('"') for line in cmake.splitlines() if line.endswith('.c"')],
                              ["generated/" + source for source in build["sources"]])
        font_header = (font_dir / "ui_project_font.h").read_text(encoding="utf-8")
        self.assertNotIn("ui_project_font_99", font_header)
        self.assertNotIn("ui_project_font_88", font_header)
        (self.images / "图标/徽章.png").unlink()
        new_output = self.root / "failed-native"
        with self.assertRaisesRegex(ValueError, r"component:card\.indicator\.asset"):
            create_project(spec, new_output, profile, resources=self.resources)
        self.assertFalse(new_output.exists())

    def test_cross_scope_symbol_collision_is_rejected_before_creating_output(self) -> None:
        for name in ("nested/Placeholder.jpg", "nested/placeholder_map.png"):
            with self.subTest(asset=name):
                spec = project()
                spec["components"][0]["widgets"][0]["asset"] = name
                out = self.root / "collision"
                issues = diagnose_project(spec, resources=self.resources)
                conflict, = [row for row in issues if row.code == "image.output_conflict"]
                self.assertIn("home.hero.asset", conflict.message)
                self.assertIn("component:card.indicator.asset", conflict.message)
                with self.assertRaisesRegex(ValueError, "LVGL 图片符号"):
                    generate(spec, out, resources=self.resources)
                self.assertFalse(out.exists())

    def test_cli_legacy_source_requires_explicit_apply(self) -> None:
        spec = project(2)
        spec["components"][0]["widgets"][0]["asset"] = "legacy/indicator.png"
        source = self.shared / "images/legacy/indicator.png"
        source_bytes = self.png(source, (1, 222, 33, 255))
        destination = self.images / "legacy/indicator.png"
        document = self.images.parent / "project.json"
        document.write_text(json.dumps(spec), encoding="utf-8")
        out = self.root / "delivered"
        blocked = self.cli("generate", document, "-o", out, "--strict")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("component:card.indicator.asset", blocked.stderr)
        self.assertIn(str(source), blocked.stderr)
        dry = self.cli("migrate-assets", document)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn(f"{source} -> images/legacy/indicator.png", dry.stdout)
        self.assertFalse(destination.exists())
        apply = self.cli("migrate-assets", document, "--apply")
        self.assertEqual(apply.returncode, 0, apply.stderr)
        self.assertEqual(destination.read_bytes(), source_bytes)
        self.assertEqual(source.read_bytes(), source_bytes)
        generated = self.cli("generate", document, "-o", out, "--strict")
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertEqual((out / "dependencies/images/legacy/indicator.png").read_bytes(), source_bytes)

    def test_flat_lvgl8_and_qt_preserve_originals(self) -> None:
        widget = picture("hero", "placeholder.png")
        for framework in ("qt", "lvgl"):
            with self.subTest(framework=framework):
                spec = {"page": "home", "framework": framework, "widgets": [widget]}
                out = self.root / framework
                generate(spec, out, resources=self.resources)
                self.assertEqual((out / "dependencies/images/placeholder.png").read_bytes(), self.hero)
                if framework == "lvgl":
                    source = (out / "home.c").read_text(encoding="utf-8")
                    self.assertIn("LV_IMG_DECLARE(ui_img_placeholder);", source)
                    self.assertIn("lv_img_set_src(hero, &ui_img_placeholder);", source)
                    data = (out / "dependencies/lvgl_assets/ui_img_placeholder.c").read_text(encoding="utf-8")
                    self.assertIn("const lv_img_dsc_t ui_img_placeholder", data)
                    self.assertIn("UI_RGBA(12, 34, 56, 255)", data)
                else:
                    self.assertIn('QPixmap(":/images/placeholder.png")', (out / "home.cpp").read_text(encoding="utf-8"))


class ProjectPreviewFontTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def test_cjk_conversion_uses_font_only_discovery(self) -> None:
        profile = simulator.find_font_converter()
        if not profile:
            self.skipTest("installed standalone lv_font_conv tools required")
        spec = {"page": "home", "framework": "lvgl", "lvgl_version": "9", "widgets": [
            {"id": "title", "type": "label", "text": "工程预览中文"},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(simulator, "find_embedded_runtime", side_effect=AssertionError("native tool discovery is unnecessary")):
                fonts = simulator.generate_preview_font_bins(spec, Path(folder))
            self.assertTrue(fonts)
            self.assertTrue(all(item["path"].stat().st_size > 0 for item in fonts))
            metadata = Path(folder) / "dependencies/fonts/ui_project_font.chars.txt"
            self.assertIn("U+5DE5\t工", metadata.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
