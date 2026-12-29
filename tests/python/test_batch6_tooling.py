"""Test runner timing, and acceptance scripts that tell a broken session from a broken editor."""
from __future__ import annotations

import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scripts import normalize_eol, run_tests
from scripts import verify_editor_workflow as verifier
from scripts.automation import webview2_automation as automation

HINT = "WebView2 浏览器进程未能启动。请以普通用户身份重新打开编辑器。\n\n（错误码 0x80080005：服务器运行失败）"
STARTUP_FAILED = {
    "host": {"elapsed_ms": 0, "error": "System.Runtime.InteropServices.COMException (0x80080005): 服务器运行失败\n   at ...",
             "hint": HINT},
    "browser": None,
}


class RunnerTimingTests(unittest.TestCase):
    def test_timed_result_records_each_test(self) -> None:
        class Sample(unittest.TestCase):
            def test_a(self) -> None:
                pass

            def test_b(self) -> None:
                pass

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Sample)
        result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=run_tests.TimedResult).run(suite)
        self.assertEqual(sorted(test_id.rsplit(".", 1)[-1] for test_id in result.durations), ["test_a", "test_b"])
        self.assertTrue(all(seconds >= 0 for seconds in result.durations.values()))

    def test_report_lists_slowest_tests_and_modules(self) -> None:
        durations = {"tests.python.test_x.A.test_slow": 9.0, "tests.python.test_x.A.test_fast": 1.0,
                     "tests.python.test_y.B.test_mid": 5.0}
        out = io.StringIO()
        run_tests.report_durations(durations, 2, stream=out)
        text = out.getvalue()
        self.assertIn("Slowest 2 of 3 tests (15.0s in tests)", text)
        self.assertLess(text.index("test_slow"), text.index("test_mid"))
        self.assertNotIn("test_fast", text)
        self.assertIn("10.00s  tests.python.test_x  (67%)", text)
        quiet = io.StringIO()
        run_tests.report_durations(durations, 0, stream=quiet)
        self.assertEqual(quiet.getvalue(), "")


class UndefinedNameGateTests(unittest.TestCase):
    """Fast-suite gate: a name nobody defines fails only when its line runs (e.g. Save with a named font)."""

    def test_sources_have_no_undefined_names(self) -> None:
        try:
            problems = run_tests.undefined_names()
        except ModuleNotFoundError:
            message = "缺少 pyflakes，无法检查未定义名称：python -m pip install -r requirements.txt"
            # CI installs requirements.txt, so a missing pyflakes there is a broken gate.
            # A developer machine whose Python belongs to another toolchain may lack it:
            # skip there, with the same message, instead of failing every local run.
            if os.environ.get("CI"):
                self.fail(message)
            self.skipTest(message)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_gate_reports_an_undefined_name_but_not_a_star_import(self) -> None:
        try:
            import pyflakes  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("pyflakes missing (reported by test_sources_have_no_undefined_names)")
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / "package"
            (package / "__pycache__").mkdir(parents=True)
            (package / "sample.py").write_text("def save(spec):\n    names.add(spec)\n", encoding="utf-8")
            (package / "star.py").write_text("from os.path import *\n\nprint(join)\n", encoding="utf-8")
            (package / "__pycache__" / "stale.py").write_text("print(missing)\n", encoding="utf-8")
            with mock.patch.object(run_tests, "ROOT", Path(folder)):
                problems = run_tests.undefined_names(("package",))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("sample.py:2:", problems[0])
        self.assertIn("undefined name 'names'", problems[0])


