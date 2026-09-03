#!/usr/bin/env python3
"""Editor service: property edits update instant scene without Tk or LVGL builds."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from canvas_bridge import CanvasState
from run_pipeline import RunStage
from ui_productivity_gui import LOG_PATH, UiProductivityApp


ROOT = Path(__file__).resolve().parent


class InstantCanvasGuiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = UiProductivityApp()
        host = mock.Mock()
        host.available = True
        host.last_error = ""
        host.post_json = mock.Mock()
        host.set_asset_root = mock.Mock()
        host.destroy = mock.Mock()
        self.app._canvas_host = host
        self.app._canvas_bridge.mark_ready()
        self.app._canvas_bridge.on_outbound = lambda message: host.post_json(message)

    def test_property_edit_does_not_start_run_controller(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        before_stage = self.app._run_controller.stage
        spec = self.app.read_spec()
        page = self.app._project_page(spec)
        widgets = page.get("widgets", [])
        target = next((w for w in widgets if "value" in w), None)
        if target is None:
            target = next(w for w in widgets if w.get("type") in {"label", "button", "slider", "arc", "bar"})
            target["value"] = 12
        else:
            target["value"] = int(target.get("value") or 0) + 1
        self.app._write_project_page_widgets(spec, widgets)
        self.app._write_spec_to_editor(spec)
        self.app.render_preview(spec)
        self.assertEqual(self.app._run_controller.stage, before_stage)
        self.assertNotEqual(self.app._run_controller.stage, RunStage.BUILDING)
        self.assertIsNone(self.app._simulator_process)
        self.assertGreaterEqual(self.app._canvas_bridge.revision, 1)

    def test_waiting_lvgl_not_default_badge(self) -> None:
        self.app._set_preview_badge("ready")
        text = str(self.app.preview_state_label.cget("text"))
        self.assertNotIn("等待 LVGL", text)

    def test_instant_preview_builds_scene(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        scene = self.app.build_preview_scene()
        self.assertGreater(len(scene["nodes"]), 0)
        badge = str(self.app.preview_state_label.cget("text"))
        self.assertIn("即时预览就绪", badge)

    def test_webview_unavailable_keeps_scene(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        self.app._show_instant_unavailable("Edge missing")
        scene = self.app.build_preview_scene()
        self.assertGreater(len(scene["nodes"]), 0)

    def test_nudge_updates_geometry(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        spec = self.app.read_spec()
        page = self.app._project_page(spec)
        widgets = page.get("widgets", [])
        target = next(w for w in widgets if w.get("id") and "x" in w)
        self.app.selected_widget = str(target["id"])
        self.app.selected_ids = [str(target["id"])]
        self.app.grid_enabled.set(False)
        event = mock.Mock()
        event.keysym = "Right"
        event.state = 0
        event.widget = mock.Mock()
        event.widget.winfo_class.return_value = "Canvas"
        result = self.app._nudge_selected(event)
        self.assertEqual(result, "break")
        updated = self.app.read_spec()
        page2 = self.app._project_page(updated)
        moved = next(w for w in page2["widgets"] if w.get("id") == target["id"])
        self.assertEqual(int(moved["x"]), int(target["x"]) + 1)

    def test_run_mode_toggles_switch(self) -> None:
        spec = {
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "basic",
            "pages": [{
                "name": "basic",
                "widgets": [
                    {"id": "enable", "type": "switch", "x": 20, "y": 40, "width": 56, "height": 28, "checked": False},
                    {"id": "volume", "type": "slider", "x": 20, "y": 80, "width": 160, "height": 20, "min_value": 0, "max_value": 100, "value": 10},
                ],
            }],
        }
        self.app.current_page = "basic"
        self.app._write_spec_to_editor(spec)
        self.app.render_preview(spec)
        self.app._set_run_mode(True)
        self.app._run_canvas_action("enable")
        updated = self.app.read_spec()
        page = next(p for p in updated["pages"] if p["name"] == "basic")
        switch = next(w for w in page["widgets"] if w["id"] == "enable")
        self.assertTrue(switch.get("checked"))
        self.app._drag_state = {"id": "volume", "mode": "run_value", "spec": self.app.read_spec(), "history_saved": True}
        event = mock.Mock()
        with mock.patch.object(self.app, "_canvas_transform", (1.0, 0.0, 0.0)):
            with mock.patch.object(self.app, "_layout_widget_size", return_value=(160.0, 20.0)):
                with mock.patch("editor_service.widget_abs_xy", return_value=(20, 80)):
                    event.x = 20 + 80
                    event.y = 90
                    self.app._apply_run_value_at(event, commit=True)
        page2 = next(p for p in self.app.read_spec()["pages"] if p["name"] == "basic")
        slider = next(w for w in page2["widgets"] if w["id"] == "volume")
        self.assertEqual(int(slider["value"]), 50)

    def test_run_mode_navigates_gallery_next_button(self) -> None:
        gallery = (ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8")
        self.app._load_text(gallery)
        self.app.current_page = "basic"
        self.app._set_run_mode(True)
        self.assertTrue(self.app.run_mode)
        next_btn = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "next")
        self.assertEqual(next_btn.get("events", {}).get("clicked", {}).get("page"), "input")
        self.app._run_canvas_action("next")
        self.assertEqual(self.app.current_page, "input")
        titles = [w.get("text") for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "title"]
        self.assertTrue(titles and "输入" in str(titles[0]))
        self.app._refresh_page_list()
        self.app._run_canvas_action("back")
        self.assertEqual(self.app.current_page, "basic")
        self.app._last_runtime_click = 0
        switch = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "enable")
        before = bool(switch.get("checked"))
        self.app._run_canvas_action("enable")
        after = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "enable")
        self.assertNotEqual(bool(after.get("checked")), before)

    def test_command_undo_restores_text(self) -> None:
        self.app._load_text(json.dumps({
            "framework": "lvgl", "screen": {"width": 100, "height": 80},
            "pages": [{"name": "main", "widgets": [{"id": "a", "type": "button", "x": 1, "y": 1, "width": 40, "height": 20, "text": "A"}]}],
        }))
        self.app.current_page = "main"
        self.app.selected_widget = "a"
        self.app.handle_command({"name": "apply_properties", "payload": {"patch": {"text": "B"}}})
        self.assertEqual(self.app._active_widgets(self.app.read_spec())[0]["text"], "B")
        self.app.handle_command({"name": "undo"})
        self.assertEqual(self.app._active_widgets(self.app.read_spec())[0]["text"], "A")

    def test_startup_log_is_fresh(self) -> None:
        self.assertTrue(LOG_PATH.is_file())
        self.assertIn("应用启动", LOG_PATH.read_text(encoding="utf-8"))

    def test_prepare_simulator_profile_uses_embedded_runtime(self) -> None:
        spec = {
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 80, "height": 60},
            "pages": [{"name": "main", "widgets": []}],
        }
        profile = {"lvgl_root": "L", "cmake": "c", "sdl_include": "i"}
        with (
            mock.patch("lvgl_simulator.find_embedded_runtime", return_value=profile),
            mock.patch("lvgl_simulator.prepare_embedded_runtime") as prepare,
            mock.patch("lvgl_simulator.sdl2_paths_at", return_value={}),
            mock.patch(
                "lvgl_simulator.prepare_sdl2_runtime",
                return_value=({"sdl_dll": "D", "sdl_include": "I", "sdl_import": "L"}, ["sdl2: mock"]),
            ) as sdl,
        ):
            got, status = self.app._prepare_simulator_profile(spec)
        prepare.assert_not_called()
        sdl.assert_called_once()
        self.assertEqual(got["lvgl_root"], "L")
        self.assertEqual(got["sdl_dll"], "D")
        self.assertIn("backend", got)
        self.assertTrue(status)

    def test_start_lvgl_validation_launches_named_exe(self) -> None:
        import tempfile

        class ImmediateThread:
            def __init__(self, target=None, daemon=None, name=None):
                self._target = target

            def start(self) -> None:
                self._target()

        tmp = Path(tempfile.mkdtemp())
        exe = tmp / "ui_lvgl_simulator.exe"
        exe.write_bytes(b"MZ")
        project = mock.Mock()
        project.build_dir = tmp
        project.executable_name = "ui_lvgl_simulator.exe"
        process = mock.Mock()
        process.poll.return_value = None
        with (
            mock.patch.object(self.app, "_prepare_simulator_profile", return_value=({"backend": "sdl"}, ["ok"])),
            mock.patch("lvgl_simulator.create_project", return_value=project),
            mock.patch("lvgl_simulator.configure_and_build", return_value=(0, "built")),
            mock.patch("lvgl_simulator.find_executable", return_value=exe),
            mock.patch("subprocess.Popen", return_value=process) as launched,
            mock.patch("threading.Thread", ImmediateThread),
        ):
            self.app.start_lvgl_validation()
        launched.assert_called_once()
        self.assertEqual(launched.call_args[0][0], [str(exe)])
        self.assertIs(self.app._simulator_process, process)
        self.assertEqual(self.app._run_controller.stage, RunStage.RUNNING)
        self.assertTrue(self.app.ui_state()["simulator_running"])

    def test_start_lvgl_validation_reports_prepare_failure(self) -> None:
        class ImmediateThread:
            def __init__(self, target=None, daemon=None, name=None):
                self._target = target

            def start(self) -> None:
                self._target()

        with (
            mock.patch.object(self.app, "_prepare_simulator_profile", side_effect=ValueError("LVGL 根目录无效")),
            mock.patch("subprocess.Popen") as launched,
            mock.patch("threading.Thread", ImmediateThread),
        ):
            self.app.start_lvgl_validation()
        launched.assert_not_called()
        self.assertEqual(self.app._run_controller.stage, RunStage.FAILED)
        self.assertIsNone(self.app._simulator_process)
        self.assertIn("LVGL 根目录无效", self.app.status.cget("text"))

    def test_all_editor_commands(self) -> None:
        import tempfile

        result = self.app.handle_command({"name": "open_example"})
        self.assertTrue(result["ok"], result)
        pages = [page["name"] for page in result["state"]["pages"]]
        self.assertEqual(pages, ["basic", "input", "data"])
        self.assertTrue(result["state"]["widgets"])
        self.assertTrue(result["state"]["scene"]["nodes"])
        self.assertIn("options", result["state"])

        result = self.app.handle_command({"name": "set_page", "payload": {"page": "input"}})
        self.assertEqual(result["state"]["current_page"], "input")
        result = self.app.handle_command({"name": "set_page", "payload": {"page": "data"}})
        self.assertEqual(result["state"]["current_page"], "data")
        result = self.app.handle_command({"name": "set_page", "payload": {"page": "basic"}})
        self.assertEqual(result["state"]["current_page"], "basic")

        result = self.app.handle_command({"name": "select", "payload": {"ids": ["save"]}})
        self.assertEqual(result["state"]["selected_ids"], ["save"])
        self.assertEqual(result["state"]["selected_widget"]["id"], "save")
        result = self.app.handle_command({"name": "apply_properties", "payload": {"patch": {"text": "确定", "x": 24}}})
        self.assertEqual(result["state"]["selected_widget"]["text"], "确定")
        self.assertEqual(result["state"]["selected_widget"]["x"], 24)

        before = len(result["state"]["widgets"])
        result = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "button"}})
        self.assertGreater(len(result["state"]["widgets"]), before)

        result = self.app.handle_command({"name": "new_page"})
        self.assertTrue(any(page["name"].startswith("page_") for page in result["state"]["pages"]))
        result = self.app.handle_command({"name": "set_initial_page"})
        self.assertTrue(result["ok"])

        result = self.app.handle_command({"name": "validate"})
        self.assertTrue(result["ok"])
        self.assertIn("校验通过", result["state"]["status"])

        out = Path(tempfile.mkdtemp())
        result = self.app.handle_command({"name": "generate", "payload": {"folder": str(out)}})
        self.assertTrue(result["ok"], result)
        self.assertTrue(any(out.rglob("*.c")))
        self.assertIn("已生成文件", result["state"]["status"])

        result = self.app.handle_command({"name": "set_screen", "payload": {"width": 400, "height": 240}})
        self.assertEqual(result["state"]["screen"], {"width": 400, "height": 240})
        result = self.app.handle_command({"name": "set_grid", "payload": {"enabled": False}})
        self.assertTrue(result["ok"])
        result = self.app.handle_command({"name": "set_layout_assist", "payload": {"enabled": False}})
        self.assertFalse(result["state"]["layout_assist"])

        result = self.app.handle_command({"name": "set_run_mode", "payload": {"run": True}})
        self.assertTrue(result["state"]["run_mode"])
        result = self.app.handle_command({"name": "set_run_mode", "payload": {"run": False}})
        self.assertFalse(result["state"]["run_mode"])

        self.app.handle_command({"name": "select", "payload": {"ids": ["save"]}})
        self.app.handle_command({"name": "copy"})
        result = self.app.handle_command({"name": "paste"})
        self.assertTrue(result["ok"])

        result = self.app.handle_command({"name": "undo"})
        self.assertTrue(result["ok"])
        result = self.app.handle_command({"name": "redo"})
        self.assertTrue(result["ok"])

        self.app.handle_command({"name": "select", "payload": {"ids": ["save"]}})
        result = self.app.handle_command({"name": "delete"})
        self.assertTrue(result["ok"])

        result = self.app.handle_command({
            "name": "dsl_replace",
            "payload": {"text": json.dumps({
                "framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
                "screen": {"width": 120, "height": 80},
                "pages": [{"name": "main", "widgets": [
                    {"id": "hello", "type": "label", "text": "Hi", "x": 4, "y": 4, "width": 40, "height": 16},
                ]}],
            })},
        })
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["current_page"], "main")
        self.assertEqual(result["state"]["widgets"][0]["id"], "hello")

        result = self.app.handle_command({"name": "set_language", "payload": {"language": "English"}})
        self.assertEqual(result["state"]["language"], "English")
        result = self.app.handle_command({"name": "no_such_command"})
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
