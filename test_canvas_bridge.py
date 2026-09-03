#!/usr/bin/env python3
"""Tests for CanvasBridge revision protocol."""
from __future__ import annotations

import unittest

from canvas_bridge import CanvasBridge, CanvasState


class CanvasBridgeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
