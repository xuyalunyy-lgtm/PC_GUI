from __future__ import annotations

import unittest
from unittest.mock import patch
import json
import tempfile
from pathlib import Path

from debug_scenario import ScenarioRecorder, compare_results, project_fingerprints, validate_scenario


PROJECT = {"pages": [{"name": "main", "widgets": [{"id": "a", "type": "button"}]}], "data_contract": {"points": []}}


class DebugScenarioTests(unittest.TestCase):
    def test_records_semantic_actions_and_paused_time_is_excluded(self) -> None:
        with patch("debug_scenario.time.monotonic", side_effect=[10.0, 10.1, 10.2, 20.0, 20.1, 20.2]):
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

    def test_editor_record_replay_restores_original_session(self) -> None:
        from editor_service import EditorService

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
            }],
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
        self.assertIn('"card"', generated)


if __name__ == "__main__":
    unittest.main()