class LineEndingTests(unittest.TestCase):
    def test_normalize_converts_only_line_endings(self) -> None:
        self.assertEqual(normalize_eol.normalize(b"a\r\nb\nc\r\n", b"\n"), b"a\nb\nc\n")
        self.assertEqual(normalize_eol.normalize(b"a\r\nb\nc", b"\r\n"), b"a\r\nb\r\nc")
        self.assertEqual(normalize_eol.normalize(b"\xe6\xb8\xa9\r\n", b"\n"), b"\xe6\xb8\xa9\n")

    def test_committed_text_is_stored_with_lf(self) -> None:
        import shutil
        import subprocess

        if not shutil.which("git") or not (normalize_eol.ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        # After patch.dict restores os.environ, the Windows process block
        # can lack empty values still present in Python (e.g. GIT_CONFIG_VALUE_0).
        listing = subprocess.run(["git", "ls-files", "--eol"], cwd=normalize_eol.ROOT,
                                 env=os.environ.copy(), capture_output=True, text=True, check=True).stdout
        offenders = [line.split("\t", 1)[-1] for line in listing.splitlines()
                     if line.split()[0] in ("i/crlf", "i/mixed") and "attr/-text" not in line]
        self.assertEqual(offenders, [], "text files must be committed with LF; see .gitattributes")

    def test_gitattributes_makes_lf_the_default(self) -> None:
        text = (normalize_eol.ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("* text=auto eol=lf", text.splitlines()[:6])
        self.assertIn("*.ps1 text eol=crlf", text)


class RecoveryIsolationTests(unittest.TestCase):
    def test_tests_never_write_to_the_real_recovery_folder(self) -> None:
        from infrastructure import paths

        real = paths._USER_ROOT / "recovery"
        self.assertNotEqual(paths.RECOVERY_ROOT, real.resolve())
        self.assertTrue(paths.RECOVERY_ROOT.is_relative_to(Path(tempfile.gettempdir()).resolve()))

    def test_sessions_that_closed_normally_are_deleted_after_a_day(self) -> None:
        from application.document_lifecycle import FINISHED_SESSION_RETENTION_SEC, RecoveryStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = time.time() - FINISHED_SESSION_RETENTION_SEC - 60

            def session(name: str, *, closed_at: float | None, draft: bool = True) -> Path:
                folder = root / name
                folder.mkdir()
                if draft:
                    (folder / "draft.json").write_text("{}", encoding="utf-8")
                if closed_at is not None:
                    marker = folder / "clean_shutdown"
                    marker.write_text("1", encoding="utf-8")
                    os.utime(marker, (closed_at, closed_at))
                return folder

            stale = session("stale", closed_at=old)
            recent = session("recent", closed_at=time.time())
            crashed = session("crashed", closed_at=None)
            live = RecoveryStore(session_id="live", root=root)
            live.start_session()  # holds owner.lock like a running editor
            try:
                marker = root / "live" / "clean_shutdown"
                marker.write_text("1", encoding="utf-8")
                os.utime(marker, (old, old))
                RecoveryStore(root=root).list_recoverable_sessions()
            finally:
                live.end_session()
            self.assertFalse(stale.exists())
            self.assertTrue(recent.exists(), "kept for a day")
            self.assertTrue(crashed.exists(), "an unfinished session may still be recovered")
            self.assertTrue((root / "live").exists(), "a session in use is never deleted")


class EnvironmentFailureTests(unittest.TestCase):
    def test_startup_failure_is_one_classified_message(self) -> None:
        failures = verifier.validate_workflow(STARTUP_FAILED, "this-run")
        self.assertEqual(len(failures), 1)
        self.assertTrue(failures[0].startswith(automation.ENVIRONMENT_FAILURE))
        self.assertIn("请以普通用户身份重新打开编辑器", failures[0])
        self.assertNotIn("\n", failures[0])

    def test_without_a_hint_the_first_error_line_is_used(self) -> None:
        report = {"host": {"error": STARTUP_FAILED["host"]["error"]}, "browser": None}
        self.assertEqual(automation.host_startup_failure(report),
                         "System.Runtime.InteropServices.COMException (0x80080005): 服务器运行失败")

    def test_host_error_after_the_page_ran_is_still_a_product_failure(self) -> None:
        report = {"host": {"error": "WebView2 crashed"}, "browser": {"ok": False, "run_id": "this-run"}}
        self.assertIsNone(automation.host_startup_failure(report))
        failures = verifier.validate_workflow(report, "this-run")
        self.assertIn("WebView2 host failed: WebView2 crashed", failures)
        self.assertFalse(any(f.startswith(automation.ENVIRONMENT_FAILURE) for f in failures))

    def test_smoke_gate_reports_the_same_classification(self) -> None:
        failures = automation.validate_report(STARTUP_FAILED, scenario={"run_id": "x"})
        self.assertEqual(len(failures), 1)
        self.assertTrue(failures[0].startswith(automation.ENVIRONMENT_FAILURE))

    def _fake_run(self, command, **_kwargs):  # noqa: ANN001, ANN003
        result = Path(command[command.index("--automation-result") + 1])
        result.write_text(json.dumps(STARTUP_FAILED, ensure_ascii=False), encoding="utf-8")
        return {"exit_code": 0, "timed_out": False}

    def test_verifier_exits_2_with_a_single_actionable_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(verifier, "_run_process", side_effect=self._fake_run), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            code = verifier.main(["--output", temp])
            summary = json.loads((Path(temp) / "verification.json").read_text(encoding="utf-8"))
        self.assertEqual(code, verifier.EXIT_ENVIRONMENT)
        self.assertTrue(summary["environment_failure"])
        self.assertEqual(len(summary["errors"]), 1, summary["errors"])
        self.assertIn("could not run in this session", stdout.getvalue())
        self.assertIn("non-elevated", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
