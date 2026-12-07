from __future__ import annotations

import copy
import unittest

from application.data_binding_workflow import preflight_data_binding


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
        applied = service._apply_data_binding_plan({"plan": checked["plan"]})
        self.assertTrue(applied["ok"])
        self.assertEqual(len(service._history), history_before + 1)
        for widget in service._document.spec["pages"][0]["widgets"][:2]:
            self.assertEqual(widget["binding"]["value"]["point"], "device.value")
        stale = service._apply_data_binding_plan({"plan": checked["plan"]})
        self.assertTrue(stale["revision_conflict"])
        service.destroy()


if __name__ == "__main__":
    unittest.main()
