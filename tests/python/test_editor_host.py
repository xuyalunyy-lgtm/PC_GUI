from __future__ import annotations

import copy
import json
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from application.canvas_bridge import CanvasBridge, CanvasState
from application.document_lifecycle import RecoveryStore
from domain.generation import resolve_generation_target
from application.editor_core import empty_project
from application.editor_service import EditorService
from infrastructure.project_assets import ProjectAssets


class EditorHostPortTests(unittest.TestCase):
    def setUp(self) -> None:
        # No document, filesystem, preview compiler or desktop process is
        # needed to exercise transport ordering and ownership of callbacks.
        self.service = object.__new__(EditorService)
        self.service._command_lock = threading.RLock()
        # Host dispatch records how long it holds the command lock.
        self.service._runtime_metrics_lock = threading.Lock()
        self.service._runtime_samples = {}
        self.service.logger = Mock()
        self.service._canvas_bridge = Mock(spec=CanvasBridge)
        self.service._resources = ProjectAssets(bundled_dir=None, legacy_dir=None)
        self.service._ensure_preview_font_mount = Mock()
        self.service._on_canvas_state = Mock()
        self.service.ui_state = Mock(return_value={"revision": 3})
        self.service.format_ui_message = Mock(side_effect=lambda state, **kwargs: {"type": "ui", **state})
        self.service.handle_command = Mock()
        self.host = Mock()
        self.service.attach_host(self.host)

    def test_attach_and_ready_preserve_bridge_preparation(self) -> None:
        self.assertEqual(self.service._canvas_bridge.on_outbound, self.service._on_bridge_outbound)
        self.host.set_project_assets.assert_called_once_with(self.service._resources)
        self.service._ensure_preview_font_mount.assert_called_once_with()
        self.service.handle_host_state("ready", "loaded")
        self.service._canvas_bridge.set_state.assert_called_once_with(CanvasState.READY, "loaded")
        self.service._on_canvas_state.assert_called_once_with(CanvasState.READY, "loaded")
        self.service.format_ui_message.assert_called_once_with({"revision": 3}, force_full=True)
        self.host.post_json.assert_called_once_with({"type": "ui", "revision": 3})

    def test_close_result_precedes_state_and_host_control(self) -> None:
        result = {"allow": True, "request_id": "ipc-2", "close_request_id": "close-1"}
        self.service.handle_command.return_value = {"result": result, "state": {"revision": 4}}
        self.service.handle_host_message({"type": "command", "name": "confirm_close"})
        self.assertEqual([call.args[0] for call in self.host.post_json.call_args_list], [
            {"type": "command_result", "result": result},
            {"type": "ui", "revision": 4},
            {"type": "host_control", "name": "allow_close", "request_id": "close-1"},
        ])

    def test_code_response_does_not_send_extra_ui_state(self) -> None:
        self.service.handle_command.return_value = {"result": {"code": "generated"}}
        self.service.handle_host_message({"type": "command", "name": "request_code"})
        self.host.post_json.assert_called_once_with({"type": "command_result", "result": {"code": "generated"}})
        self.service.ui_state.assert_not_called()

    def test_page_change_is_optional_for_legacy_hosts(self) -> None:
        self.service.run_mode = False
        self.service.current_page = "main"
        result = {"ok": True, "request_id": "page"}
        self.service.handle_command.return_value = {"result": result, "state": {"revision": 7}}
        self.service.handle_host_message({"type": "command", "name": "set_page", "payload": {"page": "other"}})
        self.assertEqual([call.args[0] for call in self.host.post_json.call_args_list], [
            {"type": "command_result", "result": result}, {"type": "ui", "revision": 7},
        ])

    def test_ready_reaches_canvas_bridge_and_forces_ui_sync(self) -> None:
        message = {"type": "ready"}
        self.service.handle_host_message(message)
        self.service._canvas_bridge.handle_web_message.assert_called_once_with(message)
        self.service.format_ui_message.assert_called_once_with({"revision": 3}, force_full=True)

    def test_desktop_adapter_needs_only_public_service_port(self) -> None:
        from ui_editor import LAUNCH_DESKTOP, run_editor

        service = Mock(spec=[
            "configure_launch_mode", "attach_host", "handle_host_state", "handle_host_message",
            "log", "publish_ui_state", "shutdown_lifecycle",
        ])
        host = Mock()
        host.initialize.return_value = True

        def run_callbacks() -> int:
            host.on_state("ready", "loaded")
            host.on_message('{"type":"request_ui_sync"}')
            host.on_message('[]')
            return 0

        host.wait.side_effect = run_callbacks
        with patch("ui_editor.WebView2Host", autospec=True, return_value=host) as constructor:
            self.assertEqual(run_editor(service), 0)
        constructor.assert_called_once_with(
            mode=LAUNCH_DESKTOP,
            automation_scenario=None,
            automation_result=None,
            automation_screenshots=None,
            automation_timeout_sec=180.0,
        )
        service.attach_host.assert_called_once_with(host)
        service.handle_host_state.assert_called_once_with("ready", "loaded")
        service.handle_host_message.assert_called_once_with({"type": "request_ui_sync"})
        service.shutdown_lifecycle.assert_called_once_with()
        host.destroy.assert_called_once_with()

    def test_legacy_mainloop_stays_in_desktop_compatibility_adapter(self) -> None:
        from ui_productivity_gui import UiProductivityApp

        app = object.__new__(UiProductivityApp)
        with patch("ui_editor.run_editor") as run_editor:
            app.mainloop()
        run_editor.assert_called_once_with(app)
        self.assertFalse(hasattr(EditorService, "mainloop"))


class EditorTargetValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        recovery = patch("application.editor_service.RecoveryStore", side_effect=lambda: RecoveryStore(root=Path(temporary.name)))
        recovery.start()
        self.addCleanup(recovery.stop)
        # These tests cover document replacement and the UI response, not the
        # asynchronous preview compiler or external assets.
        preview = patch.object(EditorService, "_schedule_preview_compile")
        preview.start()
        self.addCleanup(preview.stop)
        self.service = EditorService()
        self.addCleanup(self.service.shutdown_lifecycle)
        self.service._load_text(json.dumps(empty_project()), mark_saved=True)

    def test_page_change_publishes_scene_ack_and_tree_in_one_envelope(self) -> None:
        from desktop.canvas_http import CanvasHttpBridge
        from desktop.webview2_embed import WebView2Host

        project = empty_project()
        project["pages"].append({"name": "other", "widgets": [
            {"id": "target", "type": "button", "x": 0, "y": 0, "width": 60, "height": 20, "text": "Go"},
        ]})
        self.service._load_text(json.dumps(project), mark_saved=True)
        host = object.__new__(WebView2Host)
        bridge = host._http = CanvasHttpBridge(Path(__file__).parent)
        self.service.attach_host(host)
        self.service.publish_ui_state()
        initial = json.loads(bridge.drain_outbound_envelope())["messages"][-1]
        revision = self.service._document.revision
        # A reader can run after any post, including immediately after the scene.
        def probe(message):
            bridge.post_json(message)
            self.assertIsNone(bridge.drain_outbound_envelope(timeout=0))

        with patch.object(host, "post_json", side_effect=probe):
            self.service.handle_host_message({
                "type": "command", "name": "set_page", "payload": {"page": "other", "request_id": "switch"},
            })
        envelope = json.loads(bridge.drain_outbound_envelope())
        scene, ack, delta = envelope["messages"]
        self.assertEqual([scene["type"], ack["type"], delta["type"]], ["scene", "command_result", "ui_delta"])
        self.assertEqual(scene["options"]["page"], "other")
        self.assertEqual(ack["result"]["request_id"], "switch")
        self.assertEqual(delta["base_projection_sequence"], initial["projection_sequence"])
        self.assertEqual((scene["revision"], delta["revision"]), (revision, revision))
        self.assertEqual(delta["changes"]["current_page"], "other")
        self.assertEqual(delta["changes"]["widgets"][0]["id"], "target")

    def test_selection_support_details_are_optional_only_for_the_current_client(self) -> None:
        project = empty_project()
        project["pages"][0]["widgets"].append({
            "id": "target", "type": "button", "x": 0, "y": 0, "width": 60, "height": 20, "text": "Go",
        })
        self.service._load_text(json.dumps(project), mark_saved=True)
        host = Mock()
        self.service.attach_host(host)
        self.service.handle_host_message({"type": "ready", "omit_property_capabilities": True})
        initial = host.post_json.call_args.args[0]
        self.assertEqual(initial["property_capabilities"], {})
        with patch("application.ui_projection.property_support") as details:
            self.service.handle_host_message({"type": "intent", "intent": {
                "type": "select", "ids": ["target"], "interaction_id": "first-click",
            }})
            details.assert_not_called()
        delta = host.post_json.call_args.args[0]
        self.assertEqual(delta["type"], "ui_delta")
        self.assertEqual(delta["base_projection_sequence"], initial["projection_sequence"])
        changes = delta["changes"]
        self.assertEqual(changes["selection_interaction_id"], "first-click")
        self.assertEqual(changes["selected_ids"], ["target"])
        self.assertNotIn("property_capabilities", changes)
        self.service.handle_host_message({"type": "request_ui_sync"})
        compact = host.post_json.call_args.args[0]
        self.assertEqual(compact["property_capabilities"], {})
        self.assertEqual(compact["selected_widget"]["text"], "Go")
        for options in ({}, {"omit_property_capabilities": "true"}):
            self.service.handle_host_message({"type": "ready", **options})
            legacy = host.post_json.call_args.args[0]
            self.assertTrue(legacy["property_capabilities"]["text"]["editable"])
            for key in ("selected_widget", "property_sources", "event_capability", "editable_properties"):
                self.assertEqual(legacy[key], compact[key])

    def assert_rejected_open_preserves_document(self, candidate: dict) -> None:
        before = copy.deepcopy(self.service._document.spec)
        revision = self.service._document.revision
        editor_text = self.service.editor.get("1.0", "end")
        result = self.service.handle_command({
            "type": "command", "name": "open_text",
            "payload": {"text": json.dumps(candidate), "discard": True, "request_id": "open-rejected"},
        })
        self.assertFalse(result["result"]["ok"])
        self.assertIn("generator", result["result"]["error"])
        self.assertEqual(self.service._document.spec, before)
        self.assertEqual(self.service._document.revision, revision)
        self.assertEqual(self.service.editor.get("1.0", "end"), editor_text)
        self.assertIn("state", result)
        # A failed open must leave subsequent host requests usable as well.
        state = self.service.ui_state(include_scene=False, include_analysis=True, include_code=False)
        self.assertEqual(state["revision"], revision)

    def test_invalid_generator_version_keeps_open_document_and_ui_usable(self) -> None:
        candidate = empty_project()
        candidate["generator_api_version"] = "typo"
        self.assert_rejected_open_preserves_document(candidate)

    def test_target_policy_rejection_happens_before_replacing_document(self) -> None:
        candidate = empty_project()
        candidate.update(project="unsupported_target", generator_api_version=4)

        def reject_target(spec: dict) -> int:
            if spec.get("project") == "unsupported_target":
                raise ValueError("generator target combination is unsupported")
            return resolve_generation_target(spec)

        with patch("application.project_io.resolve_generation_target", side_effect=reject_target):
            self.assert_rejected_open_preserves_document(candidate)


if __name__ == "__main__":
    unittest.main()
