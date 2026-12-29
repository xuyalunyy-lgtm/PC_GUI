"""Native validation cancellation must not publish an obsolete worker's state."""
from __future__ import annotations

import tempfile
import threading
import sys
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from application.dummy_ui import DummyStatus
from infrastructure.project_assets import ProjectAssets
from application.editor_service import EditorService
from infrastructure.lvgl_simulator import OperationCancelled
from application.run_pipeline import RunController, RunStage


class NativeValidationLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = EditorService.__new__(EditorService)
        self.app._command_lock = threading.RLock()
        self.app._resources = ProjectAssets(self.root / "images")
        self.app._document_path = self.root / "page.json"
        self.app._simulator_build_lock = threading.Lock()
        self.app._run_controller = RunController(self.root)
        self.app._simulator_process = None
        self.app._validation_armed = False
        self.app._preview_session = mock.Mock()
        self.app.status = DummyStatus()
        self.app._log = mock.Mock()
        self.app._emit_ui = mock.Mock()
        self.app._watch_simulator_process = mock.Mock()
        self.app._canvas_host = mock.Mock()
        self.app.read_spec = mock.Mock(return_value={
            "screen": {"width": 80, "height": 60},
            "pages": [{"name": "main", "widgets": []}],
        })
        self.workers = []
        workers = self.workers

        class QueuedThread:
            def __init__(self, target=None, **_kwargs):
                self.target = target

            def start(self):
                workers.append(self.target)

        self.queued_thread = QueuedThread

    def test_native_demo_default_and_opt_out_are_captured_at_start(self) -> None:
        self.app._document_open_revision = 1
        for payload, enabled in (({}, True), ({"demo_data": False}, False)):
            with self.subTest(enabled=enabled), mock.patch("threading.Thread", self.queued_thread), \
                    mock.patch.object(self.app, "_prepare_simulator_profile", return_value=({}, [])), \
                    mock.patch("infrastructure.lvgl_simulator.create_project", side_effect=OperationCancelled) as create:
                self.app._command_simulator(payload, stop=False)
                self.workers.pop()()
                self.assertIs(create.call_args.kwargs["demo_data"], enabled)
                self.assertNotIn("demo_data", create.call_args.args[0])

    def test_busy_start_does_not_replace_request_or_spawn_second_worker(self) -> None:
        with mock.patch("threading.Thread", self.queued_thread):
            self.app.start_lvgl_validation()
            first = self.app._run_controller.current
            token = self.app._run_controller.cancel_event_for(first)
            self.app.start_lvgl_validation()
        self.assertIs(self.app._run_controller.current, first)
        self.assertFalse(token.is_set())
        self.assertEqual(len(self.workers), 1)

    def test_stop_before_worker_starts_skips_runtime_preparation(self) -> None:
        with (
            mock.patch("threading.Thread", self.queued_thread),
            mock.patch.object(self.app, "_prepare_simulator_profile") as prepare,
        ):
            self.app.start_lvgl_validation()
            self.app.stop_lvgl_validation()
            self.workers[0]()
        prepare.assert_not_called()
        self.assertEqual(self.app._run_controller.stage, RunStage.IDLE)
        self.app._preview_session.fail_current.assert_not_called()

    def test_prepare_late_progress_and_exception_do_not_overwrite_retry(self) -> None:
        tokens = []

        def prepare(_spec, *, cancel_event, progress_callback):
            tokens.append(cancel_event)
            self.app.stop_lvgl_validation()
            self.app.start_lvgl_validation()
            progress_callback("obsolete download")
            raise PermissionError("obsolete locked archive")

        with (
            mock.patch("threading.Thread", self.queued_thread),
            mock.patch.object(self.app, "_prepare_simulator_profile", side_effect=prepare),
            mock.patch("infrastructure.lvgl_simulator.create_project") as create,
        ):
            self.app.start_lvgl_validation()
            first = self.app._run_controller.current
            first_token = self.app._run_controller.cancel_event_for(first)
            self.workers[0]()
        self.assertIs(tokens[0], first_token)
        self.assertTrue(first_token.is_set())
        self.assertIsNot(self.app._run_controller.current, first)
        self.assertEqual(self.app._run_controller.stage, RunStage.PREFLIGHT)
        self.assertIn("正在准备", self.app.status.cget("text"))
        self.app._preview_session.fail_current.assert_not_called()
        self.app._log.assert_not_called()
        create.assert_not_called()

    def test_cancel_during_project_generation_does_not_build_or_launch(self) -> None:
        def create(*_args, **_kwargs):
            self.app.stop_lvgl_validation()
            return mock.Mock()

        with (
            mock.patch("threading.Thread", self.queued_thread),
            mock.patch.object(self.app, "_prepare_simulator_profile", return_value=({}, [])),
            mock.patch("infrastructure.lvgl_simulator.create_project", side_effect=create),
            mock.patch("infrastructure.lvgl_simulator.configure_and_build") as build,
            mock.patch("subprocess.Popen") as launch,
        ):
            self.app.start_lvgl_validation()
            self.workers[0]()
        build.assert_not_called()
        launch.assert_not_called()
        self.assertEqual(self.app._run_controller.stage, RunStage.IDLE)
        self.assertIn("已停止", self.app.status.cget("text"))

    def test_build_uses_its_own_token_and_retry_survives_late_failure(self) -> None:
        exe = self.root / "ui_lvgl_simulator.exe"
        exe.write_bytes(b"MZ")
        tokens = []

        def build(_project, _profile, *, cancel_event, progress_callback):
            tokens.append(cancel_event)
            if len(tokens) == 1:
                self.app.stop_lvgl_validation()
                self.app.start_lvgl_validation()
                progress_callback("obsolete build progress")
                return -1, "obsolete failed build"
            return 0, "built retry"

        with (
            mock.patch("threading.Thread", self.queued_thread),
            mock.patch.object(self.app, "_prepare_simulator_profile", return_value=({}, [])),
            mock.patch("infrastructure.lvgl_simulator.create_project", return_value=mock.Mock()),
            mock.patch("infrastructure.lvgl_simulator.configure_and_build", side_effect=build),
            mock.patch("infrastructure.lvgl_simulator.find_executable", return_value=exe),
            mock.patch("subprocess.Popen") as launch,
        ):
            self.app.start_lvgl_validation()
            first_token = self.app._run_controller.cancel_event_for(self.app._run_controller.current)
            self.workers[0]()
            second_token = self.app._run_controller.cancel_event_for(self.app._run_controller.current)
            self.assertEqual(self.app._run_controller.stage, RunStage.PREFLIGHT)
            self.app._log.assert_not_called()
            launch.assert_not_called()
            self.app._canvas_host.post_json.assert_not_called()
            self.workers[1]()
        self.assertIs(tokens[0], first_token)
        self.assertIs(tokens[1], second_token)
        self.assertTrue(first_token.is_set())
        self.assertFalse(second_token.is_set())
        self.app._preview_session.fail_current.assert_not_called()
        launch.assert_called_once()
        self.app._canvas_host.post_json.assert_called_once_with({
            "type": "host_control", "name": "show_simulator", "pid": launch.return_value.pid,
        })
        if sys.platform == "win32":
            self.assertTrue(launch.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
        self.assertEqual(self.app._run_controller.stage, RunStage.RUNNING)

    def test_cancelled_preparation_keeps_stopped_state(self) -> None:
        def prepare(_spec, **_kwargs):
            self.app.stop_lvgl_validation()
            raise OperationCancelled("操作已取消")

        with (
            mock.patch("threading.Thread", self.queued_thread),
            mock.patch.object(self.app, "_prepare_simulator_profile", side_effect=prepare),
        ):
            self.app.start_lvgl_validation()
            self.workers[0]()
        self.assertEqual(self.app._run_controller.stage, RunStage.IDLE)
        self.app._preview_session.fail_current.assert_not_called()
        self.app._log.assert_not_called()

    def test_retry_waits_for_cancelled_worker_to_finish_shared_output(self) -> None:
        real_thread = threading.Thread
        entered = threading.Event()
        release = threading.Event()
        retry_entered = threading.Event()
        threads = []
        calls = []

        def launch_thread(*, target, **kwargs):
            is_retry = bool(threads)

            def run():
                if is_retry:
                    retry_entered.set()
                target()

            thread = real_thread(target=run, **kwargs)
            threads.append(thread)
            return thread

        def prepare(_spec, **_kwargs):
            calls.append(len(calls))
            if len(calls) == 1:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test did not release preparation")
            return {}, []

        with (
            mock.patch("threading.Thread", side_effect=launch_thread),
            mock.patch.object(self.app, "_prepare_simulator_profile", side_effect=prepare),
            mock.patch("infrastructure.lvgl_simulator.create_project", return_value=mock.Mock()) as create,
            mock.patch("infrastructure.lvgl_simulator.configure_and_build", return_value=(1, "expected test failure")) as build,
        ):
            try:
                self.app.start_lvgl_validation()
                self.assertTrue(entered.wait(3))
                self.app.stop_lvgl_validation()
                self.app.start_lvgl_validation()
                self.assertTrue(retry_entered.wait(3))
                self.assertEqual(len(calls), 1)
            finally:
                release.set()
                for thread in threads:
                    thread.join(5)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(calls), 2)
        create.assert_called_once()
        build.assert_called_once()

    def test_profile_forwards_token_and_progress_to_runtime_download(self) -> None:
        token = threading.Event()
        callback = mock.Mock()
        profile = {"sdl_include": "include", "sdl_import": "import", "sdl_dll": "dll"}

        def prepare(_destination, *, release, cancel_event, progress_callback):
            self.assertEqual(release, "9.5.0")
            self.assertIs(cancel_event, token)
            progress_callback("runtime download")
            return profile, []

        with (
            mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime", return_value={}),
            mock.patch("infrastructure.lvgl_simulator.prepare_embedded_runtime", side_effect=prepare),
        ):
            self.app._prepare_simulator_profile(
                self.app.read_spec(), cancel_event=token, progress_callback=callback,
            )
        callback.assert_called_once_with("runtime download")
        self.app._log.assert_not_called()

    def test_profile_stops_before_download_when_already_cancelled(self) -> None:
        token = threading.Event()
        token.set()
        with mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime") as discover:
            with self.assertRaises(OperationCancelled):
                self.app._prepare_simulator_profile(self.app.read_spec(), cancel_event=token)
        discover.assert_not_called()

    def test_profile_forwards_token_to_missing_sdl_download(self) -> None:
        token = threading.Event()
        with (
            mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime", return_value={"lvgl_root": "lvgl"}),
            mock.patch("infrastructure.lvgl_simulator.sdl2_paths_at", return_value={}),
            mock.patch("infrastructure.lvgl_simulator.prepare_sdl2_runtime", return_value=({}, [])) as prepare,
        ):
            self.app._prepare_simulator_profile(self.app.read_spec(), cancel_event=token)
        self.assertIs(prepare.call_args.kwargs["cancel_event"], token)

    def test_late_process_watcher_does_not_reap_replacement(self) -> None:
        old_process = mock.Mock()
        new_process = mock.Mock()
        old_process.poll.return_value = 0
        new_process.poll.return_value = None
        with mock.patch("threading.Thread", self.queued_thread):
            self.app._simulator_process = old_process
            EditorService._watch_simulator_process(self.app, old_process)
            self.app.stop_lvgl_validation()
            self.app._simulator_process = new_process
            self.app._run_controller.stage = RunStage.RUNNING
            self.app.status.configure(text="replacement running")
            self.workers[0]()
        self.assertIs(self.app._simulator_process, new_process)
        self.assertEqual(self.app._run_controller.stage, RunStage.RUNNING)
        self.assertEqual(self.app.status.cget("text"), "replacement running")


if __name__ == "__main__":
    unittest.main()
