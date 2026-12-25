"""Phase 3 tests: direct JSON Pointer COW edits, incremental hot scenes, and explicit EditorWorkspaceState."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from application.document_lifecycle import RecoveryStore
from application.editor_state import EditorWorkspaceState
from scripts.benchmarks.bench_editor_scale import build_multi_page_spec


def _sample_spec() -> dict:
    return {
        "project": "phase3_demo",
        "framework": "lvgl",
        "lvgl_version": "9",
        "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{
            "name": "main",
            "widgets": [
                {"id": "panel", "type": "container", "x": 10, "y": 10, "width": 180, "height": 120},
                {"id": "a", "type": "button", "text": "Alpha", "parent": "panel", "x": 12, "y": 14, "width": 60, "height": 28, "style": {"bg_color": "#224466", "radius": 4}},
                {"id": "b", "type": "label", "text": "Beta", "x": 200, "y": 20, "width": 80, "height": 24},
                {"id": "c", "type": "label", "text": "Gamma", "x": 200, "y": 70, "width": 90, "height": 24},
            ],
        }],
    }


class Phase3DirectPatchAndStateTests(unittest.TestCase):
    def _make_service(self, tmp: str) -> editor_service.EditorService:
        root = Path(tmp)
        settings_path = root / "settings.json"
        recovery_root = root / "recovery"
        with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path),              mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)),              mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]):
            svc = editor_service.EditorService()
        svc._load_text(json.dumps(_sample_spec(), ensure_ascii=False, indent=2) + "\n", mark_saved=True)
        return svc

    def test_high_frequency_edits_use_direct_cow_without_read_spec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._make_service(tmp)
            try:
                svc.grid_enabled.set(False)
                svc.handle_command({"name": "select", "payload": {"ids": ["b"]}})
                untouched_panel = svc._document.spec["pages"][0]["widgets"][0]
                untouched_a = svc._document.spec["pages"][0]["widgets"][1]

                with mock.patch.object(svc, "read_spec", side_effect=AssertionError("hot edit must not call read_spec()")):
                    # 1. Property + style edit
                    r1 = svc.handle_command({
                        "name": "apply_properties",
                        "payload": {"patch": {"text": "Beta-2", "style": {"bg_color": "#112233", "radius": 6}}},
                    })
                    self.assertTrue(r1["ok"] and r1["result"]["ok"])
                    w_b = svc._document.spec["pages"][0]["widgets"][2]
                    self.assertEqual(w_b["text"], "Beta-2")
                    self.assertEqual(w_b["style"]["bg_color"], "#112233")
                    self.assertEqual(w_b["style"]["radius"], 6)
                    # Untouched widgets preserve exact dict identity (COW structural sharing).
                    self.assertIs(svc._document.spec["pages"][0]["widgets"][0], untouched_panel)
                    self.assertIs(svc._document.spec["pages"][0]["widgets"][1], untouched_a)

                    # 2. Single canvas move (same parent)
                    svc._apply_canvas_geometry_intent({"type": "move", "id": "b", "x": 215, "y": 35})
                    w_b = svc._document.spec["pages"][0]["widgets"][2]
                    self.assertEqual((w_b["x"], w_b["y"]), (215, 35))

                    # 3. Canvas resize
                    svc._apply_canvas_geometry_intent({"type": "resize", "id": "b", "x": 215, "y": 35, "width": 95, "height": 30})
                    w_b = svc._document.spec["pages"][0]["widgets"][2]
                    self.assertEqual((w_b["width"], w_b["height"]), (95, 30))

                    # 4. Multi-widget move_many
                    svc._apply_canvas_move_many({"items": [{"id": "b", "x": 220, "y": 40}, {"id": "c", "x": 225, "y": 80}]})
                    self.assertEqual((svc._document.spec["pages"][0]["widgets"][2]["x"], svc._document.spec["pages"][0]["widgets"][3]["x"]), (220, 225))

                    # 5. Keyboard nudge
                    svc.handle_command({"name": "select", "payload": {"ids": ["b", "c"]}})
                    svc.nudge("Right")
                    self.assertEqual((svc._document.spec["pages"][0]["widgets"][2]["x"], svc._document.spec["pages"][0]["widgets"][3]["x"]), (221, 226))

                    # 6. Align & explicit geometry edits (_arrange_selection)
                    svc._arrange_selection({
                        "mode": "left",
                        "target_ids": ["b", "c"],
                        "target_page": "main",
                        "target_scope": "",
                    })
                    self.assertEqual(svc._document.spec["pages"][0]["widgets"][3]["x"], 221)
                    svc._arrange_selection({
                        "field": "width",
                        "edits": {"b": 88, "c": 88},
                        "target_ids": ["b", "c"],
                        "target_page": "main",
                        "target_scope": "",
                    })
                    self.assertEqual((svc._document.spec["pages"][0]["widgets"][2]["width"], svc._document.spec["pages"][0]["widgets"][3]["width"]), (88, 88))

                    # 7. Screen resize
                    svc.handle_command({"name": "set_screen", "payload": {"width": 480, "height": 320}})
                    self.assertEqual(svc._document.spec["screen"], {"width": 480, "height": 320})
                    self.assertEqual((svc._state.screen_width, svc._state.screen_height), (480, 320))

                # Undo unwinds cleanly.
                svc._undo_edit()
                self.assertEqual(svc._document.spec["screen"], {"width": 320, "height": 240})
                self.assertEqual((svc._state.screen_width, svc._state.screen_height), (320, 240))
            finally:
                svc.shutdown_lifecycle()

    def test_incremental_hot_scene_matches_full_build_scene_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._make_service(tmp)
            try:
                svc.grid_enabled.set(False)
                svc.handle_command({"name": "select", "payload": {"ids": ["a"]}})
                svc.render_preview()
                self.assertIsNotNone(svc._last_bridge_scene)
                # A component and the active page can both have a local object "a".
                self.assertIsNone(svc._try_incremental_hot_scene(
                    svc._last_bridge_scene, svc._document.spec,
                    {"widget_ids": ["a"], "pages": ["component:other"]}, svc._document.revision + 1,
                ))

                # Hot edit on a child inside a container (leaf widget)
                res = svc.handle_command({
                    "name": "apply_properties",
                    "payload": {"patch": {"text": "Updated", "x": 18, "y": 20, "style": {"bg_color": "#336699", "radius": 8}}},
                })
                self.assertTrue(res["ok"] and res["result"]["ok"])

                incremental = svc._last_bridge_scene
                full = svc.build_preview_scene(svc._document.spec, include_program=False)
                full["document_revision"] = svc._document.revision
                self.assertEqual(incremental, full)
            finally:
                svc.shutdown_lifecycle()

    def test_explicit_workspace_state_and_lazy_editor_view(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._make_service(tmp)
            try:
                self.assertIsInstance(svc._state, EditorWorkspaceState)
                self.assertEqual((svc._state.screen_width, svc._state.screen_height), (320, 240))
                self.assertFalse(svc._dirty)

                # Hot edit must NOT call canonical_dsl_text eagerly.
                svc.handle_command({"name": "select", "payload": {"ids": ["b"]}})
                with mock.patch("application.editor_state.canonical_dsl_text", side_effect=AssertionError("eager json.dumps")):
                    res = svc.handle_command({"name": "apply_properties", "payload": {"patch": {"text": "LazyCheck"}}})
                    self.assertTrue(res["ok"])
                self.assertTrue(svc._dirty)
                self.assertIn("b", svc._state.status_text)
                self.assertEqual(svc.status.cget("text"), svc._state.status_text)

                # Reading editor lazily reflects the updated document.
                self.assertIn("LazyCheck", svc.editor.get("1.0", "end"))

                # Undo back to saved baseline clears dirty flag in O(1).
                svc._undo_edit()
                self.assertFalse(svc._dirty)

                # Run mode toggles screen_editable explicitly and exposes disabled via compat view.
                svc.mode_var.set("运行模式")
                self.assertFalse(svc._state.screen_editable)
                self.assertEqual(svc.screen_width.cget("state"), "disabled")
                svc.mode_var.set("设计模式")
                self.assertTrue(svc._state.screen_editable)
                self.assertEqual(svc.screen_width.cget("state"), "normal")
            finally:
                svc.shutdown_lifecycle()

    def test_2000_widget_hot_edit_and_move_performance_budget(self) -> None:
        spec = build_multi_page_spec(2000)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_path = root / "settings.json"
            recovery_root = root / "recovery"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path),                  mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)),                  mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]):
                svc = editor_service.EditorService()
            try:
                svc._load_text(json.dumps(spec, ensure_ascii=False), mark_saved=True)
                svc.handle_command({"name": "select", "payload": {"ids": ["p0_btn_42"]}})
                # Warm up initial bridge scene
                svc.handle_command({"name": "apply_properties", "payload": {"patch": {"text": "Warm"}}})

                samples = []
                with mock.patch.object(svc, "read_spec", side_effect=AssertionError("must not call read_spec")):
                    for i in range(10):
                        t0 = time.perf_counter()
                        res = svc.handle_command({
                            "name": "apply_properties",
                            "payload": {"patch": {"text": f"Fast {i}", "style": {"bg_color": f"#{i:02x}4488"}}},
                        })
                        samples.append((time.perf_counter() - t0) * 1000.0)
                        self.assertTrue(res["ok"] and res["result"]["ok"])
                    for i in range(5):
                        t0 = time.perf_counter()
                        svc._apply_canvas_geometry_intent({"type": "move", "id": "p0_btn_42", "x": 16 + i * 8, "y": 24})
                        samples.append((time.perf_counter() - t0) * 1000.0)
                mean_ms = sum(samples) / len(samples)
                self.assertLess(mean_ms, 30.0, f"2000-widget hot edit/move too slow: mean={mean_ms:.2f}ms samples={samples}")
            finally:
                svc.shutdown_lifecycle()


if __name__ == "__main__":
    unittest.main()
