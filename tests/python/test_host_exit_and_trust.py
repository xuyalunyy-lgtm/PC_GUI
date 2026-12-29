"""The desktop host can always be closed, and the page cannot pick files or run foreign script."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "desktop" / "canvas_webview_host.cs"
WEB = ROOT / "canvas_web"


class HostExitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = HOST.read_text(encoding="utf-8")

    def test_second_close_click_offers_exit_with_recovery_drafts(self) -> None:
        closing = self.source[self.source.index("form.FormClosing +="):self.source.index("form.Shown +=")]
        pending = closing[closing.index("if (closePromptPending)"):closing.index("closePromptPending = true;")]
        # Not every click: only one that comes after the grace period while the request is unanswered.
        self.assertIn("closePromptClock.Elapsed < CloseFallbackGrace", pending)
        self.assertIn("是否保留恢复草稿并直接退出", pending)
        self.assertIn("MessageBoxDefaultButton.Button2", pending)
        self.assertIn("exitKeepingDrafts()", pending)
        self.assertIn("closePromptClock.Restart()", closing)
        self.assertRegex(self.source, r"CloseFallbackGrace = TimeSpan\.FromSeconds\(\d+\)")

    def test_failed_webview_process_clears_the_close_request_and_offers_reload_or_exit(self) -> None:
        failed = self.source[self.source.index("core.ProcessFailed +="):self.source.index("var bridgeBase =")]
        for needle in ("CoreWebView2ProcessFailedKind.RenderProcessExited",
                       "CoreWebView2ProcessFailedKind.RenderProcessUnresponsive",
                       "CoreWebView2ProcessFailedKind.BrowserProcessExited",
                       "closePromptPending = false;", "core.Reload()", "exitKeepingDrafts()",
                       "form.BeginInvoke(ask)"):
            self.assertIn(needle, failed)

    def test_exit_paths_never_close_underneath_the_exit_prompt(self) -> None:
        self.assertIn("if (!form.IsDisposed && !closeFallbackOpen) form.Close();", self.source)
        allow = self.source[self.source.index("Action<string> handleAllowClose"):self.source.index("Action<int> handleShowSim")]
        self.assertIn("form.BeginInvoke(closeWindow)", allow)

    def test_host_stays_csharp5(self) -> None:
        # The host is built by the .NET Framework 4 csc (C# 5) on the user's machine.
        code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', self.source)
        self.assertNotRegex(code, r'\$"|\?\.|\bnameof\(|\bout var\b')


class PageTrustTests(unittest.TestCase):
    def test_native_picker_grants_are_checked_before_forwarding_file_commands(self) -> None:
        source = HOST.read_text(encoding="utf-8")
        self.assertIn("core.Settings.AreDevToolsEnabled = false;", source)
        self.assertNotIn("core.Settings.AreDevToolsEnabled = true;", source)
        handler = source[source.index("core.WebMessageReceived +="):source.index("form.FormClosed +=")]
        self.assertIn('commandPayload["_picked_open_path"] = selectedFile;', handler)
        self.assertIn('selectedOutputFolder = selectedFolder;', handler)
        check = handler.index("String.Equals(folder, selectedOutputFolder, StringComparison.Ordinal)")
        self.assertLess(handler.index("RemoveHostOnlyKeys(parsed)"), check)
        self.assertLess(check, handler.index('data["_picked_output_folder"] = folder;'))
        self.assertIn('data.Remove("folder");', handler)
        self.assertIn('messageName == "open_text"', handler)

    def test_host_drops_page_supplied_picked_paths(self) -> None:
        source = HOST.read_text(encoding="utf-8")
        handler = source[source.index("core.WebMessageReceived +="):source.index("form.FormClosed +=")]
        strip = handler.index('RemoveHostOnlyKeys(MessageObject(parsed, "payload"))')
        # The kernel reads the top level of a command whose payload is missing or empty.
        strip_top = handler.index("RemoveHostOnlyKeys(parsed)")
        for picker in ('messageName == "pick_output_folder"', 'messageName == "open_file"',
                       'messageName == "save_as"', 'messageName == "install_native_sdk"'):
            self.assertLess(strip, handler.index(picker), picker)
            self.assertLess(strip_top, handler.index(picker), picker)
        # A message the host cannot read is dropped, not forwarded with its keys unchecked.
        unreadable = handler[handler.index("var parsed = ParseMessage(json);"):]
        self.assertRegex(unreadable[:unreadable.index("var messageType")], r"if \(parsed == null\)\s*\{[^}]*return;\s*\}")
        self.assertRegex(source, r"new JavaScriptSerializer \{[^}]*RecursionLimit = \d{3,}")
        self.assertIn('key.StartsWith("_picked_", StringComparison.Ordinal)', source)
        # Only the kernel's one-time grant skips the SDK archive picker.
        self.assertIn('messageName == "install_native_sdk" && String.IsNullOrWhiteSpace(MessageString(commandPayload, "unverified_token"))',
                      handler)
        page = (WEB / "preview_mode_commands.js").read_text(encoding="utf-8")
        self.assertNotIn("allow_unverified", page)
        self.assertNotIn("_picked_", page)

    def test_editor_page_allows_only_its_own_scripts(self) -> None:
        html = (WEB / "index.html").read_text(encoding="utf-8")
        policy = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', html)
        self.assertIsNotNone(policy)
        directives = {part.split()[0]: part.split()[1:] for part in policy.group(1).split(";") if part.strip()}
        # 'wasm-unsafe-eval' only allows compiling the LVGL preview module, not eval().
        self.assertEqual(directives["script-src"], ["'self'", "'wasm-unsafe-eval'"])
        self.assertEqual(directives["object-src"], ["'none'"])
        # Under that policy inline script and handlers would silently not run.
        self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html), [])
        self.assertEqual(re.findall(r"\son[a-z]+\s*=", html), [])
        for script in sorted(WEB.glob("*.js")):
            text = script.read_text(encoding="utf-8")
            with self.subTest(script=script.name):
                self.assertNotRegex(text, r"\beval\(|new Function\(|set(?:Timeout|Interval)\(\s*[\"'`]|javascript:")
                self.assertNotRegex(text, r"setAttribute\(\s*[\"']on[a-z]+")


if __name__ == "__main__":
    unittest.main()
