#!/usr/bin/env python3
"""控件树契约与 Flex/Grid 布局事务。"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from application.document_lifecycle import RecoveryStore
from application.editor_core import empty_project
from application.editor_service import EditorService


class LayoutPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        recovery_root = Path(self._tmp.name) / "recovery"
        patcher = mock.patch("application.editor_service.RecoveryStore")
        self.addCleanup(patcher.stop)
        mocked = patcher.start()
        mocked.side_effect = lambda *a, **k: RecoveryStore(root=recovery_root)
        # 避免真实恢复目录
        with mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]):
            self.service = EditorService()
        self.service._load_text(json.dumps({
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "box", "type": "container", "x": 10, "y": 10, "width": 200, "height": 120},
                {"id": "a", "type": "button", "text": "A", "parent": "box", "x": 0, "y": 0, "width": 40, "height": 20,
                 "grid": {"column": 0, "row": 0}},
                {"id": "b", "type": "button", "text": "B", "parent": "box", "x": 50, "y": 0, "width": 40, "height": 20,
                 "grid": {"column": 1, "row": 0}},
            ]}],
        }, ensure_ascii=False, indent=2) + "\n", mark_saved=True)

    def test_apply_flex_keeps_child_coordinates(self) -> None:
        self.service._select_ids(["box"])
        result = self.service._command_apply_layout({
            "layout": {"type": "flex", "flow": "row", "main_place": "start", "cross_place": "center", "track_place": "start", "row_gap": 4},
        })
        self.assertTrue(result.get("ok"))
        widgets = {w["id"]: w for w in self.service._document.spec["pages"][0]["widgets"]}
        self.assertEqual(widgets["box"]["layout"]["type"], "flex")
        self.assertEqual(widgets["a"]["x"], 0)
        self.assertEqual(widgets["b"]["x"], 50)

    def test_grid_shrink_blocked_when_children_overflow(self) -> None:
        self.service._select_ids(["box"])
        self.service._command_apply_layout({
            "layout": {"type": "grid", "columns": ["1fr", "1fr"], "rows": ["40"]},
        })
        blocked = self.service._command_apply_layout({
            "layout": {"type": "grid", "columns": ["1fr"], "rows": ["40"]},
        })
        self.assertFalse(blocked.get("ok"))
        self.assertIn("b", blocked.get("blockers") or [])

    def test_flex_child_ignores_absolute_xy_patch(self) -> None:
        self.service._select_ids(["box"])
        self.service._command_apply_layout({"layout": {"type": "flex", "flow": "row"}})
        self.service._select_ids(["a"])
        before = next(w for w in self.service._document.spec["pages"][0]["widgets"] if w["id"] == "a")
        old_x = before.get("x")
        self.service.apply_widget_patch({"x": 99, "y": 88, "text": "A2"})
        after = next(w for w in self.service._document.spec["pages"][0]["widgets"] if w["id"] == "a")
        self.assertEqual(after.get("x"), old_x)
        self.assertEqual(after.get("text"), "A2")

    def test_ui_state_exposes_tree_fields(self) -> None:
        self.service._select_ids(["a"])
        state = self.service.ui_state(include_scene=False, include_analysis=False)
        ids = {item["id"] for item in state["widgets"]}
        self.assertEqual(ids, {"box", "a", "b"})
        box = next(item for item in state["widgets"] if item["id"] == "box")
        self.assertEqual(box["parent"], "")
        child = next(item for item in state["widgets"] if item["id"] == "a")
        self.assertEqual(child["parent"], "box")
        self.assertIn("text", child)
        self.assertTrue(state["event_capability"]["supported"])
        self.assertIn("clicked", state["event_capability"]["events"])
        self.assertIn("pressed", state["event_capability"]["events"])

    def test_event_patch_persists_for_supported_event(self) -> None:
        self.service._select_ids(["a"])
        result = self.service.apply_widget_patch({"events": {"pressed": {"action": "back"}}}, interaction_id="event-test")
        self.assertTrue(result["ok"])
        widget = next(item for item in self.service._document.spec["pages"][0]["widgets"] if item["id"] == "a")
        self.assertEqual(widget["events"], {"pressed": {"action": "back"}})

    def test_v8_data_entry_points_explain_sdk_limit_before_mutating_the_project(self) -> None:
        self.service._set_display_target({"lvgl_release": "8.4.0"})
        original = self.service._document.spec
        self.assertFalse(self.service._preflight_data_binding({})["can_apply"])
        result = self.service.handle_command({"name": "upsert_data_point", "payload": {
            "point": {"id": "temperature", "type": "number", "access": "read"},
        }})["result"]
        self.assertFalse(result["ok"])
        self.assertIn("LVGL 9", result["error"])
        self.assertIs(self.service._document.spec, original)

    def test_pressed_button_color_preserves_other_rules_and_can_restore_the_theme(self) -> None:
        spec = self.service.read_spec()
        rules = [
            {"state": "pressed", "props": {"bg_color": "#112233", "border_width": 2}},
            {"state": "focused", "props": {"bg_color": "#334455"}},
            {"part": "main", "state": "pressed", "props": {"bg_color": "#556677"}},
        ]
        spec["pages"][0]["widgets"][1]["styles"] = rules
        self.service._load_text(json.dumps(spec), mark_saved=True)
        self.service._select_ids(["a"])

        def selected():
            return self.service.ui_state(lean=True)["selected_widget"]

        self.assertEqual(selected()["pressed_bg_color"], "#556677")
        self.service.apply_widget_patch({"pressed_bg_color": "#203040"})
        self.assertEqual(selected()["styles"][:2], rules[:2])
        self.assertEqual(selected()["pressed_bg_color"], "#203040")
        self.service.apply_widget_patch({"pressed_bg_color": ""})
        self.assertEqual(selected()["styles"], [{"state": "pressed", "props": {"border_width": 2}}, rules[1]])
        self.assertEqual(selected()["pressed_bg_color"], "")
        self.service.handle_command({"name": "undo"})
        self.assertEqual(selected()["pressed_bg_color"], "#203040")

    def test_copy_container_remaps_event_target_even_if_original_target_exists(self) -> None:
        self.service._select_ids(["a"])
        self.service.apply_widget_patch({"events": {"clicked": {"action": "hide", "target": "b"}}})
        self.service._select_ids(["box"])
        copied = self.service.handle_command({"name": "copy", "payload": {"request_id": "copy"}})
        self.assertEqual(copied["result"]["request_id"], "copy")
        for suffix in ("_copy", "_copy_2"):
            pasted = self.service.handle_command({"name": "paste", "payload": {"request_id": suffix}})
            self.assertTrue(pasted["result"]["ok"])
            self.assertEqual(pasted["result"]["request_id"], suffix)
            widgets = {w["id"]: w for w in self.service._document.spec["pages"][0]["widgets"]}
            self.assertEqual(widgets["a" + suffix]["events"]["clicked"]["target"], "b" + suffix)
            self.assertEqual(widgets["a" + suffix]["parent"], "box" + suffix)
            self.assertEqual(widgets["a"]["events"]["clicked"]["target"], "b")

    def test_referenced_target_delete_is_atomic_and_batch_delete_is_undoable(self) -> None:
        self.service._select_ids(["a"])
        self.service.apply_widget_patch({"events": {"pressed": {"action": "hide", "target": "b"}}})
        self.service.apply_widget_patch({"text": "pending redo"})
        self.service.handle_command({"name": "undo"})
        self.service._select_ids(["b"])
        before = self.service._document.spec
        revision = self.service._document.revision
        blocked = self.service.handle_command({"name": "delete"})
        self.assertFalse(blocked["result"]["ok"])
        self.assertIs(self.service._document.spec, before)
        self.assertEqual(self.service._document.revision, revision)
        self.assertEqual(self.service.selected_ids, ["b"])
        self.service.handle_command({"name": "redo"})
        self.assertEqual(self.service._document.spec["pages"][0]["widgets"][1]["text"], "pending redo")
        before = self.service._document.spec
        self.service._select_ids(["a", "b"])
        deleted = self.service.handle_command({"name": "delete", "payload": {"request_id": "delete"}})
        self.assertTrue(deleted["result"]["ok"])
        self.assertEqual(deleted["result"]["request_id"], "delete")
        self.assertEqual([w["id"] for w in self.service._document.spec["pages"][0]["widgets"]], ["box"])
        self.service.handle_command({"name": "undo"})
        self.assertEqual(self.service._document.spec, before)

    def test_failed_paste_keeps_redo_when_external_target_is_missing(self) -> None:
        self.service._select_ids(["a"])
        self.service.apply_widget_patch({"events": {"clicked": {"action": "show", "target": "b"}}})
        self.service.handle_command({"name": "copy"})
        self.service.handle_command({"name": "new_page"})
        self.service.handle_command({"name": "add_widget", "payload": {"widget_type": "button"}})
        added = self.service._document.spec
        self.service.handle_command({"name": "undo"})
        before = self.service._document.spec
        revision = self.service._document.revision
        result = self.service.handle_command({"name": "paste"})
        self.assertFalse(result["result"]["ok"])
        self.assertIs(self.service._document.spec, before)
        self.assertEqual(self.service._document.revision, revision)
        self.service.handle_command({"name": "redo"})
        self.assertEqual(self.service._document.spec, added)

    def test_external_control_requires_explicit_properties(self) -> None:
        self.service._select_ids(["a"])
        with self.assertRaisesRegex(ValueError, "explicit property selection"):
            self.service.apply_widget_patch({"external_control": True}, interaction_id="external-api-legacy")
        selected = self.service.apply_widget_patch({
            "external_control": {"properties": ["text", "visible"]},
        }, interaction_id="external-api-properties")
        self.assertTrue(selected["ok"])
        widget = next(item for item in self.service._document.spec["pages"][0]["widgets"] if item["id"] == "a")
        self.assertEqual(widget.get("external_control"), {"properties": ["text", "visible"]})
        disabled = self.service.apply_widget_patch({"external_control": False}, interaction_id="external-api-off")
        self.assertTrue(disabled["ok"])
        widget = next(item for item in self.service._document.spec["pages"][0]["widgets"] if item["id"] == "a")
        self.assertNotIn("external_control", widget)

    def test_external_control_hint_uses_the_name_in_the_generated_v2_header(self) -> None:
        self.service._select_ids(["a"])
        self.service.apply_widget_patch({"id": "value", "external_control": {"properties": ["visible"]}})
        offered = self.service.ui_state(include_scene=False)["selected_widget"]["external_control_apis"]["visible"]
        self.assertEqual(offered, "ui_control_main_value_widget_set_visible")
        headers = [text for path, text in self.service._request_code()["files"].items() if path.endswith(".h")]
        self.assertTrue(any(offered + "(" in text for text in headers))

    def test_runtime_uses_the_actual_event_trigger(self) -> None:
        """A configured press action must not wait for a synthetic click event."""
        self.service._select_ids(["a"])
        result = self.service.apply_widget_patch({
            "events": {"pressed": {"action": "hide", "target": "b"}},
        }, interaction_id="runtime-event-test")
        self.assertTrue(result["ok"])
        widgets = {item["id"]: item for item in self.service._document.spec["pages"][0]["widgets"]}
        self.service._run_canvas_event("a", "clicked")
        self.assertNotIn("visible", widgets["b"])
        self.service._run_canvas_event("a", "pressed")
        # Runtime interaction is session state and must not pollute the DSL.
        runtime = self.service._runtime_project_view(self.service._document.spec, mutable_page="main")
        widgets = {item["id"]: item for item in runtime["pages"][0]["widgets"]}
        self.assertIs(widgets["b"].get("visible"), False)
        design_widgets = {item["id"]: item for item in self.service._document.spec["pages"][0]["widgets"]}
        self.assertNotIn("visible", design_widgets["b"])

    def test_runtime_applies_set_action_to_preview_state(self) -> None:
        self.service._select_ids(["a"])
        result = self.service.apply_widget_patch({
            "events": {"released": {"action": "set", "target": "b", "property": "visible", "value": False}},
        }, interaction_id="runtime-set-test")
        self.assertTrue(result["ok"])
        self.service._run_canvas_event("a", "released")
        runtime = self.service._runtime_project_view(self.service._document.spec, mutable_page="main")
        widgets = {item["id"]: item for item in runtime["pages"][0]["widgets"]}
        self.assertIs(widgets["b"].get("visible"), False)
        design_widgets = {item["id"]: item for item in self.service._document.spec["pages"][0]["widgets"]}
        self.assertNotIn("visible", design_widgets["b"])

    def test_lean_ui_state_omits_heavy_fields(self) -> None:
        lean = self.service.ui_state(include_scene=False, include_analysis=False, lean=True)
        full = self.service.ui_state(include_scene=True, include_analysis=True, lean=False)
        self.assertTrue(lean.get("lean"))
        self.assertNotIn("spec", lean)
        self.assertNotIn("dsl", lean)
        self.assertNotIn("capability_catalog", lean)
        self.assertNotIn("log", lean)
        self.assertNotIn("widget_type_groups", lean)
        self.assertNotIn("spec", full)
        self.assertIn("dsl", full)
        self.assertNotIn("capability_catalog", full)
        lean_bytes = len(json.dumps(lean, ensure_ascii=False).encode("utf-8"))
        full_bytes = len(json.dumps(full, ensure_ascii=False).encode("utf-8"))
        self.assertLess(lean_bytes, full_bytes)
        catalog = self.service.handle_command({"name": "get_capability_catalog", "payload": {}})
        self.assertTrue(catalog.get("ok"))
        self.assertIn("capability_catalog", (catalog.get("result") or {}))
        self.assertTrue((catalog.get("state") or {}).get("lean"))

    def test_flush_ignores_stale_dsl_after_property_edit(self) -> None:
        """lean 不刷新前端 DSL 时，保存 flush 不得用过期文本回滚属性修改。"""
        self.service._select_ids(["a"])
        stale = self.service.ui_state(include_scene=True, lean=False)["dsl"]
        base_rev = int(self.service._document.revision)
        self.service.apply_widget_patch({"text": "STALE-SAFE"})
        self.assertGreater(int(self.service._document.revision), base_rev)
        after = next(w for w in self.service._document.spec["pages"][0]["widgets"] if w["id"] == "a")
        self.assertEqual(after.get("text"), "STALE-SAFE")
        # 模拟旧前端：仍回传过期 dsl，但声明未编辑 / 版本落后
        flush = self.service._flush_pending_edits({
            "dsl_text": stale,
            "dsl_user_edited": False,
            "dsl_base_revision": base_rev,
        })
        self.assertTrue(flush.get("ok"))
        kept = next(w for w in self.service._document.spec["pages"][0]["widgets"] if w["id"] == "a")
        self.assertEqual(kept.get("text"), "STALE-SAFE")
        # 无标志且 base_rev 落后时同样忽略
        flush2 = self.service._flush_pending_edits({
            "dsl_text": stale,
            "dsl_base_revision": base_rev,
        })
        self.assertTrue(flush2.get("ok"))
        kept2 = next(w for w in self.service._document.spec["pages"][0]["widgets"] if w["id"] == "a")
        self.assertEqual(kept2.get("text"), "STALE-SAFE")

    def test_browser_hot_property_uses_transaction_cow(self) -> None:
        self.service.bind_ui(lambda _message: None)
        self.service._select_ids(["a"])
        old_root = self.service._document.spec
        with mock.patch.object(self.service, "render_preview"):
            result = self.service.apply_widget_patch({"text": "COW"}, interaction_id="hot")
        self.assertTrue(result.get("ok"))
        self.assertEqual(self.service._document.spec["pages"][0]["widgets"][1]["text"], "COW")
        self.assertIs(self.service._document.spec["pages"][0]["widgets"][0], old_root["pages"][0]["widgets"][0])
        self.assertEqual((self.service._last_transaction or {}).get("revision"), self.service._document.revision)

    def test_canvas_resize_keeps_local_coordinates_and_one_undo_step(self) -> None:
        self.service.bind_ui(lambda _message: None)
        self.addCleanup(self.service.shutdown_lifecycle)
        baseline = self.service._document.spec
        revision = self.service._document.revision
        self.service._on_canvas_intent({"type": "resize", "id": "a", "x": 22, "y": 25, "width": 54, "height": 32})
        widgets = self.service._document.spec["pages"][0]["widgets"]
        self.assertEqual({key: widgets[1][key] for key in ("x", "y", "width", "height")},
                         {"x": 12, "y": 15, "width": 54, "height": 32})
        self.assertEqual(self.service._document.revision, revision + 1)
        self.service.handle_command({"name": "undo"})
        self.assertEqual(self.service._document.spec, baseline)

    def test_invalid_multi_edit_is_rejected_before_any_widget_or_history_changes(self) -> None:
        self.service.bind_ui(lambda message: None)
        self.service._select_ids(["a", "b"])
        before = self.service._document.spec
        revision = self.service._document.revision
        result = self.service.handle_command({"name": "apply_properties", "payload": {"patch": {"width": -1}}})
        self.assertFalse(result["result"]["ok"])
        self.assertIs(self.service._document.spec, before)
        self.assertEqual(self.service._document.revision, revision)
        self.assertTrue(self.service._undo_edit().get("skipped"))

    def test_concurrent_http_commands_are_serialized(self) -> None:
        self.service.bind_ui(lambda _message: None)
        self.service._select_ids(["a"])
        base_revision = self.service._document.revision
        results: list[dict] = []
        threads = []

        def edit(index: int) -> None:
            results.append(self.service.handle_command({
                "name": "apply_properties",
                "payload": {
                    "patch": {"text": f"parallel-{index}"},
                    "target_page": "main",
                    "target_ids": ["a"],
                    "target_widget_id": "a",
                    "interaction_id": f"parallel-{index}",
                },
            }))

        for index in range(8):
            thread = threading.Thread(target=edit, args=(index,), daemon=True)
            threads.append(thread)
            thread.start()
        for thread in threads:
            thread.join(timeout=2.0)
        self.assertTrue(all(result.get("ok") for result in results))
        self.assertEqual(len(results), 8)
        self.assertEqual(self.service._document.revision, base_revision + 8)

    def test_property_target_rejects_late_page_or_selection_response(self) -> None:
        self.service._select_ids(["a"])
        before_revision = self.service._document.revision
        before_text = next(item for item in self.service._document.spec["pages"][0]["widgets"] if item["id"] == "a")["text"]
        result = self.service.apply_widget_patch(
            {"text": "late"},
            interaction_id="property-1",
            expected_page="other-page",
            expected_widget_id="a",
            property_sequence=7,
        )
        self.assertFalse(result.get("ok"))
        self.assertTrue(result.get("property_stale"))
        self.assertEqual(result.get("property_sequence"), 7)
        self.assertEqual(self.service._document.revision, before_revision)
        self.assertEqual(next(item for item in self.service._document.spec["pages"][0]["widgets"] if item["id"] == "a")["text"], before_text)

    def test_property_target_checks_entire_selection_and_empty_scope(self) -> None:
        self.service._select_ids(["a", "b"])
        revision = self.service._document.revision
        result = self.service.apply_widget_patch({"text": "wrong"}, expected_ids=["a"], expected_widget_id="a")
        self.assertFalse(result["ok"])
        self.service._edit_scope = {"kind": "component", "name": "card"}
        result = self.service.apply_widget_patch({"text": "wrong"}, expected_scope="")
        self.assertFalse(result["ok"])
        self.assertEqual(revision, self.service._document.revision)

    def test_code_request_uses_export_files_and_no_ui_projection(self) -> None:
        def fake_generate(spec, root, **options):
            path = root / "page.c"
            path.write_text("/* exported */", encoding="utf-8")
            return [path]
        with mock.patch("application.editor_service.generate", side_effect=fake_generate) as generate_mock, mock.patch.object(self.service, "ui_state", side_effect=AssertionError("unexpected projection")):
            first = self.service.handle_command({"name": "request_code", "payload": {"request_id": "code-1"}})
            second = self.service.handle_command({"name": "request_code", "payload": {"request_id": "code-2"}})
        self.assertEqual(first["result"]["files"], {"page.c": "/* exported */"})
        self.assertNotIn("state", first)
        self.assertEqual(second["result"]["request_id"], "code-2")
        self.assertEqual(generate_mock.call_count, 1)

    def test_failed_generated_package_preserves_existing_export(self) -> None:
        out = Path(self._tmp.name) / "export"
        out.mkdir()
        existing = out / "page.c"
        existing.write_text("old valid package", encoding="utf-8")
        def bad_generate(spec, root, **options):
            path = root / "page.c"
            path.write_text("invalid", encoding="utf-8")
            return [path]
        with mock.patch("application.project_io.generate", side_effect=bad_generate), mock.patch("application.project_io.verify_source", return_value=1):
            result = self.service.generate_files(str(out))
        self.assertFalse(result["ok"])
        self.assertTrue(result["open_issues"])
        self.assertEqual(existing.read_text(encoding="utf-8"), "old valid package")

    def test_flush_applies_explicit_user_dsl_edit(self) -> None:
        self.service._select_ids(["a"])
        edited = json.loads(self.service.ui_state(include_scene=True, lean=False)["dsl"])
        edited["pages"][0]["widgets"][1]["text"] = "FROM-DSL"
        text = json.dumps(edited, ensure_ascii=False, indent=2) + "\n"
        flush = self.service._flush_pending_edits({
            "dsl_text": text,
            "dsl_user_edited": True,
            "dsl_base_revision": int(self.service._document.revision),
        })
        self.assertTrue(flush.get("ok"))
        widget = next(w for w in self.service._document.spec["pages"][0]["widgets"] if w["id"] == "a")
        self.assertEqual(widget.get("text"), "FROM-DSL")

    def test_flush_rejects_invalid_dsl_without_replacing_document(self) -> None:
        before = json.loads(json.dumps(self.service._document.spec))
        bad = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "x", "type": "not_real", "x": 0, "y": 0, "width": 10, "height": 10},
            ]}],
        }
        flush = self.service._flush_pending_edits({
            "dsl_text": json.dumps(bad, ensure_ascii=False, indent=2) + "\n",
            "dsl_user_edited": True,
            "dsl_base_revision": int(self.service._document.revision),
        })
        self.assertFalse(flush.get("ok"))
        self.assertTrue(flush.get("dsl_error"))
        self.assertEqual(self.service._document.spec.get("pages"), before.get("pages"))
        self.assertIsNotNone(self.service._dsl_draft)

    def test_flush_rejects_non_object_root(self) -> None:
        flush = self.service._flush_pending_edits({
            "dsl_text": "[1,2,3]\n",
            "dsl_user_edited": True,
            "dsl_base_revision": int(self.service._document.revision),
        })
        self.assertFalse(flush.get("ok"))
        self.assertTrue(flush.get("dsl_error"))


class WidgetTreeSourceTests(unittest.TestCase):
    def test_editor_defines_searchable_tree(self) -> None:
        source = (Path(__file__).resolve().parents[2] / "canvas_web" / "editor.js").read_text(encoding="utf-8")
        html = (Path(__file__).resolve().parents[2] / "canvas_web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("renderWidgetTree", source)
        self.assertIn("widget-search", html)
        inspector = (Path(__file__).resolve().parents[2] / "canvas_web" / "inspector_panel.js").read_text(encoding="utf-8")
        self.assertIn('commandAsync("apply_layout"', inspector)
        self.assertIn("layout_type", html)
        self.assertIn("dsl_user_edited", source)
        self.assertIn("dslUserEdited", source)
        self.assertIn("flushPendingEdits", source)
        self.assertIn("commandAsync(\"apply_properties\"", source)
        self.assertIn("propertyInflight", source)
        self.assertIn("hasUnsavedLocalEdits", source)
        self.assertIn("!dslUserEdited", source)


if __name__ == "__main__":
    unittest.main()
