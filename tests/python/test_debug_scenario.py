from __future__ import annotations

import unittest
from unittest.mock import patch
import json
import tempfile
from pathlib import Path

from application.debug_scenario import ScenarioRecorder, compare_results, project_fingerprints, validate_scenario


PROJECT = {"pages": [{"name": "main", "widgets": [{"id": "a", "type": "button"}]}], "data_contract": {"points": []}}


class DebugScenarioTests(unittest.TestCase):
    def test_records_semantic_actions_and_paused_time_is_excluded(self) -> None:
        with patch("application.debug_scenario.time.monotonic", side_effect=[10.0, 10.1, 10.2, 20.0, 20.1, 20.2]):
            recorder = ScenarioRecorder()
            recorder.start(PROJECT, initial_page="main")
            recorder.record({"type": "widget_event", "target": {"page": "main", "widget_id": "a"}})
            recorder.pause()
            recorder.resume()
            recorder.record({"type": "navigate", "page": "next"})
            result = recorder.stop()
        self.assertEqual(result["schema"], "agent-gui-debug-scenario-v1")
        self.assertEqual(len(result["actions"]), 2)
        self.assertLess(result["actions"][1]["at_ms"], 1000)

    def test_strict_fingerprint_mismatch_is_rejected(self) -> None:
        scenario = {"schema": "agent-gui-debug-scenario-v1", "fingerprints": project_fingerprints(PROJECT), "actions": []}
        self.assertTrue(validate_scenario(scenario, PROJECT)["ok"])
        changed = {"pages": [{"name": "main", "widgets": []}], "data_contract": {"points": []}}
        self.assertFalse(validate_scenario(scenario, changed)["ok"])

    def test_compare_stops_at_first_field_difference(self) -> None:
        result = compare_results(
            {"actions": [{"checkpoint": {"page": "main", "value": 1}}]},
            {"actions": [{"checkpoint": {"page": "main", "value": 2}}]},
        )
        self.assertEqual((result["index"], result["field"]), (0, "value"))

    def test_component_targets_and_command_actions_are_validated(self) -> None:
        project = {
            "pages": [{"name": "main", "widgets": [{"id": "card", "type": "component", "component": "meter"}]}],
            "components": [{"name": "meter", "widgets": [{"id": "value", "type": "slider"}]}],
            "data_contract": {"version": 2, "points": [], "commands": [{"id": "device.start", "payload_type": "none"}]},
        }
        scenario = {
            "schema": "agent-gui-debug-scenario-v1", "fingerprints": project_fingerprints(project),
            "actions": [
                {"type": "widget_event", "target": {"page": "main", "widget_id": "card/value"}},
                {"type": "command", "command": "device.start"},
            ],
        }
        self.assertTrue(validate_scenario(scenario, project)["ok"])

    def test_explicit_component_instance_path_is_validated(self) -> None:
        project = {
            "pages": [{"name": "main", "widgets": [{"id": "left", "type": "component", "component": "meter"}]}],
            "components": [{"name": "meter", "widgets": [{"id": "value", "type": "slider"}]}],
            "data_contract": {"version": 2, "points": []},
        }
        scenario = {
            "schema": "agent-gui-debug-scenario-v1", "fingerprints": project_fingerprints(project),
            "actions": [{"type": "widget_event", "target": {
                "page": "main", "instance_path": "left", "widget_id": "value",
            }}],
        }
        self.assertTrue(validate_scenario(scenario, project)["ok"])
        scenario["actions"][0]["target"]["widget_id"] = "missing"
        checked = validate_scenario(scenario, project)
        self.assertFalse(checked["ok"])
        self.assertEqual(checked["incompatibilities"][0]["id"], "left/missing")

    def test_editor_record_replay_restores_original_session(self) -> None:
        from application.editor_service import EditorService

        project = {
            "project": "scenario", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 120, "height": 80}, "initial_page": "main",
            "data_contract": {"version": 1, "points": [{"id": "device.value", "type": "number", "access": "read_write", "ownership": "external", "default": 0}]},
            "pages": [{"name": "main", "widgets": [{"id": "slider", "type": "slider", "value": 0, "binding": {"value": {"point": "device.value", "mode": "read", "transform": "identity"}}}]}],
        }
        service = EditorService()
        service._write_spec_to_editor(project, mark_dirty=False)
        service._scenario_record_start()
        service._inject_runtime_data({"point": "device.value", "value": 42, "sequence": 1})
        stopped = service._scenario_record_stop()
        scenario = stopped["scenario"]
        self.assertEqual(scenario["actions"][0]["type"], "data")
        service._runtime_data.receive("device.value", 99, sequence=2)
        started = service._scenario_replay_start({"scenario": scenario})
        self.assertTrue(started["ok"])
        replayed = service._scenario_replay_continue({})
        self.assertTrue(replayed["complete"], replayed)
        restored = service._scenario_replay_stop()
        self.assertEqual(restored["result"]["actions"][0]["checkpoint"]["data_points"]["device.value"]["value"], 42)
        self.assertEqual(service._runtime_data.value_for("device.value", "read")[1], 99)
        service.destroy()

    def test_command_confirmation_replay_maps_session_local_request_ids(self) -> None:
        from application.editor_service import EditorService

        project = {
            "project": "command_scenario", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 40}, "initial_page": "main",
            "data_contract": {"version": 2, "points": [], "commands": [{"id": "device.start", "payload_type": "none"}]},
            "pages": [{"name": "main", "widgets": []}],
        }
        service = EditorService()
        service._write_spec_to_editor(project, mark_dirty=False)
        invoked = service._invoke_runtime_command({"command": "device.start"})
        scenario = {
            "schema": "agent-gui-debug-scenario-v1", "fingerprints": project_fingerprints(project),
            "initial_page": "main", "actions": [
                {"type": "command", "command": "device.start", "command_request_id": invoked["command_request_id"]},
                {"type": "command_confirmation", "command": "device.start", "command_request_id": invoked["command_request_id"], "accepted": True},
            ],
        }
        self.assertTrue(service._scenario_replay_start({"scenario": scenario})["ok"])
        self.assertTrue(service._scenario_replay_continue({})["complete"])
        self.assertEqual(service._runtime_commands.projection()["pending"], [])
        service._scenario_replay_stop()
        service.destroy()

    def test_navigation_widget_event_records_the_source_page(self) -> None:
        from application.editor_service import EditorService

        project = {
            "project": "navigation_scenario", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 40}, "initial_page": "main",
            "pages": [
                {"name": "main", "widgets": [{
                    "id": "next", "type": "button",
                    "events": {"released": {"action": "navigate", "page": "details"}},
                }]},
                {"name": "details", "widgets": []},
            ],
        }
        service = EditorService()
        service._write_spec_to_editor(project, mark_dirty=False)
        service._select_page("main")
        service.run_mode = True
        service._scenario_record_start()
        service._on_canvas_intent_locked({"type": "event", "event": "released", "id": "next"})
        scenario = service._scenario_record_stop()["scenario"]
        self.assertEqual(service.current_page, "details")
        self.assertEqual(scenario["actions"][0]["target"]["page"], "main")
        service.destroy()

    def test_c_converter_emits_filesystem_free_semantic_actions(self) -> None:
        from codegen.v3.emitters.scenario import emit_scenario_runner, scenario_converter_script

        header, source = emit_scenario_runner()
        self.assertIn("ui_scenario_init", header)
        self.assertIn("ui_scenario_query_checkpoint", source)
        scenario = {
            "schema": "agent-gui-debug-scenario-v1", "actions": [{
                "type": "widget_event", "at_ms": 15,
                "target": {"page": "main", "instance_path": "card", "widget_id": "button"},
                "event": "clicked",
            }, {"type": "command", "at_ms": 20, "command": "device.start", "payload": True}],
        }
        namespace = {"__name__": "scenario_converter_test"}
        exec(scenario_converter_script(), namespace)  # noqa: S102 - validates the emitted standalone tool
        with tempfile.TemporaryDirectory() as folder:
            source_path = Path(folder) / "sample.agscenario.json"
            output_path = Path(folder) / "sample_actions.c"
            source_path.write_text(json.dumps(scenario), encoding="utf-8")
            namespace["convert"](source_path, output_path)
            generated = output_path.read_text(encoding="utf-8")
        self.assertIn("UI_SCENARIO_WIDGET_EVENT", generated)
        self.assertIn("UI_SCENARIO_COMMAND", generated)
        self.assertIn('"card"', generated)


if __name__ == "__main__":
    unittest.main()
