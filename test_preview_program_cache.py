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

    def test_page_switch_bumps_preview_program_generation(self) -> None:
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
