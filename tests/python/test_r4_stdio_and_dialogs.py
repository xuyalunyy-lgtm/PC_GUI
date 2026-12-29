"""R4 tests: duplex stdio NDJSON bridge, native C# host file dialogs, and HTTP fallback."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from desktop.canvas_http import CanvasHttpBridge
from desktop.webview2_embed import (
    LAUNCH_BROWSER_DEBUG, LAUNCH_DESKTOP, WebView2Host, ensure_webview2_host, webview2_sdk_directory,
)


ROOT = Path(__file__).resolve().parents[2]


class R4StdioAndNativeDialogsTests(unittest.TestCase):
    def test_destroy_never_terminates_browsers_sharing_a_persistent_profile(self) -> None:
        for private in (False, True):
            with self.subTest(private=private), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch("desktop.webview2_embed.PREVIEW_CACHE_DIR", Path(tmp)), \
                    mock.patch.dict(os.environ, AGENT_GUI_EPHEMERAL_WEBVIEW2="1" if private else ""), \
                    mock.patch("desktop.webview2_embed.stop_browser_tree", return_value=[]) as stop:
                host = WebView2Host(mode=LAUNCH_DESKTOP)
                host._edge_proc = mock.Mock(pid=31415, stdin=None, stdout=None)
                host._edge_proc.poll.return_value = 0
                host.destroy()
                if private:
                    stop.assert_called_once_with(31415, since=host._edge_launched_at)
                else:
                    stop.assert_not_called()

    def test_queued_selection_projection_cannot_be_merged_past_its_ack(self) -> None:
        bridge = CanvasHttpBridge(ROOT)
        self.addCleanup(bridge.stop)
        for number in (1, 2):
            bridge.post_json({"type": "options", "options": {"selected_ids": [str(number)]}})
            bridge.post_json({"type": "ui_delta", "revision": 9, "base_revision": 9,
                              "projection_sequence": number, "base_projection_sequence": number - 1,
                              "changes": {"selected_ids": [str(number)]}})
            bridge.post_json({"type": "command_result", "result": {
                "command": "select", "ok": True, "request_id": str(number)}})
        queued = json.loads(bridge.drain_outbound_envelope())["messages"]
        self.assertEqual([m["type"] for m in queued], ["options", "ui_delta", "command_result"] * 2)
        for options, projection, ack in zip(queued[::3], queued[1::3], queued[2::3]):
            self.assertEqual(options["options"]["selected_ids"], projection["changes"]["selected_ids"])
            self.assertEqual(projection["changes"]["selected_ids"], [ack["result"]["request_id"]])

    def test_canvas_http_drain_outbound_envelope_and_inbound_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bridge = CanvasHttpBridge(Path(tmp))
            try:
                bridge.post_json({"type": "options", "options": {"page": "p1"}})
                bridge.post_json({"type": "command_result", "result": {"ok": True, "command": "save"}})
                bridge.post_json({"type": "options", "options": {"page": "p2"}})
                bridge.post_json({"type": "ui_state", "revision": 2, "status": "新状态"})
                raw = bridge.drain_outbound_envelope(timeout=0.1)
                self.assertIsNotNone(raw)
                envelope = json.loads(raw.decode("utf-8"))
                types = [m["type"] for m in envelope["messages"]]
                self.assertIn("command_result", types)
                self.assertEqual(envelope["messages"][-1]["status"], "新状态")
                self.assertEqual(len(envelope["message_bytes"]), len(envelope["messages"]))
                self.assertIsNone(bridge.drain_outbound_envelope(timeout=0.05))

                sample_in = {"type": "command", "name": "validate", "payload": {"request_id": "r1"}}
                bridge.record_inbound_message(sample_in, 64)
                self.assertGreaterEqual(bridge.telemetry["inbound_messages"], 1)
                self.assertGreaterEqual(bridge.telemetry["inbound_bytes"], 64)
            finally:
                bridge.stop()

    def test_webview2_embed_stdio_duplex_pipe_roundtrip_utf8(self) -> None:
        received: list[dict] = []
        done = threading.Event()

        def on_msg(raw: str) -> None:
            received.append(json.loads(raw))
            if len(received) >= 2:
                done.set()

        embed = WebView2Host(on_message=on_msg, mode=LAUNCH_DESKTOP)
        echo_script = (
            "import sys, json\n"
            "for line in sys.stdin.buffer:\n"
            "    env = json.loads(line.decode('utf-8'))\n"
            "    for msg in env.get('messages', []):\n"
            "        reply = {'type': 'echo', 'text': msg.get('text'), 'seq': msg.get('seq')}\n"
            "        sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + '\\n').encode('utf-8'))\n"
            "        sys.stdout.buffer.flush()\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-u", "-c", echo_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )
        try:
            embed._edge_proc = proc
            embed._stdio_stop.clear()
            embed._start_stdio_threads()

            embed.post_json({"type": "ping", "seq": 1, "text": "打开 DSL · 中文"})
            embed.post_json({"type": "ping", "seq": 2, "text": "保存成功 72°C"})
            self.assertTrue(done.wait(timeout=5.0), f"Timed out waiting for stdio echo; got {received}")
            self.assertEqual(received[0], {"type": "echo", "text": "打开 DSL · 中文", "seq": 1})
            self.assertEqual(received[1], {"type": "echo", "text": "保存成功 72°C", "seq": 2})
            self.assertGreaterEqual(embed.bridge_telemetry["inbound_messages"], 2)
        finally:
            embed.destroy()

    def test_webview2_embed_transport_selection_and_http_fallback(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_GUI_HTTP_BRIDGE", None)
            desktop_embed = WebView2Host(mode=LAUNCH_DESKTOP)
            try:
                self.assertEqual(desktop_embed.bridge_transport, "stdio")
            finally:
                desktop_embed.destroy()

            debug_embed = WebView2Host(mode=LAUNCH_BROWSER_DEBUG)
            try:
                self.assertEqual(debug_embed.bridge_transport, "http")
            finally:
                debug_embed.destroy()

        with mock.patch.dict(os.environ, {"AGENT_GUI_HTTP_BRIDGE": "1"}, clear=False):
            http_embed = WebView2Host(mode=LAUNCH_DESKTOP)
            try:
                self.assertEqual(http_embed.bridge_transport, "http")
            finally:
                http_embed.destroy()

    def test_native_host_supports_stdio_bridge_and_winforms_file_dialogs(self) -> None:
        source = (ROOT / "desktop" / "canvas_webview_host.cs").read_text(encoding="utf-8")
        for needle in (
            "--stdio-bridge",
            "RelayStdioOutboundAsync",
            "DisableStdioInheritance",
            "SetHandleInformation",
            "OpenFileDialog",
            "SaveFileDialog",
            "FolderBrowserDialog",
            "MaxJsonLength",
        ):
            self.assertIn(needle, source)
        # The UI thread never writes the pipe; a background writer drains a queue.
        handler = source[source.index("core.WebMessageReceived +="):source.index("form.FormClosed +=")]
        self.assertNotIn("stdioOut.WriteLine", handler)
        self.assertIn("stdioQueue.Add(", handler)
        self.assertIn("GetConsumingEnumerable()", source)
        # Every remaining picker runs in the host, owned by the window.
        for picked in ("_picked_archive_dst", "_picked_archive_src", "_picked_archive_dest", "_picked_video", "_picked_font"):
            self.assertIn(f'"{picked}"', source)
        # The window closes when the kernel's output ends without an allowed close.
        self.assertIn("onKernelExit()", source)
        if sys.platform == "win32":
            # Compile the current source even if a running editor has the
            # workspace copy locked or an older binary has a newer timestamp.
            with tempfile.TemporaryDirectory() as folder:
                sdk = Path(folder)
                for dll in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
                    shutil.copyfile(webview2_sdk_directory() / dll, sdk / dll)
                host, status = ensure_webview2_host(sdk_directory=sdk)
                self.assertIsNotNone(host, f"CanvasWebViewHost compilation failed: {status}")
                self.assertIn(b"PostWebMessageAsString", host.read_bytes())


if __name__ == "__main__":
    unittest.main()
