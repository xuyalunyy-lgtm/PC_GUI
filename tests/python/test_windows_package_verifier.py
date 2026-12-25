"""Package-verifier orchestration tests; these never launch the editor or a GUI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import verify_windows_package as verifier
from tests.python.test_webview2_automation import _passing_report
from scripts.automation import webview2_automation


def _passing_self_test(*, native=False):
    releases = {"8.4.0": [2], "9.5.0": [2, 3, 4]}
    checks = {"generators": {"ok": True, "detail": releases}}
    compiled = {}
    for release in releases:
        checks["preview_" + release] = {"ok": True, "detail": {
            "release": release, "mode": "wasm", "clicks": 1, "retry": True, "frame_sha256": "0" * 64}}
        if native:
            compiled[release] = {"release": release, "sha256": "1" * 64, "size_bytes": 1024}
    return {"ok": True, "frozen": True, "errors": [], "checks": checks,
            "native_compile_verified": native, "native_compiles": compiled}


class WindowsPackageVerifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / "editor.exe"
        self.exe.write_bytes(b"mock executable")
        self.output = self.root / "results"

    def runner(self, self_test=None, browser=None, *, exit_code=0, timed_out=False):
        def run(command, **kwargs):
            if "--self-test-json" in command:
                report_path = Path(command[command.index("--self-test-json") + 1])
                data = _passing_self_test() if self_test is None else self_test
            else:
                report_path = Path(command[command.index("--automation-result") + 1])
                scenario_path = Path(command[command.index("--automation-scenario") + 1])
                scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
                data = _passing_report(scenario) if browser is None else browser
                shots = Path(command[command.index("--automation-screenshots") + 1])
                (shots / "webview2-final.png").write_bytes(b"screenshot evidence")
            report_path.write_text(json.dumps(data), encoding="utf-8-sig")
            return {"exit_code": exit_code, "timed_out": timed_out}
        return run

    def test_skip_ui_verifies_same_exe_and_isolates_writable_data(self):
        with patch.object(verifier, "_run_process", side_effect=self.runner()) as run:
            result = verifier.verify_package(self.exe, output=self.output, skip_ui=True)
        self.assertTrue(result["ok"])
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][0], str(self.exe.resolve()))
        data_dir = Path(run.call_args.kwargs["env"]["AGENT_GUI_DATA_DIR"])
        self.assertEqual(data_dir.parent, Path(result["run_dir"]))
        self.assertEqual(json.loads((self.output / "verification.json").read_text(encoding="utf-8")), result)

    def test_failed_self_test_prevents_gui_launch(self):
        with patch.object(verifier, "_run_process", side_effect=self.runner({"ok": False, "frozen": True, "errors": ["missing WebView2"]})) as run:
            result = verifier.verify_package(self.exe, output=self.output)
        self.assertFalse(result["ok"])
        self.assertEqual(run.call_count, 1)
        self.assertIn("missing WebView2", result["errors"][0])

    def test_single_kernel_wrong_version_and_missing_first_click_are_rejected(self):
        for change in ({"release": "9.5.0"}, {"mode": "dom"}, {"clicks": 0}, {"clicks": 2}, {"retry": False}):
            report = _passing_self_test()
            report["checks"]["preview_8.4.0"]["detail"].update(change)
            with self.subTest(change=change), patch.object(verifier, "_run_process", side_effect=self.runner(report)):
                result = verifier.verify_package(self.exe, output=self.output, skip_ui=True)
                self.assertFalse(result["ok"])
                self.assertIn("8.4.0", result["errors"][0])

    def test_global_success_cannot_mask_one_missing_native_build(self):
        report = _passing_self_test(native=True)
        del report["native_compiles"]["8.4.0"]
        with patch.object(verifier, "_run_process", side_effect=self.runner(report)):
            result = verifier.verify_package(self.exe, output=self.output, skip_ui=True, verify_native_compile=True)
        self.assertFalse(result["ok"])
        self.assertIn("8.4.0", result["errors"][0])

    def test_unfrozen_self_test_is_not_accepted_as_package_evidence(self):
        with patch.object(verifier, "_run_process", side_effect=self.runner({"ok": True, "frozen": False})) as run:
            result = verifier.verify_package(self.exe, output=self.output)
        self.assertFalse(result["ok"])
        self.assertEqual(run.call_count, 1)

    def test_automation_invokes_packaged_exe_and_validates_host_report(self):
        with patch.object(verifier, "_run_process", side_effect=self.runner()) as run:
            result = verifier.verify_package(self.exe, output=self.output, timeout=80)
        self.assertTrue(result["ok"])
        self.assertEqual(run.call_count, 2)
        command = run.call_args.args[0]
        self.assertEqual(command[0], str(self.exe.resolve()))
        self.assertEqual(command[command.index("--automation-timeout") + 1], "80")
        self.assertTrue(Path(result["automation"]["scenario"]).is_file())
        self.assertTrue(Path(result["automation"]["screenshots"]).is_dir())

    def test_stale_automation_result_is_rejected(self):
        report = {"host": {"error": None}, "browser": {
            "ok": True, "run_id": "old-run", "revision": 3,
            "revision_continuous": True, "stale_guard_ok": True, "data_arbitration_ok": True,
        }}
        with patch.object(verifier, "_run_process", side_effect=self.runner(browser=report)):
            result = verifier.verify_package(self.exe, output=self.output)
        self.assertFalse(result["ok"])
        self.assertTrue(any("run_id" in error for error in result["errors"]))

    def test_success_json_does_not_override_failed_process_or_timeout(self):
        for options in ({"exit_code": 1}, {"timed_out": True}):
            with self.subTest(options=options), patch.object(verifier, "_run_process", side_effect=self.runner(**options)) as run:
                result = verifier.verify_package(self.exe, output=self.output)
            self.assertFalse(result["ok"])
            self.assertEqual(run.call_count, 1)

    def test_success_result_with_uncaught_browser_error_is_rejected(self):
        scenario = verifier._build_scenario()
        report = _passing_report(scenario)
        report["browser"]["browser_errors"] = [{"message": "RuntimeError: table index is out of bounds"}]
        with patch.object(verifier, "_run_process", side_effect=self.runner(browser=report)), patch.object(verifier, "_build_scenario", return_value=scenario):
            result = verifier.verify_package(self.exe, output=self.output)
        self.assertFalse(result["ok"])
        self.assertTrue(any("uncaught errors" in error for error in result["errors"]))

    def test_missing_json_keeps_failure_summary(self):
        with patch.object(verifier, "_run_process", return_value={"exit_code": 0, "timed_out": False}):
            result = verifier.verify_package(self.exe, output=self.output)
        self.assertFalse(result["ok"])
        self.assertTrue((Path(result["run_dir"]) / "verification.json").is_file())

    def test_timeout_terminates_only_the_launched_process_tree(self):
        process = Mock(pid=9876)
        process.wait.side_effect = [subprocess.TimeoutExpired([str(self.exe)], 1), 1]
        process.poll.return_value = None
        with patch.object(webview2_automation.subprocess, "Popen", return_value=process), patch.object(webview2_automation.subprocess, "run") as terminate_tree:
            result = webview2_automation._run_process([str(self.exe)], cwd=self.root, env={}, timeout=1, log_prefix=self.root / "timeout")
        self.assertTrue(result["timed_out"])
        process.kill.assert_called_once()
        if os.name == "nt":
            self.assertEqual(terminate_tree.call_args.args[0], ["taskkill", "/PID", "9876", "/T", "/F"])
        else:
            terminate_tree.assert_not_called()


if __name__ == "__main__":
    unittest.main()
