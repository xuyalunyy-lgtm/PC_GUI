"""Batch 4: outermost lock timing with throttled warnings, request_code copies outside the lock, bounded crash log."""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import application.editor_core as editor_core
import application.editor_service as editor_service
from application.document_lifecycle import RecoveryStore


class _ServiceCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        for patcher in (
            mock.patch.object(editor_service, "SETTINGS_PATH", root / "settings.json"),
            mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=root / "rec")),
            mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.svc = editor_service.EditorService()
        self.addCleanup(setattr, self.svc, "_closing", True)


class LockTimingTests(_ServiceCase):
    def _samples(self) -> int:
        return int(self.svc.runtime_metrics().get("backend", {}).get("command_lock_ms", {}).get("count", 0))

    def test_nested_acquisitions_count_once_and_cover_the_outer_hold(self) -> None:
        before = self._samples()
        recorded: list[float] = []
        original = self.svc._record_runtime_metric

        def spy(name, value):
            if name == "command_lock_ms":
                recorded.append(value)
            return original(name, value)

        with mock.patch.object(self.svc, "_record_runtime_metric", side_effect=spy):
            with self.svc._timed_command_lock("outer"):
                time.sleep(0.03)
                with self.svc._timed_command_lock("inner"):
                    pass
        self.assertEqual(len(recorded), 1, "the re-entrant inner hold is part of the outer one")
        self.assertGreaterEqual(recorded[0], 25.0)
        self.assertGreaterEqual(self._samples(), before)

    def test_slow_holds_of_one_command_are_logged_at_most_every_10_seconds(self) -> None:
        clock = [1000.0]
        with mock.patch.object(editor_service.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(self.svc.logger, "warning") as warning:
            for _ in range(5):
                self.svc._note_slow_lock("apply_properties", 80.0)
            self.assertEqual(warning.call_count, 1)
            clock[0] += 11.0
            self.svc._note_slow_lock("apply_properties", 120.0)
            self.assertEqual(warning.call_count, 2)
            args = warning.call_args.args
            self.assertEqual(args[1:], ("apply_properties", 120.0, 5, 120.0), "4 suppressed + this one, worst 120 ms")
            self.svc._note_slow_lock("save", 60.0)  # another command is not throttled by the first
            self.assertEqual(warning.call_count, 3)

    def test_host_dispatch_is_timed_under_its_own_label(self) -> None:
        labels: list[str] = []
        original = self.svc._timed_command_lock

        def spy(label="command"):
            labels.append(label)
            return original(label)

        host = mock.Mock()
        self.svc._canvas_host = host
        with mock.patch.object(self.svc, "_timed_command_lock", side_effect=spy):
            self.svc.handle_host_message({"type": "command", "name": "select", "payload": {"ids": []}})
        self.assertEqual(labels[0], "host:select")


class RequestCodeCopyTests(_ServiceCase):
    def test_document_is_copied_by_the_worker_not_under_the_lock(self) -> None:
        import application.ui_projection as ui_projection

        holding: list[bool] = []

        def watched_deepcopy(value, *args, **kwargs):
            if value is self.svc._document.spec:
                holding.append(self.svc._command_lock._is_owned())  # noqa: SLF001
            return ui_projection_copy(value, *args, **kwargs)

        ui_projection_copy = ui_projection.copy.deepcopy
        captured: dict = {}

        def fake_generate(snapshot, root, resources=None):
            captured["snapshot"] = snapshot
            return []

        done = threading.Event()
        self.svc._on_ui = lambda message: done.set() if message.get("type") == "command_result" else None
        with mock.patch.object(ui_projection.copy, "deepcopy", side_effect=watched_deepcopy), \
                mock.patch.object(self.svc, "_codegen_generate", side_effect=fake_generate):
            result = self.svc.handle_command({"name": "request_code", "payload": {"request_id": "r1"}})
            self.assertTrue(result.get("_defer_command_result"))
            self.assertTrue(done.wait(10))
        self.assertEqual(holding, [False], "the copy happens once, outside the command lock")
        self.assertIsNot(captured["snapshot"], self.svc._document.spec)
        self.assertEqual(captured["snapshot"], self.svc._document.spec)


class CrashLogRotationTests(unittest.TestCase):
    def test_a_large_crash_log_is_rotated_and_old_ones_shift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "crash_traceback.log"
            log.write_text("x" * 50, encoding="utf-8")
            editor_core._rotate_crash_log(log, max_bytes=100)
            self.assertTrue(log.is_file(), "a small log is kept in place")

            log.write_text("a" * 150, encoding="utf-8")
            editor_core._rotate_crash_log(log, max_bytes=100)
            self.assertFalse(log.exists())
            self.assertEqual(log.with_name(log.name + ".1").read_text(encoding="utf-8"), "a" * 150)

            log.write_text("b" * 150, encoding="utf-8")
            editor_core._rotate_crash_log(log, max_bytes=100)
            self.assertEqual(log.with_name(log.name + ".1").read_text(encoding="utf-8"), "b" * 150)
            self.assertEqual(log.with_name(log.name + ".2").read_text(encoding="utf-8"), "a" * 150)

            log.write_text("c" * 150, encoding="utf-8")
            editor_core._rotate_crash_log(log, max_bytes=100)
            self.assertFalse(log.with_name(log.name + ".3").exists(), "only two rotated files are kept")
            self.assertEqual(log.with_name(log.name + ".2").read_text(encoding="utf-8"), "b" * 150)


if __name__ == "__main__":
    unittest.main()
