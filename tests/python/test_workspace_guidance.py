"""Component impact and the bundled no-SDK walkthrough."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application.component_locations import ComponentLocations, instance_counts
from application.editor_service import EditorService


def instance(widget, name):
    return {"id": widget, "type": "component", "component": name, "width": 100, "height": 40}


def shared():
    return {
        "framework": "lvgl", "lvgl_version": "9", "initial_page": "home",
        "screen": {"width": 320, "height": 240},
        "components": [
            {"name": "card", "width": 100, "height": 40,
             "widgets": [{"id": "label", "type": "label", "text": "Ready"}]},
            {"name": "wrapper", "width": 100, "height": 40, "widgets": [instance("inner", "card")]},
        ],
        "pages": [
            {"name": "home", "widgets": [instance("a", "card"), instance("b", "wrapper")]},
            {"name": "settings", "widgets": [instance("c", "wrapper")]},
        ],
    }


class ComponentLocationsTests(unittest.TestCase):
    def test_count_paths_through_reused_components_not_unique_child_ids(self):
        usage = ComponentLocations(shared(), "card")
        self.assertEqual(instance_counts(shared()), {"card": 3, "wrapper": 2})
        self.assertEqual(usage.summary, {"definition": "card", "instance_count": 3, "page_count": 2, "cycle": False})
        self.assertEqual(usage.batch()["rows"], [
            {"page": "home", "widget": "a", "path": ["a"]},
            {"page": "home", "widget": "b", "path": ["b", "inner"]},
            {"page": "settings", "widget": "c", "path": ["c", "inner"]},
        ])
        self.assertEqual(ComponentLocations(shared(), "unused").summary["page_count"], 0)

    def test_cycle_does_not_hide_reachable_occurrences_or_loop(self):
        spec = shared()
        spec["components"][1]["widgets"].insert(0, instance("loop", "wrapper"))
        usage = ComponentLocations(spec, "card")
        self.assertTrue(usage.summary["cycle"])
        self.assertEqual(usage.summary["instance_count"], 3)
        self.assertEqual(len(usage.batch()["rows"]), 3)

    def test_paginate_without_materializing_exponential_number_of_rows(self):
        spec = shared()
        name = "card"
        for depth in range(22):
            spec["components"].append({"name": f"node{depth}", "widgets": [instance("a", name), instance("b", name)]})
            name = f"node{depth}"
        spec["pages"] = [{"name": "example", "widgets": [instance("root", name)]}]
        usage = ComponentLocations(spec, "card")
        self.assertEqual(usage.summary["instance_count"], 2**22)
        self.assertEqual(usage.batch()["next_offset"], 50)
        last = usage.batch(2**22 - 1)
        self.assertIsNone(last["next_offset"])
        self.assertEqual(last["rows"][0]["path"], ["root"] + ["b"] * 22)


class WorkspaceGuidanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        settings = patch("application.editor_service.SETTINGS_PATH", self.root / "settings.json")
        settings.start()
        self.addCleanup(settings.stop)
        self.service = EditorService()
        self.addCleanup(self.service.destroy)
        self.service._load_text(json.dumps(shared()))

    def command(self, name, **payload):
        return self.service.handle_command({"name": name, "payload": payload})

    def test_scope_indicator_lazily_resolves_nested_instances_and_locates_the_page(self):
        svc = self.service
        start = svc._document.revision
        state = self.command("enter_component", id="a")["state"]
        self.assertEqual(state["component_impact"]["instance_count"], 3)
        self.assertEqual(state["component_impact"]["page_count"], 2)
        self.assertIn("2 个页面", state["status"])
        request = dict(definition="card", revision=start, document_open_revision=state["document_open_revision"])
        with patch("application.document_editing.ComponentLocations", side_effect=AssertionError("unexpected rescan")):
            svc._select_ids(["label"])
            self.assertEqual(svc.ui_state(lean=True)["component_impact"], state["component_impact"])
            row = self.command("component_locations", **request)["result"]["rows"][2]
        location = dict(**request, offset=2, page_id=row["page"], widget_id=row["widget"], path=row["path"])
        invalid = self.command("focus_issue", **{**location, "revision": start - 1})["result"]
        self.assertFalse(invalid["ok"])
        self.assertTrue(svc._edit_scope)
        state = self.command("focus_issue", **location)["state"]
        self.assertIsNone(state["edit_scope"])
        self.assertIsNone(state["component_impact"])
        self.assertEqual((state["current_page"], state["selected_ids"]), ("settings", ["c"]))
        self.assertEqual(svc._document.revision, start)
        self.assertFalse(svc._history)
        self.assertFalse(self.command("component_locations", **request)["result"]["ok"])

    def test_move_instance_is_local_and_nested_exit_keeps_page_instance_selected(self):
        self.service._select_ids(["b"])
        state = self.command("nudge", keysym="Right")["state"]
        self.assertIsNone(state["component_impact"])
        self.assertNotIn("实例", state["status"])
        self.command("enter_component", id="b")
        state = self.command("enter_component", id="inner")["state"]
        self.assertEqual(state["component_impact"]["instance_count"], 3)
        self.assertEqual(self.command("exit_scope")["state"]["selected_ids"], ["b"])

    def test_bundled_guide_opens_moves_saves_and_exports_without_native_tools(self):
        service = self.service
        service._desktop_file_io = True
        with patch.object(service, "_prepare_simulator_profile", side_effect=AssertionError("Native SDK requested")):
            loaded = self.command("open_example", guide=True, discard=True)
            guide = loaded["result"]["guide"]
            self.assertEqual((guide["page"], guide["id"]), ("basic", "save"))
            self.assertEqual(loaded["state"]["selected_ids"], ["save"])
            self.assertFalse(loaded["state"]["document_path"])
            self.command("nudge", keysym="Right")
            blocked = self.command("open_example", guide=True)
            self.assertFalse(blocked["result"]["ok"])
            doc = self.root / "sample.json"
            saved = self.command("save", _picked_save_path=str(doc))["result"]
            self.assertTrue(saved["ok"], saved)
            page = json.loads(doc.read_text(encoding="utf-8"))["pages"][0]
            self.assertGreater(next(w["x"] for w in page["widgets"] if w["id"] == "save"), guide["x"])
            folder = self.root / "output"
            generated = self.command("generate", folder=str(folder))["result"]
            self.assertTrue(generated["ok"], generated)
            self.assertTrue((folder / "pages" / "ui_page_basic.c").is_file())
            self.assertTrue((folder / "ui_manifest.json").is_file())
