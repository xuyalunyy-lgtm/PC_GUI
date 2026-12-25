"""Regression tests for dialog checks and native jobs crossing editor revisions."""
import json
import queue
import tempfile
import threading
import unittest
from concurrent.futures import CancelledError
from pathlib import Path
from unittest.mock import Mock, patch

from application.compile_check import CompileCheckError, CompileSdkUnavailable, check_generated_c
from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService
from application.run_pipeline import RunController
from infrastructure.lvgl_simulator import OperationCancelled


def design(release="9.5.0"):
    return json.dumps({
        "project": "checks", "framework": "lvgl", "lvgl_release": release, "lvgl_version": release[0],
        "generator_api_version": 2, "screen": {"width": 240, "height": 160}, "initial_page": "home",
        "pages": [{"name": "home", "widgets": [{"type": "label", "id": "title", "text": "Before"}]}],
    })


class EditorValidationJobsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", self.root / "settings.json"))
        self.enterContext(patch("application.editor_service.configure_runtime_log"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                return_value=RecoveryStore(root=self.root / "recovery")))
        self.app = EditorService()
        self.addCleanup(self.app.shutdown_lifecycle)
        self.app._load_text(design())
        self.app._select_ids(["title"])
        self.app._run_controller = RunController(self.root / "native")

    def _bind_host(self):
        self.results = queue.Queue()

        def post(message):
            if message["type"] == "command_result":
                self.results.put(message["result"])
        host = Mock()
        host.post_json = post
        self.app._canvas_host = host
        self.app.bind_ui(post)

    def _send(self, name, request_id, **payload):
        self.app.handle_host_message({"type": "command", "name": name,
                                      "payload": {"request_id": request_id, **payload}})

    def _result(self, request_id):
        result = self.results.get(timeout=5)
        self.assertEqual(result["request_id"], request_id)
        return result

    def test_host_edit_and_retry_finish_before_blocked_clang_replies(self):
        self._bind_host()
        entered, release = threading.Event(), threading.Event()
        roots = []
        tokens = []

        def clang(root, spec, *, cancel_event):
            roots.append(root)
            tokens.append(cancel_event)
            if spec["lvgl_release"] == "8.4.0":
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("test timed out waiting for edit")
                raise CompileCheckError([{"level": "error", "stage": "compile", "message": "obsolete"}])
            raise CompileSdkUnavailable("missing SDK")

        with patch("application.project_io.check_generated_c", side_effect=clang):
            try:
                before = self.app._document.revision
                self._send("preflight_export", "old", preflight_id=1, compile_check=True, lvgl_release="8.4.0")
                self.assertTrue(entered.wait(5))
                self.assertTrue(self.results.empty(), "a deferred job must not acknowledge early")
                self._send("cancel_preflight_export", "closed", preflight_id=1)
                self.assertTrue(self._result("closed")["ok"])
                self.assertTrue(tokens[0].is_set())
                self._send("apply_properties", "edit", target_ids=["title"], target_page="home",
                           patch={"text": "After"})
                self.assertTrue(self._result("edit")["ok"])
                self.assertGreater(self.app._document.revision, before)
                self.assertEqual(self.app.read_spec()["pages"][0]["widgets"][0]["text"], "After")
                self._send("preflight_export", "new", preflight_id=2, compile_check=True)
                retry = self._result("new")
                self.assertEqual(retry["revision"], self.app._document.revision)
                self.assertEqual(retry["lvgl_release"], "9.5.0")
                self.assertEqual(retry["compile_check"], "unavailable")
                self.assertEqual(retry["compile_scope"]["config"], "required_lvgl_config")
                self.assertTrue(roots[0].exists())
                self.assertNotEqual(*roots)
            finally:
                release.set()
            old = self._result("old")
        self.assertTrue(old["cancelled"])
        self.assertNotIn("issues", old)
        self.assertTrue(all(not folder.exists() for folder in roots))
        self.assertTrue(self.results.empty())
        self.assertIsNone(self.app._last_command_result)

    def test_switch_projects_or_edit_during_diagnostics_discards_old_snapshot(self):
        self._bind_host()
        for action in ("apply_properties", "new_project"):
            entered, release = threading.Event(), threading.Event()
            original = self.app._document.revision
            captured = []

            def diagnose(spec, *, resources):
                entered.set()
                release.wait(10)
                captured.append((spec["pages"][0]["widgets"][0]["text"], resources))
                return []

            resources = self.app._resources
            with patch("application.project_io.diagnose_project", side_effect=diagnose):
                try:
                    self._send("preflight_export", "check")
                    self.assertTrue(entered.wait(5))
                    self._send(action, "mutation", discard=True, patch={"text": "Edited"})
                    self.assertTrue(self._result("mutation")["ok"])
                finally:
                    release.set()
                answer = self._result("check")
            self.assertEqual(answer["revision"], original)
            self.assertTrue(answer["cancelled"])
            self.assertEqual(captured, [("Before" if action == "apply_properties" else "Edited", resources)])

    def test_superseded_check_stops_scheduling_translation_units(self):
        manifest = {"build": {"include_dirs": [], "sources": ["one.c", "two.c", "three.c"]},
                    "lvgl_release": "9.5.0", "required_lvgl_config": []}
        (self.root / "ui_manifest.json").write_text(json.dumps(manifest))
        event = threading.Event()

        def compile_first(*_args, **_kwargs):
            event.set()
            return Mock(returncode=0)
        with (patch("application.compile_check.find_embedded_runtime",
                    return_value={"compiler": "clang", "lvgl_root": "sdk"}),
              patch("application.compile_check.os.cpu_count", return_value=1),
              patch("application.compile_check.subprocess.run", side_effect=compile_first) as run):
            with self.assertRaises(CancelledError):
                check_generated_c(self.root, {}, cancel_event=event)
        run.assert_called_once()

    def test_host_preflight_file_error_and_worker_start_failure_each_resolve_once(self):
        self._bind_host()
        with patch("application.project_io.generate", side_effect=PermissionError("unwritable temporary files")):
            self._send("preflight_export", "write", compile_check=True)
            self.assertIn("unwritable", self._result("write")["error"])
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
            self._send("preflight_export", "start", compile_check=True)
            self.assertIn("no thread", self._result("start")["error"])
        self._send("preflight_export", "retry")
        self.assertTrue(self._result("retry")["ok"])
        self.assertTrue(self.results.empty())
        self.assertIsNone(self.app._preflight_request)

    def _queue_native(self):
        # Control only the simulator worker. Leave editor recovery timers intact.
        workers = []
        start = threading.Thread.start

        def queue_worker(thread):
            if thread.name == "lvgl-simulator":
                workers.append(thread.run)
            else:
                start(thread)
        self.enterContext(patch.object(threading.Thread, "start", queue_worker))
        self.enterContext(patch.object(self.app, "_prepare_simulator_profile", return_value=({}, [])))
        self.enterContext(patch.object(self.app, "_watch_simulator_process"))
        self.enterContext(patch("infrastructure.lvgl_simulator.create_project"))
        exe = self.root / "simulator.exe"
        exe.touch()
        self.enterContext(patch("infrastructure.lvgl_simulator.find_executable", return_value=exe))
        return workers

    def _edit(self, text):
        state = self.app.handle_command({"name": "apply_properties", "payload": {"patch": {"text": text}}})
        self.assertTrue(state["result"]["ok"], state["result"])
        return state["state"]

    def test_native_snapshot_stays_pinned_through_build_and_running_then_revalidates(self):
        workers = self._queue_native()
        process = Mock()
        process.poll.return_value = None
        build_states = []

        def build(*_args, **_kwargs):
            build_states.append(self._edit("During build"))
            return 0, ""

        with (patch("infrastructure.lvgl_simulator.configure_and_build", side_effect=build),
              patch("subprocess.Popen", return_value=process)):
            initial = self.app.handle_command({"name": "start_simulator"})["state"]
            first = self.app._run_controller.current
            self.assertFalse(initial["simulator_snapshot"]["stale"])
            workers.pop(0)()
            running = self._edit("After launch")
        self.assertEqual(build_states[0]["simulator_stage"], "building")
        self.assertEqual(running["simulator_stage"], "running")
        for state in (build_states[0], running):
            self.assertTrue(state["simulator_snapshot"]["stale"])
            self.assertEqual(state["simulator_snapshot"]["revision"], first.revision)
            self.assertEqual(state["simulator_snapshot"]["lvgl_release"], "9.5.0")
            self.assertGreater(state["revision"], first.revision)
        self.assertEqual(first.spec["pages"][0]["widgets"][0]["text"], "Before")
        payload = {"simulator_sequence": first.request_id, "document_open_revision": first.document_open_revision,
                   "revalidate": True}
        fresh = self.app.handle_command({"name": "start_simulator", "payload": payload})["state"]
        process.terminate.assert_called_once()
        self.assertFalse(fresh["simulator_snapshot"]["stale"])
        self.assertEqual(fresh["simulator_snapshot"]["revision"], running["revision"])
        self.assertEqual(self.app._run_controller.current.spec["pages"][0]["widgets"][0]["text"], "After launch")
        late = self.app.handle_command({"name": "stop_simulator", "payload": payload})
        self.assertTrue(late["result"]["cancelled"])
        self.assertEqual(late["state"]["simulator_snapshot"], fresh["simulator_snapshot"])

    def test_native_project_switch_cancels_worker_and_rejects_delayed_revalidate(self):
        workers = self._queue_native()
        self.app._load_text(design("8.4.0"))
        state = self.app.handle_command({"name": "start_simulator"})["state"]
        self.assertEqual(state["simulator_snapshot"]["lvgl_release"], "8.4.0")
        first = self.app._run_controller.current
        token = self.app._run_controller.cancel_event_for(first)
        self.app._load_text(design())
        self.assertTrue(token.is_set())
        switched = self.app.ui_state(lean=True)
        self.assertIsNone(switched["simulator_snapshot"])
        self.assertEqual(switched["simulator_stage"], "idle")
        self.app.start_lvgl_validation()
        second = self.app._run_controller.current
        workers.pop(0)()
        self.app._prepare_simulator_profile.assert_not_called()
        self.assertEqual(second.lvgl_release, "9.5.0")
        late = self.app.handle_command({"name": "start_simulator", "payload": {
            "document_open_revision": first.document_open_revision, "simulator_sequence": first.request_id,
            "revalidate": True}})
        self.assertTrue(late["result"]["cancelled"])
        self.assertIs(self.app._run_controller.current, second)
        self.assertEqual(len(workers), 1)

    def test_native_worker_start_failure_and_independent_abort_leave_retry_available(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
            result = self.app.handle_command({"name": "start_simulator"})
        self.assertFalse(result["result"]["ok"])
        self.assertEqual(result["state"]["simulator_stage"], "failed")
        self.assertFalse(self.app._run_controller.busy)
        workers = self._queue_native()
        self.app._prepare_simulator_profile.side_effect = OperationCancelled("cancelled by tool")
        self.app.start_lvgl_validation()
        workers.pop(0)()
        state = self.app.ui_state(lean=True)
        self.assertEqual(state["simulator_stage"], "idle")
        self.assertIsNone(state["simulator_snapshot"])
        self.assertFalse(self.app._validation_armed)

    def test_target_change_and_retry_during_build_never_launches_the_old_executable(self):
        workers = self._queue_native()
        projections = []

        def finish_late(_project, _profile, *, cancel_event, progress_callback):
            changed = self.app.handle_command({"name": "set_display_target", "payload": {"lvgl_release": "8.4.0"}})
            projections.append(changed["state"])
            retry = self.app.handle_command({"name": "start_simulator", "payload": {
                "simulator_sequence": changed["state"]["simulator_sequence"], "revalidate": True}})
            projections.append(retry["state"])
            progress_callback("obsolete")
            return 0, "obsolete"

        with (patch("infrastructure.lvgl_simulator.configure_and_build", side_effect=finish_late),
              patch("subprocess.Popen") as launch):
            self.app.start_lvgl_validation()
            old_token = self.app._run_controller.cancel_event_for(self.app._run_controller.current)
            workers.pop(0)()
        launch.assert_not_called()
        self.assertTrue(old_token.is_set(), self.app._status_text())
        self.assertEqual(projections[0]["lvgl_release"], "8.4.0")
        self.assertEqual(projections[0]["simulator_snapshot"]["lvgl_release"], "9.5.0")
        self.assertTrue(projections[0]["simulator_snapshot"]["stale"])
        self.assertEqual(projections[1]["simulator_snapshot"]["lvgl_release"], "8.4.0")
        self.assertFalse(projections[1]["simulator_snapshot"]["stale"])
        self.assertNotIn("obsolete", self.app._status_text())
        self.assertEqual(len(workers), 1)
