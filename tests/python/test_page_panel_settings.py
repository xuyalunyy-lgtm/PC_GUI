"""Page-panel preferences survive desktop restarts and changing host ports."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from application.editor_service import EditorService


class PagePanelSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.settings = Path(self.folder.name) / "settings.json"
        self.patch = mock.patch("application.editor_service.SETTINGS_PATH", self.settings)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def write_layout(self, layout: dict) -> None:
        self.settings.write_text(json.dumps({"workspace_layout": layout}), encoding="utf-8")

    def test_new_and_older_layouts_default_to_expanded_page_panel(self) -> None:
        app = EditorService()
        self.assertEqual(app._workspace_layout["page_panel_height"], 260)
        self.assertIs(app._workspace_layout["page_panel_collapsed"], False)
        for version in (1, 2):
            with self.subTest(version=version):
                self.write_layout({"layout_version": version, "zoom": 125})
                app = EditorService()
                self.assertEqual(app._workspace_layout["page_panel_height"], 260)
                self.assertIs(app._workspace_layout["page_panel_collapsed"], False)
                self.assertEqual(app._workspace_layout["zoom"], 125)

    def test_explicit_layout_save_reports_write_failure_and_can_retry(self) -> None:
        app = EditorService()
        self.addCleanup(app.shutdown_lifecycle)
        command = {"name": "set_workspace_layout", "payload": {"zoom": 150, "request_id": "layout"}}
        with mock.patch("application.workspace_settings.atomic_write_text", side_effect=OSError("disk full")):
            result = app.handle_command(command)
            self.assertFalse(result["result"]["ok"])
            self.assertEqual(result["result"]["request_id"], "layout")
            app._save_workspace_settings()  # Non-interactive settings remain best effort.
        self.assertTrue(app.handle_command(command)["result"]["ok"])
        self.assertEqual(json.loads(self.settings.read_text("utf8"))["workspace_layout"]["zoom"], 150)

    def test_load_clamps_height_and_rejects_malformed_values(self) -> None:
        for value, expected in ((20, 180), (5000, 1200), ("420", 420), ("bad", 260),
                                (None, 260), (True, 260), (float("inf"), 260)):
            with self.subTest(height=value):
                self.write_layout({"layout_version": 2, "page_panel_height": value,
                                   "page_panel_collapsed": "false"})
                app = EditorService()
                self.assertEqual(app._workspace_layout["page_panel_height"], expected)
                self.assertIs(app._workspace_layout["page_panel_collapsed"], False)

    def test_commands_persist_across_service_restart_without_document_edits(self) -> None:
        app = EditorService()
        original_document = json.dumps(app._document.spec, sort_keys=True)
        for nested in (False, True):
            with self.subTest(nested=nested):
                desired = {"page_panel_height": 384 if nested else 480,
                           "page_panel_collapsed": nested}
                payload = {"workspace_layout": desired} if nested else desired
                result = app.handle_command({"name": "set_workspace_layout", "payload": payload})
                self.assertTrue(result["ok"], result)
                saved = json.loads(self.settings.read_text(encoding="utf-8"))["workspace_layout"]
                restarted = EditorService()
                for key, value in desired.items():
                    self.assertEqual(saved[key], value)
                    self.assertEqual(restarted._workspace_layout[key], value)
                self.assertEqual(json.dumps(app._document.spec, sort_keys=True), original_document)

    def test_commands_clamp_height_and_ignore_invalid_values(self) -> None:
        app = EditorService()
        app._set_workspace_layout({"page_panel_height": 420, "page_panel_collapsed": True})
        for malformed in (None, "bad", [], True, float("inf")):
            app._set_workspace_layout({"page_panel_height": malformed, "page_panel_collapsed": "false"})
            self.assertEqual(app._workspace_layout["page_panel_height"], 420)
            self.assertIs(app._workspace_layout["page_panel_collapsed"], True)
        app._set_workspace_layout({"page_panel_height": -1})
        self.assertEqual(app._workspace_layout["page_panel_height"], 180)
        app._set_workspace_layout({"page_panel_height": 100000, "page_panel_collapsed": False})
        self.assertEqual(app._workspace_layout["page_panel_height"], 1200)
        self.assertIs(app._workspace_layout["page_panel_collapsed"], False)


if __name__ == "__main__":
    unittest.main()
