"""Regression tests for the portable data contract and device data port."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from codegen.v3.generate_v3 import generate_v3
from data_contract import collect_data_contract_issues, contract_projection
from editor_service import EditorService
from project_diagnostics import diagnose_project
from ui_productivity import generate, validate_project


def _project() -> dict:
    return {
        "project": "data_demo",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": 160, "height": 80},
        "initial_page": "main",
        "data_contract": {
            "version": 1,
            "points": [
                {"id": "sensor.temperature", "type": "string", "access": "read", "default": "21 C", "unit": "C"},
                {"id": "device.enabled", "type": "boolean", "access": "read_write", "default": True},
                {"id": "device.level", "type": "number", "access": "read_write", "default": 40},
            ],
        },
        "pages": [{"name": "main", "widgets": [
            {"id": "temperature", "type": "label", "x": 0, "y": 0, "width": 90, "height": 20,
             "binding": {"text": {"point": "sensor.temperature", "mode": "read"}}},
            {"id": "enabled", "type": "switch", "x": 0, "y": 25, "width": 42, "height": 20,
             "binding": {"checked": {"point": "device.enabled", "mode": "two_way"}}},
            {"id": "level", "type": "slider", "x": 50, "y": 25, "width": 90, "height": 20,
             "binding": {"value": {"point": "device.level", "mode": "two_way"}}},
        ]}],
    }


class DataContractTests(unittest.TestCase):
    def test_legacy_string_binding_stays_source_compatible(self) -> None:
        spec = _project()
        spec.pop("data_contract")
        spec["pages"][0]["widgets"][0]["binding"] = {"text": "legacy.temperature"}
        spec["pages"][0]["widgets"][1]["binding"] = {"checked": "legacy.enabled"}
        spec["pages"][0]["widgets"][2]["binding"] = {"value": "legacy.level"}
        validate_project(spec)
        projection = contract_projection(spec)
        legacy = next(point for point in projection["points"] if point["id"] == "legacy.temperature")
        self.assertFalse(legacy["declared"])

    def test_legacy_bindings_can_migrate_incrementally_after_contract_added(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"][0]["binding"] = {"text": "legacy.temperature"}
        self.assertNotIn("data.binding.unknown_point", {item.code for item in collect_data_contract_issues(spec)})
        spec["pages"][0]["widgets"][0]["binding"] = {"text": {"point": "legacy.temperature", "mode": "read"}}
        self.assertIn("data.binding.unknown_point", {item.code for item in collect_data_contract_issues(spec)})

    def test_contract_reports_type_and_write_direction_errors(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"][0]["binding"] = {"text": {"point": "device.level", "mode": "two_way"}}
        issues = collect_data_contract_issues(spec)
        codes = {issue.code for issue in issues}
        self.assertIn("data.binding.type", codes)
        self.assertIn("data.binding.write_unsupported", codes)
        diagnostics = diagnose_project(spec, revision=12)
        rows = [issue for issue in diagnostics if issue.code == "data.binding.type"]
        self.assertEqual(rows[0].page_id, "main")
        self.assertEqual(rows[0].widget_id, "temperature")
        self.assertEqual(rows[0].revision, 12)

    def test_contract_rejects_non_finite_number_defaults(self) -> None:
        spec = _project()
        spec["data_contract"]["points"][2]["default"] = float("nan")
        self.assertIn("data.point.default_type", {item.code for item in collect_data_contract_issues(spec)})

    def test_multiple_writers_require_explicit_conflict_policy(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"].append({
            "id": "enabled_second", "type": "switch", "x": 100, "y": 0, "width": 42, "height": 20,
            "binding": {"checked": {"point": "device.enabled", "mode": "two_way"}},
        })
        self.assertIn("data.binding.write_conflict", {item.code for item in collect_data_contract_issues(spec)})
        spec["data_contract"]["points"][1]["ownership"] = "last_write_wins"
        self.assertNotIn("data.binding.write_conflict", {item.code for item in collect_data_contract_issues(spec)})

    def test_projection_exposes_binding_priority(self) -> None:
        spec = _project()
        spec["data_contract"]["points"][1]["ownership"] = "ui"
        projection = contract_projection(spec)
        enabled = next(item for item in projection["points"] if item["id"] == "device.enabled")
        binding = next(item for item in projection["bindings"] if item["point"] == "device.enabled")
        self.assertEqual(enabled["priority"], "session")
        self.assertEqual(binding["priority"], "session")
        spec["data_contract"]["points"][1]["ownership"] = "external"
        projection = contract_projection(spec)
        self.assertEqual(next(item for item in projection["bindings"] if item["point"] == "device.enabled")["priority"], "data")

    def test_v3_package_has_device_port_mock_and_replay_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v3(_project(), root)
            manifest = json.loads((root / "ui_manifest.json").read_text(encoding="utf-8"))
            budget = json.loads((root / "ui_budget_report.json").read_text(encoding="utf-8"))
            source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            port_header = (root / "data" / "ui_data_port.h").read_text(encoding="utf-8")
            bindings_header = (root / "data" / "ui_data_bindings.h").read_text(encoding="utf-8")
            mock_header = (root / "test_support" / "ui_mock_data_port.h").read_text(encoding="utf-8")
            cmake = (root / "CMakeLists.txt").read_text(encoding="utf-8")
            vectors = json.loads((root / "test_support" / "ui_data_test_vectors.json").read_text(encoding="utf-8"))
            self.assertTrue((root / "user" / "ui_device_data_port.c").is_file())
            self.assertTrue((root / "test_support" / "ui_mock_data_port.c").is_file())
            self.assertIn("ui_data_port_t", source)
            self.assertIn("ui_data_write_main_enabled_checked", source)
            self.assertIn("ui_data_bindings_refresh_active", source)
            self.assertIn("ui_data_bindings_write", source)
            self.assertIn("UI_DATA_OWNERSHIP_EXTERNAL", source)
            self.assertIn("pending_local", source)
            self.assertIn("previous_pending", source)
            self.assertIn("had_previous", source)
            self.assertIn("ui_data_bindings_reset_local", source)
            self.assertIn("UI_DATA_PORT_VERSION 2u", port_header)
            self.assertIn("ui_data_write_request_t", port_header)
            self.assertIn("write_async", port_header)
            self.assertIn("UI_DATA_STRING_CAPACITY 256u", bindings_header)
            self.assertIn("value_text", bindings_header)
            self.assertIn("ui_data_value_copy", source)
            self.assertIn("ui_data_bindings_on_write_ack", source)
            self.assertIn("ui_mock_data_port_confirm_pending", mock_header)
            self.assertIn("data/ui_data_bindings.c", cmake)
            self.assertNotIn("preview_wasm", cmake)
            self.assertNotIn("SDL", cmake)
            self.assertFalse(manifest["delivery"]["simulator_dependency"])
            self.assertEqual(manifest["delivery"]["runtime_dependencies"], ["lvgl"])
            manifest_points = {point["id"]: point for point in manifest["data_contract"]["points"]}
            self.assertEqual(manifest_points["device.enabled"]["priority"], "data")
            self.assertEqual(next(route for route in manifest["data_contract"]["routes"] if route["point"] == "device.enabled")["priority"], "data")
            self.assertTrue(manifest["wasm_preview"]["not_a_delivery_dependency"])
            self.assertEqual(len(manifest["generated_files"]), len(set(manifest["generated_files"])))
            self.assertEqual({point["id"] for point in vectors["points"]}, {"sensor.temperature", "device.enabled", "device.level"})
            self.assertEqual(vectors["version"], 2)
            self.assertEqual({item["id"] for item in vectors["state_vectors"]}, {"external_confirm", "ui_release", "last_write_wins", "write_rejected"})
            self.assertEqual(next(point for point in vectors["points"] if point["id"] == "device.enabled")["access"], "read_write")
            self.assertEqual(budget["counts"]["data_points"], 3)
            self.assertIn("data_bindings_context", budget["ram_estimate_bytes"])

    def test_refresh_policies_emit_distinct_port_entry_points(self) -> None:
        spec = _project()
        spec["data_contract"]["points"][1]["update"] = "on_page_show"
        spec["data_contract"]["points"][2]["update"] = "poll"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v3(spec, root)
            source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            mock = (root / "test_support" / "ui_mock_data_port.c").read_text(encoding="utf-8")
            refresh = source[source.index("void ui_data_bindings_refresh_active"):source.index("void ui_data_bindings_poll_active")]
            poll = source[source.index("void ui_data_bindings_poll_active"):source.index("void ui_data_bindings_set_port")]
            self.assertIn("UI_DATA_BINDING_CACHE_CAPACITY", (root / "data" / "ui_data_bindings.h").read_text(encoding="utf-8"))
            self.assertIn('"device.enabled"', refresh)
            self.assertNotIn('"device.level"', refresh)
            self.assertIn('"device.level"', poll)
            self.assertNotIn('"sensor.temperature"', poll)
            self.assertIn("mock->callback(mock->callback_context", mock)

    def test_default_generation_upgrades_data_projects_to_portable_v3(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate(_project(), root)
            manifest = json.loads((root / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["generator_api_version"], 3)
            self.assertTrue((root / "data" / "ui_data_port.h").is_file())

    def test_device_adapter_is_preserved_when_regenerating(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v3(_project(), root)
            adapter = root / "user" / "ui_device_data_port.c"
            adapter.write_text("/* device integration stays owned by the application */\n", encoding="utf-8")
            generate_v3(_project(), root, preserve_user=True)
            self.assertEqual(adapter.read_text(encoding="utf-8"), "/* device integration stays owned by the application */\n")

    def test_component_data_binding_routes_for_every_instance(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"] = [{"id": "card_a", "type": "component", "component": "card", "x": 0, "y": 0, "width": 60, "height": 40}]
        spec["components"] = [{"name": "card", "width": 60, "height": 40, "widgets": [
            {"id": "enabled", "type": "switch", "x": 0, "y": 0, "width": 40, "height": 20,
             "binding": {"checked": {"point": "device.enabled", "mode": "two_way"}}},
        ]}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v3(spec, root)
            component = (root / "components" / "ui_component_card.c").read_text(encoding="utf-8")
            routes = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            self.assertIn("ui_component_card_set_checked", component)
            self.assertIn("page->components.card_a", routes)
            self.assertIn("ui_data_write_component_card_enabled_checked", routes)

    def test_editor_data_center_renames_references_and_protects_used_points(self) -> None:
        service = EditorService()
        spec = service.read_spec()
        spec["pages"][0]["widgets"] = [
            {"id": "enabled", "type": "switch", "x": 0, "y": 0, "width": 42, "height": 20},
        ]
        service._write_spec_to_editor(spec)
        service.selected_ids = ["enabled"]
        service.selected_widget = "enabled"
        service._upsert_data_point({"point": {"id": "device.enabled", "type": "boolean", "access": "read_write"}})
        result = service.apply_widget_patch({"binding": {"checked": {"point": "device.enabled", "mode": "two_way"}}})
        self.assertTrue(result["ok"])
        service._upsert_data_point({
            "old_id": "device.enabled",
            "point": {"id": "device.power", "type": "boolean", "access": "read_write"},
        })
        bound = service._document.spec["pages"][0]["widgets"][0]["binding"]["checked"]
        self.assertEqual(bound["point"], "device.power")
        with self.assertRaisesRegex(ValueError, "仍被使用"):
            service._delete_data_point({"id": "device.power"})

    def test_editor_runtime_data_overlay_does_not_dirty_or_mutate_dsl(self) -> None:
        service = EditorService()
        spec = _project()
        spec["data_contract"]["points"][1]["ownership"] = "ui"
        service._write_spec_to_editor(spec, mark_dirty=False)
        service.current_page = "main"
        service._set_run_mode(True)
        before_spec = service.read_spec()
        before_dirty = service._dirty
        self.assertTrue(service.handle_command({"name": "inject_data", "payload": {
            "point": "device.enabled", "value": False, "sequence": 10,
        }})["ok"])
        service._run_canvas_event("enabled", "value_changed", 1)
        pending = next(point for point in service.ui_state()["runtime_data"]["points"] if point["id"] == "device.enabled")["pending"]
        self.assertIsNotNone(pending)
        service.handle_command({"name": "inject_data", "payload": {
            "point": "device.enabled", "value": False, "sequence": 12,
        }})
        service.handle_command({"name": "confirm_data_write", "payload": {
            "point": "device.enabled", "request_id": "rpc-confirm-1",
            "write_request_id": pending["write_request_id"],
            "session_id": service._runtime_data.session_id,
            "accepted": True, "value": True, "sequence": 11,
        }})
        after_confirm = next(point for point in service.ui_state()["runtime_data"]["points"] if point["id"] == "device.enabled")
        self.assertIsNone(after_confirm["pending"])
        scene = service.build_preview_scene(include_program=False)
        self.assertTrue(next(node for node in scene["nodes"] if node["id"] == "enabled")["checked"])
        self.assertEqual(service.read_spec(), before_spec)
        self.assertEqual(service._dirty, before_dirty)
        self.assertTrue(service.handle_command({"name": "release_data_override", "payload": {"point": "device.enabled"}})["ok"])
        scene = service.build_preview_scene(include_program=False)
        self.assertFalse(next(node for node in scene["nodes"] if node["id"] == "enabled")["checked"])


if __name__ == "__main__":
    unittest.main()
