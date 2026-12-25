"""LVGL release boundaries for the editor's live (including asynchronous) preview."""
import json
from pathlib import Path
from queue import Queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService


def project(release):
    return {
        "project": "dual_preview", "framework": "lvgl", "lvgl_version": release[0], "lvgl_release": release,
        "screen": {"width": 320, "height": 240}, "initial_page": "main", "pages": [
            {"name": "main", "widgets": [
                {"id": "save", "type": "button", "x": 10, "y": 10, "width": 100, "height": 44,
                 "text": "保存参数", "style": {"bg_color": "#2468AE"},
                 "styles": [{"state": "pressed", "props": {"bg_color": "#19CC5A"}}]},
                {"id": "level", "type": "slider", "x": 10, "y": 80, "width": 150, "height": 24, "value": 25},
            ]},
        ],
    }


class DualPreviewTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", root / "settings.json"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                side_effect=lambda: RecoveryStore(root=root / "recovery")))
        self.fonts = self.enterContext(patch("infrastructure.lvgl_simulator.generate_preview_font_bins", return_value=[]))
        self.editor = EditorService()
        self.addCleanup(self.editor.destroy)

    def test_switch_recompiles_the_same_page_and_font_bins_without_a_cross_sdk_delta(self):
        generations = []
        for release in ("8.4.0", "9.5.0", "8.4.0"):
            spec = project(release)
            scene = self.editor.build_preview_scene(spec, page_name="main")
            program = scene["preview_program"]
            self.assertEqual(program["lvgl_release"], release)
            self.assertNotIn("preview_delta", scene)
            generations.append(program["generation"])
            self.assertIs(self.editor.build_preview_scene(spec, page_name="main")["preview_program"], program)
        self.assertEqual(len(set(generations)), 3)
        paths = [call.args[1] for call in self.fonts.call_args_list]
        self.assertEqual(len(paths), 3)
        self.assertNotEqual(paths[0], paths[1])
        self.assertEqual(paths[0], paths[2])

    def test_meter_first_frame_and_unsupported_v8_settings(self):
        spec = project("8.4.0")
        widgets = spec["pages"][0]["widgets"]
        widgets.extend([
            {"id": "gauge", "type": "meter", "width": 80, "height": 80, "value": 42},
            {"id": "image", "type": "image", "width": 30, "height": 30, "asset": "animation.gif"},
        ])
        for mode in ("first_frame", "animate"):
            spec["lvgl8_gif_mode"] = mode
            ops = self.editor.build_preview_scene(spec, page_name="main")["preview_program"]["ops"]
            meter = next(op for op in ops if op.get("object_id") == "gauge")
            self.assertEqual((meter["kind"], meter["kind_code"]), ("meter", 21))
            image = next(op for op in ops if op["op"] == "load_image")
            self.assertEqual(image.get("first_frame", False), mode == "first_frame")
        widgets[-2]["type"] = "scale"
        self.assertIn("scale", self.editor.build_preview_scene(spec, page_name="main")["preview_error"])
        widgets[-2]["type"] = "meter"
        widgets[-1]["image_align"] = "stretch"
        self.assertIn("image_align", self.editor.build_preview_scene(spec, page_name="main")["preview_error"])

    def test_async_state_preview_changes_only_the_selected_control_and_does_not_edit_the_project(self):
        editor = self.editor
        editor._load_text(json.dumps(project("8.4.0")))
        editor._select_ids(["save"])
        saved = editor.read_spec()
        revision = editor._document.revision
        history = list(editor._history)
        messages = Queue()
        editor._canvas_host = Mock()
        editor._canvas_host.post_json.side_effect = lambda m: messages.put(m) if m["type"] == "preview_program" else None
        editor._canvas_bridge.mark_ready()

        def check_color(rgb):
            message = messages.get(timeout=5)
            self.assertEqual(message["lvgl_release"], "8.4.0")
            self.assertEqual(message["runtime_revision"], editor._runtime_state_revision)
            program = message["program"]
            op = next(op for op in program["ops"] if op.get("name") == "bg_color"
                      and op.get("handle") == program["handles"]["save"] and op["state"] == "default")
            self.assertEqual(op["value"]["rgb"], rgb)

        editor._set_preview_state("pressed")
        check_color(0x19CC5A)
        editor._on_canvas_intent({"type": "select", "ids": ["level"]})
        check_color(0x2468AE)
        editor._set_preview_state("default")
        check_color(0x2468AE)
        self.assertEqual(editor._document.revision, revision)
        self.assertEqual(editor._history, history)
        self.assertEqual(editor.read_spec(), saved)

    def test_switch_and_undo_reset_runtime_state_and_drop_late_input(self):
        editor = self.editor
        editor._load_text(json.dumps(project("9.5.0")))
        editor._set_run_mode(True)

        def context():
            return {"page": "main", "resource_scope": editor._resources.token, "run_epoch": editor._run_epoch,
                    "document_revision": editor._document.revision, "lvgl_release": editor._canvas_options_payload()["lvgl_release"],
                    "sequence": 1, "events": [{"id": "level", "event": "value_changed", "value": 80}]}

        old = context()
        for switch in (lambda: editor._set_display_target({"lvgl_release": "8.4.0"}), editor._undo_edit):
            previous = context()
            editor._apply_wasm_events(previous)
            self.assertEqual(editor._run_input_sequence, 1)
            editor._runtime_history.append("prior")
            editor._set_run_mode(False)
            epoch = editor._run_epoch
            switch()
            self.assertGreater(editor._run_epoch, epoch)
            self.assertEqual(editor._runtime_page_state, {})
            self.assertEqual(editor._runtime_history, [])
            editor._set_run_mode(True)
            editor._apply_wasm_events(old)
            editor._apply_wasm_events({**context(), "lvgl_release": previous["lvgl_release"]})
            self.assertEqual(editor._run_input_sequence, 0)
