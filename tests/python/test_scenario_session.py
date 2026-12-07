from __future__ import annotations

import copy
import json
import unittest

from application.scenario_session import ScenarioRuntime, ScenarioSession
from application.debug_scenario import project_fingerprints


class ScenarioSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = {"pages": [{"name": "main", "widgets": []}]}
        self.runtime = {"page": "main", "running": False, "value": 7}
        self.begun: list[str] = []
        self.applied: list[dict] = []
        self.request_maps: list[dict] = []
        self.refresh_count = 0
        self.session = ScenarioSession(ScenarioRuntime(
            project=lambda: self.project,
            current_page=lambda: self.runtime["page"],
            is_running=lambda: self.runtime["running"],
            enter_run_mode=lambda: self.runtime.update(running=True),
            checkpoint=lambda: {"value": self.runtime["value"]},
            begin_replay=self.begin,
            restore_runtime=self.restore,
            apply_action=self.apply,
            refresh=self.refresh,
        ))

    def begin(self, page: str) -> dict:
        self.begun.append(page)
        backup = copy.deepcopy(self.runtime)
        self.runtime.update(page=page, running=True, value=0)
        return backup

    def restore(self, backup: dict) -> None:
        self.runtime = backup

    def apply(self, action: dict, request_map: dict) -> None:
        self.applied.append(action)
        self.request_maps.append(request_map)
        self.runtime["value"] += 1
        # Real runtime actions may produce events that normally get recorded.
        self.session.record({"type": "wait"})

    def refresh(self) -> None:
        self.refresh_count += 1

    def scenario(self, actions: list[dict]) -> dict:
        return {
            "schema": "agent-gui-debug-scenario-v1",
            "initial_page": "main", "fingerprints": project_fingerprints(self.project),
            "actions": actions,
        }

    def test_replay_suppresses_recording_and_restores_runtime(self) -> None:
        self.session.start_recording()
        self.session.record({"type": "wait"})
        document = self.scenario([{"type": "wait"}, {"type": "wait"}])
        self.assertTrue(self.session.start_replay(document)["ok"])
        result = self.session.continue_replay()
        self.assertTrue(result["complete"])
        self.assertEqual(self.runtime["value"], 2)
        self.assertEqual(self.session.status()["action_count"], 1)
        self.assertIs(self.request_maps[0], self.request_maps[1])
        restored = self.session.stop_replay()
        self.assertFalse(restored["replaying"])
        self.assertEqual(self.runtime["value"], 7)
        self.assertEqual(len(restored["result"]["actions"]), 2)

    def test_difference_stops_before_following_actions(self) -> None:
        document = self.scenario([
            {"type": "wait", "checkpoint": {"value": 99}},
            {"type": "wait"},
        ])
        self.session.start_replay(document)
        result = self.session.continue_replay()
        self.assertFalse(result["ok"])
        self.assertTrue(result["stopped_on_difference"])
        self.assertEqual(result["replay_index"], 1)
        self.assertEqual(len(self.applied), 1)
        report = self.session.stop_replay()["result"]
        self.assertEqual(report["difference"]["index"], 0)
        self.assertEqual(self.runtime["value"], 7)

    def test_invalid_scenario_does_not_replace_active_replay(self) -> None:
        document = self.scenario([{"type": "wait"}])
        self.session.start_replay(document)
        invalid = copy.deepcopy(document)
        invalid["fingerprints"] = {}
        self.assertFalse(self.session.start_replay(invalid)["ok"])
        self.assertEqual(self.begun, ["main"])
        self.assertTrue(self.session.step()["complete"])
        self.session.stop_replay()
        self.assertEqual(self.runtime["value"], 7)

    def test_import_and_replay_own_their_documents(self) -> None:
        document = self.scenario([{"type": "wait"}])
        imported = self.session.import_text(json.dumps(document))
        imported["scenario"]["actions"].clear()
        self.assertEqual(len(json.loads(self.session.export()["text"])["actions"]), 1)
        self.session.start_replay(document)
        document["actions"].clear()
        self.assertEqual(self.session.status()["replay_total"], 1)
        self.assertTrue(self.session.step()["complete"])

    def test_new_replay_restores_previous_backup_and_uses_fresh_request_map(self) -> None:
        document = self.scenario([{"type": "wait"}])
        self.session.start_replay(document)
        self.session.step()
        self.request_maps[-1]["recorded"] = "live"
        self.session.start_replay(document)
        self.session.step()
        self.assertEqual(self.request_maps[-1], {})
        self.assertIsNot(self.request_maps[0], self.request_maps[1])
        self.session.stop_replay()
        self.assertEqual(self.runtime["value"], 7)


if __name__ == "__main__":
    unittest.main()
