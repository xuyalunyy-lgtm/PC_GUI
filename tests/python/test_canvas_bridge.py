#!/usr/bin/env python3
"""Tests for CanvasBridge revision protocol."""
from __future__ import annotations

import json
import unittest
import tempfile
from http.client import HTTPConnection
from pathlib import Path
from urllib.request import Request, urlopen

from application.canvas_bridge import CanvasBridge, CanvasState
from desktop.canvas_http import CanvasHttpBridge


class CanvasBridgeTests(unittest.TestCase):
    def test_only_published_document_roots_are_shared_and_patches_leave_them_unchanged(self) -> None:
        bridge = CanvasBridge()
        document = {"pages": [{"name": "one"}, {"name": "two"}]}
        bridge.load(document, 1)
        document["pages"][0]["name"] = "changed"
        self.assertEqual(bridge.snapshot["pages"][0]["name"], "one")
        bridge.load(document, 2, published=True)
        self.assertIs(bridge.snapshot, document)
        bridge.patch([{"op": "replace", "path": "/pages/0/name", "value": "patched"}], 3)
        self.assertEqual(document["pages"][0]["name"], "changed")
        self.assertEqual(bridge.snapshot["pages"][0]["name"], "patched")
        self.assertIs(bridge.snapshot["pages"][1], document["pages"][1])

    def test_load_and_patch(self) -> None:
        outbound: list[dict] = []
        bridge = CanvasBridge(on_outbound=outbound.append)
        bridge.load({"screen": {"width": 320}, "pages": []}, 1)
        self.assertEqual(bridge.revision, 1)
        self.assertEqual(outbound[-1]["type"], "load")
        bridge.patch([{"op": "replace", "path": "/screen/width", "value": 480}], 2)
        self.assertEqual(bridge.revision, 2)
        self.assertEqual(bridge.snapshot["screen"]["width"], 480)
        self.assertEqual(outbound[-1]["type"], "patch")
        self.assertEqual(outbound[-1]["protocol"], 2)
        self.assertEqual(outbound[-1]["base_revision"], 1)

    def test_reject_out_of_order_patch(self) -> None:
        outbound: list[dict] = []
        bridge = CanvasBridge(on_outbound=outbound.append)
        bridge.load({"a": 1}, 3)
        outbound.clear()
        message = bridge.patch([{"op": "replace", "path": "/a", "value": 2}], 5)
        self.assertEqual(message["type"], "load")
        self.assertEqual(message["revision"], 3)

    def test_request_full_sync_after_gap(self) -> None:
        bridge = CanvasBridge()
        bridge.load({"a": 1}, 1)
        bridge.handle_web_message({"type": "request_full_sync"})
        self.assertEqual(bridge.revision, 1)

    def test_intent_callback(self) -> None:
        seen: list[dict] = []
        bridge = CanvasBridge(on_intent=seen.append)
        bridge.handle_web_message({"type": "intent", "intent": {"type": "select", "ids": ["btn"]}})
        self.assertEqual(seen[0]["type"], "select")

    def test_ready_marks_state(self) -> None:
        states: list[CanvasState] = []
        bridge = CanvasBridge(on_state=lambda s, _d: states.append(s))
        bridge.handle_web_message({"type": "ready"})
        self.assertEqual(bridge.state, CanvasState.READY)
        self.assertIn(CanvasState.READY, states)

    def test_sync_from_document_continuous(self) -> None:
        outbound: list[dict] = []
        bridge = CanvasBridge(on_outbound=outbound.append)
        bridge.load({"value": 1}, 1)
        outbound.clear()
        bridge.sync_from_document({"value": 2}, 2)
        self.assertEqual(outbound[-1]["type"], "patch")
        self.assertEqual(bridge.snapshot["value"], 2)

    def test_reopening_identical_project_advances_the_receivers_base(self) -> None:
        sent = []
        bridge = CanvasBridge(on_outbound=sent.append)
        bridge.load({"width": 100}, 3)
        bridge.sync_from_document({"width": 100}, 4)
        bridge.sync_from_document({"width": 140}, 5)
        self.assertEqual([message["base_revision"] for message in sent[1:]], [3, 4])
        self.assertEqual([message["revision"] for message in sent], [3, 4, 5])

    def test_sync_from_document_accepts_transaction_ops(self) -> None:
        outbound: list[dict] = []
        bridge = CanvasBridge(on_outbound=outbound.append)
        bridge.load({"pages": [{"name": "main", "widgets": [{"id": "a", "text": "A"}]}]}, 1)
        outbound.clear()
        bridge.sync_from_document(
            {"pages": [{"name": "main", "widgets": [{"id": "a", "text": "B"}]}]},
            2,
            operations=[{"op": "replace", "path": "/pages/0/widgets/0/text", "value": "B"}],
            change_set={"kinds": ["hot"]},
        )
        self.assertEqual(outbound[-1]["type"], "patch")
        self.assertEqual(outbound[-1]["change_set"]["kinds"], ["hot"])
        self.assertEqual(bridge.snapshot["pages"][0]["widgets"][0]["text"], "B")

    def test_ui_projection_delta_is_latest_revision_scoped(self) -> None:
        from application.editor_service import EditorService

        service = EditorService.__new__(EditorService)
        service._last_ui_projection = None
        first = {"type": "ui_state", "lean": True, "revision": 1, "selected_ids": []}
        second = {"type": "ui_state", "lean": True, "revision": 2, "selected_ids": ["button_1"]}
        self.assertEqual(service.format_ui_message(first)["type"], "ui_state")
        delta = service.format_ui_message(second)
        self.assertEqual(delta["type"], "ui_delta")
        self.assertEqual(delta["base_revision"], 1)
        self.assertEqual(delta["base_projection_sequence"], 1)
        self.assertEqual(delta["changes"]["selected_ids"], ["button_1"])

    def test_http_coalesces_ui_delta_fields_without_losing_projection_continuity(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bridge = CanvasHttpBridge(Path(folder))
            bridge.post_json({
                "type": "ui_delta", "base_revision": 3, "revision": 3,
                "base_projection_sequence": 8, "projection_sequence": 9,
                "changes": {"selected_ids": ["a"]},
            })
            bridge.post_json({
                "type": "ui_delta", "base_revision": 3, "revision": 3,
                "base_projection_sequence": 9, "projection_sequence": 10,
                "changes": {"status": "完成"},
            })
            bridge.start()
            try:
                with urlopen(Request(bridge.base_url + "api/pull", headers=bridge.control_headers()), timeout=2) as response:
                    envelope = json.load(response)
            finally:
                bridge.stop()
            merged, = envelope["messages"]
            self.assertEqual(envelope["message_bytes"], [
                len(json.dumps(merged, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            ])
            self.assertEqual(merged["base_projection_sequence"], 8)
            self.assertEqual(merged["projection_sequence"], 10)
            self.assertEqual(merged["changes"]["selected_ids"], ["a"])
            self.assertEqual(merged["changes"]["status"], "完成")

    def test_full_projection_is_a_coalescing_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bridge = CanvasHttpBridge(Path(folder))
            bridge.start()
            try:
                bridge.post_json({"type": "ui_delta", "revision": 3, "base_revision": 2,
                                  "base_projection_sequence": 7, "projection_sequence": 8,
                                  "changes": {"current_page": "previous"}})
                bridge.post_json({"type": "ui_state", "revision": 3, "projection_sequence": 9,
                                  "current_page": "main", "selected_ids": []})
                bridge.post_json({"type": "ui_delta", "revision": 3, "base_revision": 3,
                                  "base_projection_sequence": 9, "projection_sequence": 10,
                                  "changes": {"selected_ids": ["label"]}})
                with urlopen(Request(bridge.base_url + "api/pull", headers=bridge.control_headers()), timeout=2) as response:
                    first, reset, selection = json.load(response)["messages"]
                self.assertEqual(first["changes"]["current_page"], "previous")
                self.assertEqual(selection["base_projection_sequence"], reset["projection_sequence"])
                self.assertEqual({**reset, **selection["changes"]}["current_page"], "main")
                self.assertEqual(selection["changes"]["selected_ids"], ["label"])
            finally:
                bridge.stop()

    def test_control_requests_reuse_connection_without_replaying_edits(self) -> None:
        seen: list[str] = []
        with tempfile.TemporaryDirectory() as folder:
            bridge = CanvasHttpBridge(Path(folder))

            def receive(message: dict) -> None:
                request_id = message["payload"]["request_id"]
                seen.append(request_id)
                bridge.post_json({"type": "command_result", "result": {"request_id": request_id, "ok": True}})

            bridge.on_message = receive
            bridge.start()
            connection = HTTPConnection("127.0.0.1", bridge.port, timeout=2)
            try:
                connection.connect()
                socket = connection.sock
                for request_id in ("undo-1", "redo-2", "undo-3"):
                    body = json.dumps({"type": "command", "payload": {"request_id": request_id}})
                    connection.request("POST", "/api/push", body, {"Content-Type": "application/json", **bridge.control_headers()})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    response.read()
                    connection.request("GET", "/api/pull", headers=bridge.control_headers())
                    response = connection.getresponse()
                    reply, = json.load(response)["messages"]
                    self.assertEqual(reply["result"]["request_id"], request_id)
                    self.assertIs(connection.sock, socket)
                self.assertEqual(seen, ["undo-1", "redo-2", "undo-3"])
            finally:
                connection.close()
                bridge.stop()


if __name__ == "__main__":
    unittest.main()
