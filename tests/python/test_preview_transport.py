"""Large WebView preview frames travel separately from the ordered command pipe."""
from __future__ import annotations

import http.client
import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from queue import Queue
import tempfile
import unittest
from unittest.mock import Mock

from desktop.canvas_http import CanvasHttpBridge
from desktop.webview2_embed import WebView2Host
from infrastructure.project_assets import ProjectAssets


def _wire(message: dict) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _frame(revision=7, text="中文" * 12000, scope="first"):
    return {
        "type": "preview_program", "protocol": 2, "page": "main", "page_preview": True, "document_revision": revision,
        "preview_generation": revision, "lvgl_release": "9.5.0", "runtime_revision": 4,
        "program": {"initial_page": "main", "resource_scope": scope, "ops": [{"op": "set_text", "text": text}]},
    }


class PreviewTransportTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = WebView2Host.__new__(WebView2Host)  # No native window or WebView process.
        self.host._stdio_bridge = True
        self.received = []
        self.host.on_message = lambda raw: self.received.append(json.loads(raw))
        self.bridge = self.host._http = CanvasHttpBridge(root, on_message=self.host._on_http_message)
        self.addCleanup(self.bridge.stop)

    def _receive(self, message):
        incoming = Queue()
        incoming.put((message, len(_wire(message)) + 1))
        incoming.put(None)
        self.host._inbound_dispatch_loop(incoming)

    def _drain(self):
        envelope = json.loads(self.bridge.drain_outbound_envelope())
        self.assertEqual(envelope["message_bytes"], [len(_wire(m)) for m in envelope["messages"]])
        return envelope["messages"]

    def _send(self, message):
        self.host.post_json(message)
        frame, = self._drain()
        return frame

    def _request(self, *headers, route="/api/preview", method="GET"):
        conn = http.client.HTTPConnection("127.0.0.1", self.bridge.port, timeout=3)
        try:
            conn.putrequest(method, route)
            for name, value in headers:
                conn.putheader(name, value)
            conn.endheaders()
            with conn.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_native_fetch_preserves_json_and_counts_full_frame_once(self):
        origin = self.bridge.start().rstrip("/")
        ready = {"type": "ready", "preview_fetch": True}
        self._receive(ready)
        self.assertEqual(self.received, [ready])
        frame = _frame()
        descriptor = self._send(frame)
        expected = _wire({**frame, "sequence": 1, "kind": "preview_program"})
        self.assertEqual(descriptor, {
            "type": "preview_program", "sequence": 1, "document_revision": 7,
            "page": "main", "resource_scope": "first", "runtime_revision": 4, "lvgl_release": "9.5.0",
            "ticket": descriptor["ticket"], "bytes": len(expected),
        })
        self.assertNotIn(self.bridge.control_token, json.dumps(descriptor))
        self.assertLess(len(_wire(descriptor)), 512)
        before = self.host.bridge_telemetry
        self.assertEqual(before, {
            "inbound_messages": 1, "inbound_bytes": len(_wire(ready)) + 1, "inbound_by_type": {"ready": 1},
            "outbound_messages": 1, "outbound_bytes": len(expected), "outbound_by_type": {"preview_program": 1},
        })
        status, headers, body = self._request(("Origin", origin), ("X-Preview-Ticket", descriptor["ticket"]))
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(body, expected)
        self.assertEqual(self.host.bridge_telemetry, before)

    def test_consecutive_page_requests_reuse_the_connection_but_not_the_ticket(self):
        self.bridge.start()
        self._receive({"type": "ready", "preview_fetch": True})
        conn = http.client.HTTPConnection("127.0.0.1", self.bridge.port, timeout=3)
        self.addCleanup(conn.close)
        first = self._send(_frame())["ticket"]
        conn.request("GET", "/api/preview", headers={"X-Preview-Ticket": first})
        socket = conn.sock
        with conn.getresponse() as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["sequence"], 1)
        self.assertIsNotNone(socket)
        self.assertIs(conn.sock, socket)
        for _ in range(2):
            latest = self._send(_frame())["ticket"]
        for ticket, status in [(first, 404), (latest, 200)]:
            conn.request("GET", "/api/preview", headers={"X-Preview-Ticket": ticket})
            with conn.getresponse() as response:
                self.assertEqual(response.status, status)
                data = response.read()
                if status == 200:
                    self.assertEqual(json.loads(data)["sequence"], 3)
            self.assertIs(conn.sock, socket)
        conn.request("GET", "/api/preview")
        with conn.getresponse() as response:
            self.assertEqual(response.status, 403)

    def test_aborting_a_superseded_frame_is_local_to_its_connection(self):
        self.bridge.start()
        self._receive({"type": "ready", "preview_fetch": True})
        ticket = self._send(_frame())["ticket"]
        handler_class = self.bridge._server.RequestHandlerClass
        handler = handler_class.__new__(handler_class)
        handler.path = "/api/preview"
        handler.headers = BaseHTTPRequestHandler.MessageClass()
        handler.headers["Host"] = f"127.0.0.1:{self.bridge.port}"
        handler.headers["X-Preview-Ticket"] = ticket
        handler._send = Mock(side_effect=ConnectionAbortedError)
        handler.do_GET()
        self.assertEqual(handler._send.call_args.args[0], 200)
        self.assertTrue(handler.close_connection)
        self.assertEqual(self._request(("X-Preview-Ticket", ticket))[0], 200)
        handler._send.side_effect = OSError("unrelated send failure")
        with self.assertRaisesRegex(OSError, "unrelated"):
            handler.do_GET()

    def test_only_a_valid_ticket_header_and_local_origin_can_fetch(self):
        origin = self.bridge.start().rstrip("/")
        self._receive({"type": "ready", "preview_fetch": True})
        ticket = self._send(_frame())["ticket"]
        valid = ("X-Preview-Ticket", ticket)
        foreign = ("Origin", "https://foreign.invalid")
        self.assertEqual(self._request()[0], 403)
        self.assertEqual(self._request(("X-Bridge-Token", self.bridge.control_token))[0], 403)
        self.assertEqual(self._request(("X-Preview-Ticket", "é"))[0], 403)
        for extra in (valid, foreign, ("Host", "foreign.invalid"), ("Origin", "null")):
            with self.subTest(extra=extra[0]):
                self.assertEqual(self._request(valid, extra)[0], 403)
        self.assertEqual(self._request(valid, ("Origin", origin), foreign)[0], 403)
        self.assertEqual(self._request(route="/api/preview?ticket=" + ticket)[0], 403)
        self.assertEqual(self._request(foreign, method="OPTIONS")[0], 403)
        self.assertEqual(self._request(("X-Preview-Ticket", self.bridge.control_token))[0], 404)
        self.assertEqual(self._request(valid)[0], 200)

    def test_only_last_two_frames_survive_and_resource_switch_expires_them(self):
        self.bridge.start()
        self.host.set_project_assets(ProjectAssets(token="first"))
        self._receive({"type": "ready", "preview_fetch": True})
        tickets = [self._send(_frame(rev))["ticket"] for rev in (1, 2, 3)]
        self.assertEqual(len(set(tickets)), 3)
        self.assertEqual(self._request(("X-Preview-Ticket", tickets[0]))[0], 404)
        self.host.set_project_assets(ProjectAssets(token="first"))
        for revision, ticket in enumerate(tickets[1:], 2):
            status, _, body = self._request(("X-Preview-Ticket", ticket))
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["document_revision"], revision)
        self.host.set_project_assets(ProjectAssets(token="second"))
        for ticket in tickets[1:]:
            self.assertEqual(self._request(("X-Preview-Ticket", ticket))[0], 404)
        current = self._send(_frame(scope="second"))["ticket"]
        self.assertEqual(self._request(("X-Preview-Ticket", current))[0], 200)

    def test_fetch_is_opt_in_for_stdio_and_inline_recovery_precedes_sync_callback(self):
        self.assertIn("program", self._send(_frame()))
        for value in (False, 1, "true", None):
            self._receive({"type": "ready", "preview_fetch": value})
            self.assertIn("program", self._send(_frame()))
        self._receive({"type": "ready", "preview_fetch": True})
        self._receive({"type": "request_full_sync"})
        self.assertIn("ticket", self._send(_frame()))
        self.host.on_message = lambda raw: self.host.post_json(_frame())
        self._receive({"type": "request_full_sync", "inline_preview": True})
        self.assertIn("program", self._drain()[0])
        self.assertIn("program", self._send(_frame()))
        self._receive({"type": "ready", "preview_fetch": True})
        self.assertIn("ticket", self._drain()[0])
        self._receive({"type": "ready"})
        self.assertIn("program", self._drain()[0])
        self.host._stdio_bridge = False
        self.host._on_http_message({"type": "ready", "preview_fetch": True})
        self.assertIn("program", self._drain()[0])

    def test_only_full_large_programs_use_tickets_and_latest_frame_wins(self):
        self._receive({"type": "ready", "preview_fetch": True})
        self.assertIn("program", self._send(_frame(text="small")))
        self.assertIn("program", self._send({**_frame(), "page_preview": False}))
        self.assertIn("program", self._send({**_frame(), "preview_delta": {"kind": "hot"}}))
        edit = {"type": "preview_program", "document_revision": 8, "op_edits": [[0, {"text": "x" * 70000}]]}
        self.assertIn("op_edits", self._send(edit))
        self.assertIn("program", self._send({**_frame(), "type": "scene"}))
        self.host.post_json(_frame(9))
        self.host.post_json({"type": "command_result", "result": {"command": "select"}})
        self.host.post_json(_frame(10))
        ack, last = self._drain()
        self.assertEqual(ack["type"], "command_result")
        self.assertEqual(last["document_revision"], 10)
        self.assertIn("ticket", last)
        self.assertEqual(self.host.bridge_telemetry["outbound_by_type"],
                         {"preview_program": 6, "scene": 1, "command_result": 1})


if __name__ == "__main__":
    unittest.main()
