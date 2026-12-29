from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from application.data_binding_workflow import preflight_data_binding
from domain.generation import resolve_generation_target
from domain.project import validate_spec
from domain.simulator_data import without_simulator_data


def fixture() -> dict:
    return {
        "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "data_contract": {"version": 1, "points": [
            {"id": "device.value", "type": "number", "access": "read_write", "ownership": "external", "default": 5},
            {"id": "device.name", "type": "string", "access": "read", "ownership": "external", "default": "A"},
        ]},
        "pages": [{"name": "main", "widgets": [
            {"id": "slider_a", "type": "slider", "value": 1},
            {"id": "slider_b", "type": "slider", "value": 2},
            {"id": "label_a", "type": "label", "text": "x"},
        ]}],
    }


class SimulatorBindingTests(unittest.TestCase):
    def setUp(self):
        self.series = {"preset": "battery", "values": [96, 58, 12], "interval_ms": 1250}
        self.request = {
            "operation": "simulate", "target_page": "main", "target_ids": ["slider_a", "slider_b"],
            "property": "value", "simulator_data": self.series,
        }

    def test_no_device_migration_or_overwrite_on_explicit_simulation(self):
        project = fixture()
        project["pages"][0]["widgets"][0]["binding"] = {"value": "device.value"}
        original = copy.deepcopy(project)
        full = preflight_data_binding(project, revision=4, payload=self.request)
        self.assertTrue(full["can_apply"], full["errors"])
        self.assertTrue(full["warnings"])
        candidate = full.pop("candidate")
        self.assertEqual(full, preflight_data_binding(project, revision=4, payload=self.request, include_candidate=False))
        self.assertEqual(project, original)
        self.assertEqual(without_simulator_data(candidate), original)
        self.assertEqual(resolve_generation_target(candidate), resolve_generation_target(original))
        self.assertIs(without_simulator_data(project), project)
        self.series["values"][0] = 0
        self.assertEqual(candidate["pages"][0]["widgets"][0]["simulator_data"]["value"]["values"][0], 96)

    def test_batch_service_undo_redo_save_open_remove_on_v8(self):
        from application import editor_service
        project = fixture()
        del project["data_contract"]
        project.update(lvgl_version="8", lvgl_release="8.4.0", project="mock_test")
        with tempfile.TemporaryDirectory() as folder, patch.object(editor_service, "SETTINGS_PATH", Path(folder) / "prefs.json"):
            service = editor_service.EditorService()
            service._desktop_file_io = True
            try:
                service._write_spec_to_editor(project, mark_dirty=False)
                service.current_page = "main"
                service._select_ids(["slider_a", "slider_b"])
                self.assertFalse(service._preflight_data_binding({"operation": "bind"})["can_apply"])
                checked = service._preflight_data_binding(self.request)
                self.assertTrue(checked["can_apply"], checked)
                self.assertNotIn("candidate", checked)
                self.assertTrue(service._apply_data_binding_plan(checked["plan"])["ok"])
                self.assertTrue(service._apply_data_binding_plan(checked["plan"])["revision_conflict"])
                again = service._preflight_data_binding(self.request)
                self.assertTrue(service._apply_data_binding_plan(again["plan"])["skipped"])
                service._undo_edit()
                self.assertEqual(service.read_spec()["pages"], project["pages"])
                service._redo_edit()
                path = Path(folder) / "simulator.json"
                saved = service._command_save({"_picked_save_path": str(path)}, save_as=True)
                self.assertTrue(saved["ok"], saved)
                opened = service._command_open_file({"path": str(path), "discard": True})
                self.assertTrue(opened["ok"], opened)
                reopened = service.read_spec()
                self.assertNotIn("data_contract", reopened)
                for widget in reopened["pages"][0]["widgets"][:2]:
                    self.assertEqual(widget["simulator_data"], {"value": self.series})
                remove = service._preflight_data_binding({**self.request, "simulator_data": None})
                self.assertTrue(service._apply_data_binding_plan(remove["plan"])["ok"])
                self.assertEqual(service.read_spec()["pages"], project["pages"])
            finally:
                service.destroy()

    def test_exclusions_and_component_target_with_same_id(self):
        project = fixture()
        project["components"] = [{"name": "meter", "widgets": [
            {"id": "slider_a", "type": "arc"}, {"id": "slider_b", "type": "label"}]}]
        request = {**self.request, "target_scope": "component:meter"}
        self.assertFalse(preflight_data_binding(project, revision=1, payload=request)["can_apply"])
        result = preflight_data_binding(project, revision=1, payload={**request, "excluded_ids": ["slider_b"]})
        self.assertTrue(result["can_apply"])
        self.assertEqual(result["plan"]["target_ids"], ["slider_a"])
        candidate = result["candidate"]
        self.assertEqual(candidate["pages"], project["pages"])
        self.assertEqual(candidate["components"][0]["widgets"][0]["simulator_data"]["value"], self.series)

    def test_rejects_invalid_settings_on_preflight_and_load(self):
        for changes in ({"values": [True, 13]}, {"values": [42]}, {"values": [1] * 65},
                        {"values": [1, 32768]}, {"interval_ms": 199}, {"interval_ms": 3600001},
                        {"interval_ms": 240.5}, {"preset": "bad\npreset"}):
            with self.subTest(changes=changes):
                project = fixture()
                invalid = {**self.series, **changes}
                request = {**self.request, "simulator_data": invalid}
                self.assertFalse(preflight_data_binding(project, revision=1, payload=request)["can_apply"])
                project["pages"][0]["widgets"][0]["simulator_data"] = {"value": invalid}
                with self.assertRaisesRegex(ValueError, "simulator_data"):
                    validate_spec(project)

    def test_display_grids_and_flat_project_safety(self):
        project = fixture()
        request = {**self.request, "property": "display", "target_ids": ["readings"]}
        widgets = project["pages"][0]["widgets"]
        for kind, valid, invalid in (
            ("list", ["A|1\nB|2", "A|3"], ["a|b|c", "ok"]),
            ("table", ["A|1\nB", "A|3|4"], ["a\n" * 32 + "b", "ok"]),
            ("chart", [[-32768, 32766], [2, 5, 3]], [[1, 32767], [0, 2]]),
        ):
            widgets[:] = [{"type": kind, "id": "readings"}]
            request["simulator_data"] = {"preset": "custom", "values": invalid, "interval_ms": 500}
            self.assertFalse(preflight_data_binding(project, revision=1, payload=request)["can_apply"])
            request["simulator_data"]["values"] = valid
            result = preflight_data_binding(project, revision=1, payload=request)
            self.assertTrue(result["can_apply"], result)
            flat = result["candidate"]["pages"][0]
            self.assertEqual(without_simulator_data(flat)["widgets"], widgets)
            if kind == "list":
                widgets.append({"type": "label", "id": "row", "parent": "readings"})
                self.assertFalse(preflight_data_binding(project, revision=1, payload=request)["can_apply"])


