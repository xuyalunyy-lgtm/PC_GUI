"""Memory, batch 1: centered labels without local styles, measured RAM estimates, smaller editor caches."""
from __future__ import annotations

import json
import os
from dataclasses import replace
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from application.resource_budget import resource_report
from codegen.board_scaffolds import _emit_esp_idf
from codegen.v3.resources import DataBindingLayout, data_bindings_bytes
from infrastructure.font_subset import CodepointSet, font_codepoints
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

    def test_an_animated_gif_costs_its_decoder_and_a_frame_buffer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            frames = [Image.new("RGB", (64, 48), color) for color in ("red", "blue")]
            frames[0].save(folder / "anim.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
            hole = Image.new("RGBA", (64, 48), (255, 0, 0, 255))
            hole.paste((0, 0, 0, 0), (0, 0, 16, 16))
            hole.save(folder / "hole.gif", save_all=True, append_images=[Image.new("RGBA", (64, 48), "blue")],
                      duration=100, loop=0, disposal=2)
            costs = {}
            for name in ("anim.gif", "hole.gif"):
                spec = _project()
                spec["pages"][1]["widgets"].append({"id": "movie", "type": "image", "asset": name,
                                                    "x": 0, "y": 30, "width": 64, "height": 48})
                report = self._report(spec, folder)
                costs[name] = {p["name"]: p["ram"] for p in report["pages"]}["next"]
                self.assertEqual(report["ram"], costs[name])
        # An opaque GIF decodes into RGB565 on LVGL 9.5 (16-bit display); one with transparency into ARGB8888.
        self.assertEqual(costs["anim.gif"], 168 + 213 + 157 + 24_404 + 2 * 64 * 48)
        self.assertEqual(costs["hole.gif"], 168 + 213 + 157 + 24_404 + 4 * 64 * 48)

    def test_v4_peak_is_the_resident_context_plus_one_page(self) -> None:
        report = self._report(_project(generator_api_version=4))
        # No data contract: the data-binding context keeps one slot per queue (see test_batch10_memory).
        self.assertLess(report["static_ram"], 2_000)
        self.assertEqual(report["peak_ram"], report["static_ram"] + report["ram"])
        self.assertNotIn("transition_ram", report, "pages are deleted before the next one is built")
        v2 = self._report(_project())
        self.assertEqual((v2["static_ram"], v2["peak_ram"]), (0, v2["ram"]))

    def test_data_binding_context_tracks_its_capacities(self) -> None:
        # Gallery with 10 numeric points and one read-only text point, measured with gcc -m32 and the
        # LVGL 9.5 headers: 4,500 B (25,680 B when every point and queued event carried text buffers).
        text = DataBindingLayout(points=11, string_capacity=256, point_text=256, event_queue=32, command_queue=1,
                                 command_name=2, command_payload=1, command_result=1, text_points=1, text_event_queue=2)
        self.assertAlmostEqual(data_bindings_bytes(text), 4_500, delta=4_500 * 0.06)
        # Gallery with one numeric point and two commands that may answer with text: 4,872 B measured
        # (14,664 B with 32 queued acknowledgements that copied the command and its payload).
        commands = replace(text, points=1, text_points=0, text_event_queue=1, point_text=1, command_queue=8,
                           command_name=13, command_result=256)
        self.assertAlmostEqual(data_bindings_bytes(commands), 4_872, delta=4_872 * 0.06)
        # 40 read-only text points (event queue 41, 41 text slots): 38,744 B measured.
        many = replace(text, points=40, event_queue=41, text_points=40, text_event_queue=41)
        self.assertAlmostEqual(data_bindings_bytes(many), 38_744, delta=38_744 * 0.03)
        # A numeric point costs its cache entry only; a text point adds its value and device text,
        # and a writable one its previous, queued and failed text.
        self.assertEqual(data_bindings_bytes(replace(text, points=13)) - data_bindings_bytes(text), 2 * (128 + 4))
        self.assertEqual(data_bindings_bytes(replace(text, text_points=2)) - data_bindings_bytes(text), 2 * 256)
        self.assertEqual(data_bindings_bytes(replace(text, write_text_points=1)) - data_bindings_bytes(text), 3 * 256)


class FontCodepointTests(unittest.TestCase):
    def test_codepoints_are_kept_as_ranges(self) -> None:
        codes = CodepointSet([0x41, 0x42, 0x43, 0x4E2D, 0x4E2E, 0x1F525])
        self.assertEqual(len(codes), 6)
        for code in (0x41, 0x43, 0x4E2E, 0x1F525):
            self.assertIn(code, codes)
        for code in (0x40, 0x44, 0x4E2C, 0x1F524, "A", None):
            self.assertNotIn(code, codes)
        self.assertEqual(len(codes._starts), 3)

    def test_the_bundled_cjk_font_is_a_few_thousand_ranges(self) -> None:
        codes = font_codepoints(ROOT / "fonts" / "SourceHanSansSC-Regular.otf")
        self.assertGreater(len(codes), 40_000)
        self.assertLess(len(codes._starts), 5_000)
        self.assertLess(codes._starts.itemsize * len(codes._starts) * 2, 64 * 1024, "was a 3.4 MB frozenset")
        self.assertIn(ord("中"), codes)
        self.assertNotIn(0x1F525, codes)


class EditorCacheTests(unittest.TestCase):
    def test_generator_caches_can_be_emptied(self) -> None:
        import importlib
        from codegen.v3 import lower
        generate_v3 = importlib.import_module("codegen.v3.generate_v3")
        from codegen.v3.page_cache import clear_all_caches

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            generate({**_project(), "generator_api_version": 4}, Path(tmp))
        self.assertTrue(lower._widget_nodes._entries)
        self.assertTrue(generate_v3._page_sources._entries)
        clear_all_caches()
        self.assertFalse(lower._widget_nodes._entries)
        self.assertFalse(generate_v3._page_sources._entries)
        self.assertEqual(lower._lower_style_rules.cache_info().currsize, 0)

    def test_opening_another_project_drops_the_old_generated_code(self) -> None:
        from application.editor_service import EditorService

        service = EditorService()
        try:
            service._code_files_cache = {"revision": service._document.revision, "files": {"a.c": "x" * 1000}}
            with mock.patch("codegen.v3.page_cache.clear_all_caches") as cleared:
                result = service.handle_command({"name": "open_text", "payload": {
                    "text": json.dumps(_project()), "discard": True}})
            self.assertTrue(result["ok"], result)
            self.assertIsNone(service._code_files_cache)
            cleared.assert_called_once()
        finally:
            service.shutdown_lifecycle()


class CodePanelPayloadTests(unittest.TestCase):
    def setUp(self) -> None:
        from application.ui_projection import UiProjectionMixin

        self.view = UiProjectionMixin._code_view
        self.result = {"ok": True, "revision": 7, "files": {"pages/ui_page_main.c": "page", "dependencies/img.c": "x" * 10_000},
                       "code": "page"}

    def test_a_named_file_comes_alone_with_the_list_of_names(self) -> None:
        view = self.view(self.result, {"file": "pages/ui_page_main.c", "request_id": 1})
        self.assertEqual(view["names"], ["pages/ui_page_main.c", "dependencies/img.c"])
        self.assertEqual(view["files"], {"pages/ui_page_main.c": "page"})
        self.assertNotIn("code", view)
        self.assertEqual(view["revision"], 7)

    def test_an_empty_or_unknown_name_lists_files_without_content(self) -> None:
        for name in ("", "missing.c"):
            self.assertEqual(self.view(self.result, {"file": name})["files"], {})

    def test_callers_that_name_no_file_get_everything_as_before(self) -> None:
        self.assertEqual(self.view(self.result, {"request_id": 1}), self.result)
        self.assertEqual(self.view(self.result, None), self.result)
        failed = {"ok": False, "error": "boom"}
        self.assertEqual(self.view(failed, {"file": "a.c"}), failed)


if __name__ == "__main__":
    unittest.main()
