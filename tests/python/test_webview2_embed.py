#!/usr/bin/env python3
"""WebView2 host discovery tests."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import desktop.webview2_embed as wv


class WebView2DiscoveryTests(unittest.TestCase):
    TEST_SUITES = {
        "test_repair_succeeds_when_host_exists": "integration",
    }

    def test_find_evergreen_browser_folder_uses_versioned_location(self) -> None:
        with mock.patch.object(
            wv,
            "evergreen_webview2_info",
            return_value={
                "version": "152.0.4191.53",
                "location": r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application",
            },
        ):
            versioned = Path(r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application\152.0.4191.53")
            with mock.patch.object(Path, "is_file", autospec=True) as is_file:
                def _is_file(self: Path) -> bool:
                    return self == versioned / "msedgewebview2.exe"

                is_file.side_effect = _is_file
                folder = wv.find_evergreen_browser_folder()
        self.assertEqual(folder, versioned)

    def test_frozen_host_works_without_writable_installation(self) -> None:
        with (
            mock.patch.object(wv.sys, "frozen", True, create=True),
            mock.patch.object(Path, "is_file", return_value=True),
            mock.patch.object(Path, "mkdir", side_effect=PermissionError("read-only installation")),
            mock.patch.object(wv.urllib.request, "urlopen") as download,
        ):
            host, _status = wv.ensure_webview2_host()
            self.assertEqual(host, wv.host_executable_path())
        download.assert_not_called()

    def test_staged_host_requires_local_dlls_without_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(wv.urllib.request, "urlopen") as download:
            host, status = wv.ensure_webview2_host(sdk_directory=Path(tmp))
            self.assertIsNone(host)
            self.assertIn("WebView2 SDK DLL", str(status))
            download.assert_not_called()

    def test_incomplete_frozen_host_reports_missing_file_without_repair(self) -> None:
        with (
            mock.patch.object(wv.sys, "frozen", True, create=True),
            mock.patch.object(Path, "is_file", autospec=True, side_effect=lambda path: path.name != "WebView2Loader.dll"),
            mock.patch.object(Path, "mkdir", side_effect=PermissionError("read-only installation")),
            mock.patch.object(wv.urllib.request, "urlopen") as download,
        ):
            host, status = wv.ensure_webview2_host()
        self.assertIsNone(host)
        self.assertIn("WebView2Loader.dll", "; ".join(status))
        download.assert_not_called()

    def test_repair_succeeds_when_host_exists(self) -> None:
        host = wv.host_executable_path()
        if not host.is_file():
            self.skipTest("CanvasWebViewHost.exe not built in this environment")
        ok, status = wv.repair_webview2()
        self.assertTrue(ok)
        self.assertTrue(any("WebView2" in item or "宿主" in item for item in status))


if __name__ == "__main__":
    unittest.main()
