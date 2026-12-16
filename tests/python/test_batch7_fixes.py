"""A reloaded page still gets its document over the HTTP long poll; every downloaded tool is pinned by hash."""
from __future__ import annotations

import json
import socket
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from desktop.canvas_http import CanvasHttpBridge


class AbandonedPollTests(unittest.TestCase):
    def setUp(self) -> None:
        self.web = tempfile.TemporaryDirectory()
        (Path(self.web.name) / "index.html").write_text("<!doctype html>", encoding="utf-8")
        self.bridge = CanvasHttpBridge(Path(self.web.name), on_message=lambda _message: None, preferred_port=None)
        self.base = self.bridge.start()
        self.address = (urlparse(self.base).hostname, urlparse(self.base).port)

    def tearDown(self) -> None:
        self.bridge.stop()
        self.web.cleanup()

    def _open_poll(self) -> socket.socket:
        """Start a long poll the way a page does, without reading the answer."""
        connection = socket.create_connection(self.address, timeout=5)
        connection.sendall((
            "GET /api/pull?wait=20 HTTP/1.1\r\n"
            f"Host: {self.address[0]}:{self.address[1]}\r\n"
            f"X-Bridge-Token: {self.bridge.control_token}\r\n\r\n"
        ).encode("ascii"))
        return connection

    def _pull(self, wait: bool = False) -> list[dict]:
        request = urllib.request.Request(self.base + "api/pull" + ("?wait=20" if wait else ""),
                                         headers={"X-Bridge-Token": self.bridge.control_token})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))["messages"]

    def test_message_sent_after_the_page_reloaded_reaches_the_new_page(self) -> None:
        old_page = self._open_poll()
        time.sleep(0.2)          # the poll is now waiting on the server
        old_page.close()         # the page reloads: its poll is abandoned
        time.sleep(0.2)
        self.bridge.post_json({"type": "load", "revision": 1, "snapshot": {"pages": []}})
        time.sleep(0.3)          # the abandoned poll wakes up first
        messages = self._pull()
        self.assertEqual([message["type"] for message in messages], ["load"],
                         "the abandoned poll swallowed the document the new page asked for")

    def test_two_messages_keep_their_order_past_an_abandoned_poll(self) -> None:
        old_page = self._open_poll()
        time.sleep(0.2)
        old_page.close()
        time.sleep(0.2)
        self.bridge.post_json({"type": "load", "revision": 1})
        self.bridge.post_json({"type": "ui_state", "revision": 1})
        time.sleep(0.3)
        self.assertEqual([message["type"] for message in self._pull()], ["load", "ui_state"])

    def test_a_live_poll_still_gets_its_message_at_once(self) -> None:
        import threading

        received: list[dict] = []
        poll = threading.Thread(target=lambda: received.extend(self._pull(wait=True)))
        poll.start()
        time.sleep(0.2)
        started = time.monotonic()
        self.bridge.post_json({"type": "ui_state", "revision": 2})
        poll.join(timeout=5)
        self.assertFalse(poll.is_alive())
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual([message["type"] for message in received], ["ui_state"])


class DownloadPinTests(unittest.TestCase):
    def test_every_downloaded_tool_is_pinned_by_sha256(self) -> None:
        from infrastructure.font_tools import FONT_CONVERTER
        from infrastructure.lvgl_simulator import PORTABLE_TOOLCHAIN, SDL2_RUNTIME

        pins = {**FONT_CONVERTER, **PORTABLE_TOOLCHAIN, "sdl2": SDL2_RUNTIME}
        self.assertEqual(sorted(pins), ["cmake", "compiler", "lv_font_conv", "ninja", "node", "sdl2"])
        for name, item in pins.items():
            with self.subTest(tool=name):
                self.assertTrue(str(item["url"]).startswith("https://"))
                self.assertRegex(str(item.get("sha256", "")), r"^[0-9a-f]{64}$")

    def test_a_download_with_other_bytes_is_rejected_and_removed(self) -> None:
        from infrastructure import lvgl_simulator

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "tool.zip"
            source.write_bytes(b"not the published archive")
            target = Path(folder) / "out" / "tool.zip"
            target.parent.mkdir()
            # A mismatch is retried like any failed download, then reported.
            with self.assertRaisesRegex(OSError, "校验失败"):
                lvgl_simulator._download_file(source.as_uri(), target, expected_sha256="0" * 64)
            self.assertFalse(target.exists(), "a rejected download must not be left for the next run to trust")

if __name__ == "__main__":
    unittest.main()
