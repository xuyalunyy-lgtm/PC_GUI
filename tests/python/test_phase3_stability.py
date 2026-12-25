"""Cross-command reliability checks using the actual document service, without a GUI."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService


def _project():
    def page(name):
        return {"name": name, "widgets": [
            {"id": "caption", "type": "label", "text": name, "x": 2, "y": 4, "width": 90, "height": 20},
            {"id": "outer", "type": "component", "component": "wrapper", "x": 4, "y": 40},
            {"id": "card", "type": "component", "component": "badge", "x": 4, "y": 100},
        ]}

    return {
        "framework": "lvgl", "lvgl_version": "9", "initial_page": "home",
        "screen": {"width": 320, "height": 240},
        "components": [
            {"name": "badge", "width": 100, "height": 40, "props": {"title": "ready"},
             "widgets": [{"id": "caption", "type": "label", "text": "{{title}}", "x": 2, "y": 4}]},
            {"name": "wrapper", "width": 100, "height": 40,
             "widgets": [{"id": "inside", "type": "component", "component": "badge"}]},
        ],
        "pages": [page("home"), page("settings")],
    }


def _png(color):
    data = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(data, format="PNG")
    return data.getvalue()


class EditorStabilityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        recovery = self.root / "recovery"
        for setting in (
            patch("application.editor_service.SETTINGS_PATH", self.root / "settings.json"),
            patch("application.editor_service.RecoveryStore", side_effect=lambda: RecoveryStore(root=recovery)),
            patch("infrastructure.publication._registry_path", return_value=self.root / "registry"),
        ):
            setting.start()
            self.addCleanup(setting.stop)
        self.editor = self._editor()
        self.editor._load_text(json.dumps(_project()))
        self.editor.grid_enabled.set(False)
        self.editor._select_ids(["caption"])

    def _editor(self):
        editor = EditorService()
        self.addCleanup(editor.shutdown_lifecycle)
        return editor

    def command(self, name, **data):
        return self.editor.handle_command({"name": name, "payload": data})["result"]

    def test_fast_edits_never_migrate_to_homonyms_or_cross_save_point(self):
        svc = self.editor
        destination = dict(target_page="home", target_scope="", target_widget_id="caption",
                           document_open_revision=svc._document_open_revision,
                           target_ids=["caption"], interaction_id="typing")
        for index in range(10):
            result = self.command("apply_properties", **destination, patch={"text": str(index)}, property_sequence=index)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["property_sequence"], index)
        self.assertEqual(len(svc._history), 1)
        path = self.root / "copy.json"
        save = self.command("save", _picked_save_path=str(path))
        self.assertTrue(save["ok"], save)
        self.command("apply_properties", **destination, patch={"text": "next"})
        self.command("undo")
        self.assertFalse(svc._dirty)
        self.assertEqual(svc._document.spec["pages"][0]["widgets"][0]["text"], "9")
        for page in ("settings", "home"):
            svc._select_page(page)
            svc._select_ids(["caption"])
            if page == "home":
                svc._load_text(path.read_text(encoding="utf-8"), path=path)
                svc._select_ids(["caption"])
            rejected = self.command("apply_properties", **destination, patch={"text": "late"})
            self.assertTrue(rejected["property_stale"], rejected)
            self.assertEqual(svc._document.spec, json.loads(path.read_text(encoding="utf-8")))

    def test_failed_rename_and_rejected_page_edit_leave_history_and_selection_intact(self):
        svc = self.editor
        svc.apply_widget_patch({"id": "changed"})
        self.assertEqual(svc.selected_ids, ["changed"])
        svc._undo_edit()
        self.assertEqual(svc.selected_ids, ["caption"])
        with self.assertRaises(ValueError):
            svc.apply_widget_patch({"id": "invalid_size", "width": -7})
        self.assertEqual(svc.selected_ids, ["caption"])
        with self.assertRaises(ValueError):
            svc._rename_page("home", "settings")
        self.assertFalse(svc._history)
        svc._redo_edit()
        self.assertEqual(svc.selected_ids, ["changed"])
        self.assertEqual(svc._document.spec["pages"][0]["widgets"][0]["id"], "changed")

    def test_geometry_and_nested_definition_undo_restore_own_scope_and_instance_override(self):
        svc = self.editor
        states = [svc.read_spec()]
        svc._apply_canvas_geometry_intent({"type": "move", "id": "caption", "x": 34, "y": 17})
        states.append(svc.read_spec())
        svc._apply_canvas_geometry_intent({"type": "resize", "id": "caption", "width": 130, "height": 26})
        states.append(svc.read_spec())
        svc.nudge("Right")
        states.append(svc.read_spec())
        svc._select_ids(["card"])
        svc.apply_widget_patch({"props": {"title": "local"}})
        states.append(svc.read_spec())
        svc.enter_component_scope("outer")
        svc.enter_component_scope("inside")
        svc._select_ids(["caption"])
        svc.apply_widget_patch({"x": 8})
        self.assertTrue(svc.apply_widget_patch({"x": 100}, expected_scope="")["property_stale"])
        states.append(svc.read_spec())
        self.assertEqual(states[-1]["components"][0]["widgets"][0]["x"], 8)
        self.assertEqual(states[-1]["pages"][0]["widgets"][2]["props"], {"title": "local"})
        self.assertNotIn("props", states[-1]["pages"][1]["widgets"][2])
        svc._select_page("settings")
        svc._select_ids(["caption"])
        svc._undo_edit()
        self.assertEqual(svc.current_page, "home")
        self.assertEqual(svc._edit_scope["name"], "badge")
        self.assertEqual(svc._edit_scope["instance_id"], "outer")
        self.assertEqual(svc.selected_ids, ["caption"])
        self.assertEqual(svc.read_spec(), states[-2])
        for previous in reversed(states[:-2]):
            svc._undo_edit()
            self.assertIsNone(svc._edit_scope)
            self.assertEqual(svc.read_spec(), previous)
        for expected in states[1:]:
            svc._redo_edit()
            self.assertEqual(svc.read_spec(), expected)

    def test_dirty_recovery_preserves_active_page_and_clean_undo_retires_older_draft(self):
        svc = self.editor
        path = self.root / "project.json"
        self.assertTrue(self.command("save", _picked_save_path=str(path))["ok"])
        svc.apply_widget_patch({"text": "discarded"})
        store = svc._recovery
        self.assertTrue(store.flush_now())
        svc.apply_widget_patch({"text": "discarded too"})
        self.assertTrue(store.flush_now())
        svc._undo_edit()
        svc._undo_edit()
        self.assertFalse(svc._dirty)
        self.assertTrue(store.flush_now())
        self.assertFalse(list(store.session_dir.glob("draft*.json")))
        svc._select_page("settings")
        svc._select_ids(["caption"])
        svc.apply_widget_patch({"text": "restore this"})
        self.assertTrue(store.flush_now())
        store.end_session()
        recovered = self._editor()
        result = recovered._command_restore_recovery({"session_id": store.session_id})
        self.assertTrue(result["recovery_persisted"], result)
        self.assertEqual(recovered.current_page, "settings")
        self.assertEqual(recovered.read_spec(), svc.read_spec())
        self.assertTrue(recovered._dirty)
        self.assertNotIn("restore this", path.read_text(encoding="utf-8"))
        self.assertTrue(recovered._command_save({}, save_as=False)["ok"])
        reopened = self._editor()
        self.assertTrue(reopened._command_open_file({"path": str(path), "discard": True})["ok"])
        self.assertEqual(reopened.read_spec(), recovered.read_spec())

    def test_same_name_image_refresh_and_delayed_import_after_project_change(self):
        svc = self.editor
        svc.new_blank_project()
        svc._import_image({"filename": "photo.png", "data": _png("red")})
        scene = svc.build_preview_scene()
        first = scene["preview_program"]
        original = svc._resources.resolve("photo.png")
        # Reimport after an in-place external replacement. The logical DSL name is unchanged.
        original.write_bytes(_png("blue"))
        revision = svc._document.revision
        svc._import_image({"filename": "photo.png", "data": original.read_bytes(), "replace": True})
        updated = svc.build_preview_scene()
        second = updated["preview_program"]
        self.assertEqual(svc._document.revision, revision)
        self.assertNotEqual(first["resource_scope"], second["resource_scope"])
        self.assertGreater(second["generation"], first["generation"])
        self.assertNotEqual(scene["nodes"][0]["asset_url"], updated["nodes"][0]["asset_url"])
        self.assertIn(second["resource_scope"] + "/photo.png",
                      [op["asset"] for op in second["ops"] if op["op"] == "load_image"])
        source = svc._document_open_revision
        svc.new_blank_project()
        svc._import_image({"filename": "photo.png", "data": _png("green")})
        self.assertNotEqual(svc._resources.token, second["resource_scope"])
        with self.assertRaisesRegex(ValueError, "过期"):
            svc._import_image({"filename": "late.png", "data": _png("red"), "replace": True,
                               "document_open_revision": source})
        self.assertIsNone(svc._resources.resolve("late.png"))
        self.assertEqual(svc._resources.resolve("photo.png").read_bytes(), _png("green"))
        svc._import_image({"filename": "photo.png", "data": _png("blue"), "replace": True})
        self.assertEqual(svc._selected_widget_dict(svc.read_spec())["asset"], "photo_2.png")
        svc._undo_edit()
        self.assertEqual(svc._selected_widget_dict(svc.read_spec())["asset"], "photo.png")

    def test_repeated_export_preserves_business_files_and_generated_pages(self):
        self.assertTrue(self.command("open_example", guide=True, discard=True)["ok"])
        out = self.root / "firmware"
        self.assertTrue(self.command("generate", folder=str(out))["ok"])
        user = out / "user" / "ui_user_hooks.c"
        original = user.read_bytes() + b"\n/* hand-edited */\n"
        user.write_bytes(original)
        pages = {p: p.read_bytes() for p in (out / "pages").glob("*.c")}
        self.assertTrue(pages)
        result = self.command("generate", folder=str(out))
        self.assertTrue(result["ok"], result)
        self.assertEqual(user.read_bytes(), original)
        self.assertEqual({p: p.read_bytes() for p in (out / "pages").glob("*.c")}, pages)

    def test_image_import_in_percent_container_is_undoable(self):
        svc = self.editor
        spec = _project()
        spec["pages"][0]["widgets"].append({"id": "host", "type": "container",
                                            "width": "50%", "height": "content"})
        svc._load_text(json.dumps(spec))
        svc._select_ids(["host"])
        before = svc.read_spec()
        svc._import_image({"filename": "nested.png", "data": _png("green")})
        self.assertEqual(svc._selected_widget_dict(svc.read_spec())["parent"], "host")
        svc._undo_edit()
        self.assertEqual(svc.read_spec(), before)
        self.assertEqual(svc.selected_ids, ["host"])

    def test_long_session_shutdown_cancels_waiting_callbacks_and_simulator(self):
        svc = self.editor
        for x in range(75):
            svc.apply_widget_patch({"x": x})
        self.assertEqual(len(svc._history), 50)
        self.assertTrue(svc._recovery.flush_now())
        with patch("threading.Timer") as timer, patch.object(svc._runtime_data, "next_timeout_delay", return_value=10), \
                patch.object(svc._runtime_data, "tick") as tick:
            svc._arm_runtime_timeout()
            delayed_timeout = timer.call_args.args[1]
            svc._schedule_preview_compile(svc._document.spec, svc._document.revision)
            delayed_compile = timer.call_args.args[1]
            process = Mock()
            svc._simulator_process = process
            svc.shutdown_lifecycle()
            process.terminate.assert_called_once()
            delayed_timeout()
            delayed_compile()
            tick.assert_not_called()
            self.assertIsNone(svc._preview_compile_thread)
            self.assertIsNone(svc._runtime_timeout_timer)
            self.assertIsNone(svc._preview_compile_timer)
            self.assertIsNone(svc._preview_compile_pending)
