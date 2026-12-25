"""project_id is a document identity: it survives undo and DSL edits, and copies never share it."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service


def _legacy_spec(text: str = "A") -> dict:
    return {
        "project": "shared_name",
        "framework": "lvgl",
        "lvgl_version": "9",
        "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24, "text": text},
        ]}],
    }


class ProjectIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # Keep the developer's real settings file (recent projects, export folders) untouched.
        patcher = mock.patch.object(editor_service, "SETTINGS_PATH", self.root / "settings.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.svc = editor_service.EditorService()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.svc.shutdown_lifecycle)

    def _open(self, path: Path) -> None:
        result = self.svc.handle_command({"name": "open_file", "payload": {"path": str(path), "discard": True}})
        self.assertTrue(result["ok"], result)

    def _apply_dsl(self, spec: dict) -> dict:
        return self.svc._flush_pending_edits({
            "dsl_text": json.dumps(spec, ensure_ascii=False, indent=2),
            "dsl_user_edited": True,
            "dsl_base_revision": self.svc._document.revision,
        })

    def _current_id(self) -> str:
        return str(self.svc._document.spec.get("project_id") or "")

    def _title_text(self) -> str:
        return self.svc._document.spec["pages"][0]["widgets"][0]["text"]

    def test_undo_after_save_as_keeps_the_copy_identity(self) -> None:
        original = self.root / "original.json"
        copy = self.root / "copy.json"
        original.write_text(json.dumps(_legacy_spec("A"), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self._open(original)
        original_id = self._current_id()

        edited = json.loads(json.dumps(self.svc._document.spec))
        edited["pages"][0]["widgets"][0]["text"] = "B"
        self.assertTrue(self._apply_dsl(edited)["ok"])
        self.assertEqual(self._title_text(), "B")

        saved = self.svc._command_save({"_picked_save_path": str(copy)}, save_as=True)
        self.assertTrue(saved["ok"], saved)
        copy_id = self._current_id()
        self.assertNotEqual(copy_id, original_id)

        # Undo reverts the content edit but must not hand the copy its original's ID back.
        self.svc._undo_edit()
        self.assertEqual(self._title_text(), "A")
        self.assertEqual(self._current_id(), copy_id)
        self.svc._redo_edit()
        self.assertEqual(self._title_text(), "B")
        self.assertEqual(self._current_id(), copy_id)

        self.svc._undo_edit()
        resaved = self.svc._command_save({}, save_as=False)
        self.assertTrue(resaved["ok"], resaved)
        self.assertEqual(json.loads(copy.read_text(encoding="utf-8"))["project_id"], copy_id)

    def test_dsl_edit_without_project_id_keeps_identity_but_explicit_change_is_kept(self) -> None:
        path = self.root / "project.json"
        path.write_text(json.dumps({**_legacy_spec(), "project_id": "keep-me-0001"}, indent=2) + "\n", encoding="utf-8")
        self._open(path)
        self.assertEqual(self._current_id(), "keep-me-0001")

        without_id = json.loads(json.dumps(self.svc._document.spec))
        without_id.pop("project_id")
        without_id["pages"][0]["widgets"][0]["text"] = "edited"
        self.assertTrue(self._apply_dsl(without_id)["ok"])
        self.assertEqual(self._title_text(), "edited")
        self.assertEqual(self._current_id(), "keep-me-0001")

        explicit = json.loads(json.dumps(self.svc._document.spec))
        explicit["project_id"] = "typed-by-user-02"
        self.assertTrue(self._apply_dsl(explicit)["ok"])
        self.assertEqual(self._current_id(), "typed-by-user-02")

    def test_pathless_documents_never_share_an_id(self) -> None:
        ids = []
        for _ in range(2):
            result = self.svc.handle_command({"name": "open_example", "payload": {"discard": True}})
            self.assertTrue(result["ok"], result)
            ids.append(self._current_id())
        text = json.dumps(_legacy_spec(), ensure_ascii=False)
        for _ in range(2):
            result = self.svc.handle_command({"name": "open_text", "payload": {"text": text, "discard": True}})
            self.assertTrue(result["ok"], result)
            ids.append(self._current_id())
        self.assertTrue(all(len(item) == 16 for item in ids), ids)
        self.assertEqual(len(set(ids)), len(ids), ids)

        # Two copies saved from the same example therefore stay distinct projects.
        first, second = self.root / "first.json", self.root / "second.json"
        for target in (first, second):
            self.svc.handle_command({"name": "open_example", "payload": {"discard": True}})
            saved = self.svc._command_save({"_picked_save_path": str(target)}, save_as=True)
            self.assertTrue(saved["ok"], saved)
        first_id = json.loads(first.read_text(encoding="utf-8"))["project_id"]
        second_id = json.loads(second.read_text(encoding="utf-8"))["project_id"]
        self.assertNotEqual(first_id, second_id)

    def test_save_that_assigns_an_id_writes_it_back_to_the_document(self) -> None:
        path = self.root / "project.json"
        path.write_text(json.dumps(_legacy_spec(), indent=2) + "\n", encoding="utf-8")
        self._open(path)
        self.svc._document.spec.pop("project_id", None)
        saved = self.svc._command_save({}, save_as=False)
        self.assertTrue(saved["ok"], saved)
        on_disk = json.loads(path.read_text(encoding="utf-8"))["project_id"]
        self.assertEqual(self._current_id(), on_disk)
        self.assertFalse(self.svc._dirty)

    def test_project_with_utf8_bom_opens_and_saves_without_it(self) -> None:
        path = self.root / "bom.json"
        text = json.dumps({**_legacy_spec("温度"), "project_id": "bom-project-0001"}, ensure_ascii=False, indent=2) + "\n"
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))  # PowerShell 5 Set-Content -Encoding UTF8
        opened = self.svc.handle_command({"name": "open_file", "payload": {"path": str(path), "discard": True}})
        self.assertTrue(opened.get("result", opened)["ok"], opened.get("result", opened))
        self.assertEqual(self._title_text(), "温度")
        self.assertEqual(self._current_id(), "bom-project-0001")
        self.assertFalse(self.svc._dirty)

        # Browser file readers drop the BOM: the same file opened as text is not a conflicting copy.
        reopened = self.svc.handle_command({"name": "open_text", "payload": {"text": text, "path": str(path), "discard": True}})
        self.assertTrue(reopened.get("result", reopened)["ok"], reopened.get("result", reopened))

        edited = json.loads(json.dumps(self.svc._document.spec))
        edited["pages"][0]["widgets"][0]["text"] = "湿度"
        self.assertTrue(self._apply_dsl(edited)["ok"])
        saved = self.svc._command_save({}, save_as=False)
        self.assertTrue(saved["ok"], saved)
        raw = path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(json.loads(raw)["pages"][0]["widgets"][0]["text"], "湿度")


if __name__ == "__main__":
    unittest.main()
