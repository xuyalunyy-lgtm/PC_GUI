import sys
import threading
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from application.run_pipeline import RunController, RunStage
from infrastructure.lvgl_simulator import OperationCancelled, SimulatorProject, _run_cancellable, _stop_stale_build_processes, configure_and_build
from ui_productivity import lvgl_code, validate_spec
from ui_productivity_gui import LIVE_GEOMETRY_FIELDS, live_hot_fields_for, lvgl_structure_key


class RunPipelineTests(unittest.TestCase):
    def setUp(self):
        self.controller = RunController(Path(".ui_simulator_output"))
        self.spec = {"framework": "lvgl", "screen": {"width": 80, "height": 60}, "widgets": []}

    def test_new_request_invalidates_late_callbacks(self):
        first = self.controller.request(self.spec, run_after_build=True)
        second = self.controller.request({**self.spec, "page": "next"}, run_after_build=True)
        self.assertFalse(self.controller.is_current(first))
        self.assertTrue(self.controller.is_current(second))
        self.assertFalse(self.controller.advance(first, RunStage.BUILDING))
        self.assertTrue(self.controller.advance(second, RunStage.BUILDING))

    def test_stop_clears_request_and_cancels_worker(self):
        request = self.controller.request(self.spec, run_after_build=True)
        token = self.controller.cancel_event_for(request)
        self.controller.cancel()
        self.assertTrue(token.is_set())
        self.assertIsNone(self.controller.current)
        self.assertEqual(self.controller.stage, RunStage.IDLE)

    def test_fingerprint_is_stable_and_content_sensitive(self):
        self.assertEqual(self.controller.fingerprint(self.spec), self.controller.fingerprint(dict(self.spec)))
        self.assertNotEqual(self.controller.fingerprint(self.spec), self.controller.fingerprint({**self.spec, "page": "other"}))

    def test_complete_keeps_running_request_current(self):
        request = self.controller.request(self.spec, run_after_build=True)
        self.assertTrue(self.controller.complete(request, running=True))
        self.assertEqual(self.controller.stage, RunStage.RUNNING)
        self.assertTrue(self.controller.is_current(request))

    def test_cancellable_subprocess_does_not_wait_for_completion(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(OperationCancelled):
            _run_cancellable([sys.executable, "-c", "import time; time.sleep(10)"], cancel_event=cancelled)

    def test_build_cleanup_leaves_other_projects_using_the_same_toolchain_running(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            build = root / "one project/.ui_simulator/build"
            other = root / "other project/.ui_simulator/build"
            cmake = root / "toolchain/bin/cmake.exe"
            ninja = root / "toolchain/bin/ninja.exe"
            commands = [
                (1, cmake, f'--build "{build}" --config Debug'),
                (2, cmake, f'-S other -B "{other}"'),
                (3, ninja, ""),
                (4, cmake, f'--build "{build}-other"'),
                (5, ninja, f'-C "{build.as_posix()}"'),
            ]
            listing = "\n\n".join(f'ProcessId={pid}\nExecutablePath={exe}\nCommandLine="{exe}" {args}'
                                   for pid, exe, args in commands)
            with patch("infrastructure.lvgl_simulator.subprocess.run", return_value=CompletedProcess([], 0, listing, "")), \
                 patch("infrastructure.lvgl_simulator.runtime_search_roots", return_value=(root,)), \
                 patch("infrastructure.lvgl_simulator._kill_process_tree") as terminate:
                self.assertEqual(_stop_stale_build_processes(build), [1, 5])
            self.assertEqual([call.args[0] for call in terminate.call_args_list], [1, 5])

    def test_retries_cmake_after_ninja_recompaction_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            build = root / "build"
            build.mkdir()
            for name in (".ninja_log", ".ninja_log.restat", ".ninja_deps"):
                (build / name).write_text("derived", encoding="utf-8")
            project = SimulatorProject(root, root / "generated", build)
            failed = CompletedProcess(["cmake"], 1, "", "ninja: error: failed recompaction: Permission denied")
            configured = CompletedProcess(["cmake"], 0, "configured", "")
            built = CompletedProcess(["cmake"], 0, "built", "")
            with patch("infrastructure.lvgl_simulator._needs_cmake_configure", return_value=True), \
                 patch("infrastructure.lvgl_simulator._stop_stale_build_processes", return_value=[]), \
                 patch("infrastructure.lvgl_simulator._run_cancellable", side_effect=[failed, configured, built]) as run:
                code, output = configure_and_build(project, {"cmake": "cmake"})
            self.assertEqual(code, 0)
            self.assertEqual(run.call_count, 3)
            self.assertIn("重试 CMake 配置", output)
            self.assertFalse((build / ".ninja_log").exists())

    def test_wireframe_resolves_content_and_percent_dimensions(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._load_text(Path("examples/lvgl_control_gallery.json").read_text(encoding="utf-8"))
            app.update()
            app._show_compare_surfaces(True)
            app._preview_display_mode = "compare"
            app._force_tk_preview = True
            app._redraw_canvas()
            self.assertTrue(app.canvas.find_withtag("widget:hint"))
            page = app._project_page(app.read_spec())
            hint = next(item for item in page["widgets"] if item["id"] == "hint")
            self.assertGreater(app._layout_widget_size(hint, page["widgets"])[0], 1)
            percent = {"id": "percent", "type": "container", "width": "50%", "height": "100%"}
            app._layout_screen_size = (480.0, 320.0)
            self.assertEqual(app._layout_widget_size(percent, [percent]), (240.0, 320.0))
        finally:
            app.destroy()

    def test_lvgl9_events_use_target_specific_setters_and_state_api(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 80, "height": 60},
            "widgets": [
                {"id": "trigger", "type": "button", "events": {"clicked": {"action": "toggle", "target": "enabled"}}},
                {"id": "enabled", "type": "switch", "binding": {"checked": "enabled"}},
                {"id": "progress", "type": "bar", "events": {"clicked": {"action": "set", "target": "progress", "property": "value", "value": 20}}},
                {"id": "input", "type": "textarea"},
                {"id": "keys", "type": "keyboard", "target": "input"},
            ],
        }
        validate_spec(spec)
        _header, source = lvgl_code(spec)
        self.assertIn("lv_obj_remove_state(enabled, LV_STATE_CHECKED)", source)
        self.assertIn("lv_bar_set_value(progress, 20, LV_ANIM_OFF)", source)
        self.assertNotIn("lv_obj_clear_state", source)

    def test_validation_rejects_unknown_targets_and_layout_enums(self):
        base = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 80, "height": 60}}
        with self.assertRaises(ValueError):
            validate_spec({**base, "widgets": [{"id": "a", "type": "button", "events": {"clicked": {"action": "show", "target": "missing"}}}]})
        with self.assertRaises(ValueError):
            validate_spec({**base, "widgets": [{"id": "a", "type": "container", "layout": {"type": "flex", "flow": "diagonal"}}]})

    def test_preflight_accepts_content_dimensions(self):
        from ui_productivity_gui import analyze_project_issues
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 120, "height": 80},
            "widgets": [{"id": "caption", "type": "label", "text": "dark theme", "width": "content", "height": 20}],
        }
        self.assertNotIn(("错误", "could not convert string to float: 'content'"), analyze_project_issues(spec))

    def test_container_geometry_requires_a_safe_rebuild(self):
        panel = {"id": "panel", "type": "container", "x": 2, "y": 3, "width": 40, "height": 30}
        moved = {**panel, "x": 12}
        base = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 80, "height": 60}, "widgets": [panel]}
        self.assertFalse(LIVE_GEOMETRY_FIELDS <= live_hot_fields_for(panel))
        self.assertNotEqual(lvgl_structure_key(base), lvgl_structure_key({**base, "widgets": [moved]}))


if __name__ == "__main__":
    unittest.main()
