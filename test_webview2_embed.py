#!/usr/bin/env python3
"""WebView2 host discovery tests."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import webview2_embed as wv


class WebView2DiscoveryTests(unittest.TestCase):
    TEST_SUITES = {
        "test_stop_stale_hosts_returns_list": "integration",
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

    def test_stop_stale_hosts_returns_list(self) -> None:
        status = wv.stop_stale_webview_hosts()
        self.assertIsInstance(status, list)

    def test_repair_succeeds_when_host_exists(self) -> None:
        host = wv.host_executable_path()
        if not host.is_file():
            self.skipTest("CanvasWebViewHost.exe not built in this environment")
        ok, status = wv.repair_webview2()
        self.assertTrue(ok)
        self.assertTrue(any("WebView2" in item or "宿主" in item for item in status))


if __name__ == "__main__":
    unittest.main()
