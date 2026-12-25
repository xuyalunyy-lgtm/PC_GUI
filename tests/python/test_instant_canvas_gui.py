#!/usr/bin/env python3
"""Editor service: property edits update instant scene without Tk or LVGL builds."""
from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from application.canvas_bridge import CanvasState
from application.run_pipeline import RunStage
from ui_productivity_gui import LOG_PATH, UiProductivityApp


ROOT = Path(__file__).resolve().parents[2]


class InstantCanvasGuiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = UiProductivityApp()
        host = mock.Mock()
        host.available = True
        host.last_error = ""
        host.post_json = mock.Mock()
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

    def test_webview_generate_is_async_and_reports_completion(self) -> None:
        from application.editor_core import ensure_placeholder_image

        ensure_placeholder_image()
        messages: list[dict] = []
        completed = threading.Event()

        def on_ui(message: dict) -> None:
            messages.append(message)
            if (message.get("command_result") or {}).get("request_id") == "generate-test":
                completed.set()

        self.app.bind_ui(on_ui)
        with tempfile.TemporaryDirectory() as temporary:
            folder = str(Path(temporary) / "generated")
            self.app.last_generated_dir = Path(folder)
            accepted = self.app.handle_command({
                "name": "generate",
                "payload": {"request_id": "generate-test", "folder": folder},
            })
            self.assertTrue(accepted["ok"], accepted)
            self.assertIsNone(accepted["result"])
            self.assertIn("正在生成", accepted["state"]["status"])
            self.assertIsNone(accepted["state"].get("command_result"))
            duplicate = self.app.handle_command({
                "name": "generate",
                "payload": {"request_id": "generate-duplicate", "folder": folder},
            })
            self.assertTrue(duplicate["ok"])
            self.assertTrue((duplicate["result"] or {}).get("busy"))
            self.assertTrue(completed.wait(20), messages)
            final = next(
                item for item in messages
                if (item.get("command_result") or {}).get("request_id") == "generate-test"
            )
            self.assertTrue(final["command_result"]["ok"], final)
            self.assertEqual(Path(final["command_result"]["path"]), Path(folder))
            self.assertTrue(any(Path(folder).rglob("*.c")))

    def test_webview_generate_requires_explicit_folder(self) -> None:
        self.app.bind_ui(lambda _message: None)
        result = self.app.handle_command({
            "name": "generate",
            "payload": {"request_id": "generate-without-folder"},
        })
        self.assertTrue(result["ok"])
        self.assertFalse(result["result"]["ok"])
        self.assertTrue(result["result"]["requires_folder"])
        self.assertIn("选择", result["result"]["error"])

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
        self.assertFalse(switch.get("checked"))
        scene = self.app.build_preview_scene(include_program=False)
        self.assertTrue(next(node for node in scene["nodes"] if node["id"] == "enable")["checked"])
        self.app._drag_state = {"id": "volume", "mode": "run_value"}
        event = mock.Mock()
        with mock.patch.object(self.app, "_canvas_transform", (1.0, 0.0, 0.0)):
            with mock.patch.object(self.app, "_layout_widget_size", return_value=(160.0, 20.0)):
                with mock.patch("application.runtime_preview.widget_abs_xy", return_value=(20, 80)):
                    event.x = 20 + 80
                    event.y = 90
                    self.app._apply_run_value_at(event, commit=True)
        page2 = next(p for p in self.app.read_spec()["pages"] if p["name"] == "basic")
        slider = next(w for w in page2["widgets"] if w["id"] == "volume")
        self.assertEqual(int(slider["value"]), 10)
        scene = self.app.build_preview_scene(include_program=False)
        self.assertEqual(next(node for node in scene["nodes"] if node["id"] == "volume")["value"], 50)

    def test_run_state_survives_page_return_and_preview_rebuild(self) -> None:
        """Run interactions are session state, not DSL edits or one-frame UI."""
        spec = {
            "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 320, "height": 240}, "initial_page": "main",
            "pages": [
                {"name": "main", "widgets": [
                    {"id": "enabled", "type": "switch", "x": 16, "y": 16, "width": 56, "height": 28, "checked": False},
                    {"id": "next", "type": "button", "x": 16, "y": 64, "width": 80, "height": 32,
                     "events": {"clicked": {"action": "navigate", "page": "details"}}},
                ]},
                {"name": "details", "widgets": [
                    {"id": "back", "type": "button", "x": 16, "y": 16, "width": 80, "height": 32,
                     "events": {"clicked": {"action": "back"}}},
                ]},
            ],
        }
        self.app._write_spec_to_editor(spec)
        self.app.current_page = "main"
        self.app._set_run_mode(True)
        before_runtime_revision = self.app._runtime_state_revision
        self.app._run_canvas_event("enabled", "value_changed", 1)
        self.assertGreater(self.app._runtime_state_revision, before_runtime_revision)
        self.app._run_canvas_action("next")
        self.assertEqual(self.app.current_page, "details")
        self.app._run_canvas_action("back")
        self.assertEqual(self.app.current_page, "main")

        # A fresh PreviewProgram scene still gets the runtime overlay, while
        # save/generate source remains the original design-time value.
        scene = self.app.build_preview_scene(include_program=False)
        node = next(item for item in scene["nodes"] if item["id"] == "enabled")
        self.assertTrue(node["checked"])
        self.assertEqual(scene["runtime_revision"], self.app._runtime_state_revision)
        saved = next(item for item in self.app.read_spec()["pages"][0]["widgets"] if item["id"] == "enabled")
        self.assertFalse(saved["checked"])

    def test_wasm_switch_batch_keeps_value_and_drops_events_after_navigation(self) -> None:
        spec = {
            "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 120, "height": 80}, "initial_page": "main",
            "pages": [
                {"name": "main", "widgets": [
                    {"id": "enabled", "type": "switch", "checked": False},
                    {"id": "next", "type": "switch", "checked": False,
                     "events": {"clicked": {"action": "navigate", "page": "details"}}},
                ]},
                {"name": "details", "widgets": [
                    {"id": "next", "type": "switch", "checked": False,
                     "events": {"clicked": {"action": "set", "target": "next", "property": "checked", "value": True}}},
                ]},
            ],
        }
        self.app._write_spec_to_editor(spec)
        self.app._select_page("main")
        self.app._set_run_mode(True)
        context = {"type": "event", "source": "wasm", "page": "main", "run_epoch": self.app._run_epoch,
                   "document_revision": self.app._document.revision, "resource_scope": self.app._resources.token}

        def release(sequence: int, widget_id: str, value: int, *following: str) -> dict:
            return {**context, "sequence": sequence, "events": [
                {"id": widget_id, "event": event, "value": value}
                for event in ("value_changed", "released", "clicked", *following)
            ]}

        def checked(widget_id: str) -> bool:
            scene = self.app.build_preview_scene(include_program=False)
            return next(node["checked"] for node in scene["nodes"] if node["id"] == widget_id)

        for sequence, value in enumerate((1, 0, 1), 1):
            self.app._on_canvas_intent_locked(release(sequence, "enabled", value))
            self.assertEqual(checked("enabled"), bool(value))

        self.app._on_canvas_intent_locked(release(4, "next", 1, "clicked"))
        self.assertEqual(self.app.current_page, "details")
        self.assertFalse(checked("next"), "remaining old-page events must not target the duplicate widget ID")
        self.app._on_canvas_intent_locked(release(5, "next", 1))
        self.assertFalse(checked("next"), "late batches from the source page must also be ignored")

        self.app._select_page("main")
        self.assertTrue(checked("next"), "the absolute value applied before navigation survives a page return")
        self.app._set_run_mode(False)
        self.app._on_canvas_intent_locked(release(6, "enabled", 0))
        self.assertFalse(self.app.run_mode, "a late native event must never re-enable run mode")
        self.app._set_run_mode(True)
        self.app._on_canvas_intent_locked(release(7, "enabled", 0))
        self.assertTrue(checked("enabled"), "the previous run epoch cannot change a fresh run")
        self.app._on_canvas_intent_locked({"type": "toggle", "id": "enabled"})
        self.assertFalse(checked("enabled"), "DOM fallback must also toggle once, not on both value_changed and clicked")
        self.app._on_canvas_intent_locked({"type": "click", "id": "enabled"})
        self.assertTrue(checked("enabled"), "a standalone synthetic click still toggles")

    def test_native_and_dom_clicks_toggle_each_gallery_control_once(self) -> None:
        self.app._load_text((ROOT / "examples/lvgl_control_gallery.json").read_text(encoding="utf-8"))
        self.app.current_page = "basic"
        self.app._set_run_mode(True)

        def checked(widget_id):
            scene = self.app.build_preview_scene(include_program=False)
            return next(node["checked"] for node in scene["nodes"] if node["id"] == widget_id)

        # LVGL switches and checkboxes report their new value before CLICKED.
        for widget_id in ("enable", "accept"):
            with self.subTest(native=widget_id):
                for event in ("value_changed", "released", "clicked"):
                    self.app._on_canvas_intent({"type": "event", "id": widget_id, "event": event, "value": 0})
                self.assertFalse(checked(widget_id))
        # A native LED reports its brightness but has no VALUE_CHANGED on click.
        self.app._on_canvas_intent({"type": "event", "id": "panel_led", "event": "clicked", "value": 1})
        self.assertFalse(checked("panel_led"))
        for widget_id in ("enable", "accept", "panel_led"):
            with self.subTest(dom=widget_id):
                self.app._on_canvas_intent({"type": "toggle", "id": widget_id})
                self.assertTrue(checked(widget_id))

    def test_runtime_state_layers_and_reset_do_not_edit_dsl(self) -> None:
        spec = {
            "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 120, "height": 80},
            "initial_page": "main", "pages": [{"name": "main", "widgets": [
                {"id": "enable", "type": "switch", "checked": False},
            ]}],
        }
        self.app.current_page = "main"
        self.app._write_spec_to_editor(spec)
        self.app._set_run_mode(True)
        self.app._run_canvas_action("enable")
        before = self.app.read_spec()
        projection = self.app.ui_state(include_scene=False)["runtime_state"]
        self.assertEqual(projection["active_layer"], "session")
        self.assertGreater(projection["page_snapshots"]["main"], 0)
        result = self.app.handle_command({"name": "reset_runtime_state", "payload": {"layer": "page"}})
        self.assertTrue(result["ok"])
        self.assertFalse(next(w for w in self.app.build_preview_scene(include_program=False)["nodes"] if w["id"] == "enable")["checked"])
        self.assertFalse(next(w for w in self.app.read_spec()["pages"][0]["widgets"] if w["id"] == "enable")["checked"])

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
        switch = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "enable")
        before = bool(switch.get("checked"))
        self.app._run_canvas_action("enable")
        after = next(node for node in self.app.build_preview_scene(include_program=False)["nodes"] if node["id"] == "enable")
        self.assertNotEqual(bool(after["checked"]), before)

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

    def test_new_blank_project_clears_example(self) -> None:
        self.app.handle_command({"name": "open_example"})
        self.assertGreater(len(self.app.ui_state()["widgets"]), 0)
        result = self.app.handle_command({"name": "new_project"})
        self.assertTrue(result["ok"], result)
        state = result["state"]
        self.assertEqual([page["name"] for page in state["pages"]], ["main"])
        self.assertEqual(state["widgets"], [])
        self.assertEqual(state["current_page"], "main")
        self.assertEqual(state["screen"], {"width": 320, "height": 240})
        self.assertIn("空白工程", state["status"])

    def test_prepare_simulator_profile_uses_embedded_runtime(self) -> None:
        spec = {
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 80, "height": 60},
            "pages": [{"name": "main", "widgets": []}],
        }
        profile = {"lvgl_root": "L", "cmake": "c", "sdl_include": "i"}
        with (
            mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime", return_value=profile),
            mock.patch("infrastructure.lvgl_simulator.prepare_embedded_runtime") as prepare,
            mock.patch("infrastructure.lvgl_simulator.sdl2_paths_at", return_value={}),
            mock.patch(
                "infrastructure.lvgl_simulator.prepare_sdl2_runtime",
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

    def test_prepare_simulator_profile_keeps_complete_sdl_without_accessing_user_cache(self) -> None:
        spec = {"screen": {"width": 80, "height": 60}, "pages": [{"name": "main", "widgets": []}]}
        profile = {"lvgl_root": "bundle/lvgl", "cmake": "bundle/cmake", "sdl_include": "bundle/include",
                   "sdl_import": "bundle/libSDL2.dll.a", "sdl_dll": "bundle/SDL2.dll"}
        for discovered in (True, False):
            with (
                self.subTest(discovered=discovered),
                mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime", return_value=profile if discovered else {}),
                mock.patch("infrastructure.lvgl_simulator.prepare_embedded_runtime", return_value=(profile, ["prepared"])) as prepare,
                mock.patch("infrastructure.lvgl_simulator.sdl2_paths_at", side_effect=PermissionError("cache is locked")) as cache,
                mock.patch("infrastructure.lvgl_simulator.prepare_sdl2_runtime", side_effect=AssertionError("unexpected download")) as download,
            ):
                got, _status = self.app._prepare_simulator_profile(spec)
            cache.assert_not_called()
            download.assert_not_called()
            self.assertEqual(prepare.call_count, 0 if discovered else 1)
            for key, value in profile.items():
                self.assertEqual(got[key], value)
            self.assertNotIn("backend", profile, "Do not mutate the discovered profile")

    def test_prepare_simulator_profile_falls_back_to_complete_cached_sdl(self) -> None:
        spec = {"screen": {"width": 80, "height": 60}, "pages": [{"name": "main", "widgets": []}]}
        cached = {"sdl_include": "cache/include", "sdl_import": "cache/import", "sdl_dll": "cache/SDL2.dll"}
        with (
            mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime", return_value={"lvgl_root": "L", "sdl_dll": "incomplete"}),
            mock.patch("infrastructure.lvgl_simulator.prepare_embedded_runtime") as prepare,
            mock.patch("infrastructure.lvgl_simulator.sdl2_paths_at", return_value=cached),
            mock.patch("infrastructure.lvgl_simulator.prepare_sdl2_runtime") as download,
        ):
            got, _status = self.app._prepare_simulator_profile(spec)
        prepare.assert_not_called()
        download.assert_not_called()
        self.assertEqual({key: got[key] for key in cached}, cached)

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
            mock.patch("infrastructure.lvgl_simulator.create_project", return_value=project),
            mock.patch("infrastructure.lvgl_simulator.configure_and_build", return_value=(0, "built")),
            mock.patch("infrastructure.lvgl_simulator.find_executable", return_value=exe),
            mock.patch("subprocess.Popen", return_value=process) as launched,
            mock.patch("threading.Thread", ImmediateThread),
        ):
            self.app.start_lvgl_validation()
        launched.assert_called_once()
        self.assertEqual(launched.call_args[0][0], [str(exe)])
        self.assertIs(self.app._simulator_process, process)
        self.assertEqual(self.app._run_controller.stage, RunStage.RUNNING)
        self.assertTrue(self.app.ui_state()["simulator_running"])

    def test_closing_simulator_window_restores_toolbar(self) -> None:
        process = mock.Mock()
        process.poll.return_value = 0
        self.app._simulator_process = process
        self.app._validation_armed = True
        self.app._run_controller.stage = RunStage.RUNNING
        self.app.status.configure(text="LVGL 模拟器已启动")
        reaped = self.app._reap_simulator_if_exited(emit=True)
        self.assertTrue(reaped)
        self.assertIsNone(self.app._simulator_process)
        self.assertFalse(self.app.ui_state()["simulator_running"])
        self.assertEqual(self.app._run_controller.stage, RunStage.IDLE)
        self.assertIn("已关闭", self.app.status.cget("text"))
        self.assertFalse(self.app._validation_armed)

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
        self.assertEqual(pages, ["basic", "input", "data", "extra"])
        self.assertTrue(result["state"]["widgets"])
        self.assertTrue(result["state"]["scene"]["nodes"])
        self.assertIn("options", result["state"])

        result = self.app.handle_command({"name": "set_page", "payload": {"page": "input"}})
        self.assertEqual(result["state"]["current_page"], "input")
        result = self.app.handle_command({"name": "set_page", "payload": {"page": "data"}})
        self.assertEqual(result["state"]["current_page"], "data")
        result = self.app.handle_command({"name": "set_page", "payload": {"page": "extra"}})
        self.assertEqual(result["state"]["current_page"], "extra")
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
        new_page = result["state"]["current_page"]
        result = self.app.handle_command({"name": "set_initial_page"})
        self.assertTrue(result["ok"])

        result = self.app.handle_command({"name": "rename_page", "payload": {"page": new_page, "name": "home_view"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["current_page"], "home_view")
        self.assertTrue(any(page["name"] == "home_view" for page in result["state"]["pages"]))

        result = self.app.handle_command({"name": "set_page", "payload": {"page": "basic"}})
        result = self.app.handle_command({"name": "select", "payload": {"ids": ["save"]}})
        result = self.app.handle_command({"name": "rename_widget", "payload": {"id": "save", "name": "ok_btn"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["selected_widget"]["id"], "ok_btn")
        self.assertFalse(any(widget["id"] == "save" for widget in result["state"]["widgets"]))

        result = self.app.handle_command({"name": "delete_page", "payload": {"page": "home_view"}})
        self.assertTrue(result["ok"], result)
        self.assertFalse(any(page["name"] == "home_view" for page in result["state"]["pages"]))

        result = self.app.handle_command({"name": "validate"})
        self.assertTrue(result["ok"])
        self.assertIn("校验通过", result["state"]["status"])

        from application.editor_core import ensure_placeholder_image

        ensure_placeholder_image()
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

    def test_style_properties_and_keyboard_input(self) -> None:
        self.app.handle_command({"name": "open_example"})
        self.app.handle_command({"name": "set_page", "payload": {"page": "basic"}})
        self.app.handle_command({"name": "select", "payload": {"ids": ["save"]}})
        result = self.app.handle_command({
            "name": "apply_properties",
            "payload": {"patch": {"bg_color": "#112233", "text_color": "#FFFFFF", "font_size": 20, "font_family": "latin", "radius": 8}},
        })
        self.assertTrue(result["ok"], result)
        widget = result["state"]["selected_widget"]
        self.assertEqual(widget["style"]["bg_color"], "#112233")
        self.assertEqual(widget["style"]["font_size"], 20)
        self.assertEqual(widget["style"]["font_family"], "latin")
        self.app.handle_command({"name": "set_page", "payload": {"page": "input"}})
        self.app.handle_command({"name": "set_run_mode", "payload": {"run": True}})
        self.app._on_canvas_intent({"type": "focus", "id": "name_input"})
        scene = self.app.build_preview_scene()
        keyboard = next(node for node in scene["nodes"] if node["id"] == "keyboard")
        self.assertFalse(keyboard["hidden"])
        before = next(w for w in self.app._active_widgets(self.app.read_spec()) if w["id"] == "name_input")["text"]
        self.app._on_canvas_intent({"type": "key", "id": "keyboard", "key": "A"})
        after = next(node for node in self.app.build_preview_scene(include_program=False)["nodes"] if node["id"] == "name_input")["text"]
        self.assertEqual(after, before + "A")

    def test_textarea_auto_links_keyboard(self) -> None:
        self.app._load_text(json.dumps({
            "framework": "lvgl", "screen": {"width": 320, "height": 240},
            "pages": [{"name": "main", "widgets": []}],
        }))
        self.app.current_page = "main"
        self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "keyboard"}})
        self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "textarea"}})
        widgets = self.app._active_widgets(self.app.read_spec())
        keyboard = next(item for item in widgets if item.get("type") == "keyboard")
        textarea = next(item for item in widgets if item.get("type") == "textarea")
        self.assertEqual(keyboard.get("target"), textarea["id"])
        self.app.handle_command({"name": "set_run_mode", "payload": {"run": True}})
        scene = self.app.build_preview_scene()
        self.assertTrue(next(node for node in scene["nodes"] if node["id"] == keyboard["id"])["hidden"])
        self.app._on_canvas_intent({"type": "focus", "id": textarea["id"]})
        scene = self.app.build_preview_scene()
        self.assertFalse(next(node for node in scene["nodes"] if node["id"] == keyboard["id"])["hidden"])
        self.app._on_canvas_intent({"type": "key", "id": keyboard["id"], "key": "B"})
        after = next(node for node in self.app.build_preview_scene(include_program=False)["nodes"] if node["id"] == textarea["id"])
        self.assertTrue(str(after.get("text") or "").endswith("B"))

    def test_rename_page_rewrites_navigate_events(self) -> None:
        self.app.handle_command({"name": "open_example"})
        result = self.app.handle_command({"name": "rename_page", "payload": {"page": "input", "name": "inputs"}})
        self.assertTrue(result["ok"], result)
        self.assertTrue(any(page["name"] == "inputs" for page in result["state"]["pages"]))
        self.app.handle_command({"name": "set_page", "payload": {"page": "basic"}})
        next_btn = next(widget for widget in self.app._active_widgets(self.app.read_spec()) if widget.get("id") == "next")
        self.assertEqual(next_btn["events"]["clicked"]["page"], "inputs")
        result = self.app.handle_command({"name": "rename_widget", "payload": {"id": "next", "name": "goto_inputs"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["selected_widget"]["id"], "goto_inputs")

    def test_load_fills_missing_keyboard_target(self) -> None:
        self.app._load_text(json.dumps({
            "framework": "lvgl", "screen": {"width": 320, "height": 240},
            "pages": [{"name": "main", "widgets": [
                {"id": "keys", "type": "keyboard", "x": 0, "y": 80, "width": 240, "height": 90},
                {"id": "name", "type": "textarea", "x": 0, "y": 0, "width": 160, "height": 56, "text": ""},
            ]}],
        }))
        widgets = self.app._active_widgets(self.app.read_spec())
        keyboard = next(item for item in widgets if item.get("id") == "keys")
        self.assertEqual(keyboard.get("target"), "name")

    def test_gallery_covers_all_widget_types(self) -> None:
        from application.editor_core import CONTROL_GALLERY_EXAMPLE, WIDGET_TYPE_LABELS, ensure_demo_gif, ensure_placeholder_image
        from ui_productivity import c_utf8_string, generate, validate_spec

        self.assertIn('""1234"', c_utf8_string("在此输入1234"))
        self.assertNotIn(r"\xA51234", c_utf8_string("在此输入1234"))
        ensure_placeholder_image()
        ensure_demo_gif()
        spec = json.loads(CONTROL_GALLERY_EXAMPLE.read_text(encoding="utf-8"))
        validate_spec(spec)
        types = {widget["type"] for page in spec["pages"] for widget in page["widgets"]}
        self.assertEqual(set(WIDGET_TYPE_LABELS), types)
        nested = [widget for page in spec["pages"] for widget in page["widgets"] if widget.get("parent")]
        self.assertGreaterEqual(len(nested), 8)
        extra = next(page for page in spec["pages"] if page["name"] == "extra")
        self.assertTrue(any(widget.get("type") == "image" for widget in extra["widgets"]))
        self.assertTrue(any(widget.get("type") == "custom_container" for widget in extra["widgets"]))
        self.assertTrue(any(widget.get("type") == "component" for widget in extra["widgets"]))
        self.assertGreaterEqual(sum(1 for widget in extra["widgets"] if widget.get("parent") == "box"), 3)
        result = self.app.handle_command({"name": "open_example"})
        self.assertTrue(result["ok"], result)
        self.assertEqual([page["name"] for page in result["state"]["pages"]], ["basic", "input", "data", "extra"])
        self.app.handle_command({"name": "set_page", "payload": {"page": "extra"}})
        scene_ids = {node["id"] for node in self.app.build_preview_scene()["nodes"]}
        self.assertIn("hero", scene_ids)
        self.assertIn("anim", scene_ids)
        self.assertIn("box_btn", scene_ids)
        self.assertIn("card", scene_ids)
        out = Path(tempfile.mkdtemp())
        generate(spec, out)
        extra_c = next(out.rglob("ui_page_extra.c")).read_text(encoding="utf-8")
        self.assertIn("lv_gif_create", extra_c)
        self.assertIn("lv_gif_set_src(page->anim, &ui_img_demo)", extra_c)
        self.assertIn("LV_COLOR_FORMAT_RAW", next(out.rglob("ui_img_demo.c")).read_text(encoding="utf-8"))
        self.assertTrue(any(out.rglob("ui_component_status_card.c")))

    def test_add_image_and_nested_container_child(self) -> None:
        self.app.handle_command({"name": "new_project"})
        result = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "container"}})
        self.assertTrue(result["ok"], result)
        container_id = result["state"]["selected_widget"]["id"]
        self.assertEqual(result["state"]["selected_widget"]["type"], "container")
        result = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "label"}})
        self.assertTrue(result["ok"], result)
        child = result["state"]["selected_widget"]
        self.assertEqual(child["parent"], container_id)
        result = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "image"}})
        self.assertTrue(result["ok"], result)
        image = result["state"]["selected_widget"]
        self.assertEqual(image["type"], "image")
        self.assertEqual(image["parent"], container_id)
        self.assertTrue(image.get("asset"))
        self.assertTrue((ROOT / "images" / image["asset"]).is_file())
        self.assertTrue(any(group["title"] == "基础" for group in result["state"]["widget_type_groups"]))
        self.app.handle_command({"name": "select", "payload": {"ids": [container_id]}})
        result = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "custom_container"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["selected_widget"]["type"], "custom_container")
        self.assertEqual(result["state"]["selected_widget"]["parent"], container_id)

    def test_place_widget_into_container(self) -> None:
        self.app.handle_command({"name": "new_project"})
        added = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "container"}})
        host = added["state"]["selected_widget"]
        self.app.handle_command({"name": "select", "payload": {"ids": []}})
        armed = self.app.handle_command({"name": "arm_place", "payload": {"widget_type": "button"}})
        self.assertTrue(armed["ok"], armed)
        self.assertEqual(armed["state"]["place_tool"]["type"], "button")
        self.app._on_canvas_intent({"type": "place", "x": host["x"] + 20, "y": host["y"] + 20})
        button = next(item for item in self.app._active_widgets(self.app.read_spec()) if item.get("type") == "button")
        self.assertEqual(button.get("parent"), host["id"])

    def test_import_image_and_switch_event(self) -> None:
        from application.editor_core import _PLACEHOLDER_PNG

        self.app.handle_command({"name": "new_project"})
        payload = {
            "filename": "zz_picked.png",
            "data": base64.b64encode(_PLACEHOLDER_PNG).decode("ascii"),
        }
        result = self.app.handle_command({"name": "import_image", "payload": payload})
        self.assertTrue(result["ok"], result)
        image = result["state"]["selected_widget"]
        self.assertEqual(image["type"], "image")
        self.assertEqual(image["asset"], "zz_picked.png")
        self.assertEqual(self.app._resources.resolve(image["asset"]).read_bytes(), _PLACEHOLDER_PNG)
        self.assertTrue(self.app._resources.image_dir.is_relative_to(self.app._recovery.session_dir))
        result = self.app.handle_command({"name": "import_image", "payload": {**payload, "replace": True}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"]["selected_widget"]["asset"], "zz_picked.png")
        result = self.app.handle_command({"name": "add_widget", "payload": {"widget_type": "switch"}})
        self.assertTrue(result["ok"], result)
        result = self.app.handle_command({
            "name": "apply_properties",
            "payload": {"patch": {"events": {"clicked": {"action": "navigate", "page": "main"}}}},
        })
        self.assertTrue(result["ok"], result)
        switch = result["state"]["selected_widget"]
        self.assertEqual(switch["events"]["clicked"]["action"], "navigate")
        self.assertEqual(switch["event_action"], "navigate")
        self.assertEqual(switch["event_page"], "main")


if __name__ == "__main__":
    unittest.main()
