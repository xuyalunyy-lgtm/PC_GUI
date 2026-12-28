#!/usr/bin/env python3
"""编辑预览快路径：低延迟传输、增量 Overlay、PreviewDelta 与临时 WASM 事务。"""
from __future__ import annotations

import json
import threading
import tempfile
import time
import unittest
import urllib.request
import urllib.error
from http.client import HTTPConnection
from pathlib import Path

from desktop.canvas_http import CanvasHttpBridge
from application.canvas_scene import build_scene
from codegen.v3.preview_delta import build_preview_delta


ROOT = Path(__file__).resolve().parents[2]


class PreviewFastPathTests(unittest.TestCase):
    def test_page_batch_preserves_concurrent_preview_order_even_on_failure(self) -> None:
        bridge = CanvasHttpBridge(ROOT / "canvas_web")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with bridge.page_response():
                bridge.post_json({"type": "scene", "revision": 2})
                worker = threading.Thread(target=bridge.post_json, args=({"type": "preview_program", "generation": 1},))
                worker.start()
                worker.join(timeout=1.0)
                self.assertFalse(worker.is_alive())
                self.assertIsNone(bridge.drain_outbound_envelope(timeout=0))
                with bridge.page_response():
                    bridge.post_json({"type": "preview_program", "generation": 2})
                self.assertIsNone(bridge.drain_outbound_envelope(timeout=0))
                raise RuntimeError("interrupted")
        messages = json.loads(bridge.drain_outbound_envelope())["messages"]
        self.assertEqual([m["type"] for m in messages], ["scene", "preview_program"])
        self.assertEqual(messages[-1]["generation"], 2)
        bridge.post_json({"type": "options"})
        self.assertEqual(json.loads(bridge.drain_outbound_envelope())["messages"][0]["type"], "options")

    def test_renderer_uses_keyed_overlay_updates(self) -> None:
        renderer = (ROOT / "canvas_web" / "renderer.js").read_text(encoding="utf-8")
        interact = (ROOT / "canvas_web" / "interact.js").read_text(encoding="utf-8")
        self.assertIn("reconcileWidgets", renderer)
        self.assertIn("updateInteraction", renderer)
        self.assertIn("layout-guide", renderer)
        self.assertNotIn('screen.innerHTML = ""', renderer)
        self.assertIn("requestAnimationFrame", interact)
        self.assertIn("updateTransientGeometry", interact)
        self.assertIn('type: "move_many"', interact)

    def test_runtime_exposes_transient_edit_contract(self) -> None:
        runtime = (ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js").read_text(encoding="utf-8")
        for name in (
            "beginTransientEdit",
            "setTransientGeometry",
            "setTransientProperty",
            "commitTransientEdit",
            "rollbackTransientEdit",
            "applyDelta",
            "_shouldForceHostRecreate",
        ):
            self.assertIn(name, runtime)
        self.assertIn("_frameCache", runtime)
        self.assertIn("_js_preview_host_begin_transient_edit", runtime)

    def test_preview_delta_classifies_hot_property_change(self) -> None:
        base = {
            "generation": 1,
            "screen": {"width": 320, "height": 240},
            "ops": [
                {"op": "create", "handle": 1, "kind": "label"},
                {"op": "set_geometry", "handle": 1, "x": {"kind": "px", "value": 0}, "y": {"kind": "px", "value": 0}, "w": {"kind": "px", "value": 40}, "h": {"kind": "px", "value": 20}},
                {"op": "set_text", "handle": 1, "text": "a"},
            ],
        }
        nxt = {
            "generation": 2,
            "screen": {"width": 320, "height": 240},
            "ops": [
                {"op": "create", "handle": 1, "kind": "label"},
                {"op": "set_geometry", "handle": 1, "x": {"kind": "px", "value": 8}, "y": {"kind": "px", "value": 0}, "w": {"kind": "px", "value": 40}, "h": {"kind": "px", "value": 20}},
                {"op": "set_text", "handle": 1, "text": "b"},
            ],
        }
        delta = build_preview_delta(base, nxt)
        self.assertEqual(delta["kind"], "hot")
        self.assertTrue(all(op["op"] in {"set_geometry", "set_text"} for op in delta["ops"]))

    def test_generation_markers_do_not_replay_a_page_for_one_text_edit(self) -> None:
        from codegen.v3.lower import lower_project
        from codegen.v3.preview_program import emit_preview_program
        from application.editor_core import empty_project

        spec = empty_project()
        widget = {"id": "caption", "type": "label", "text": "Before"}
        spec["pages"][0]["widgets"] = [widget]
        before = emit_preview_program(lower_project(spec), generation=8).to_dict()
        widget["text"] = "After"
        after = emit_preview_program(lower_project(spec), generation=9).to_dict()
        delta = build_preview_delta(before, after)
        self.assertEqual((delta["kind"], delta["base_generation"], delta["generation"]), ("hot", 8, 9))
        self.assertEqual([(op["op"], op["text"]) for op in delta["ops"]], [("set_text", "After")])

    def test_pixel_replay_matches_full_emission_and_leaves_derived_sizes_to_compiler(self):
        from application.dsl_patch import apply_ops
        from application.editor_core import empty_project
        from application.preview_compiler import _pixel_edits
        from codegen.v3.lower import lower_project
        from codegen.v3.preview_delta import update_pixel_geometry
        from codegen.v3.preview_program import emit_preview_program

        spec = empty_project()
        page = spec["pages"][0]
        page["widgets"] = [{"type": "button", "id": "go", "text": "开始", "x": 11},
                           {"type": "table", "id": "readings", "text": "A|B", "width": 60},
                           {"type": "container", "id": "fluid", "width": "100%"}]
        base = emit_preview_program(lower_project(spec), generation=6).to_dict()
        ops = [{"op": "replace", "path": "/pages/0/widgets/0/x", "value": 5},
               {"op": "add", "path": "/pages/0/widgets/1/y", "value": 12}]
        updated = apply_ops(spec, ops)
        expected = emit_preview_program(lower_project(updated), generation=7).to_dict()
        actual, delta = update_pixel_geometry(base, _pixel_edits(updated, page["name"], ops), 7)
        self.assertEqual(actual, expected)
        self.assertEqual(delta["ops"], build_preview_delta(base, expected)["ops"])
        self.assertEqual(base, emit_preview_program(lower_project(spec), generation=6).to_dict())
        self.assertIsNone(_pixel_edits(spec, page["name"], [{**ops[0], "path": "/pages/0/widgets/1/width"}]))
        self.assertIsNone(_pixel_edits(spec, "elsewhere", ops))
        self.assertIsNone(update_pixel_geometry(base, {"fluid": {"w": 30}}, 7))

    def test_scene_exposes_layout_guides(self) -> None:
        scene = build_scene(
            {
                "screen": {"width": 320, "height": 240},
                "pages": [{
                    "name": "main",
                    "widgets": [{
                        "id": "root",
                        "type": "container",
                        "x": 0,
                        "y": 0,
                        "width": 200,
                        "height": 100,
                        "layout": {"type": "flex", "flow": "row", "row_gap": 4},
                    }],
                }],
            },
            layout_assist=True,
        )
        self.assertEqual(len(scene["layout_guides"]), 1)
        self.assertEqual(scene["layout_guides"][0]["type"], "flex")

    def test_long_poll_returns_as_soon_as_message_arrives(self) -> None:
        bridge = CanvasHttpBridge(ROOT / "canvas_web")
        bridge.start()
        result: dict = {}

        def receive() -> None:
            with urllib.request.urlopen(
                urllib.request.Request(
                    bridge.base_url + "api/pull?wait=20", headers=bridge.control_headers()
                ),
                timeout=2,
            ) as response:
                result.update(json.loads(response.read().decode("utf-8")))

        thread = threading.Thread(target=receive, daemon=True)
        started = time.perf_counter()
        thread.start()
        time.sleep(0.03)
        bridge.post_json({"type": "probe"})
        thread.join(timeout=1)
        elapsed = time.perf_counter() - started
        bridge.stop()
        self.assertFalse(thread.is_alive())
        self.assertLess(elapsed, 0.5)
        self.assertEqual(result["messages"][0]["type"], "probe")
        self.assertGreater(result["messages"][0]["sequence"], 0)

    def test_http_bridge_serves_both_versioned_kernel_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bridge = CanvasHttpBridge(ROOT / "canvas_web")
            bridge.set_extra_root("preview_wasm", root)
            bridge.start()
            try:
                for folder in ("dist", "dist/lvgl8"):
                    (root / folder).mkdir()
                    for suffix in ("js", "wasm"):
                        name = f"{folder}/lvgl_preview.{suffix}"
                        (root / name).write_bytes(name.encode("ascii"))
                        with urllib.request.urlopen(bridge.base_url + "preview_wasm/" + name, timeout=2) as response:
                            self.assertEqual(response.read(), name.encode("ascii"))
                            if suffix == "wasm":
                                self.assertEqual(response.headers.get_content_type(), "application/wasm")
            finally:
                bridge.stop()

    def test_http_bridge_rejects_traversal_and_malformed_posts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "web"
            root.mkdir()
            (root / "index.html").write_text("ok", encoding="utf-8")
            outside = Path(tmp) / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            bridge = CanvasHttpBridge(root)
            bridge.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as traversal:
                    urllib.request.urlopen(bridge.base_url + "../secret.txt", timeout=2)
                self.assertEqual(traversal.exception.code, 404)
                request = urllib.request.Request(
                    bridge.base_url + "api/push", data=b"not-json", method="POST",
                    headers={"Content-Type": "application/json", **bridge.control_headers()},
                )
                with self.assertRaises(urllib.error.HTTPError) as malformed:
                    urllib.request.urlopen(request, timeout=2)
                self.assertEqual(malformed.exception.code, 400)
                wrong = urllib.request.Request(bridge.base_url + "other", data=b"{}", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as wrong_path:
                    urllib.request.urlopen(wrong, timeout=2)
                self.assertEqual(wrong_path.exception.code, 404)
            finally:
                bridge.stop()

    def test_http_control_channel_requires_token_and_same_origin(self) -> None:
        seen: list[dict] = []
        bridge = CanvasHttpBridge(ROOT / "canvas_web", on_message=seen.append)
        bridge.start()
        connection = HTTPConnection("127.0.0.1", bridge.port, timeout=2)
        origin = bridge.base_url.rstrip("/")
        token = bridge.control_headers()
        payload = b'{"type":"probe"}'

        def request(method: str, path: str, headers: dict[str, str], body: bytes | None = None):
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.getheader("Access-Control-Allow-Origin"), response.read()

        try:
            bridge.post_json({"type": "queued", "value": "keep for editor"})
            for name, headers, expected in (
                ("missing token", {}, 401),
                ("wrong token", {"X-Bridge-Token": "wrong"}, 401),
                ("foreign host", {**token, "Host": "other.invalid"}, 403),
                ("foreign origin", {**token, "Origin": "http://localhost:5173"}, 403),
            ):
                with self.subTest(name=name):
                    self.assertEqual(request("GET", "/api/pull", headers)[:2], (expected, None))
                    self.assertEqual(request("POST", "/api/push", {
                        **headers, "Content-Type": "application/json",
                    }, payload)[:2], (expected, None))

            self.assertEqual(request("OPTIONS", "/api/push", {
                "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
            })[:2], (403, None))
            self.assertEqual(request("POST", "/api/push", {
                **token, "Origin": origin, "Content-Type": "text/plain",
            }, payload)[:2], (415, None))
            self.assertEqual(seen, [])

            status, _cors, body = request("GET", "/api/pull", token)
            self.assertEqual(status, 200)
            queued, = json.loads(body)["messages"]
            self.assertEqual((queued["type"], queued["value"]), ("queued", "keep for editor"))
            self.assertEqual(request("POST", "/api/push", {
                **token, "Origin": origin, "Content-Type": "application/json; charset=utf-8",
            }, payload)[:2], (200, None))
            self.assertEqual(seen, [{"type": "probe"}])
        finally:
            connection.close()
            bridge.stop()

    def test_http_bridge_coalesces_only_latest_wins_messages(self) -> None:
        bridge = CanvasHttpBridge(ROOT / "canvas_web")
        for value in range(20):
            bridge.post_json({"type": "preview_program", "document_revision": value})
            bridge.post_json({"type": "options", "selected_ids": [str(value)]})
        bridge.post_json({"type": "patch", "revision": 1})
        bridge.post_json({"type": "patch", "revision": 2})
        bridge.start()
        try:
            with urllib.request.urlopen(
                urllib.request.Request(bridge.base_url + "api/pull", headers=bridge.control_headers()),
                timeout=2,
            ) as response:
                queued = json.load(response)["messages"]
        finally:
            bridge.stop()
        self.assertEqual([item["document_revision"] for item in queued if item["type"] == "preview_program"], [19])
        self.assertEqual([item["selected_ids"] for item in queued if item["type"] == "options"], [["19"]])
        self.assertEqual([item["revision"] for item in queued if item["type"] == "patch"], [1, 2])

    def test_webview2_bridge_has_native_transport(self) -> None:
        bridge = (ROOT / "canvas_web" / "bridge.js").read_text(encoding="utf-8")
        host = (ROOT / "desktop" / "canvas_webview_host.cs").read_text(encoding="utf-8")
        self.assertIn("PreviewTransport", bridge)
        self.assertIn("chrome.webview", bridge)
        self.assertIn("WebMessageReceived", host)
        self.assertIn("PostWebMessageAsJson", host)
        self.assertIn("FormClosing", host)
        self.assertIn("allow_close", host)
        self.assertIn("api/pull?wait=20", host)
        self.assertIn("host_event", bridge)

if __name__ == "__main__":
    unittest.main()
