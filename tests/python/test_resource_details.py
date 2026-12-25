"""Cross-check model inputs against the device emitters without running a board."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from application import resource_assets
from application.resource_budget import detailed_resource_report, resource_baseline
from infrastructure.font_tools import find_font_converter, generate_project_font
from infrastructure.lvgl_assets import convert_image_to_lvgl
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]


def _spec(version="9", api=2):
    return dict(project="accounting", framework="lvgl", lvgl_version=version,
                generator_api_version=api, initial_page="main", screen=dict(width=320, height=200),
                pages=[dict(name="main", widgets=[dict(id="value", type="textarea", text="初始值")]),
                       dict(name="next", widgets=[dict(id="title", type="label", text="Next")])])


def _image(name, wid="icon"):
    return dict(id=wid, type="image", asset=name, width=16, height=10)


@patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"})
class DetailedResources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        self.assets = ProjectAssets(self.images, bundled_dir=None)

    def report(self, spec, **kwargs):
        return detailed_resource_report(spec, self.assets, **kwargs)

    def test_cli_is_read_only_and_has_no_implicit_device_baseline(self):
        design = self.root / "ui.json"
        payload = json.dumps(_spec(api=3), ensure_ascii=False).encode("utf-8-sig")
        design.write_bytes(payload)
        command = [sys.executable, "-X", "utf8", ROOT / "ui_productivity.py", "resource-report",
                   design, "--color-depth", "32", "--keep-page"]
        result = subprocess.run(command, cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["color_depth"], 32)
        self.assertTrue(report["keep_page"])
        self.assertIsNone(report["delta"])
        self.assertEqual(design.read_bytes(), payload)
        self.assertEqual(set(self.root.iterdir()), {design, self.images})
        out = self.root / "report.json"
        subprocess.run([*command, "-o", out], cwd=self.root, capture_output=True, timeout=30, check=True)
        self.assertEqual(json.loads(out.read_bytes()), report)
        self.assertNotEqual(subprocess.run([*command, "-o", design], cwd=self.root,
                                           capture_output=True, timeout=30).returncode, 0)
        self.assertEqual(design.read_bytes(), payload)

    def test_static_images_follow_real_device_layout_and_cache_invalidates(self):
        path = self.images / "icon.png"
        spec = _spec("8")
        spec["pages"][0]["widgets"] = [_image(path.name)]
        for alpha, pixel16 in ((255, 2), (40, 3)):
            Image.new("RGBA", (19, 11), (255, 20, 10, alpha)).save(path, compress_level=0)
            os.utime(path, (10000, 10000))
            with patch.object(resource_assets, "_payload", wraps=resource_assets._payload) as measure:
                for depth, pixel in ((16, pixel16), (32, 4)):
                    image = self.report(spec, color_depth=depth)["assets"][0]
                    self.assertEqual(image["bytes"], 19 * 11 * pixel)
                self.assertLessEqual(measure.call_count, 1)
        spec["lvgl_version"] = "9"
        for fmt in ("auto", "I4", "RGB565A8", "L8", "A8", "RGB565"):
            spec["image_format"] = fmt
            asset = convert_image_to_lvgl(path, self.root / "out", pixel_format=fmt)
            data = asset.output.read_text(encoding="utf-8")
            size = int(re.search(r"\.data_size = (\d+)", data).group(1))
            for depth in (16, 32):
                self.assertEqual(self.report(spec, color_depth=depth)["assets"][0]["bytes"], size)

    def test_gif_stream_matches_converted_bytes_and_decoders_are_per_instance(self):
        source = self.images / "loop.gif"
        frames = [Image.new("RGB", (32, 18), c) for c in ("red", "blue")]
        frames[0].save(source, save_all=True, append_images=frames[1:], duration=120, loop=0, optimize=False)
        for version in ("8", "9"):
            spec = _spec(version)
            spec["pages"][0]["widgets"] = [_image(source.name, "a"), _image(source.name, "b")]
            image = convert_image_to_lvgl(source, self.root / "out", lvgl_version=version, lvgl8_gif_playback=True)
            payload = image.output.read_text(encoding="utf-8").split("};", 1)[0]
            size = len(re.findall("0x[0-9A-Fa-f]{2}", payload))
            low, high = [self.report(spec, color_depth=d) for d in (16, 32)]
            self.assertEqual([a["bytes"] for a in low["assets"]], [size])
            self.assertEqual(low["flash"], high["flash"])
            self.assertEqual(high["ram"] - low["ram"], 2 * 32 * 18 * (1 if version == "8" else 2))
            self.assertEqual(low["peak_ram"], low["static_ram"] + low["ram"] + low["assets"][0].get("scratch_ram", 0))
            if version == "8":
                still = self.report({**spec, "lvgl8_gif_mode": "first_frame"})
                self.assertEqual(still["pages"][0]["animations"], 0)
                self.assertEqual(still["assets"][0]["bytes"], 32 * 18 * 2)
                self.assertGreater(low["pages"][0]["scratch_ram"], 0)

    def test_shared_component_locations_and_signed_deltas_only_against_confirmed_snapshot(self):
        spec = _spec()
        Image.new("RGB", (16, 10), "green").save(self.images / "badge.png")
        spec["components"] = [dict(name="card", width=60, height=20, widgets=[_image("badge.png")])]
        for page in spec["pages"]:
            page["widgets"].append(dict(id="card1", type="component", component="card", width=60, height=20))
        original = deepcopy(spec)
        before = self.report(spec)
        self.assertEqual(spec, original)
        self.assertIsNone(before["delta"])
        row = next(r for r in before["rankings"]["flash"] if r["kind"] == "image")
        self.assertEqual(row["refs"], [dict(page=p, id="card1", path=["card1", "icon"]) for p in ("main", "next")])
        baseline = json.loads(json.dumps(resource_baseline(before)))
        after = self.report({**spec, "image_format": "RGB565"}, baseline=baseline)
        self.assertEqual(after["delta"]["flash"], -320)
        self.assertIsNone(self.report(spec, color_depth=32, baseline=baseline)["delta"])
        self.assertEqual(self.report(spec, baseline=before)["delta"]["ram"], 0)
        removed = self.report(_spec(), baseline=baseline)
        self.assertTrue(any(r.get("removed") and r["delta"] == -640 for r in removed["rankings"]["flash"]))
        self.assertEqual(resource_baseline(removed), resource_baseline(self.report(_spec())))
        self.assertIsNone(self.report(spec, baseline={**baseline, "rankings": []})["delta"])
        spec["components"][0]["widgets"][0]["asset"] = "lost.png"
        missing = self.report(spec, baseline=baseline)
        self.assertEqual(missing["missing"], ["lost.png"])
        self.assertIsNone(missing["delta"])

    def test_named_font_subsets_agree_with_lv_font_conv(self):
        (self.root / "fonts").mkdir()
        shutil.copyfile(FONT_DIR / "SourceHanSansSC-Regular.otf", self.root / "fonts" / "dial.otf")
        spec = _spec()
        spec["project_fonts"] = [dict(id="dial", bpp=2, characters="0-9U+10FFFF", source="fonts/dial.otf")]
        spec["pages"][1]["widgets"][0].update(style=dict(font_id="dial", font_size=18), text="42")
        row = next(r for r in self.report(spec)["rankings"]["flash"] if r.get("font_id") == "dial")
        self.assertEqual((row["glyphs"], row["bpp"], row["size"]), (10, 2, 18))
        self.assertEqual(row["refs"][0]["id"], "title")
        self.assertEqual(row["origins"]["missing"], 0)
        translated = {**spec, "translations": {"en": {"pages.next.title.text": "12nm"}}}
        limited = next(f for f in self.report(translated)["fonts"] if f["font_id"] == "dial")
        self.assertEqual(limited["origins"]["missing_sample"], "mn")
        self.assertEqual(limited["origins"]["translation"], 1)
        profile = find_font_converter()
        if profile:
            generate_project_font(spec, self.root / "out", profile, resources=self.assets)
            text = (self.root / "out/dependencies/fonts/ui_font_dial_18.c").read_text(encoding="utf-8")
            self.assertEqual(len(re.findall(r"/\* U\+[0-9A-F]+ ", text)), row["glyphs"])

    def test_system_fonts_and_explicit_default_subset_keep_character_provenance(self):
        spec = _spec()
        common = self.report(spec)["fonts"][0]
        self.assertFalse(common["embedded"])
        self.assertEqual(common["bytes"], 0)
        self.assertGreater(common["estimated_bytes"], 0)
        limited = self.report({**spec, "project_font": {"characters": "初始值"}})["fonts"][0]
        self.assertTrue(limited["embedded"])
        self.assertEqual(limited["origins"]["static"], 3)
        self.assertIn("N", limited["origins"]["missing_sample"])
        self.assertEqual(limited["origins"]["extra"], 0)

    def test_page_slots_and_saved_state_follow_router_mode_and_control_capacity(self):
        for api in (2, 3, 4):
            spec = _spec(api=api)
            regular = self.report(spec)
            keep = self.report(spec, keep_page=True)
            with self.subTest(api=api):
                self.assertEqual(regular["static_ram"], sum(regular["resident"].values()))
                self.assertEqual(regular["switch_ram"], regular["static_ram"] + regular["ram"])
                self.assertEqual(keep["slots"], 2 if api > 2 else 1)
                if api == 2:
                    self.assertEqual(regular, keep)
                    self.assertGreater(regular["resident"]["snapshots"], 0)
                else:
                    self.assertEqual(keep["switch_ram"], keep["static_ram"] + sum(p["ram"] for p in keep["pages"]))
                    small = self.report({**spec, "control_text_capacity": 32})
                    self.assertEqual(regular["static_ram"] - small["static_ram"], 224)

    def test_transition_snapshot_follows_target_display_and_only_the_animated_route(self):
        for version, api, depth, pixel in (("8", 2, 16, 3), ("8", 2, 32, 4), ("9", 2, 16, 4), ("9", 4, 32, 4)):
            with self.subTest(version=version, api=api, depth=depth):
                spec = _spec(version, api)
                spec["display_target"] = dict(width=160, height=100)
                spec["pages"].append(dict(name="larger", widgets=[
                    dict(id=f"extra{i}", type="textarea", text="extra") for i in range(4)]))
                event = dict(action="navigate", page="next")
                spec["pages"][0]["widgets"] = [dict(id="go", type="button", text="Go", events=dict(clicked=event))]
                options = dict(keep_page=api >= 3, color_depth=depth)
                original = self.report(spec, **options)
                self.assertEqual(original["transition_ram"], 0)
                event["transition"] = "fade"
                report = self.report(spec, baseline=resource_baseline(original), **options)
                self.assertEqual(report["transition_ram"], 160 * 100 * pixel)
                self.assertEqual(report["delta"]["transition_ram"], 160 * 100 * pixel)
                self.assertEqual(report["switch_pages"], ["main", "next"])
                self.assertEqual(report["peak_page"], "larger")
                heap = (sum if api >= 3 else max)(p["ram"] for p in report["pages"][:2])
                self.assertEqual(report["switch_ram"], report["static_ram"] + heap + report["transition_ram"])
                self.assertEqual(report["peak_ram"], report["switch_ram"])
                row = next(r for r in report["rankings"]["ram"] if r["kind"] == "transition")
                self.assertEqual(row["refs"], [dict(page="main", id="go", path=["go"])])

    def test_generated_context_size_against_clang_32bit_target(self):
        compiler = next((ROOT / "runtime/toolchain").glob("*/bin/i686-w64-mingw32-clang.exe"), None)
        lvgl = ROOT / "runtime/lvgl-9.5.0"
        if not compiler or not (lvgl / "lvgl.h").exists():
            self.skipTest("optional 32-bit clang / LVGL target unavailable")
        spec = _spec(api=4)
        out = self.root / "build"
        generate(spec, out, resources=self.assets)
        includes = ["-I" + str(d) for d in {p.parent for p in out.rglob("*.h")} | {lvgl}]
        for keep in (False, True):
            report = self.report(spec, keep_page=keep)
            code = '#include "ui_router.h"\n'
            for p in report["pages"]:
                code += f'_Static_assert(sizeof(ui_page_{p["name"]}_t) == {p["context_ram"]}, "slot");\n'
            code += f'_Static_assert(sizeof(ui_data_bindings_t) == {report["resident"]["bindings"]}, "bindings");\n'
            code += f'_Static_assert(sizeof(ui_project_t) == {report["static_ram"]}, "project");\n'
            cmd = [str(compiler), "-x", "c", "-fsyntax-only", "-DLV_CONF_SKIP",
                   f"-DUI_ROUTER_KEEP_PAGE_DURING_SWITCH={int(keep)}", *includes, "-"]
            result = subprocess.run(cmd, input=code, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
