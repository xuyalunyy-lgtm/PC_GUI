from __future__ import annotations

import copy
import unittest

from data_binding_workflow import preflight_data_binding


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
        from editor_service import EditorService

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
