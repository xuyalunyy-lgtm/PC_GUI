"""The WASM preview's font cache is bounded and stays out of the device export cache."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import infrastructure.font_tools as font_tools
from infrastructure.font_tools import find_font_converter, generate_preview_font_bins, prune_preview_font_cache


def _spec(text: str) -> dict:
    return {
        "project": "preview_font_cache", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 240, "height": 120}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "lbl", "type": "label", "x": 0, "y": 0, "width": 200, "height": 24, "text": text},
        ]}],
    }


class PreviewFontCachePruneTests(unittest.TestCase):
    def test_prune_keeps_the_entry_in_use_and_the_most_recent_others(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "font-subsets"
            now = time.time()
            for index in range(8):
                entry = root / f"key{index}"
                (entry / "dependencies" / "fonts").mkdir(parents=True)
                os.utime(entry, (now - 1000 + index, now - 1000 + index))
            in_use = root / "key0"  # the oldest entry, but the one the preview shows
            prune_preview_font_cache(in_use, limit=3)
            self.assertEqual(sorted(path.name for path in root.iterdir()), ["key0", "key6", "key7"])
            self.assertGreaterEqual(in_use.stat().st_mtime, now - 5, "reuse marks the entry as recent")


class PreviewFontCacheConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = find_font_converter()
        if not self.profile.get("font_node") or not self.profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_preview_bins_do_not_fill_the_export_cache(self) -> None:
        cache = self.root / "export_cache"
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(cache)}):
            fonts = generate_preview_font_bins(_spec("预览字库"), self.root / "preview", self.profile)
        self.assertTrue(fonts)
        entries = list((cache / "fonts").iterdir()) if (cache / "fonts").is_dir() else []
        self.assertEqual(entries, [], "preview glyph sets must not evict cached device fonts")

    def test_editor_preview_keeps_a_bounded_number_of_glyph_sets(self) -> None:
        from application.editor_service import EditorService

        service = EditorService()
        self.addCleanup(service.shutdown_lifecycle)
        host = mock.Mock()
        service._canvas_host = host
        subsets = self.root / "preview_cache"
        with mock.patch("application.preview_compiler.PREVIEW_CACHE_DIR", subsets), \
                mock.patch.object(font_tools, "_PREVIEW_FONT_CACHE_ENTRIES", 2):
            for text in ("第一", "第二", "第三", "第四"):
                result = service.handle_command({"name": "open_text", "payload": {
                    "text": json.dumps(_spec(text), ensure_ascii=False), "discard": True}})
                self.assertTrue(result["ok"], result)
                scene = service.build_preview_scene()
                self.assertTrue(scene.get("preview_fonts"), scene.get("preview_font_error"))
        entries = sorted((subsets / "font-subsets").iterdir())
        self.assertEqual(len(entries), 2)
        mounted = host.set_preview_font_root.call_args.args[0]
        self.assertIn(mounted.parents[1], entries, "the glyph set on screen is kept")


if __name__ == "__main__":
    unittest.main()
