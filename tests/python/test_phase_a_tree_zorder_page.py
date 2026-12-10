"""Phase A tests: tree drag reparenting, Z-order controls, and duplicate page with undo."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from codegen.api import generate


class PhaseATreeZOrderAndDuplicatePageTests(unittest.TestCase):
    def test_reparent_preserves_absolute_position_rejects_cycles_and_supports_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "container", "x": 40, "y": 32}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "button", "x": 104, "y": 80}})
                    ws = svc.read_spec()["pages"][0]["widgets"]
                    c_id, b_id = ws[0]["id"], ws[1]["id"]

                    # Nest button into container -> absolute (104, 80) becomes relative (64, 48)
                    res = svc.handle_command({"name": "reparent_widget", "payload": {"id": b_id, "parent": c_id}})
                    self.assertTrue(res["ok"])
                    ws = svc.read_spec()["pages"][0]["widgets"]
                    by_id = {w["id"]: w for w in ws}
                    self.assertEqual(by_id[b_id].get("parent"), c_id)
                    self.assertEqual((by_id[b_id]["x"], by_id[b_id]["y"]), (64, 48))
                    # Parent precedes child
                    self.assertLess([w["id"] for w in ws].index(c_id), [w["id"] for w in ws].index(b_id))

                    # Cycle check: cannot move container into its own child
                    bad = svc.handle_command({"name": "reparent_widget", "payload": {"id": c_id, "parent": b_id}})
                    self.assertFalse(bad["ok"])

                    # Un-nest back to page root -> relative (64, 48) returns to absolute (104, 80)
                    res2 = svc.handle_command({"name": "reparent_widget", "payload": {"id": b_id, "parent": None}})
                    self.assertTrue(res2["ok"])
                    by_id = {w["id"]: w for w in svc.read_spec()["pages"][0]["widgets"]}
                    self.assertIsNone(by_id[b_id].get("parent"))
                    self.assertEqual((by_id[b_id]["x"], by_id[b_id]["y"]), (104, 80))

                    # Undo restores nested state in a single step
                    svc.handle_command({"name": "undo"})
                    by_id = {w["id"]: w for w in svc.read_spec()["pages"][0]["widgets"]}
                    self.assertEqual(by_id[b_id].get("parent"), c_id)
                    self.assertEqual((by_id[b_id]["x"], by_id[b_id]["y"]), (64, 48))
                finally:
                    svc._closing = True

    def test_reorder_widget_updates_z_order_and_exported_c_creation_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "label", "x": 10, "y": 10}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "button", "x": 20, "y": 20}})
                    svc.handle_command({"name": "add_widget", "payload": {"widget_type": "slider", "x": 30, "y": 30}})
                    ids0 = [w["id"] for w in svc.read_spec()["pages"][0]["widgets"]]
                    w0, w1, w2 = ids0

                    # Bring w0 to front -> [w1, w2, w0]
                    self.assertTrue(svc.handle_command({"name": "reorder_widget", "payload": {"id": w0, "direction": "front"}})["ok"])
                    self.assertEqual([w["id"] for w in svc.read_spec()["pages"][0]["widgets"]], [w1, w2, w0])

                    # Move w0 backward one step -> [w1, w0, w2]
                    self.assertTrue(svc.handle_command({"name": "reorder_widget", "payload": {"id": w0, "direction": "backward"}})["ok"])
                    self.assertEqual([w["id"] for w in svc.read_spec()["pages"][0]["widgets"]], [w1, w0, w2])

                    # Send w2 to back -> [w2, w1, w0]
                    self.assertTrue(svc.handle_command({"name": "reorder_widget", "payload": {"id": w2, "direction": "back"}})["ok"])
                    self.assertEqual([w["id"] for w in svc.read_spec()["pages"][0]["widgets"]], [w2, w1, w0])

                    # Move w2 forward one step -> [w1, w2, w0]
                    self.assertTrue(svc.handle_command({"name": "reorder_widget", "payload": {"id": w2, "direction": "forward"}})["ok"])
                    self.assertEqual([w["id"] for w in svc.read_spec()["pages"][0]["widgets"]], [w1, w2, w0])

                    # Exported C creates widgets in exact Z-order [w1, w2, w0]
                    out_dir = Path(tmp) / "gen"
                    generate(svc.read_spec(), out_dir)
                    page_c = (out_dir / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                    self.assertLess(page_c.index(f"page->{w1} ="), page_c.index(f"page->{w2} ="))
                    self.assertLess(page_c.index(f"page->{w2} ="), page_c.index(f"page->{w0} ="))
                finally:
                    svc._closing = True

    def test_duplicate_page_clones_widgets_generates_unique_name_and_undoes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "industrial"}})
                    orig_widgets = len(svc.read_spec()["pages"][0]["widgets"])
                    res = svc.handle_command({"name": "duplicate_page", "payload": {}})
                    self.assertTrue(res["ok"])
                    pages = svc.read_spec()["pages"]
                    self.assertEqual([p["name"] for p in pages], ["main", "main_copy"])
                    self.assertEqual(len(pages[1]["widgets"]), orig_widgets)
                    self.assertEqual(svc.current_page, "main_copy")

                    # Duplicate main again -> main_copy2
                    res2 = svc.handle_command({"name": "duplicate_page", "payload": {"page": "main"}})
                    self.assertTrue(res2["ok"])
                    self.assertEqual([p["name"] for p in svc.read_spec()["pages"]], ["main", "main_copy2", "main_copy"])

                    # Undo removes main_copy2 cleanly
                    svc.handle_command({"name": "undo"})
                    self.assertEqual([p["name"] for p in svc.read_spec()["pages"]], ["main", "main_copy"])
                finally:
                    svc._closing = True


if __name__ == "__main__":
    unittest.main()
