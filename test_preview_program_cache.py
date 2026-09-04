#!/usr/bin/env python3
"""PreviewProgram cache: selection-only scene rebuilds must not bump generation."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from ui_productivity_gui import UiProductivityApp


ROOT = Path(__file__).resolve().parent


class PreviewProgramCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = UiProductivityApp()
        host = mock.Mock()
        host.available = True
        host.last_error = ""
        host.post_json = mock.Mock()
        host.set_asset_root = mock.Mock()
        host.set_preview_font_root = mock.Mock()
        host.destroy = mock.Mock()
        self.app._canvas_host = host
        self.app._canvas_bridge.mark_ready()

    def test_selection_reuses_preview_program_generation(self) -> None:
        gallery = (ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8")
        self.app._load_text(gallery)
        first = self.app.build_preview_scene()
        self.assertIn("preview_program", first)
        gen = first["preview_program"]["generation"]
        nodes = first.get("nodes") or []
        if nodes:
            self.app.selected_ids = [str(nodes[0].get("id") or "")]
            self.app.selected_widget = self.app.selected_ids[0]
        second = self.app.build_preview_scene()
        self.assertEqual(second["preview_program"]["generation"], gen)
        self.assertIs(second["preview_program"], first["preview_program"])
        # 缓存命中仍需重新挂载字库目录，否则 WASM fetch 会 404。
        self.assertTrue(self.app._canvas_host.set_preview_font_root.called)
        self.assertGreaterEqual(self.app._canvas_host.set_preview_font_root.call_count, 2)

    def test_select_intent_does_not_push_full_canvas_load(self) -> None:
        gallery = (ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8")
        self.app._load_text(gallery)
        self.app._canvas_host.post_json.reset_mock()
        nodes = (self.app.build_preview_scene().get("nodes") or [])
        if not nodes:
            self.skipTest("gallery page has no nodes")
        before = self.app._canvas_host.post_json.call_count
        self.app._on_canvas_intent({"type": "select", "ids": [str(nodes[0].get("id") or "")]})
        types = [call.args[0].get("type") for call in self.app._canvas_host.post_json.call_args_list[before:]]
        self.assertNotIn("load", types)
        self.assertNotIn("patch", types)
        self.assertNotIn("scene", types)
        self.assertIn("options", types)

    def test_push_instant_canvas_skips_duplicate_scene_after_load(self) -> None:
        gallery = (ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8")
        self.app._load_text(gallery)
        self.app._canvas_bridge.revision = 0
        self.app._canvas_host.post_json.reset_mock()
        self.app._push_instant_canvas(force_full=True)
        types = [call.args[0].get("type") for call in self.app._canvas_host.post_json.call_args_list]
        # outbound load 已带 scene；不应再额外 post 一份 type=scene。
        self.assertEqual(types.count("load"), 1)
        self.assertEqual(types.count("scene"), 0)
        gallery = (ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8")
        self.app._load_text(gallery)
        first = self.app.build_preview_scene()
        gen = first["preview_program"]["generation"]
        pages = [page.get("name") for page in (self.app.read_spec().get("pages") or []) if page.get("name")]
        other = next((name for name in pages if name != self.app.current_page), None)
        if other is None:
            self.skipTest("gallery has only one page")
        self.app.current_page = other
        second = self.app.build_preview_scene()
        self.assertNotEqual(second["preview_program"]["generation"], gen)


if __name__ == "__main__":
    unittest.main()
