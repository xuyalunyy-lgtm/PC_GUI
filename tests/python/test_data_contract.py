"""Regression tests for the portable data contract and device data port."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from codegen.v3.generate_v3 import generate_v3
from codegen.v4.generate_v4 import generate_v4
from domain.data_binding_graph import apply_transform, iter_binding_routes
from domain.data_contract import collect_data_contract_issues, contract_projection, migrate_project_to_v2
from application.editor_service import EditorService
from application.project_diagnostics import diagnose_project
from application.runtime_data import RuntimeDataSession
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
    def test_component_ports_expand_to_independent_instance_routes(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{
            "name": "level_card",
            "data_ports": [{"id": "level", "kind": "state", "type": "number", "direction": "inout", "default": 0}],
            "widgets": [{"id": "value", "type": "slider", "binding": {"value": {"port": "level", "mode": "two_way"}}}],
        }]
        spec["pages"][0]["widgets"] = [
            {"id": "left", "type": "component", "component": "level_card", "data_bindings": {"level": {"point": "device.left", "mode": "two_way"}}},
            {"id": "right", "type": "component", "component": "level_card", "data_bindings": {"level": {"point": "device.right", "mode": "two_way"}}},
        ]
        routes = [route for route in iter_binding_routes(spec) if route.source == "component_instance"]
        self.assertEqual({route.point for route in routes}, {"device.left", "device.right"})
        self.assertEqual({route.instance_path for route in routes}, {"main/left", "main/right"})

    def test_component_instance_wire_checks_port_direction_and_point_access(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{
            "name": "read_card",
            "data_ports": [{"id": "level", "type": "number", "direction": "in"}],
            "widgets": [{"id": "value", "type": "slider", "binding": {"value": {"port": "level", "mode": "read"}}}],
        }]
        spec["pages"][0]["widgets"] = [{"id": "card", "type": "component", "component": "read_card", "data_bindings": {"level": {"point": "device.level", "mode": "two_way"}}}]
        codes = {issue.code for issue in collect_data_contract_issues(spec)}
        self.assertIn("data.component.instance_write_direction", codes)

    def test_component_instance_inherits_safe_definition_transform(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{
            "name": "temperature_card",
            "data_ports": [{"id": "temperature", "type": "string", "direction": "in"}],
            "widgets": [{"id": "label", "type": "label", "binding": {
                "text": {"port": "temperature", "mode": "read",
                          "transform": {"read": [{"op": "format", "template": "{value} °C", "decimals": 1}]}}
            }}],
        }]
        spec["data_contract"]["points"].append({"id": "sensor.raw", "type": "number", "access": "read"})
        spec["pages"][0]["widgets"] = [{"id": "card", "type": "component", "component": "temperature_card",
                                          "data_bindings": {"temperature": {"point": "sensor.raw", "mode": "read"}}}]
        self.assertNotIn("data.component.instance_type", {item.code for item in collect_data_contract_issues(spec)})

    def test_component_instance_writers_participate_in_conflict_check(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{"name": "card", "data_ports": [{"id": "level", "type": "number", "direction": "inout"}],
                               "widgets": [{"id": "value", "type": "slider", "binding": {"value": {"port": "level", "mode": "two_way"}}}]}]
        spec["pages"][0]["widgets"] = [
            {"id": "left", "type": "component", "component": "card", "data_bindings": {"level": {"point": "device.level", "mode": "two_way"}}},
            {"id": "right", "type": "component", "component": "card", "data_bindings": {"level": {"point": "device.level", "mode": "two_way"}}},
        ]
        self.assertIn("data.binding.write_conflict", {item.code for item in collect_data_contract_issues(spec)})

    def test_runtime_preview_applies_component_instance_values_independently(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{
            "name": "level_card",
            "data_ports": [{"id": "level", "kind": "state", "type": "number", "direction": "in"}],
            "widgets": [{"id": "value", "type": "slider", "value": 0, "binding": {"value": {"port": "level", "mode": "read"}}}],
        }]
        spec["pages"][0]["widgets"] = [
            {"id": "left", "type": "component", "component": "level_card", "data_bindings": {"level": {"point": "device.left", "mode": "read"}}},
            {"id": "right", "type": "component", "component": "level_card", "data_bindings": {"level": {"point": "device.right", "mode": "read"}}},
        ]
        service = EditorService()
        service._write_spec_to_editor(spec, mark_dirty=False)
        service.current_page = "main"
        service._set_run_mode(True)
        service.handle_command({"name": "inject_data", "payload": {"point": "device.left", "value": 11, "sequence": 1}})
        service.handle_command({"name": "inject_data", "payload": {"point": "device.right", "value": 22, "sequence": 1}})
        scene = service.build_preview_scene(include_program=False)
        values = {node["id"]: node.get("value") for node in scene["nodes"] if node.get("id") in {"left/value", "right/value"}}
        self.assertEqual(values, {"left/value": 11, "right/value": 22})
        service.destroy()

    def test_component_instance_inspector_explains_port_source(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{
            "name": "level_card",
            "data_ports": [{"id": "level", "type": "number", "direction": "in"}],
            "widgets": [{"id": "value", "type": "slider", "value": 0,
                          "binding": {"value": {"port": "level", "mode": "read"}}}],
        }]
        spec["pages"][0]["widgets"] = [{
            "id": "card", "type": "component", "component": "level_card",
            "data_bindings": {"level": {"point": "device.level", "mode": "read"}},
        }]
        service = EditorService()
        service._write_spec_to_editor(spec, mark_dirty=False)
        service.current_page = "main"
        service.selected_widget = "card"
        service.selected_ids = ["card"]
        service._set_run_mode(True)
        service.handle_command({"name": "inject_data", "payload": {"point": "device.level", "value": 37, "sequence": 1}})
        rows = service._selected_value_sources(service._document.spec)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["property_path"], "value/value")
        self.assertEqual(rows[0]["point"], "device.level")
        self.assertEqual(rows[0]["final_value"], 37)
        service.destroy()

    def test_v1_migration_preserves_component_points_as_instance_wires(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 1
        spec["components"] = [{"name": "card", "widgets": [{
            "id": "value", "type": "slider", "value": 2,
            "binding": {"value": {"point": "device.level", "mode": "two_way"}},
        }]}]
        spec["pages"][0]["widgets"] = [{"id": "card_a", "type": "component", "component": "card"}]
        migrated = migrate_project_to_v2(spec)
        self.assertEqual(migrated["data_contract"]["version"], 2)
        component = migrated["components"][0]
        self.assertEqual(component["widgets"][0]["binding"]["value"]["port"], "value_value")
        self.assertEqual(migrated["pages"][0]["widgets"][0]["data_bindings"]["value_value"]["point"], "device.level")
        self.assertEqual(spec["data_contract"]["version"], 1)

    def test_safe_transform_pipeline_and_non_reversible_two_way(self) -> None:
        spec = _project()
        spec["pages"][0]["widgets"][0]["binding"]["text"] = {
            "point": "sensor.temperature", "mode": "read",
            "transform": {"read": [
                {"op": "scale", "factor": 0.1, "offset": 0},
                {"op": "clamp", "min": -40, "max": 125},
                {"op": "format", "template": "{value} °C", "decimals": 1},
            ]},
        }
        self.assertEqual(apply_transform(215, {"read": [{"op": "scale", "factor": 0.1, "offset": 0}, {"op": "format", "template": "{value} °C", "decimals": 1}]}, direction="read"), "21.5 °C")
        self.assertEqual(apply_transform(2.5, {"read": [{"op": "round", "step": 1}]}, direction="read"), 3)
        self.assertEqual(apply_transform(-2.5, {"read": [{"op": "round", "step": 1}]}, direction="read"), -3)
        self.assertEqual(apply_transform(True, {"read": [{"op": "format", "template": "{value}"}]}, direction="read"), "true")
        spec["pages"][0]["widgets"][2]["binding"]["value"]["transform"] = {"read": [{"op": "scale", "factor": 2}]}
        self.assertIn("data.binding.non_reversible", {item.code for item in collect_data_contract_issues(spec)})

    def test_commands_are_separate_from_state_points(self) -> None:
        spec = _project()
        spec["data_contract"]["commands"] = [{"id": "device.start", "payload_type": "boolean", "requires_confirmation": True}]
        spec["pages"][0]["widgets"][1]["events"] = {"clicked": {"action": "command", "command": "device.start", "payload": True}}
        projection = contract_projection(spec)
        self.assertEqual(projection["commands"][0]["id"], "device.start")
        self.assertNotIn("device.start", {point["id"] for point in projection["points"]})

    def test_v4_component_events_and_typed_command_payloads_are_generated(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["data_contract"]["commands"] = [
            {"id": "device.label", "payload_type": "string", "requires_confirmation": False},
        ]
        spec["components"] = [{
            "name": "card", "widgets": [{
                "id": "fire", "type": "button", "text": "Fire",
                "events": {"clicked": {"action": "command", "command": "device.label", "payload": "#FF0000"}},
            }],
        }]
        spec["pages"][0]["widgets"] = [{"id": "card_a", "type": "component", "component": "card"}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v4(spec, root)
            component = (root / "components" / "ui_component_card.c").read_text(encoding="utf-8")
            page = (root / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
        self.assertIn("ui_data_bindings_command", component)
        self.assertIn("UI_DATA_VALUE_STRING", component)
        self.assertNotIn("UI_DATA_VALUE_COLOR", component)
        self.assertIn("page->router", page)

    def test_v4_port_exposes_point_samples_asset_resolution_and_owned_commands(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["data_contract"]["commands"] = [{
            "id": "device.start", "payload_type": "string", "requires_confirmation": True,
        }]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v4(spec, root)
            port = (root / "data" / "ui_data_port.h").read_text(encoding="utf-8")
            header = (root / "data" / "ui_data_bindings.h").read_text(encoding="utf-8")
            source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
        self.assertIn("subscribe_sample_point", port)
        self.assertIn("resolve_asset", port)
        self.assertIn("pending_commands", header)
        self.assertIn("pending->payload_text", source)
        self.assertIn("command_requires_confirmation", source)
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

    def test_page_binding_cannot_use_component_port_target(self) -> None:
        spec = {
            "data_contract": {"version": 2, "points": []},
            "pages": [{"name": "main", "widgets": [{
                "id": "label", "type": "label",
                "binding": {"text": {"port": "title"}},
            }]}],
        }
        self.assertIn("data.binding.port_scope", {item.code for item in collect_data_contract_issues(spec)})

    def test_binding_cannot_specify_point_and_component_port(self) -> None:
        spec = {
            "data_contract": {"version": 2, "points": [{"id": "device.title", "type": "string"}]},
            "pages": [{"name": "main", "widgets": [{
                "id": "label", "type": "label",
                "binding": {"text": {"point": "device.title", "port": "title"}},
            }]}],
        }
        self.assertIn("data.binding.target", {item.code for item in collect_data_contract_issues(spec)})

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
            self.assertTrue((root / "user" / "ui_data_port_v2_compat.c").is_file())
            self.assertTrue((root / "test_support" / "ui_mock_data_port.c").is_file())
            self.assertIn("ui_data_port_t", source)
            self.assertIn("ui_data_write_main_enabled_checked", source)
            self.assertIn("ui_data_bindings_refresh_active", source)
            self.assertIn("ui_data_bindings_write", source)
            self.assertIn("ui_data_bindings_is_known_command", source)
            self.assertIn("UI_DATA_OWNERSHIP_EXTERNAL", source)
            self.assertIn("pending_local", source)
            self.assertIn("previous_pending", source)
            self.assertIn("had_previous", source)
            self.assertIn("ui_data_bindings_reset_local", source)
            self.assertIn("UI_DATA_PORT_VERSION 2u", port_header)
            self.assertIn("ui_data_write_request_t", port_header)
            self.assertIn("write_async", port_header)
            self.assertIn("ui_data_port_v2_adapter_init", (root / "user" / "ui_data_port_v2_compat.h").read_text(encoding="utf-8"))
            self.assertIn("UI_DATA_STRING_CAPACITY 256u", bindings_header)
            self.assertIn("value_text", bindings_header)
            self.assertIn("ui_data_value_copy", source)
            self.assertIn("ui_data_bindings_on_write_ack", source)
            self.assertIn("ui_mock_data_port_confirm_pending", mock_header)
            self.assertIn("ui_mock_data_port_confirm_command", mock_header)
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

    def test_refresh_and_poll_generation_is_scoped_to_current_page(self) -> None:
        spec = _project()
        spec["pages"].append({"name": "settings", "widgets": [{
            "id": "settings_level", "type": "slider", "value": 0,
            "binding": {"value": {"point": "device.level", "mode": "read"}},
        }]})
        spec["data_contract"]["points"][0]["update"] = "on_page_show"
        spec["data_contract"]["points"][2]["update"] = "poll"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v3(spec, root)
            source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            refresh = source[source.index("void ui_data_bindings_refresh_active"):source.index("void ui_data_bindings_poll_active")]
            poll = source[source.index("void ui_data_bindings_poll_active"):source.index("void ui_data_bindings_set_port")]
            self.assertIn("case UI_PAGE_ID_MAIN", refresh)
            self.assertIn("case UI_PAGE_ID_SETTINGS", refresh)
            self.assertIn('"sensor.temperature"', refresh)
            self.assertNotIn('"sensor.temperature"', poll)
            self.assertIn("case UI_PAGE_ID_MAIN", poll)

    def test_default_generation_upgrades_data_projects_to_portable_v3(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate(_project(), root)
            manifest = json.loads((root / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["generator_api_version"], 3)
            self.assertTrue((root / "data" / "ui_data_port.h").is_file())

    def test_v4_manifest_uses_canonical_point_ownership_and_transform_runtime(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["data_contract"]["points"][2]["ownership"] = "ui"
        spec["pages"][0]["widgets"][2]["binding"]["value"]["transform"] = {
            "read": [{"op": "scale", "factor": 2, "offset": 1}],
            "write": [{"op": "scale", "factor": 0.5, "offset": -0.5}],
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v4(spec, root)
            manifest = json.loads((root / "ui_manifest.json").read_text(encoding="utf-8"))
            route = next(item for item in manifest["data_contract"]["routes"] if item["point"] == "device.level")
            self.assertEqual(route["priority"], "session")
            source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            self.assertIn("ui_data_transform_read_", source)
            self.assertIn("ui_data_transform_write_", source)
            self.assertIn("ui_router_data_bindings", (root / "router" / "ui_router.h").read_text(encoding="utf-8"))
            self.assertNotIn("router->slots", source)

    def test_generated_runtime_queue_limits_are_configurable_and_bounded(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["data_contract"]["runtime"] = {
            "string_capacity": 512,
            "event_queue_capacity": 8,
            "command_queue_capacity": 4,
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v4(spec, root)
            header = (root / "data" / "ui_data_bindings.h").read_text(encoding="utf-8")
            manifest = json.loads((root / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertIn("#define UI_DATA_STRING_CAPACITY 512u", header)
            self.assertIn("#define UI_DATA_EVENT_QUEUE_CAPACITY 8u", header)
            # Without declared commands nothing can be sent: one slot, not the configured four.
            self.assertIn("#define UI_DATA_COMMAND_QUEUE_CAPACITY 1u", header)
            self.assertEqual(manifest["data_contract"]["runtime"]["string_capacity"], 512)
        spec["data_contract"]["commands"] = [{"id": "device.start", "payload_type": "boolean"}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v4(spec, root)
            header = (root / "data" / "ui_data_bindings.h").read_text(encoding="utf-8")
            self.assertIn("#define UI_DATA_COMMAND_QUEUE_CAPACITY 4u", header)
            self.assertIn("#define UI_DATA_COMMAND_NAME_CAPACITY 13u", header)  # "device.start" + NUL
            self.assertIn("#define UI_DATA_COMMAND_PAYLOAD_CAPACITY 1u", header)  # boolean payload
            # Text capacities follow the configured (and board-overridable) string capacity of 512.
            self.assertIn("#define UI_DATA_STRING_CAPACITY 512u", header)
            self.assertIn("#define UI_DATA_COMMAND_RESULT_CAPACITY UI_DATA_STRING_CAPACITY", header)

    def test_invalid_runtime_capacity_is_reported_before_generation(self) -> None:
        spec = _project()
        spec["data_contract"]["runtime"] = {"event_queue_capacity": 1}
        self.assertIn("data.runtime.capacity", {item.code for item in collect_data_contract_issues(spec)})

    def test_v4_normalizes_legacy_component_point_bindings_before_emission(self) -> None:
        spec = _project()
        spec["data_contract"]["version"] = 2
        spec["components"] = [{"name": "card", "widgets": [{
            "id": "level", "type": "slider", "value": 0,
            "binding": {"value": {"point": "device.level", "mode": "two_way"}},
        }]}]
        spec["pages"][0]["widgets"] = [{"id": "card_a", "type": "component", "component": "card"}]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v4(spec, root)
            component = (root / "components" / "ui_component_card.c").read_text(encoding="utf-8")
            data_source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            self.assertNotIn("device.level", component)
            self.assertIn("ui_data_write_route_main_card_a_level_value", data_source)
            self.assertIn("UI_COMPONENT_CARD_VALUE_LEVEL", data_source)

    def test_runtime_data_batch_collapses_public_revision(self) -> None:
        session = RuntimeDataSession()
        session.configure(_project(), preserve=False)
        before = session.revision
        result = session.receive_batch([
            {"point": "device.level", "value": 10, "sequence": 1},
            {"point": "device.enabled", "value": False, "sequence": 1},
        ])
        self.assertTrue(result["ok"])
        self.assertTrue(result["updated"])
        self.assertEqual(session.revision, before + 1)

    def test_write_only_point_ignores_unsolicited_device_samples(self) -> None:
        spec = _project()
        spec["data_contract"]["points"].append({
            "id": "device.trigger", "type": "boolean", "access": "write", "default": False,
        })
        session = RuntimeDataSession()
        session.configure(spec, preserve=False)
        before = session.revision
        result = session.receive("device.trigger", True, sequence=1)
        self.assertTrue(result["ok"])
        self.assertTrue(result["ignored"])
        self.assertEqual(session.revision, before)
        point = next(item for item in session.projection()["points"] if item["id"] == "device.trigger")
        self.assertFalse(point["display_value"])
        self.assertIsNone(point["data_value"])

    def test_named_preset_uses_one_device_batch_without_editing_or_replaying_input(self) -> None:
        from unittest.mock import Mock

        spec = _project()
        spec["data_contract"]["points"][1]["ownership"] = "ui"
        spec["data_contract"]["points"].append({"id": "trigger", "access": "write", "type": "boolean", "default": False})
        service = EditorService()
        self.addCleanup(service.destroy)
        service._load_text(json.dumps(spec))
        service._set_run_mode(True)

        def preset(operation, **extra):
            args = {"revision": service._document.revision, "asset_context_token": service._resources.token,
                    "run_epoch": service._run_epoch, "name": "正常运行", "operation": operation, **extra}
            return service.handle_command({"name": "data_preset", "payload": args}, for_host=True)["result"]

        self.assertTrue(preset("capture")["ok"])
        captured = service._document.spec["data_presets"]["正常运行"]
        self.assertEqual(captured, {"sensor.temperature": "21 C", "device.enabled": True, "device.level": 40})
        self.assertFalse(preset("capture")["ok"])
        self.assertTrue(preset("capture", replace=True)["ok"])
        session = service._runtime_data
        session.receive("device.level", 1, sequence=50)
        before = service._document.spec
        context = {"run_epoch": service._run_epoch, "page": "main", "document_revision": service._document.revision,
                   "resource_scope": service._resources.token}
        service._apply_wasm_events({**context, "sequence": 3, "events": [{"id": "enabled", "event": "value_changed", "value": False}]})
        prior = session.revision
        history = list(service._history)
        self.assertFalse(preset("apply", run_epoch=context["run_epoch"] - 1)["ok"])
        self.assertEqual(session.revision, prior)
        host = Mock()
        service.attach_host(host)
        service.handle_host_message({"type": "command", "name": "data_preset", "payload": {
            "name": "正常运行", "operation": "apply", "request_id": "one-batch", "run_epoch": context["run_epoch"],
            "revision": service._document.revision, "asset_context_token": service._resources.token}})
        receipts = [call.args[0]["result"] for call in host.post_json.call_args_list if call.args[0]["type"] == "command_result"]
        self.assertEqual([r["request_id"] for r in receipts], ["one-batch"])
        self.assertTrue(receipts[0]["ok"], receipts)
        self.assertEqual(session.revision, prior + 1)
        self.assertEqual(next(r["sequence"] for r in receipts[0]["results"] if r["point"] == "device.level"), 51)
        service._apply_wasm_events({**context, "sequence": 3, "events": [{"id": "enabled", "event": "value_changed", "value": True}]})
        points = {p["id"]: p for p in session.projection()["points"]}
        self.assertFalse(points["device.enabled"]["display_value"])
        self.assertTrue(points["device.enabled"]["data_value"])
        self.assertEqual(points["device.level"]["display_value"], 40)
        self.assertEqual(service._run_input_sequence, 3)
        self.assertIs(service._document.spec, before)
        self.assertEqual(service._history, history)
        with tempfile.TemporaryDirectory() as folder:
            generate(before, Path(folder))
            vectors = json.loads((Path(folder) / "test_support/ui_data_test_vectors.json").read_bytes())
            self.assertEqual(vectors["data_presets"], {"正常运行": captured})
        self.assertTrue(preset("remove")["ok"])
        self.assertNotIn("data_presets", service._document.spec)

    def test_active_page_subscription_does_not_mark_session_points_active(self) -> None:
        spec = _project()
        spec["data_contract"]["points"][0]["subscription"] = "active_page"
        spec["data_contract"]["points"][1]["subscription"] = "session"
        session = RuntimeDataSession()
        session.configure(spec, preserve=False)
        session.set_active_page(spec, "main")
        rows = {row["id"]: row for row in session.projection()["points"]}
        self.assertTrue(rows["sensor.temperature"]["subscribed"])
        self.assertTrue(rows["device.enabled"]["subscribed"])
        # Session points are always subscribed; the distinction is that an
        # active-page point disappears after leaving its page.
        session.set_active_page(spec, "other")
        rows = {row["id"]: row for row in session.projection()["points"]}
        self.assertFalse(rows["sensor.temperature"]["subscribed"])

    def test_active_page_only_contract_still_emits_point_subscription(self) -> None:
        spec = _project()
        for point in spec["data_contract"]["points"]:
            point["subscription"] = "active_page"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            generate_v3(spec, root)
            source = (root / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            self.assertIn("subscribe_point", source)
            self.assertIn('"sensor.temperature"', source)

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
        self.assertEqual(service.read_spec()["data_contract"]["version"], 2)
        service._upsert_data_point({
            "old_id": "device.enabled",
            "point": {"id": "device.power", "type": "boolean", "access": "read_write"},
        })
        bound = service._document.spec["pages"][0]["widgets"][0]["binding"]["checked"]
        self.assertEqual(bound["point"], "device.power")
        with self.assertRaisesRegex(ValueError, "仍被使用"):
            service._delete_data_point({"id": "device.power"})

    def test_direct_inspector_binding_edit_migrates_v1_once(self) -> None:
        service = EditorService()
        spec = _project()
        service._write_spec_to_editor(spec, mark_dirty=False)
        service.current_page = "main"
        service.selected_ids = ["enabled"]
        service.selected_widget = "enabled"
        result = service.apply_widget_patch({
            "binding": {"checked": {"point": "device.enabled", "mode": "two_way"}},
        })
        self.assertTrue(result["ok"])
        self.assertEqual(service.read_spec()["data_contract"]["version"], 2)
        service.destroy()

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
