"""Regression tests for the batch-1 stability fixes: locks, percent sizes, Save As root, wizard board, component font."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from application.document_lifecycle import RecoveryStore
from codegen.api import generate


def _spec() -> dict:
    return {
        "project": "batch1",
        "framework": "lvgl",
        "lvgl_version": "9",
        "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "panel", "type": "container", "x": 10, "y": 10, "width": 180, "height": 120, "locked": True},
            {"id": "inner", "type": "label", "text": "In", "parent": "panel", "x": 8, "y": 8, "width": 60, "height": 20},
            {"id": "free", "type": "label", "text": "Free", "x": 200, "y": 20, "width": 80, "height": 24},
            {"id": "pinned", "type": "label", "text": "Pin", "x": 200, "y": 60, "width": 80, "height": 24, "locked": True},
            {"id": "wide", "type": "label", "text": "Wide", "x": 0, "y": 200, "width": "50%", "height": 24},
            {"id": "row", "type": "container", "x": 0, "y": 140, "width": 300, "height": 40,
             "layout": {"type": "flex", "flow": "row"}},
            {"id": "r1", "type": "button", "text": "1", "parent": "row", "width": 40, "height": 30},
            {"id": "r2", "type": "button", "text": "2", "parent": "row", "width": 40, "height": 30},
        ]}],
    }


class Batch1StabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        recovery_root = self.root / "recovery"
        patches = [
            mock.patch.object(editor_service, "SETTINGS_PATH", self.root / "settings.json"),
            mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)),
            mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.svc = editor_service.EditorService()
        self.addCleanup(setattr, self.svc, "_closing", True)
        self.svc._load_text(json.dumps(_spec(), ensure_ascii=False), mark_saved=True)
        self.svc.grid_enabled.set(False)

    def _widget(self, wid: str) -> dict:
        return next(w for w in self.svc._document.spec["pages"][0]["widgets"] if w["id"] == wid)

    # --- 4. the kernel enforces locks ------------------------------------
    def test_lock_holder_covers_the_widget_and_its_ancestors(self) -> None:
        from domain.project import locked_widget_holder

        by_id = {w["id"]: w for w in _spec()["pages"][0]["widgets"]}
        self.assertEqual(locked_widget_holder("pinned", by_id), "pinned")
        self.assertEqual(locked_widget_holder("inner", by_id), "panel")
        self.assertIsNone(locked_widget_holder("free", by_id))

    def test_locked_widgets_cannot_be_moved_or_resized_by_any_client(self) -> None:
        revision = self.svc._document.revision
        for intent in (
            {"type": "move", "id": "pinned", "x": 5, "y": 5},
            {"type": "resize", "id": "pinned", "x": 200, "y": 60, "width": 10, "height": 10},
            {"type": "move", "id": "inner", "x": 30, "y": 30},  # inside the locked panel
        ):
            self.svc._apply_canvas_geometry_intent(intent)
        self.assertEqual(self.svc._document.revision, revision)
        self.assertEqual((self._widget("pinned")["x"], self._widget("pinned")["width"]), (200, 80))
        self.assertIn("锁定", self.svc.status.cget("text"))

    def test_move_many_skips_locked_and_layout_managed_and_moves_the_rest(self) -> None:
        self.svc._apply_canvas_move_many({"items": [
            {"id": "pinned", "x": 1, "y": 1}, {"id": "r1", "x": 2, "y": 2}, {"id": "free", "x": 210, "y": 30},
        ]})
        self.assertEqual((self._widget("free")["x"], self._widget("free")["y"]), (210, 30))
        self.assertEqual(self._widget("pinned")["x"], 200)
        self.assertNotIn("x", self._widget("r1"))
        status = self.svc.status.cget("text")
        self.assertIn("pinned", status)
        self.assertIn("r1", status)

    def test_move_many_is_ignored_in_run_mode(self) -> None:
        revision = self.svc._document.revision
        with mock.patch.object(self.svc, "run_mode", True):
            self.svc._apply_canvas_move_many({"items": [{"id": "free", "x": 5, "y": 5}]})
        self.assertEqual(self.svc._document.revision, revision)

    def test_nudge_skips_locked_ancestors_and_managed_items_and_preserves_grid_steps(self):
        self.svc._select_ids(["inner", "pinned", "r1"])
        revision = self.svc._document.revision
        self.svc.nudge("Right")
        self.assertEqual(self.svc._document.revision, revision)
        self.assertEqual(len(self.svc._history), 0)
        self.svc._select_ids(["inner", "pinned", "r1", "wide"])
        self.svc.grid_enabled.set(True)
        self.svc.grid_size_var.set(4)
        self.svc.nudge("Right", 1)
        self.assertEqual((self._widget("wide")["x"], self._widget("wide")["width"]), (40, "50%"))
        self.assertEqual(self._widget("inner")["x"], 8)
        self.assertEqual(self._widget("pinned")["x"], 200)
        self.assertNotIn("x", self._widget("r1"))
        for wid in ("inner", "pinned", "r1"):
            self.assertIn(wid, self.svc.status.cget("text"))

    def test_parent_and_child_translate_once_in_both_sdk_versions(self):
        from domain.project import widget_abs_xy
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                spec = _spec()
                spec.update(lvgl_version=release[0], lvgl_release=release)
                spec["pages"][0]["widgets"][0]["locked"] = False
                self.svc._load_text(json.dumps(spec))
                self.svc._select_ids(["inner", "panel"])
                self.svc.nudge("Right")
                self.assertEqual(self._widget("panel")["x"], 11)
                self.assertEqual(self._widget("inner")["x"], 8)
                self.svc._apply_canvas_move_many({"items": [
                    {"id": "panel", "x": 21, "y": 10}, {"id": "inner", "x": 29, "y": 18},
                ]})
                widgets = self.svc._document.spec["pages"][0]["widgets"]
                self.assertEqual(widget_abs_xy(self._widget("inner"), widgets), (29, 18))
                self.assertEqual(self._widget("panel")["x"], 21)
                self.assertEqual(len(self.svc._history), 2)
                self.svc._undo_edit()
                self.assertEqual(self._widget("panel")["x"], 11)

    def test_noop_move_or_reorder_keeps_history_and_revision(self):
        revision = self.svc._document.revision
        self.svc.grid_enabled.set(True)
        self.svc._apply_canvas_move_many({"items": [{"id": "free", "x": 200, "y": 20}]})
        self.svc._apply_canvas_geometry_intent({"type": "move", "id": "free", "x": 200, "y": 20})
        self.svc._apply_canvas_layout_move({"id": "r1", "target_id": "r2", "layout": "flex"})
        self.svc._apply_canvas_layout_move({"id": "r2", "target_id": "r1", "layout": "grid"})
        self.assertEqual(self.svc._document.revision, revision)
        self.assertFalse(self.svc._history)
        self.svc._apply_canvas_layout_move({"id": "r2", "target_id": "r1", "layout": "flex"})
        self.assertEqual(self.svc._document.spec["pages"][0]["widgets"][-1]["id"], "r1")
        self.assertEqual(len(self.svc._history), 1)

    def test_layout_swap_checks_ancestor_lock_target_lock_and_run_mode(self):
        spec = _spec()
        row, first, second = spec["pages"][0]["widgets"][-3:]
        row["layout"] = {"type": "grid", "columns": ["1fr", "1fr"], "rows": ["40"]}
        first["grid"] = {"column": 0, "row": 0}
        second["grid"] = {"column": 1, "row": 0}
        intent = {"id": "r1", "target_id": "r2", "layout": "grid"}
        for target in (row, first, second):
            target["locked"] = True
            self.svc._load_text(json.dumps(spec))
            self.svc._apply_canvas_layout_move(intent)
            self.assertFalse(self.svc._history)
            target.pop("locked")
        self.svc._load_text(json.dumps(spec))
        with mock.patch.object(self.svc, "run_mode", True):
            self.svc._apply_canvas_layout_move(intent)
        self.assertFalse(self.svc._history)
        self.svc._apply_canvas_layout_move(intent)
        self.assertEqual(self._widget("r1")["grid"]["column"], 1)
        self.assertEqual(self._widget("r2")["grid"]["column"], 0)
        self.assertEqual(len(self.svc._history), 1)

    def test_percent_width_widget_moves_and_keeps_its_percentage(self) -> None:
        self.svc._apply_canvas_geometry_intent({"type": "move", "id": "wide", "x": 12, "y": 190})
        wide = self._widget("wide")
        self.assertEqual((wide["x"], wide["y"]), (12, 190))
        self.assertEqual(wide["width"], "50%")

    def test_resize_without_a_size_keeps_percent_values(self) -> None:
        self.svc._apply_canvas_geometry_intent({"type": "resize", "id": "wide", "x": 14, "y": 190, "height": 30})
        wide = self._widget("wide")
        self.assertEqual((wide["width"], wide["height"]), ("50%", 30))

    # --- 10. tree drag and Z-order -----------------------------------------
    def test_tree_drag_refuses_locked_widgets(self) -> None:
        for wid in ("pinned", "inner"):
            result = self.svc.handle_command({"name": "reparent_widget", "payload": {"id": wid, "parent": "row"}})
            self.assertFalse(result["ok"], wid)
            self.assertIn("锁定", result.get("error") or result["result"].get("error", ""))

    def test_z_order_in_flex_container_is_refused_with_an_explanation(self) -> None:
        order = [w["id"] for w in self.svc._document.spec["pages"][0]["widgets"]]
        result = self.svc.handle_command({"name": "reorder_widget", "payload": {"id": "r1", "direction": "front"}})
        self.assertFalse(result["ok"])
        self.assertIn("Flex/Grid", result.get("error") or result["result"].get("error", ""))
        self.assertEqual([w["id"] for w in self.svc._document.spec["pages"][0]["widgets"]], order)

        # An absolutely positioned widget still changes its Z-order.
        result = self.svc.handle_command({"name": "reorder_widget", "payload": {"id": "free", "direction": "front"}})
        self.assertTrue(result["ok"], result)

    # --- 5. Save As never mutates a root another thread may hold -----------
    def test_save_as_replaces_the_root_instead_of_mutating_it(self) -> None:
        first = self.root / "first.json"
        self.assertTrue(self.svc._command_save({"_picked_save_path": str(first)}, save_as=True)["ok"])
        held = self.svc._document.spec  # e.g. a preview worker's snapshot
        self.svc._record_export_settings(folder=self.root / "out", board_target="esp_idf", compile_check=True)
        copied_key = self.svc._project_export_key(self.root / "copy.json")
        self.svc.project_export_settings[copied_key] = {"folder": "previous-owner"}
        held_id = held["project_id"]
        revision = self.svc._document.revision
        saved = self.svc._command_save({"_picked_save_path": str(self.root / "copy.json")}, save_as=True)
        self.assertTrue(saved["ok"], saved)
        self.assertEqual(held["project_id"], held_id, "the previous root must stay untouched")
        self.assertIsNot(self.svc._document.spec, held)
        self.assertNotEqual(self.svc._document.spec["project_id"], held_id)
        self.assertEqual(self.svc.last_export_settings, {})
        self.assertTrue(self.svc.project_export_settings[self.svc._project_export_key(first)]["compile_check"])
        self.assertEqual(self.svc._document.revision, revision)
        self.assertFalse(self.svc._dirty)


class WizardBoardTargetTests(unittest.TestCase):
    def test_wizard_board_survives_first_save_and_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_path = root / "settings.json"
            project = root / "handheld.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    created = svc.handle_command({"name": "new_project", "payload": {
                        "discard": True, "starter": "blank", "board_target": "esp_idf"}})
                    self.assertTrue(created["ok"], created)
                    self.assertTrue(svc._command_save({"_picked_save_path": str(project)}, save_as=False)["ok"])
                    self.assertEqual(svc.last_export_settings.get("board_target"), "esp_idf")
                finally:
                    svc._closing = True

                restarted = editor_service.EditorService()
                try:
                    opened = restarted.handle_command({"name": "open_file", "payload": {"path": str(project), "discard": True}})
                    self.assertTrue(opened["ok"], opened)
                    self.assertEqual(restarted.last_export_settings.get("board_target"), "esp_idf")
                    regen = restarted.handle_command({"name": "regenerate_last", "payload": {}})
                    self.assertTrue(regen["result"].get("needs_export_dialog"), "no folder yet: ask for one")
                finally:
                    restarted._closing = True


class ComponentRootFontTests(unittest.TestCase):
    def test_component_root_sets_the_project_font_for_v2_and_v4(self) -> None:
        spec = {
            "project": "comp_font", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 320, "height": 240}, "initial_page": "main",
            "components": [{"name": "badge", "width": 120, "height": 40, "widgets": [
                {"id": "lbl", "type": "label", "text": "温度", "x": 4, "y": 4, "width": 100, "height": 24}]}],
            "pages": [{"name": "main", "widgets": [
                {"id": "b1", "type": "component", "component": "badge", "x": 10, "y": 10, "width": 120, "height": 40}]}],
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            for api, root_expr in ((2, "root"), (4, "comp->root")):
                with self.subTest(generator_api_version=api):
                    out = Path(tmp) / f"v{api}"
                    generate({**spec, "generator_api_version": api}, out, embed_lvgl_font=True)
                    source = (out / "components" / "ui_component_badge.c").read_text(encoding="utf-8")
                    self.assertIn(f"lv_obj_set_style_text_font({root_expr}, &ui_project_font, LV_PART_MAIN);", source)


if __name__ == "__main__":
    unittest.main()
