"""WebView2 leftovers are cleaned up; characters a font cannot draw are reported."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from application.project_diagnostics import diagnose_project, diagnose_project_incremental
from desktop import webview2_cleanup as cleanup

EMOJI = "\U0001F525"


class BrowserTreeTests(unittest.TestCase):
    TABLE = [
        (100, 1, "python.exe"),
        (200, 100, "CanvasWebViewHost.exe"),
        (300, 200, "msedgewebview2.exe"),      # browser, child of the host
        (301, 300, "msedgewebview2.exe"),      # renderer, child of the browser
        (302, 300, "msedgewebview2.exe"),      # crashpad handler
        (400, 200, "conhost.exe"),             # not a browser: never touched
        (500, 999, "msedgewebview2.exe"),      # another application's browser
        (600, 200, "msedgewebview2.exe"),      # id reused by an older process
    ]

    def test_finds_the_hosts_browser_tree_only(self) -> None:
        started = {300: 50.0, 301: 51.0, 302: 51.0, 500: 50.0, 600: 1.0}
        found = cleanup.browser_descendants(200, since=50.0, table=self.TABLE, created_at=started.get)
        self.assertEqual(sorted(found), [300, 301, 302])

    def test_browser_that_exits_in_the_grace_period_is_not_terminated(self) -> None:
        calls = iter([[300], []])
        with mock.patch.object(cleanup, "browser_descendants", side_effect=lambda *a, **k: next(calls)), \
                mock.patch.object(cleanup, "_terminate") as terminate, mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(cleanup.stop_browser_tree(200, since=0.0, grace_s=5.0), [])
        terminate.assert_not_called()

    def test_browser_still_running_after_the_grace_period_is_terminated(self) -> None:
        with mock.patch.object(cleanup, "browser_descendants", return_value=[300, 301]), \
                mock.patch.object(cleanup, "_terminate") as terminate, mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(cleanup.stop_browser_tree(200, since=0.0, grace_s=0.0), [300, 301])
        terminate.assert_called_once_with([300, 301])

    @unittest.skipUnless(sys.platform == "win32", "Toolhelp snapshot is Windows-only")
    def test_real_snapshot_sees_this_process(self) -> None:
        table = cleanup._process_table()
        self.assertIn(os.getpid(), {pid for pid, _parent, _exe in table})
        self.assertIsNotNone(cleanup._created_at(os.getpid()))


class ProfileSweepTests(unittest.TestCase):
    def _profile(self, root: Path, name: str, *, age_s: float) -> Path:
        profile = root / f"{cleanup.EPHEMERAL_PROFILE_PREFIX}{name}"
        (profile / "EBWebView" / "Default").mkdir(parents=True)
        (profile / "EBWebView" / "Default" / "Preferences").write_text("{}", encoding="utf-8")
        stamp = time.time() - age_s
        os.utime(profile, (stamp, stamp))
        return profile

    def test_sweep_removes_old_unlocked_profiles_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = self._profile(root, "old", age_s=7200)
            fresh = self._profile(root, "fresh", age_s=60)
            busy = self._profile(root, "busy", age_s=7200)
            unrelated = root / "someone_else"
            unrelated.mkdir()
            os.utime(unrelated, (time.time() - 7200,) * 2)
            lock = busy / "EBWebView" / "lockfile"
            lock.write_text("", encoding="utf-8")
            with open(lock, "rb"):  # an open handle stands in for the running browser
                if sys.platform == "win32":
                    self.assertTrue(cleanup.profile_in_use(busy))
                removed = cleanup.sweep_stale_profiles(root, max_age_s=3600)
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(unrelated.exists())
            if sys.platform == "win32":
                self.assertTrue(busy.exists(), "a profile a browser still holds is left alone")
                self.assertEqual(removed, 1)

    def test_remove_profile_retries_until_the_folder_is_gone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profile = self._profile(Path(tmp), "retry", age_s=0)
            real_rmtree = cleanup.shutil.rmtree
            attempts = []

            def flaky(path, ignore_errors=False):  # noqa: ANN001
                attempts.append(path)
                if len(attempts) > 1:
                    real_rmtree(path, ignore_errors=ignore_errors)

            with mock.patch.object(cleanup.shutil, "rmtree", side_effect=flaky):
                self.assertTrue(cleanup.remove_profile(profile, attempts=3, delay_s=0))
            self.assertEqual(len(attempts), 2)
            self.assertFalse(profile.exists())


def _spec(**overrides) -> dict:
    spec = {
        "project": "glyphs", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "ok", "type": "label", "text": "温度 OK", "x": 0, "y": 0, "width": 120, "height": 20},
            {"id": "hot", "type": "label", "text": f"温度 {EMOJI}", "x": 0, "y": 30, "width": 120, "height": 20},
        ]}],
    }
    spec.update(overrides)
    return spec


def _glyph_issues(issues) -> list:  # noqa: ANN001
    return [issue for issue in issues if issue.code == "font.glyph_not_in_font"]


class GlyphCoverageDiagnosticsTests(unittest.TestCase):
    def test_character_the_project_font_cannot_draw_is_reported_on_its_widget(self) -> None:
        found = _glyph_issues(diagnose_project(_spec()))
        self.assertEqual(len(found), 1)
        issue = found[0]
        self.assertEqual(issue.level, "warning")
        self.assertEqual((issue.page_id, issue.widget_id, issue.dsl_path), ("main", "hot", "/pages/main/widgets/1"))
        self.assertIn(EMOJI, issue.message)
        self.assertNotIn("温", issue.message.split("：")[1].split("（")[0], "drawable characters are not listed")

    def test_incremental_diagnostics_report_and_clear_it(self) -> None:
        clean = _spec()
        clean["pages"][0]["widgets"][1]["text"] = "温度"
        before = diagnose_project(clean)
        self.assertEqual(_glyph_issues(before), [])
        after = diagnose_project_incremental(
            _spec(), previous_spec=clean, previous_issues=before,
            change_set={"pages": ["main"], "widgets": ["hot"]},
        )
        self.assertEqual(len(_glyph_issues(after)), 1)
        cleared = diagnose_project_incremental(
            clean, previous_spec=_spec(), previous_issues=after,
            change_set={"pages": ["main"], "widgets": ["hot"]},
        )
        self.assertEqual(_glyph_issues(cleared), [])

    def test_nothing_is_reported_when_no_font_is_converted(self) -> None:
        spec = _spec()
        del spec["lvgl_release"]
        self.assertEqual(_glyph_issues(diagnose_project(spec)), [])

    def test_lvgl_symbols_and_whitespace_are_not_glyph_problems(self) -> None:
        from domain.lvgl_symbols import LVGL_SYMBOL_CHARS

        spec = _spec()
        spec["pages"][0]["widgets"][1]["text"] = "温度\n" + next(iter(LVGL_SYMBOL_CHARS))
        self.assertEqual(_glyph_issues(diagnose_project(spec)), [])


if __name__ == "__main__":
    unittest.main()
