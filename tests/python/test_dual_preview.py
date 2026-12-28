"""LVGL release boundaries for the editor's live (including asynchronous) preview."""
import json
from pathlib import Path
from queue import Queue
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from application.document_lifecycle import RecoveryStore
from application.dsl_patch import apply_ops
from application.editor_service import EditorService
from application.preview_compiler import _pixel_edits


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

    def test_indexed_text_and_geometry_match_a_freshly_lowered_frame_in_both_sdks(self):
        editor = self.editor
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                spec = project(release)
                base = editor._build_preview_program(spec, "main", editor._resources)["preview_program"]
                original = json.dumps(base)
                editor._previous_design_frame = (release, 1, base)
                ops = [{"op": "replace", "path": "/pages/0/widgets/0/text", "value": "参数保存"},
                       {"op": "replace", "path": "/pages/0/widgets/1/x", "value": 35}]
                spec = apply_ops(spec, ops)
                edits = _pixel_edits(spec, "main", ops)
                self.assertIsNone(editor._reuse_pixel_preview(release, 3, edits, spec, editor._resources))
                result = editor._reuse_pixel_preview(release, 2, edits, spec, editor._resources)
                self.assertIsNotNone(result)
                self.assertEqual(json.dumps(base), original)
                self.assertEqual(result["preview_delta"]["base_generation"], base["generation"])
                patched = list(base["ops"])
                for i, op in result["op_edits"]:
                    patched[i] = op
                self.assertEqual(len(result["op_edits"]), 4)  # two markers and two widget edits
                self.assertEqual(patched, result["preview_program"]["ops"])
                cold = editor._build_preview_program(spec, "main", editor._resources)["preview_program"]
                for op in patched:
                    if "generation" in op:
                        self.assertEqual(op["generation"], result["preview_program"]["generation"])
                def without_generation(ops):
                    return [{k: v for k, v in op.items() if k != "generation"} for op in ops]
                self.assertEqual(without_generation(patched), without_generation(cold["ops"]))

    def test_coalesced_pixel_edits_keep_original_base_and_do_not_cross_full_edits(self):
        editor = self.editor
        spec = project("9.5.0")
        editor.current_page = "main"
        with patch("application.preview_compiler.threading.Timer"):
            def edit(revision, field, value):
                nonlocal spec
                ops = [{"op": "replace", "path": "/pages/0/widgets/0/" + field, "value": value}]
                spec = apply_ops(spec, ops)
                editor._schedule_preview_compile(spec, revision, operations=ops)
                return editor._preview_compile_pending

            first = edit(2, "width", 80)
            edit(3, "x", 20)
            last = edit(4, "width", 90)
            self.assertEqual(first.edits, {"save": {"w": 80}})
            self.assertEqual(last.base_revision, 1)
            self.assertEqual(last.edits, {"save": {"x": 20, "w": 90}})
            self.assertIsNone(edit(5, "style/bg_color", "#FFFFFF").edits)
            after_style = edit(6, "height", 60)
            self.assertEqual(after_style.base_revision, 5)
            self.assertEqual(after_style.edits, {"save": {"h": 60}})
            self.assertEqual(edit(9, "y", 50).base_revision, 8)

    def test_preview_only_recovery_reuses_the_current_program_without_reloading_the_project(self):
        editor = self.editor
        editor.current_page = "main"
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                doc = SimpleNamespace(spec=project(release), revision=3)
                program = editor._build_preview_program(doc.spec, "main", editor._resources)["preview_program"]
                scope = editor._resources.token
                context = ("main", scope, editor._runtime_state_revision, editor._run_epoch, release)
                editor._previous_design_frame = (context, doc.revision, program)
                request = {"type": "request_full_sync", "preview_only": True, "document_revision": 3,
                           "preview_generation": program["generation"], "page": "main",
                           "lvgl_release": release, "resource_scope": scope}
                with (patch.object(editor, "_document", doc), patch.object(editor, "_canvas_host") as host,
                      patch.object(editor._canvas_bridge, "revision", 3),
                      patch.object(editor._canvas_bridge, "request_full_sync") as reload_project):
                    editor.handle_host_message(request)
                    host.post_json.assert_called_once()
                    sent = host.post_json.call_args.args[0]
                    self.assertEqual(sent["type"], "preview_program")
                    self.assertIs(sent["program"], program)
                    self.assertNotIn("op_edits", sent)
                    self.assertNotIn("snapshot", sent)
                    host.reset_mock()
                    editor.handle_host_message(dict(request, document_revision=2))
                    reload_project.assert_not_called()
                    for changes in ({"page": "other"}, {"resource_scope": "other"}, {"preview_generation": -1},
                                    {"lvgl_release": "other"}, {"preview_only": False}):
                        editor.handle_host_message(dict(request, **changes))
                        reload_project.assert_called_once()
                        reload_project.reset_mock()
                    host.post_json.assert_not_called()

    def test_suppressed_compile_is_never_a_browser_delta_base(self):
        editor = self.editor
        editor.current_page = "main"
        doc = SimpleNamespace(spec=project("9.5.0"), revision=1)
        host = Mock()
        messages = Queue()
        host.post_json.side_effect = messages.put
        build = editor._build_preview_program

        def update(width):
            ops = [{"op": "replace", "path": "/pages/0/widgets/0/width", "value": width}]
            doc.spec = apply_ops(doc.spec, ops)
            doc.revision += 1
            editor._schedule_preview_compile(doc.spec, doc.revision, operations=ops)

        def interrupted(*args, **kwargs):
            scene = build(*args, **kwargs)
            if doc.revision == 1:
                update(90)
            return scene

        with (patch.object(editor, "_document", doc), patch.object(editor, "_canvas_host", host),
              patch.object(editor._canvas_bridge, "supports_preview_edits", True),
              patch.object(editor, "_build_preview_program", side_effect=interrupted)):
            editor._schedule_preview_compile(doc.spec, doc.revision)
            first = messages.get(timeout=5)
            self.assertEqual(first["document_revision"], 2)
            self.assertNotIn("op_edits", first)
            self.assertIn("ops", first["program"])
            update(75)
            second = messages.get(timeout=5)
            self.assertNotIn("program", second)
            self.assertEqual(second["preview_base_revision"], 2)
            self.assertEqual(second["preview_delta"]["base_generation"], first["preview_generation"])
            self.assertTrue(any(op.get("w") == {"kind": "px", "value": 75} for _, op in second["op_edits"]))

    def test_diagnostics_wait_for_edits_but_not_selection_or_indefinite_typing(self):
        editor = self.editor
        doc = SimpleNamespace(spec=project("9.5.0"), revision=10)
        clock = Mock()
        clock.monotonic.return_value = 0.0
        with (patch.object(editor, "_document", doc), patch.object(editor, "_on_ui", Mock()),
              patch.object(editor, "_compute_ui_analysis", return_value={"key": 12}) as analyze,
              patch.object(editor, "_emit_ui"), patch("application.ui_projection.time", clock),
              patch("application.ui_projection.threading.Timer") as timer):
            editor._schedule_ui_analysis()
            callback = timer.call_args.args[1]
            clock.monotonic.return_value = 0.15
            doc.revision = 11
            editor._schedule_ui_analysis()
            clock.monotonic.return_value = 0.19
            editor._schedule_ui_analysis()  # Only selection changed.
            timer.assert_called_once()
            clock.monotonic.return_value = 0.20
            callback()
            analyze.assert_not_called()
            self.assertAlmostEqual(timer.call_args.args[0], 0.15)
            clock.monotonic.return_value = 0.30
            editor.current_page = "settings"
            editor._schedule_ui_analysis()
            clock.monotonic.return_value = 0.34
            editor._schedule_ui_analysis()  # Selection on the new page.
            clock.monotonic.return_value = 0.35
            callback()
            analyze.assert_not_called()
            self.assertAlmostEqual(timer.call_args.args[0], 0.15)
            clock.monotonic.return_value = 0.96
            doc.revision = 12
            editor._schedule_ui_analysis()
            clock.monotonic.return_value = 1.0
            callback()
            analyze.assert_called_once()
            self.assertEqual(analyze.call_args.args[1], 12)
            self.assertIsNone(editor._ui_analysis_timer)

    def test_host_open_validates_first_and_publishes_large_project_issues_later(self):
        editor = self.editor
        spec = project("9.5.0")
        with (patch.object(editor, "_on_ui", Mock()),
              patch.object(editor, "_large_project", return_value=True),
              patch.object(editor, "_compute_ui_analysis", wraps=editor._compute_ui_analysis) as check,
              patch.object(editor, "_schedule_preview_compile"),
              patch("application.ui_projection.threading.Timer") as timer):
            opened = editor.handle_command({"name": "open_text", "payload": {
                "text": json.dumps(spec), "discard": True,
            }}, for_host=True)
            self.assertTrue(opened["result"]["ok"])
            self.assertEqual(opened["state"]["issues"], [])
            check.assert_not_called()
            editor._ui_analysis_changed_at -= 0.25  # Timer fired after the edit quiet period.
            timer.call_args.args[1]()
            self.assertEqual(editor._ui_analysis_cache["key"], editor._document.revision)
            self.assertTrue(check.call_args.kwargs["background"])
            self.assertTrue(editor._on_ui.called)
            original = editor._document.spec
            failed = editor.handle_command({"name": "open_text", "payload": {
                "text": "invalid", "discard": True,
            }}, for_host=True)
            self.assertFalse(failed.get("result", failed).get("ok"))
            self.assertIs(editor._document.spec, original)

    def test_large_diagnostics_are_lazy_and_fall_back_if_processes_are_unavailable(self):
        editor = self.editor
        editor._analysis_worker_enabled = True
        spec = project("9.5.0")
        with (patch("concurrent.futures.ProcessPoolExecutor") as pool,
              patch("application.ui_projection.diagnose_project", return_value=[]) as check,
              patch("application.ui_projection.legacy_candidates", return_value=[]),
              patch.object(editor.logger, "exception") as error):
            editor._compute_ui_analysis(spec, 1, include_code=False, background=True)
            spec["pages"][0]["widgets"] *= 500
            editor._compute_ui_analysis(spec, 2, include_code=False)
            pool.assert_not_called()
            self.assertEqual(check.call_count, 2)
            worker = pool.return_value
            worker.submit.return_value.result.return_value = []
            editor._compute_ui_analysis(spec, 3, include_code=False, background=True)
            pool.assert_called_once()
            self.assertEqual(worker.submit.call_args.args, (check, spec))
            self.assertEqual(worker.submit.call_args.kwargs["revision"], 3)
            self.assertEqual(check.call_count, 2)
            worker.submit.side_effect = OSError("process unavailable")
            for revision in (4, 5):
                editor._compute_ui_analysis(spec, revision, include_code=False, background=True)
            self.assertEqual(worker.submit.call_count, 2)
            self.assertEqual(check.call_count, 4)
            error.assert_called_once()
            editor.shutdown_lifecycle()
            worker.shutdown.assert_called_once_with(wait=False, cancel_futures=True)

    def test_selection_publishes_before_ack_and_reselect_reuses_only_current_inspector(self):
        editor = self.editor
        with patch.object(editor, "_schedule_preview_compile"):
            editor._load_text(json.dumps(project("9.5.0")))
        events = []
        editor.attach_host(SimpleNamespace(post_json=events.append, set_project_assets=Mock(),
                                           set_preview_font_root=Mock()))
        editor.publish_ui_state()

        def select(wid, request):
            events.clear()
            editor.handle_host_message({"type": "command", "name": "select",
                                        "payload": {"request_id": request, "ids": [wid]}})
            self.assertEqual(events[-1]["type"], "command_result")
            self.assertEqual(events[-1]["result"]["request_id"], request)
            self.assertEqual(events[-2]["type"], "ui_delta")
            self.assertEqual(events[-2]["changes"]["command_result"], events[-1]["result"])
            return events[-2]

        first = select("save", "one")
        with patch.object(editor, "ui_state", wraps=editor.ui_state) as project_state:
            repeated = select("save", "two")
            self.assertEqual(repeated["base_projection_sequence"], first["projection_sequence"])
            self.assertEqual(set(repeated["changes"]), {"command_result"})
            events.clear()
            editor.handle_host_message({"type": "intent", "intent": {"type": "select", "ids": ["save"]}})
            self.assertEqual(events[-1]["base_projection_sequence"], repeated["projection_sequence"])
            project_state.assert_not_called()
            self.assertFalse(editor._confirm_same_selection({"ids": ["save", "level"]}))
            for name, value in (("current_page", "other"), ("_document_open_revision", 999),
                                ("_edit_scope", {"kind": "component", "name": "card"}),
                                ("preview_state_mode", "pressed"), ("run_mode", True)):
                with self.subTest(name=name), patch.object(editor, name, value):
                    self.assertFalse(editor._confirm_same_selection({"ids": ["save"]}))
            changed = select("level", "three")
            self.assertEqual(changed["changes"]["selected_ids"], ["level"])
            project_state.assert_called_once()

    def test_selection_from_an_old_page_cannot_change_the_new_page_or_reuse_its_ack(self):
        editor = self.editor
        with patch.object(editor, "_schedule_preview_compile"):
            editor._load_text(json.dumps(project("9.5.0")))
        events = []
        editor.attach_host(SimpleNamespace(post_json=events.append, set_project_assets=Mock(),
                                           set_preview_font_root=Mock()))
        editor.publish_ui_state()
        options = editor._canvas_options_payload()
        context = {key: options[key] for key in ("page", "run_epoch", "asset_context_token", "edit_scope")}
        intent = {"type": "select", "ids": ["save"], "selection_context": context}
        editor.handle_host_message({"type": "intent", "intent": intent})
        self.assertEqual(editor.selected_ids, ["save"])
        for change in ({"page": "other"}, {"run_epoch": context["run_epoch"] - 1},
                       {"asset_context_token": "previous"}, {"edit_scope": {"kind": "component", "name": "card"}}):
            with self.subTest(change=change):
                stale = {**intent, "selection_context": {**context, **change}}
                editor.handle_host_message({"type": "intent", "intent": {**stale, "ids": ["level"]}})
                self.assertEqual(editor.selected_ids, ["save"])
                editor.handle_host_message({"type": "command", "name": "select",
                                            "payload": {**stale, "request_id": "stale"}})
                self.assertEqual(events[-1]["result"]["request_id"], "stale")
                self.assertTrue(events[-1]["result"]["cancelled"])
                self.assertFalse(events[-1]["result"]["ok"])

    def test_page_switch_skips_typing_delay_but_text_edit_is_debounced(self):
        editor = self.editor
        spec = project("9.5.0")
        with patch("application.preview_compiler.threading.Timer") as timer:
            editor._schedule_preview_compile(spec, 7)
            self.assertEqual(timer.call_args.args[0], 0)
            editor._schedule_preview_compile(spec, 8, operations=[
                {"op": "replace", "path": "/pages/0/widgets/0/text", "value": "参数"},
            ])
            self.assertEqual(timer.call_args.args[0], 0.04)

    def test_text_fast_path_falls_back_for_new_glyphs_or_custom_fonts(self):
        editor = self.editor
        spec = project("9.5.0")
        base = editor._build_preview_program(spec, "main", editor._resources)["preview_program"]
        editor._previous_design_frame = ("main", 1, base)
        ops = [{"op": "replace", "path": "/pages/0/widgets/0/text", "value": "新增字符"}]
        spec = apply_ops(spec, ops)
        edits = _pixel_edits(spec, "main", ops)
        self.assertTrue(edits)
        self.assertIsNone(editor._reuse_pixel_preview("main", 2, edits, spec, editor._resources))
        self.assertIsNone(_pixel_edits({**spec, "project_font": {"source": "my.ttf"}}, "main", ops))
        self.assertIsNone(_pixel_edits(spec, "another", ops))

    def test_2000_widget_index_survives_resize_and_invalidates_on_reorder_and_history(self):
        from scripts.benchmarks.bench_editor_scale import build_multi_page_spec
        editor = self.editor
        editor._load_text(json.dumps(build_multi_page_spec(2000, 1)), mark_saved=True)
        editor.grid_enabled.set(False)
        wid = "p0_btn_1999"
        editor._select_ids([wid])
        original = editor._document.spec
        editor._active_widgets(original)
        initial_index = editor._active_widget_indices
        self.assertEqual(initial_index[wid], 1999)
        for width in (70, 82):
            editor._apply_canvas_geometry_intent({"type": "resize", "id": wid, "width": width, "height": 32})
            editor._active_widgets(editor._document.spec)
            self.assertIs(initial_index, editor._active_widget_indices)
            self.assertEqual(editor._active_widget_by_id[wid]["width"], width)
        self.assertEqual(original["pages"][0]["widgets"][-1]["width"], 48)
        changed = editor.read_spec()
        items = changed["pages"][0]["widgets"]
        items.insert(0, items.pop())
        editor._push_history()
        editor._write_spec_to_editor(changed)
        editor.render_preview()
        self.assertTrue(editor._last_change_set["structural"])
        self.assertEqual(editor._active_widgets(editor._document.spec)[0]["id"], wid)
        self.assertEqual(editor._active_widget_indices[wid], 0)
        for width in (82, 70, 48):
            editor._undo_edit()
            editor._active_widgets(editor._document.spec)
            self.assertEqual(editor._active_widget_indices[wid], 1999)
            self.assertEqual(editor._active_widget_by_id[wid]["width"], width)
            self.assertEqual(editor._dirty, width != 48)
        editor._redo_edit()
        self.assertTrue(editor._dirty)
        self.assertEqual(editor._active_widgets(editor._document.spec)[-1]["width"], 70)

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

    def test_image_format_overrides_invalidate_the_preview_cache_but_only_apply_to_v9_stills(self):
        editor = self.editor
        for release in ("9.5.0", "8.4.0"):
            spec = project(release)
            spec["pages"][0]["widgets"] = [
                {"id": name, "type": "image", "width": 24, "height": 24, "asset": name + ext}
                for name, ext in (("icon", ".png"), ("photo", ".jpg"), ("animation", ".gif"))
            ]

            def formats():
                program = editor._build_preview_program(spec, "main", editor._resources)["preview_program"]
                return [op.get("pixel_format") for op in program["ops"] if op["op"] == "load_image"]

            self.assertEqual(formats(), [None] * 3)
            spec["image_format"] = "auto"
            self.assertEqual(formats(), ["auto", "auto", None] if release == "9.5.0" else [None] * 3)
            spec["image_formats"] = {"icon.png": "RGB565A8", "photo.jpg": "RGB565"}
            self.assertEqual(formats(), ["RGB565A8", "RGB565", None] if release == "9.5.0" else [None] * 3)
            spec["image_formats"]["icon.png"] = "ARGB8888"
            self.assertEqual(formats()[0], None)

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