class DataBindingWorkflowTests(unittest.TestCase):
    def test_component_instance_port_preflight_writes_data_bindings(self) -> None:
        project = fixture()
        project["data_contract"]["version"] = 2
        project["components"] = [{
            "name": "card",
            "data_ports": [{"id": "level", "type": "number", "direction": "inout"}],
            "widgets": [{"id": "value", "type": "slider", "binding": {"value": {"port": "level", "mode": "two_way"}}}],
        }]
        project["pages"][0]["widgets"] = [{"id": "card_a", "type": "component", "component": "card"}]
        result = preflight_data_binding(project, revision=3, payload={
            "operation": "bind", "target_page": "main", "target_ids": ["card_a"],
            "property": "level", "point": "device.value", "mode": "two_way",
        })
        self.assertTrue(result["can_apply"], result["errors"])
        self.assertEqual(result["candidate"]["pages"][0]["widgets"][0]["data_bindings"]["level"]["point"], "device.value")
        self.assertNotIn("data_bindings", project["pages"][0]["widgets"][0])

    def test_component_definition_can_expose_a_stable_public_port(self) -> None:
        project = {
            "project": "components",
            "data_contract": {"version": 2, "points": []},
            "components": [{"name": "card", "widgets": [{
                "id": "level", "type": "slider", "value": 4,
            }]}],
            "pages": [{"name": "main", "widgets": [{
                "id": "card_1", "type": "component", "component": "card",
            }]}],
        }
        result = preflight_data_binding(project, revision=3, payload={
            "operation": "expose_port", "target_scope": "component:card",
            "target_ids": ["level"], "property": "value", "port_id": "level",
            "mode": "two_way",
        })
        self.assertTrue(result["can_apply"], result)
        self.assertEqual(result["candidate"]["components"][0]["data_ports"][0]["id"], "level")
        self.assertEqual(result["candidate"]["components"][0]["widgets"][0]["binding"]["value"]["port"], "level")
        # Preflight is intentionally pure.
        self.assertNotIn("data_ports", project["components"][0])

    def test_exposing_legacy_component_string_keeps_existing_instance_wires(self) -> None:
        project = {
            "project": "legacy_components",
            "data_contract": {"version": 1, "points": [
                {"id": "device.level", "type": "number", "access": "read_write"},
            ]},
            "components": [{"name": "card", "widgets": [{
                "id": "level", "type": "slider", "value": 4,
                "binding": {"value": "device.level"},
            }]}],
            "pages": [{"name": "main", "widgets": [{
                "id": "left", "type": "component", "component": "card",
            }, {"id": "right", "type": "component", "component": "card"}]}],
        }
        result = preflight_data_binding(project, revision=4, payload={
            "operation": "expose_port", "target_scope": "component:card",
            "target_ids": ["level"], "property": "value", "port_id": "level",
        })
        self.assertTrue(result["can_apply"], result)
        wires = [
            widget.get("data_bindings", {}).get("level", {}).get("point")
            for widget in result["candidate"]["pages"][0]["widgets"]
        ]
        self.assertEqual(wires, ["device.level", "device.level"])

    def test_malformed_contract_is_reported_by_preflight(self) -> None:
        result = preflight_data_binding({
            "data_contract": [],
            "pages": [{"name": "main", "widgets": [{"id": "label", "type": "label"}]}],
        }, revision=1, payload={
            "operation": "bind", "target_page": "main", "target_ids": ["label"],
            "property": "text", "point": "device.title", "mode": "read",
        })
        self.assertFalse(result["can_apply"])
        self.assertTrue(any(item.get("code") == "binding.contract" for item in result["errors"]))
    def test_preflight_is_read_only_and_builds_object_binding(self) -> None:
        project = fixture()
        original = copy.deepcopy(project)
        result = preflight_data_binding(project, revision=7, payload={
            "operation": "bind", "target_page": "main", "target_ids": ["slider_a"],
            "property": "value", "point": "device.value", "mode": "two_way",
        })
        self.assertTrue(result["can_apply"], result["errors"])
        self.assertEqual(project, original)
        binding = result["candidate"]["pages"][0]["widgets"][0]["binding"]["value"]
        self.assertEqual(binding, {"point": "device.value", "mode": "two_way", "transform": "identity"})

    def test_summary_preflight_matches_the_independent_apply_candidate(self) -> None:
        project = fixture()
        original = copy.deepcopy(project)
        for operation in ("bind", "unbind", "set_ownership"):
            with self.subTest(operation=operation):
                payload = {"operation": operation, "target_page": "main", "target_ids": ["slider_a"],
                           "property": "value", "point": "device.value", "mode": "two_way", "ownership": "ui"}
                full = preflight_data_binding(project, revision=7, payload=payload)
                del full["candidate"]
                summary = preflight_data_binding(project, revision=7, payload=payload, include_candidate=False)
                self.assertEqual(summary, full)
                self.assertEqual(project, original)

    def test_batch_rejects_incompatible_target_atomically(self) -> None:
        result = preflight_data_binding(fixture(), revision=1, payload={
            "operation": "bind", "target_page": "main", "target_ids": ["slider_a", "label_a"],
            "property": "value", "point": "device.value", "mode": "read",
        })
        self.assertFalse(result["can_apply"])
        self.assertTrue(any(row["widget_id"] == "label_a" and row["status"] == "incompatible" for row in result["targets"]))

    def test_new_point_is_created_only_in_candidate(self) -> None:
        project = fixture()
        result = preflight_data_binding(project, revision=2, payload={
            "operation": "bind", "target_page": "main", "target_ids": ["label_a"],
            "property": "text", "point": "device.title", "mode": "read",
            "new_point": {"id": "device.title", "type": "string", "access": "read", "default": "标题"},
        })
        self.assertTrue(result["can_apply"], result["errors"])
        self.assertEqual(len(project["data_contract"]["points"]), 2)
        self.assertEqual(len(result["candidate"]["data_contract"]["points"]), 3)

    def test_service_rechecks_revision_and_commits_batch_as_one_undo(self) -> None:
        from application.editor_service import EditorService

        service = EditorService()
        service._write_spec_to_editor(fixture(), mark_dirty=False)
        service.current_page = "main"
        service.selected_ids = ["slider_a", "slider_b"]
        service.selected_widget = "slider_a"
        checked = service._preflight_data_binding({
            "base_revision": service._document.revision, "operation": "bind",
            "target_page": "main", "target_ids": ["slider_a", "slider_b"],
            "property": "value", "point": "device.value", "mode": "read",
        })
        self.assertTrue(checked["can_apply"], checked["errors"])
        history_before = len(service._history)
        before = service._document.spec
        applied = service._apply_data_binding_plan({"plan": checked["plan"]})
        self.assertTrue(applied["ok"])
        self.assertEqual(service._last_change_set["kinds"], ["binding"])
        self.assertEqual(service._last_change_set["widget_ids"], ["slider_a", "slider_b"])
        from application.project_diagnostics import diagnose_project_incremental
        with patch("application.project_diagnostics.diagnose_project", return_value=[]) as full_check:
            diagnose_project_incremental(service._document.spec, previous_spec=before,
                                         previous_issues=[], change_set=service._last_change_set)
            full_check.assert_called_once()
        self.assertEqual(len(service._history), history_before + 1)
        for widget in service._document.spec["pages"][0]["widgets"][:2]:
            self.assertEqual(widget["binding"]["value"]["point"], "device.value")
        stale = service._apply_data_binding_plan({"plan": checked["plan"]})
        self.assertTrue(stale["revision_conflict"])
        service.destroy()


if __name__ == "__main__":
    unittest.main()
