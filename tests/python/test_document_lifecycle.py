#!/usr/bin/env python3
"""文件生命周期：原子写盘、指纹脏状态、打开校验顺序与恢复草稿。"""
from __future__ import annotations

import json
import tempfile
import time
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from application.document_lifecycle import (
    RecoveryStore,
    atomic_write_text,
    canonical_dsl_text,
    content_fingerprint,
)
from application.project_export import prepare_export
from application.editor_core import ProjectDocument, empty_project
from application.editor_service import EditorService


class AtomicWriteTests(unittest.TestCase):
    def test_atomic_write_replaces_and_keeps_original_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "中文工程.json"
            atomic_write_text(path, '{"a":1}\n')
            self.assertEqual(path.read_text(encoding="utf-8"), '{"a":1}\n')
            original = path.read_text(encoding="utf-8")

            def boom(src, dst):  # noqa: ANN001
                raise OSError("simulated replace failure")

            with mock.patch("application.document_lifecycle.os.replace", boom):
                with self.assertRaises(OSError):
                    atomic_write_text(path, '{"a":2}\n')
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertTrue(path.is_file())


class _RecordingHost:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    def set_project_assets(self, _assets) -> None:  # noqa: ANN001
        return

    def post_json(self, message: dict) -> None:
        self.messages.append(message)


class EditorLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.recovery_root = self.root / "recovery"
        patcher = mock.patch("application.editor_service.RecoveryStore")
        self.addCleanup(patcher.stop)
        self.RecoveryStoreMock = patcher.start()

        def factory(*_a, **_k):  # noqa: ANN001
            return RecoveryStore(root=self.recovery_root)

        self.RecoveryStoreMock.side_effect = factory
        self.service = EditorService()
        # 避免启动示例干扰：重置为空白。
        self.service._load_text(json.dumps(empty_project(), ensure_ascii=False, indent=2) + "\n", mark_saved=True)

    def tearDown(self) -> None:
        self.service.shutdown_lifecycle()
        self._tmp.cleanup()

    def test_open_and_first_edit_leave_saved_digest_to_recovery_and_reuse_it(self) -> None:
        service = self.service
        service._current_fingerprint()  # Populate the previous document's cache.
        project = {**empty_project(), "project": "未格式化", "lvgl_version": "8"}
        with mock.patch("application.document_lifecycle.canonical_dsl_text", wraps=canonical_dsl_text) as encode:
            service._load_text(json.dumps(project))
            original = service._document.spec
            self.assertIsNone(service._cached_spec_fingerprint)
            self.assertIs(service._saved_spec["pages"], original["pages"])
            self.assertTrue(service._flush_pending_edits()["ok"])
            for index, width in enumerate((400, 500)):
                service.handle_command({"name": "set_screen", "payload": {"width": width, "height": 240}})
                self.assertTrue(service._dirty)
                if index == 0:
                    encode.assert_not_called()
                self.assertTrue(service._recovery.flush_now())
                draft = service._recovery.load_draft(service._recovery.session_id)
                self.assertEqual(draft.document["screen"]["width"], width)
                self.assertEqual(draft.saved_fingerprint, content_fingerprint(canonical_dsl_text(original)))
                self.assertEqual(encode.call_count, 2 + index)  # One saved root plus each edited revision.

    def test_clean_close_needs_no_digest(self) -> None:
        service = self.service
        with mock.patch("application.document_lifecycle.canonical_dsl_text", wraps=canonical_dsl_text) as encode:
            service._load_text(json.dumps(empty_project()))
            self.assertTrue(service._command_request_close({"close_request_id": "1"})["allow"])
            encode.assert_not_called()

    def test_dsl_only_draft_reuses_document_digest_on_shutdown(self) -> None:
        other = EditorService()
        try:
            other._load_text(json.dumps(empty_project()))
            original = other._document.spec
            other._import_json_from_text("{broken")
        finally:
            with mock.patch("application.document_lifecycle.canonical_dsl_text", wraps=canonical_dsl_text) as encode:
                other.shutdown_lifecycle()
        self.assertEqual(encode.call_count, 1)
        result = self.service._command_restore_recovery({"session_id": other._recovery.session_id})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.service._dsl_draft, "{broken")
        self.assertEqual(self.service._saved_fingerprint, content_fingerprint(canonical_dsl_text(original)))
        self.service._dsl_draft = None
        self.service._refresh_dirty_from_baseline()
        self.assertFalse(self.service._dirty)

    def test_equal_values_with_different_json_still_count_as_edits(self) -> None:
        original = self.service._document.spec
        for changed in (dict(reversed(original.items())), {**original, "screen": {**original["screen"], "width": 320.0}}):
            self.assertEqual(changed, original)
            self.service._document.replace(changed)
            self.service._refresh_dirty_from_baseline()
            self.assertTrue(self.service._dirty)
            self.service._document.replace(json.loads(canonical_dsl_text(original)))
            self.service._refresh_dirty_from_baseline()
            self.assertFalse(self.service._dirty)

    def test_save_roundtrip_and_dirty_baseline(self) -> None:
        path = self.root / "demo.json"
        self.service._document_path = path
        self.service._capture_save_baseline(path=path)
        self.assertFalse(self.service._dirty)

        spec = self.service._document.spec
        spec["project"] = "changed"
        self.service._write_spec_to_editor(spec)
        self.assertTrue(self.service._dirty)

        result = self.service._command_save({"force_overwrite": True}, save_as=False)
        self.assertTrue(result.get("ok"))
        self.assertFalse(self.service._dirty)
        loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded.get("project"), "changed")

        # 撤销回已保存内容后应为已保存（这里直接写回保存基线内容）。
        self.service._write_spec_to_editor(loaded)
        # 内容与基线相同
        self.service._refresh_dirty_from_baseline()
        self.assertFalse(self.service._dirty)

    def test_undo_after_edit_during_save_compares_to_the_root_written_to_disk(self) -> None:
        from application.project_assets import AssetIntents
        path = self.root / "during_save.json"
        service = self.service
        publish = AssetIntents.publish

        def edit_during_publish(intents, **kwargs):
            service._push_history()
            service._write_spec_to_editor({**service._document.spec, "project": "newer"})
            return publish(intents, **kwargs)

        with mock.patch.object(AssetIntents, "publish", edit_during_publish):
            result = service._command_save({"_picked_save_path": str(path)}, save_as=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["dirty"])
        self.assertEqual(service._document.spec["project"], "newer")
        service._undo_edit()
        self.assertEqual(service._document.spec, json.loads(path.read_text(encoding="utf-8")))
        self.assertFalse(service._dirty)
        service._redo_edit()
        self.assertTrue(service._dirty)

    def test_open_bad_json_keeps_current_document(self) -> None:
        before = json.loads(canonical_dsl_text(self.service._document.spec))
        before_ids = [w.get("id") for w in (before.get("pages") or [{}])[0].get("widgets") or []]
        result = self.service._command_open_text({"text": "{not-json", "discard": True})
        self.assertFalse(result.get("ok"))
        after = self.service._document.spec
        after_ids = [w.get("id") for w in (after.get("pages") or [{}])[0].get("widgets") or []]
        self.assertEqual(after.get("project"), before.get("project"))
        self.assertEqual(after_ids, before_ids)

    def test_open_qt_project_keeps_the_current_document_and_source_file(self) -> None:
        previous = self.root / "existing.json"
        self.assertTrue(self.service._command_save({"_picked_save_path": str(previous)}, save_as=True)["ok"])
        before = self.service._document
        example = Path(__file__).resolve().parents[2] / "examples" / "multi_page.json"
        path = self.root / example.name
        raw = example.read_bytes()
        path.write_bytes(raw)
        for result in (
            self.service._command_open_file({"path": str(path)}),
            self.service._command_open_text({"text": raw.decode()}),
            self.service._command_open_text({"text": raw.decode(), "path": str(path)}),
            self.service._command_open_text({"text": '{"format":1,"lvgl":"9.5.0","initialPage":"home"}'}),
        ):
            self.assertFalse(result["ok"], result)
            self.assertIn("LVGL", result["error"])
            self.assertIs(self.service._document, before)
            self.assertEqual(self.service._document_path, previous)
        self.assertTrue(self.service._command_save({}, save_as=False)["ok"])
        self.assertEqual(path.read_bytes(), raw)

    def test_component_group_ungroup_and_reorder_commit_to_the_definition(self) -> None:
        children = [
            {"id": "panel", "type": "container", "x": 20, "y": 15, "width": 150, "height": 70},
            {"id": "a", "type": "label", "parent": "panel", "x": 6, "y": 8, "width": 30, "height": 18},
            {"id": "b", "type": "label", "parent": "panel", "x": 48, "y": 8, "width": 30, "height": 18},
        ]
        project = {**empty_project(), "initial_page": "main",
                   "components": [{"name": "card", "width": 200, "height": 100, "widgets": children}],
                   "pages": [{"name": "main", "widgets": [
                       {"id": "item", "type": "component", "component": "card", "width": 200, "height": 100},
                   ]}]}
        service = self.service
        service._load_text(json.dumps(project))
        service.enter_component_scope("item")
        service._select_ids(["a", "b"])
        service._group_selected()
        grouped = service._document.spec["components"][0]["widgets"]
        self.assertEqual([item["id"] for item in grouped], ["panel", "a", "b", "group"])
        self.assertEqual((grouped[3]["parent"], grouped[3]["x"], grouped[3]["y"]), ("panel", 6, 8))
        self.assertEqual(grouped[1]["parent"], "group")
        self.assertEqual(service._document.spec["pages"], project["pages"])
        service._ungroup_selected()
        self.assertEqual(service._document.spec["components"][0]["widgets"], children)
        service._select_ids(["a"])
        service._reorder_sibling(to_front=True)
        reordered = service._document.spec["components"][0]["widgets"]
        self.assertEqual([item["id"] for item in reordered], ["panel", "b", "a"])
        service._reorder_sibling(to_front=True)
        self.assertEqual(len(service._history), 3)
        for expected in (children, grouped, children):
            service._undo_edit()
            self.assertEqual(service._document.spec["components"][0]["widgets"], expected)
        self.assertFalse(service._dirty)

    def test_second_recovery_requires_explicit_discard_before_consuming_source(self) -> None:
        for name in ("first", "second"):
            draft = RecoveryStore(session_id=name, root=self.recovery_root)
            draft.schedule(document={**empty_project(), "project": name}, dsl_draft=None,
                           document_path=None, current_page="main", dirty=True, saved_fingerprint=None)
            self.assertTrue(draft.flush_now())
        service = self.service
        service._recovery_prompt = service._recovery.list_recoverable_sessions()
        self.assertTrue(service._command_restore_recovery({"session_id": "first"})["recovery_persisted"])
        request = {"session_id": "second"}
        blocked = service._command_restore_recovery(request)
        self.assertEqual(blocked.get("needs_confirm"), "dirty")
        self.assertFalse(blocked["ok"])
        self.assertEqual(service._document.spec["project"], "first")
        store = service._recovery
        self.assertEqual(store.load_draft(store.session_id).document["project"], "first")
        self.assertEqual(store.load_draft("second").document["project"], "second")
        self.assertEqual([row["session_id"] for row in service._recovery_prompt], ["second"])
        self.assertTrue(service._command_restore_recovery({**request, "discard": True})["ok"])
        self.assertEqual(service._document.spec["project"], "second")

    def test_discard_close_does_not_require_writable_recovery_storage(self) -> None:
        service = self.service
        service.handle_command({"name": "set_screen", "payload": {"width": 410, "height": 240}})
        request = {"close_request_id": "discard"}
        with mock.patch.object(service._recovery, "_write_payload", side_effect=OSError("disk full")) as write:
            self.assertFalse(service._recovery.flush_now())
            self.assertEqual(service._command_request_close(request)["needs_confirm"], "dirty")
            self.assertTrue(service._command_confirm_close({**request, "action": "discard"})["allow"])
            self.assertTrue(service._recovery.flush_now())
            write.assert_called_once()
        self.assertTrue((service._recovery.session_dir / "clean_shutdown").exists())

    def test_external_conflict_requires_force(self) -> None:
        path = self.root / "conflict.json"
        atomic_write_text(path, canonical_dsl_text(empty_project()))
        self.service._load_text(path.read_text(encoding="utf-8"), path=path, mark_saved=True)
        # 外部修改
        external = empty_project()
        external["project"] = "external"
        atomic_write_text(path, canonical_dsl_text(external))
        self.service._document.spec["project"] = "local-edit"
        self.service._write_spec_to_editor(self.service._document.spec)
        blocked = self.service._command_save({}, save_as=False)
        self.assertTrue(blocked.get("conflict"))
        forced = self.service._command_save({"force_overwrite": True}, save_as=False)
        self.assertTrue(forced.get("ok"))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")).get("project"), "local-edit")

    def test_external_binary_replacement_is_not_treated_as_an_absent_document(self) -> None:
        path = self.root / "external.json"
        path.write_bytes(canonical_dsl_text(empty_project()).encode())
        self.assertTrue(self.service._command_open_file({"path": str(path)})["ok"])
        replacement = b"\xff\xfe\x00"
        path.write_bytes(replacement)
        result = self.service._command_save({}, save_as=False)
        self.assertTrue(result["conflict"])
        self.assertEqual(path.read_bytes(), replacement)

    def test_generate_can_override_sdk_without_changing_the_project(self) -> None:
        folder = self.root / "delivery"
        original = self.service.read_spec()
        revision = self.service._document.revision
        for override in (None, "8.4.0", "9.5.0"):
            release = override or "9.5.0"
            result = self.service.handle_command({"name": "generate", "payload": {
                "folder": str(folder), **({"lvgl_release": override} if override else {}),
            }})["result"]
            self.assertTrue(result["ok"], result)
            manifest = json.loads((folder / "ui_manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["lvgl_release"], release)
            self.assertEqual(manifest["lvgl_version"], release[0])
            fonts = [p for p in manifest["generated_files"] if p.startswith("dependencies/fonts/") and p.endswith(".c")]
            self.assertTrue(fonts)
            cmake = (folder / "CMakeLists.txt").read_text("utf-8")
            for font in fonts:
                self.assertTrue((folder / font).is_file())
                self.assertIn(font, cmake)
            self.assertEqual((folder / "ui_lvgl8.h").exists(), release == "8.4.0")
        manifest_path = folder / "ui_manifest.json"
        previous = manifest_path.read_bytes()
        invalid = self.service.handle_command({"name": "generate", "payload": {
            "folder": str(folder), "lvgl_release": "8.99.0",
        }})["result"]
        self.assertFalse(invalid["ok"])
        self.assertIn("8.99.0", invalid["error"])
        self.assertEqual(manifest_path.read_bytes(), previous)
        self.assertEqual(self.service.read_spec(), original)
        self.assertEqual(self.service._document.revision, revision)
        self.assertFalse(self.service._dirty)

    def test_edit_during_export_does_not_publish_a_stale_revision(self) -> None:
        folder = self.root / "delivery"
        self.assertTrue(self.service.generate_files(str(folder))["ok"])
        before = {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        staged, release = threading.Event(), threading.Event()

        @contextmanager
        def pause_after_generation(*args, **kwargs):
            with prepare_export(*args, **kwargs) as delivery:
                staged.set()
                if not release.wait(10):
                    raise RuntimeError("test edit did not complete during staging")
                yield delivery

        results = []
        self.service.bind_ui(lambda message: results.append(message["result"]) if message["type"] == "command_result" else None)
        with mock.patch("application.project_io.prepare_export", pause_after_generation):
            self.service.handle_command({"name": "generate", "payload": {"request_id": "export", "folder": str(folder)}})
            worker = self.service._generate_thread
            try:
                self.assertTrue(staged.wait(5))
                self.service.handle_command({"name": "set_screen", "payload": {"width": 400, "height": 240}})
            finally:
                release.set()
                worker.join(10)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["request_id"], "export")
        self.assertTrue(results[0]["conflict"])
        self.assertFalse(results[0]["ok"])
        self.assertEqual(before, {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()})

    def test_recovered_draft_does_not_overwrite_an_external_edit_on_close(self) -> None:
        path = self.root / "work.json"
        saved = canonical_dsl_text(empty_project())
        path.write_bytes(saved.encode("utf-8"))
        draft = RecoveryStore(session_id="old", root=self.recovery_root)
        draft.schedule(document={**empty_project(), "project": "draft"}, dsl_draft=None,
                       document_path=path, current_page="main", dirty=True,
                       saved_fingerprint=content_fingerprint(saved), disk_fingerprint=content_fingerprint(saved))
        self.assertTrue(draft.flush_now())
        external = canonical_dsl_text({**empty_project(), "project": "external"}).encode()
        path.write_bytes(external)
        self.assertTrue(self.service._command_restore_recovery({"session_id": "old"})["ok"])
        self.assertEqual(self.service._command_request_close({"close_request_id": "1"})["needs_confirm"], "dirty")
        close = self.service._command_confirm_close({"action": "save", "close_request_id": "1"})
        self.assertTrue(close["conflict"])
        self.assertFalse(close["allow"])
        self.assertTrue(self.service._dirty)
        self.assertEqual(path.read_bytes(), external)

    def test_stale_dsl_draft_is_preserved_without_saving_it(self) -> None:
        path = self.root / "project.json"
        original = canonical_dsl_text(empty_project()).encode()
        path.write_bytes(original)
        self.assertTrue(self.service._command_open_file({"path": str(path)})["ok"])
        revision = self.service._document.revision
        self.service.handle_command({"name": "set_screen", "payload": {"width": 400, "height": 240}})
        draft = canonical_dsl_text({**empty_project(), "project": "older selection"})
        self.assertEqual(self.service._command_request_close({"close_request_id": "2"})["needs_confirm"], "dirty")
        close = self.service._command_confirm_close({"action": "save", "close_request_id": "2", "dsl_text": draft,
                                                    "dsl_base_revision": revision, "dsl_user_edited": True})
        self.assertFalse(close["allow"])
        self.assertEqual(self.service._dsl_draft, draft)
        self.assertFalse(self.service._command_save({}, save_as=False)["ok"])
        self.assertEqual(self.service._document.spec["screen"]["width"], 400)
        self.assertEqual(path.read_bytes(), original)

    def test_late_or_changed_close_cannot_discard_the_current_draft(self) -> None:
        self.service.handle_command({"name": "set_screen", "payload": {"width": 400, "height": 240}})
        for close_id in ("1", "2"):
            self.assertEqual(self.service._command_request_close({"close_request_id": close_id})["needs_confirm"], "dirty")
        self.assertFalse(self.service._command_confirm_close({"close_request_id": "1", "action": "discard"})["allow"])
        self.service.handle_command({"name": "set_screen", "payload": {"width": 500, "height": 240}})
        self.assertFalse(self.service._command_confirm_close({"close_request_id": "2", "action": "discard"})["allow"])
        self.assertTrue(self.service._recovery.flush_now())
        draft = self.service._recovery.load_draft(self.service._recovery.session_id)
        self.assertEqual(draft.document["screen"]["width"], 500)
        self.assertFalse((self.service._recovery.session_dir / "clean_shutdown").exists())

    def _host_command(self, host: "_RecordingHost", name: str, **payload) -> dict:
        host.messages.clear()
        self.service.handle_host_message({"type": "command", "name": name, "payload": {"request_id": name, **payload}})
        return next(m["result"] for m in host.messages if m.get("type") == "command_result")

    def test_save_and_exit_of_an_untitled_project_saves_through_the_host_dialog(self) -> None:
        # The kernel never opens a file dialog: for 保存并退出 on an untitled project
        # the page first runs the normal Save (the host adds its dialog's choice),
        # then confirm_close saves to that file and lets the window close.
        host = _RecordingHost()
        self.service.attach_host(host)
        self.service.handle_command({"name": "set_screen", "payload": {"width": 400, "height": 240}})
        self.assertIsNone(self.service._document_path)
        clean_mark = self.service._recovery.session_dir / "clean_shutdown"

        self.assertEqual(self._host_command(host, "request_close", close_request_id="1")["needs_confirm"], "dirty")
        unpicked = self._host_command(host, "confirm_close", close_request_id="1", action="save")
        self.assertFalse(unpicked["allow"])
        self.assertTrue(unpicked.get("needs_file_dialog"), unpicked)
        self.assertFalse([m for m in host.messages if m.get("name") == "allow_close"])
        self.assertFalse(clean_mark.exists())

        path = self.root / "untitled.json"
        self.assertEqual(self._host_command(host, "request_close", close_request_id="2")["needs_confirm"], "dirty")
        saved = self._host_command(host, "save", need_file_dialog=True, _picked_save_path=str(path))
        self.assertTrue(saved["ok"], saved)
        closed = self._host_command(host, "confirm_close", close_request_id="2", action="save")
        self.assertTrue(closed["allow"], closed)
        self.assertEqual([m["request_id"] for m in host.messages if m.get("name") == "allow_close"], ["2"])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["screen"]["width"], 400)
        self.assertFalse(self.service._dirty)
        self.assertTrue(clean_mark.exists())

    def test_page_keys_outside_the_payload_cannot_pick_a_file(self) -> None:
        # The host adds a dialog's choice only inside "payload". handle_command reads
        # the top level when the payload is missing or empty, so a page script must
        # not get a file written there by putting _picked_* next to it.
        host = _RecordingHost()
        self.service.attach_host(host)
        self.service.handle_command({"name": "set_screen", "payload": {"width": 400, "height": 240}})
        target = self.root / "forged"
        for message in (
            {"type": "command", "name": "save", "_picked_save_path": str(target / "top_level.json")},
            {"type": "command", "name": "save_text", "payload": {}, "_picked_save_path": str(target / "empty.json")},
            {"type": "command", "name": "save_as", "payload": None, "_picked_save_path": str(target / "none.json")},
            {"type": "command", "name": "pack_project", "payload": {}, "_picked_archive_dst": str(target / "x.lvglproj.zip")},
        ):
            with self.subTest(name=message["name"], payload=message.get("payload", "missing")):
                host.messages.clear()
                self.service.handle_host_message(message)
                self.assertIsNone(self.service._document_path)
        self.assertFalse(target.exists())
        self.assertTrue(self.service._dirty)
        # The host's own choice, inside the payload, still saves.
        picked = self.root / "picked.json"
        self.assertTrue(self._host_command(host, "save", _picked_save_path=str(picked))["ok"])
        self.assertEqual(self.service._document_path, picked.absolute())

    def test_desktop_host_requires_authorized_paths_for_open_and_export(self) -> None:
        host = _RecordingHost()
        service = self.service
        service.attach_host(host)
        service._save_workspace_settings = mock.Mock()
        service.recent_projects = []
        path = self.root / "demo.json"
        text = canonical_dsl_text(empty_project())
        path.write_text(text, encoding="utf-8")
        target = str(self.root / "firmware")
        self.assertFalse(self._host_command(host, "open_file", path=str(path))["ok"])
        self.assertFalse(self._host_command(host, "open_recent", path=str(path))["ok"])
        self.assertTrue(self._host_command(host, "open_text", text=text, path=str(path))["ok"])
        self.assertIsNone(service._document_path)
        self.assertTrue(self._host_command(host, "open_file", _picked_open_path=str(path))["ok"])
        self.assertEqual(service._document_path, path)
        self.assertTrue(self._host_command(host, "open_recent", path=str(path))["ok"])
        self.assertFalse(self._host_command(host, "generate", folder=target)["ok"])
        self.assertFalse(self._host_command(host, "regenerate_last", folder=target)["ok"])
        self.assertFalse(Path(target).exists())
        with mock.patch.object(service, "_start_generate_async", return_value={"ok": True}) as generate:
            self.assertTrue(self._host_command(host, "generate", folder="wrong", _picked_output_folder=target)["ok"])
            self.assertEqual(generate.call_args.args[0]["folder"], target)

    def test_recovery_serial_write_and_restore(self) -> None:
        store = RecoveryStore(root=self.recovery_root)
        other = RecoveryStore(session_id="deadbeef", root=self.recovery_root)
        other.schedule(
            document=empty_project(),
            dsl_draft='{"broken"',
            document_path=str(self.root / "x.json"),
            current_page="main",
            dirty=True,
            saved_fingerprint="abc",
            idle_sec=0.01,
        )
        other.flush_now()
        sessions = store.list_recoverable_sessions()
        self.assertTrue(any(item["session_id"] == "deadbeef" for item in sessions))

        result = self.service._command_restore_recovery({"session_id": "deadbeef"})
        self.assertTrue(result.get("ok"))
        self.assertTrue(self.service._dirty)
        self.assertEqual(self.service._dsl_draft, '{"broken"')


class RecoveryStoreTimingTests(unittest.TestCase):
    def test_failed_write_retries_without_further_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp))
            original = store._write_payload
            retried = threading.Event()

            def write(payload):
                if attempt.call_count == 1:
                    raise OSError("temporary failure")
                original(payload)
                retried.set()

            with mock.patch.object(store, "_write_payload", side_effect=write) as attempt:
                store.schedule(document=empty_project(), dsl_draft=None, document_path=None,
                               current_page="main", dirty=True, saved_fingerprint=None,
                               idle_sec=10, max_interval_sec=0.1)
                self.assertFalse(store.flush_now())
                self.assertTrue(retried.wait(2))
                self.assertTrue(store.flush_now())
                self.assertEqual(attempt.call_count, 2)
                self.assertEqual(store.load_draft(store.session_id).document, empty_project())

    def test_draft_encodes_each_scheduled_revision_once_and_preserves_format(self) -> None:
        class CountedWidget(dict):
            reads = 0

            def items(self):
                CountedWidget.reads += 1
                return super().items()

        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp), session_id="snapshot")
            document = ProjectDocument(empty_project())
            document.spec["pages"][0]["widgets"].append(CountedWidget(text='中"\n\\{}'))
            draft = '{"document":\r\n"未完成'
            options = dict(dsl_draft=draft, document_path="中文.json", current_page="main",
                           dirty=True, saved_fingerprint=None, idle_sec=60)
            store.schedule(document=document.spec, **options)
            document.transact([{"op": "replace", "path": "/pages/0/widgets/0/text", "value": "新"}])
            CountedWidget.reads = 0  # Only count the writer, excluding copy-on-write during the edit.
            self.assertTrue(store.flush_now())
            self.assertEqual(CountedWidget.reads, 1)
            store.schedule(document=document.spec, **options)
            self.assertTrue(store.flush_now())
            for filename, expected in (("draft.prev.json", '中"\n\\{}'), ("draft.json", "新")):
                text = (store.session_dir / filename).read_text(encoding="utf-8")
                data = json.loads(text)
                self.assertEqual(text, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
                self.assertEqual(data["document"]["pages"][0]["widgets"][0]["text"], expected)
                self.assertEqual(data["dsl_draft"], draft)
                self.assertEqual(data["content_fingerprint"], content_fingerprint(canonical_dsl_text(data["document"])))

    def test_continuous_edits_flush_during_input(self) -> None:
        """截止定时器不可被后续输入推迟：持续编辑期间必须落盘。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp), session_id="burst")
            max_interval = 0.12
            draft = store.session_dir / "draft.json"
            seen = False
            end = time.monotonic() + max_interval * 5
            i = 0
            while time.monotonic() < end:
                doc = empty_project()
                doc["project"] = f"v{i}"
                store.schedule(
                    document=doc,
                    dsl_draft=None,
                    document_path=None,
                    current_page="main",
                    dirty=True,
                    saved_fingerprint="x",
                    idle_sec=30.0,
                    max_interval_sec=max_interval,
                )
                if draft.is_file():
                    seen = True
                    break
                time.sleep(0.01)
                i += 1
            # Join the writer and cancel pending timers before TempDirectory cleanup.
            # `seen` still records the deadline result before this explicit flush.
            store.flush_now()
            self.assertTrue(seen, "持续高频编辑期间应在最大间隔后写出 draft.json")
            data = json.loads(draft.read_text(encoding="utf-8"))
            self.assertTrue(str(data["document"]["project"]).startswith("v"))

    def test_flush_now_waits_for_inflight_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp), session_id="wait")
            release = threading.Event()
            started = threading.Event()
            original = store._write_payload

            def slow_write(payload):  # noqa: ANN001
                started.set()
                release.wait(timeout=2.0)
                original(payload)

            store._write_payload = slow_write  # type: ignore[method-assign]
            doc = empty_project()
            doc["project"] = "persisted"
            store.schedule(
                document=doc, dsl_draft=None, document_path=None,
                current_page="main", dirty=True, saved_fingerprint=None, idle_sec=60,
            )
            done = threading.Event()

            def runner() -> None:
                store.flush_now()
                done.set()

            threading.Thread(target=runner, daemon=True).start()
            self.assertTrue(started.wait(timeout=1.0))
            self.assertFalse(done.is_set(), "写盘未完成时 flush_now 不得返回")
            release.set()
            self.assertTrue(done.wait(timeout=2.0))
            data = json.loads((store.session_dir / "draft.json").read_text(encoding="utf-8"))
            self.assertEqual(data["document"]["project"], "persisted")

    def test_flush_now_reports_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp), session_id="timeout")
            release = threading.Event()

            def slow_write(_payload):  # noqa: ANN001
                release.wait(timeout=2.0)

            store._write_payload = slow_write  # type: ignore[method-assign]
            store.schedule(
                document=empty_project(), dsl_draft=None, document_path=None,
                current_page="main", dirty=True, saved_fingerprint=None, idle_sec=60,
            )
            worker = threading.Thread(target=lambda: store.flush_now(), daemon=True)
            worker.start()
            time.sleep(0.05)
            self.assertFalse(store.flush_now(timeout_sec=0.05))
            release.set()
            worker.join(timeout=2.0)

    def test_out_of_order_writes_keep_newest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp), session_id="race")
            release_old = threading.Event()
            started_old = threading.Event()
            original = store._write_payload

            def slow_then_write(payload):  # noqa: ANN001
                marker = (payload.get("document") or {}).get("project")
                if marker == "old":
                    started_old.set()
                    release_old.wait(timeout=2.0)
                original(payload)

            store._write_payload = slow_then_write  # type: ignore[method-assign]
            old_doc = empty_project()
            old_doc["project"] = "old"
            new_doc = empty_project()
            new_doc["project"] = "new"
            store.schedule(
                document=old_doc, dsl_draft=None, document_path=None,
                current_page="main", dirty=True, saved_fingerprint=None, idle_sec=60,
            )
            # 启动旧版本写入但卡住
            t_old = threading.Thread(target=store.flush_now, daemon=True)
            t_old.start()
            self.assertTrue(started_old.wait(timeout=1.0))
            store.schedule(
                document=new_doc, dsl_draft=None, document_path=None,
                current_page="main", dirty=True, saved_fingerprint=None, idle_sec=60,
            )
            t_new = threading.Thread(target=store.flush_now, daemon=True)
            t_new.start()
            # 先让新写入有机会拿到更新 pending；再放行旧写入
            time.sleep(0.05)
            release_old.set()
            t_old.join(timeout=2.0)
            t_new.join(timeout=2.0)
            # 确保最终落盘最新
            store.flush_now()
            data = json.loads((store.session_dir / "draft.json").read_text(encoding="utf-8"))
            self.assertEqual(data["document"]["project"], "new")

    def test_clear_waits_for_inflight_write_and_does_not_resurrect_draft(self) -> None:
        """保存清理不能被并发的旧恢复写盘重新创建。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(root=Path(tmp), session_id="clear-race")
            release = threading.Event()
            started = threading.Event()
            original = store._write_payload

            def slow_write(payload):  # noqa: ANN001
                started.set()
                release.wait(timeout=2.0)
                original(payload)

            store._write_payload = slow_write  # type: ignore[method-assign]
            doc = empty_project()
            doc["project"] = "stale"
            fingerprint = content_fingerprint(canonical_dsl_text(doc))
            store.schedule(
                document=doc, dsl_draft=None, document_path=None,
                current_page="main", dirty=True, saved_fingerprint=None, idle_sec=60,
            )
            writer = threading.Thread(target=store.flush_now, daemon=True)
            writer.start()
            self.assertTrue(started.wait(timeout=1.0))
            cleaner = threading.Thread(target=lambda: store.clear_if_matches(fingerprint), daemon=True)
            cleaner.start()
            time.sleep(0.05)
            self.assertTrue(cleaner.is_alive(), "清理应等待在途写盘完成")
            release.set()
            writer.join(timeout=2.0)
            cleaner.join(timeout=2.0)
            self.assertFalse(cleaner.is_alive())
            self.assertFalse((store.session_dir / "draft.json").exists())

    def test_corrupt_primary_falls_back_to_prev(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RecoveryStore(root=root, session_id="viewer")
            folder = root / "broken"
            folder.mkdir(parents=True)
            good = empty_project()
            good["project"] = "from-prev"
            prev = {
                "format_version": 1,
                "session_id": "broken",
                "document_path": None,
                "content_fingerprint": "x",
                "document": good,
                "dsl_draft": None,
                "current_page": "main",
                "timestamp": time.time(),
                "dirty": True,
            }
            (folder / "draft.json").write_text("{not-json", encoding="utf-8")
            (folder / "draft.prev.json").write_text(json.dumps(prev), encoding="utf-8")
            sessions = store.list_recoverable_sessions()
            self.assertTrue(any(item["session_id"] == "broken" for item in sessions))
            draft = store.load_draft("broken")
            self.assertEqual(draft.document.get("project"), "from-prev")

    def test_unreadable_recovery_entry_is_skipped_on_permission_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RecoveryStore(root=root, session_id="viewer")
            locked = root / "locked"
            locked.mkdir(parents=True)
            locked_draft = locked / "draft.json"
            locked_draft.write_text("{}", encoding="utf-8")

            good_dir = root / "good"
            good_dir.mkdir(parents=True)
            good_doc = empty_project()
            good_doc["project"] = "readable"
            (good_dir / "draft.json").write_text(json.dumps({
                "format_version": 1,
                "session_id": "good",
                "document_path": None,
                "content_fingerprint": "ok",
                "document": good_doc,
                "dsl_draft": None,
                "current_page": "main",
                "timestamp": time.time(),
                "dirty": True,
            }), encoding="utf-8")

            orig_is_file = Path.is_file

            def guarded_is_file(self_path: Path) -> bool:
                if self_path == locked_draft:
                    raise PermissionError(13, "Access is denied", str(self_path))
                return orig_is_file(self_path)

            with mock.patch.object(Path, "is_file", guarded_is_file):
                sessions = store.list_recoverable_sessions()
            self.assertEqual([item["session_id"] for item in sessions], ["good"])

    def test_malformed_recovery_metadata_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RecoveryStore(root=root, session_id="viewer")
            broken = root / "broken"
            broken.mkdir(parents=True)
            (broken / "draft.json").write_text(json.dumps({
                "document": {"project": "bad"}, "timestamp": "not-a-number",
            }), encoding="utf-8")
            self.assertEqual(store.list_recoverable_sessions(), [])

    def test_recovery_session_id_cannot_escape_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RecoveryStore(root=root, session_id="viewer")
            outside = root.parent / "outside-recovery-check"
            outside.mkdir(exist_ok=True)
            marker = outside / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            try:
                with self.assertRaises(ValueError):
                    store.delete_session(str(Path("..") / outside.name))
                with self.assertRaises(ValueError):
                    store.load_draft(str(Path("..") / outside.name))
                self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            finally:
                marker.unlink(missing_ok=True)
                outside.rmdir()

    def test_ignore_sessions_persist_across_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            writer = RecoveryStore(root=root, session_id="alive")
            other = RecoveryStore(session_id="oldsess", root=root)
            other.schedule(
                document=empty_project(),
                dsl_draft=None,
                document_path=None,
                current_page="main",
                dirty=True,
                saved_fingerprint=None,
                idle_sec=0.01,
            )
            other.flush_now()
            self.assertTrue(any(item["session_id"] == "oldsess" for item in writer.list_recoverable_sessions()))
            writer.ignore_sessions(["oldsess"])
            self.assertFalse(any(item["session_id"] == "oldsess" for item in writer.list_recoverable_sessions()))


if __name__ == "__main__":
    unittest.main()
