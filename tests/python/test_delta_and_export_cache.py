"""Regression tests for fine-grained widgets_patch deltas and content-addressed export caches."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.editor_service import EditorService
from desktop.canvas_http import _merge_transient_message
from domain.project import normalize_project
from infrastructure.lvgl_assets import convert_image_to_lvgl
from infrastructure.lvgl_simulator import find_font_converter, generate_project_font


class DeltaAndExportCacheTests(unittest.TestCase):
    def test_format_ui_message_emits_compact_widgets_patch_for_single_edit(self) -> None:
        svc = EditorService()
        try:
            widgets = [
                {"id": f"w_{i}", "type": "label", "x": i * 10, "y": 0, "width": 60, "height": 20, "text": f"T{i}"}
                for i in range(20)
            ]
            first = {"type": "ui_state", "revision": 1, "widgets": widgets, "selected_ids": ["w_0"]}
            msg1 = svc.format_ui_message(first, force_full=True)
            self.assertEqual(msg1["type"], "ui_state")

            # Mutate 1 widget out of 20
            widgets2 = list(widgets)
            widgets2[3] = {**widgets[3], "text": "Changed"}
            second = {"type": "ui_state", "revision": 2, "widgets": widgets2, "selected_ids": ["w_3"]}
            delta = svc.format_ui_message(second)
            self.assertEqual(delta["type"], "ui_delta")
            self.assertNotIn("widgets", delta["changes"])
            self.assertIn("widgets_patch", delta["changes"])
            patch = delta["changes"]["widgets_patch"]
            self.assertEqual([w["id"] for w in patch["upserted"]], ["w_3"])
            self.assertEqual(patch["removed"], [])
            self.assertNotIn("order", patch)
        finally:
            svc.shutdown_lifecycle()

    def test_edit_that_keeps_the_warnings_does_not_resend_the_issue_list(self) -> None:
        svc = EditorService()
        try:
            example = Path(__file__).resolve().parents[2] / "examples" / "lvgl_extended.json"
            opened = svc.handle_command({"name": "open_file", "payload": {"path": str(example), "discard": True}})
            self.assertTrue(opened["result"]["ok"], opened["result"])
            before = svc.ui_state(include_scene=False, include_code=False, include_analysis=True)
            self.assertTrue(before["issues"])
            self.assertTrue(all("revision" not in row for row in before["issues"]))
            svc.format_ui_message(before, force_full=True)

            widget = svc.read_spec()["pages"][0]["widgets"][0]
            svc._select_ids([widget["id"]])
            self.assertTrue(svc.apply_widget_patch({"x": int(widget.get("x", 0)) + 1})["ok"])
            after = svc.ui_state(include_scene=False, include_code=False, include_analysis=True)
            self.assertGreater(after["revision"], before["revision"])
            self.assertEqual(after["issues"], before["issues"])
            delta = svc.format_ui_message(after)
            self.assertEqual(delta["type"], "ui_delta")
            self.assertEqual(delta["revision"], after["revision"])
            self.assertNotIn("issues", delta["changes"])
        finally:
            svc.shutdown_lifecycle()

    def test_merge_transient_message_composes_consecutive_widgets_patches(self) -> None:
        older = {
            "type": "ui_delta",
            "base_revision": 1,
            "revision": 2,
            "base_projection_sequence": 1,
            "projection_sequence": 2,
            "changes": {"widgets_patch": {"upserted": [{"id": "a", "text": "1"}], "removed": ["old"]}},
        }
        newer = {
            "type": "ui_delta",
            "base_revision": 2,
            "revision": 3,
            "base_projection_sequence": 2,
            "projection_sequence": 3,
            "changes": {"widgets_patch": {"upserted": [{"id": "b", "text": "2"}], "removed": ["a"]}},
        }
        merged = _merge_transient_message(older, newer)
        patch = merged["changes"]["widgets_patch"]
        self.assertEqual([w["id"] for w in patch["upserted"]], ["b"])
        self.assertEqual(sorted(patch["removed"]), ["a", "old"])
        self.assertEqual(merged["base_revision"], 1)

    def test_image_export_cache_hits_across_fresh_staging_dirs(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "icon.png"
            Image.new("RGBA", (16, 12), (40, 120, 220, 255)).save(img)
            cache_dir = root / "cache"
            stage1 = root / "stage1"
            stage2 = root / "stage2"
            with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(cache_dir)}):
                a1 = convert_image_to_lvgl(img, stage1, lvgl_version="9", pixel_format="ARGB8888")
                with mock.patch("infrastructure.lvgl_assets._write_c_array", side_effect=AssertionError("should hit cache")):
                    a2 = convert_image_to_lvgl(img, stage2, lvgl_version="9", pixel_format="ARGB8888")
                self.assertEqual(a1.output.read_bytes(), a2.output.read_bytes())
                self.assertEqual(a1.width, a2.width)

    def test_font_export_cache_skips_subprocess_on_second_staging_dir(self) -> None:
        profile = find_font_converter()
        if not profile.get("font_node") or not profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        spec = normalize_project({
            "project": "font_cache_test",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "lbl", "type": "label", "x": 0, "y": 0, "width": 100, "height": 24, "text": "缓存加速测试"}
            ]}],
        })
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            stage1 = root / "s1"
            stage2 = root / "s2"
            with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(cache_dir)}):
                p1 = generate_project_font(spec, stage1, profile, formats=("lvgl",))
                self.assertIsNotNone(p1)
                with mock.patch("infrastructure.font_tools._run_cancellable", side_effect=AssertionError("should hit font cache")):
                    p2 = generate_project_font(spec, stage2, profile, formats=("lvgl",))
                self.assertIsNotNone(p2)
                self.assertEqual(p1.read_bytes(), p2.read_bytes())


if __name__ == "__main__":
    unittest.main()
