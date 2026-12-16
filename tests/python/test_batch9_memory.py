"""Memory, batch 1: centered labels without local styles, measured RAM estimates, smaller editor caches."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from application.resource_budget import resource_report
from codegen.board_scaffolds import _emit_esp_idf
from codegen.v3.resources import data_bindings_bytes
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]


def _project(**overrides) -> dict:
    spec = {
        "project": "memory", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "ok", "type": "button", "text": "OK", "x": 0, "y": 0, "width": 80, "height": 30},
            {"id": "gauge", "type": "arc", "x": 0, "y": 40, "width": 100, "height": 100, "value": 40},
        ]}, {"name": "next", "widgets": [
            {"id": "title", "type": "label", "text": "Next", "x": 0, "y": 0, "width": 80, "height": 20},
        ]}],
    }
    spec.update(overrides)
    return spec


class CenteredLabelTests(unittest.TestCase):
    def test_button_and_arc_labels_use_the_shared_const_style_on_every_target(self) -> None:
        for api, version in ((2, "9"), (2, "8"), (4, "9")):
            with self.subTest(api=api, lvgl=version), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                out = Path(tmp)
                generate({**_project(lvgl_version=version), "generator_api_version": api}, out)
                page = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                self.assertNotIn("lv_obj_center(", page, "three local style properties per label on the heap")
                self.assertEqual(page.count("(lv_style_t *)&ui_style_center, LV_PART_MAIN);"), 2)
                # No style pool on this page, yet the declaration must be reachable.
                self.assertIn('#include "ui_styles.h"', page)
                self.assertIn("extern const lv_style_t ui_style_center;", (out / "ui_styles.h").read_text(encoding="utf-8"))
                styles = (out / "ui_styles.c").read_text(encoding="utf-8")
                self.assertIn("{ UI_STYLE_PROPERTY(LV_STYLE_ALIGN), { .num = LV_ALIGN_CENTER } },", styles)
                self.assertIn("LV_STYLE_CONST_INIT(ui_style_center,", styles)
                # LVGL 8 counts const properties by array size; LVGL 9 needs the terminator.
                self.assertEqual("LV_STYLE_CONST_PROPS_END" in styles.split("ui_style_center_props")[1], version == "9")


    def test_files_without_pooled_or_centered_labels_do_not_include_the_styles_header(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"] = [{"id": "title", "type": "label", "x": 0, "y": 0, "text": "hi"}]
        for api in (2, 4):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                out = Path(tmp)
                generate({**spec, "generator_api_version": api}, out)
                page = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                # A consumer may build a page alone; no dependency on ui_styles.c unless needed.
                self.assertNotIn('#include "ui_styles.h"', page)
                self.assertNotIn("ui_style_center", page)

class EspIdfScaffoldTests(unittest.TestCase):
    def test_project_hooks_outlive_the_init_function(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = _emit_esp_idf(Path(tmp), "demo", "9", "main", 4, ["ui.c"], ["."])
            text = "\n".join(path.read_text(encoding="utf-8") for path in paths if path.is_file())
        # ui_project_init stores the pointer; a local would dangle once the caller returns.
        self.assertIn("static ui_project_hooks_t hooks;", text)
        self.assertNotIn("\nui_project_hooks_t hooks;", text)


class RamEstimateTests(unittest.TestCase):
    def _report(self, spec: dict, images: Path | None = None) -> dict:
        return resource_report(spec, ProjectAssets(image_dir=images) if images else ProjectAssets())

    def test_widget_heap_follows_the_lvgl_version(self) -> None:
        v9 = self._report(_project())
        v8 = self._report(_project(lvgl_version="8", lvgl_release="8.4.0"))
        page9, page8 = v9["pages"][0]["ram"], v8["pages"][0]["ram"]
        # page root + button with label + arc with label, measured per version
        self.assertEqual(page9, 168 + 410 + 421)
        self.assertEqual(page8, 148 + 320 + 310)

    def test_an_animated_gif_costs_its_decoder_and_a_full_canvas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            frames = [Image.new("RGB", (64, 48), color) for color in ("red", "blue")]
            frames[0].save(folder / "anim.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
            spec = _project()
            spec["pages"][1]["widgets"].append({"id": "movie", "type": "image", "asset": "anim.gif",
                                                "x": 0, "y": 30, "width": 64, "height": 48})
            report = self._report(spec, folder)
        page = {p["name"]: p["ram"] for p in report["pages"]}["next"]
        self.assertEqual(page, 168 + 213 + 157 + 24_404 + 4 * 64 * 48)
        self.assertEqual(report["ram"], page)

    def test_v4_counts_the_resident_context_and_two_pages_during_navigation(self) -> None:
        report = self._report(_project(generator_api_version=4))
        pages = sorted((p["ram"] for p in report["pages"]), reverse=True)
        self.assertEqual(report["transition_ram"], pages[0] + pages[1])
        self.assertGreater(report["static_ram"], 50_000, "default data-binding queues")
        self.assertEqual(report["peak_ram"], report["static_ram"] + report["transition_ram"])
        v2 = self._report(_project())
        self.assertEqual((v2["transition_ram"], v2["static_ram"]), (v2["ram"], 0))

    def test_data_binding_context_tracks_its_capacities(self) -> None:
        default = data_bindings_bytes(0, 256, 32, 32)
        self.assertAlmostEqual(default, 55_604, delta=55_604 * 0.02)  # measured on a 32-bit build
        self.assertLess(data_bindings_bytes(0, 32, 2, 2), 2_000)
        self.assertEqual(data_bindings_bytes(3, 256, 32, 32) - default, 2 * (1_400 + 4))


if __name__ == "__main__":
    unittest.main()
