#!/usr/bin/env python3
"""能力一致性、页面可达性与生成前预检。"""
from __future__ import annotations

import unittest

from application.editor_capabilities import editable_property_names, get_capability_catalog, property_support
from application.project_diagnostics import (
    compute_reachable_pages,
    diagnose_project,
    diagnose_project_incremental,
    has_errors,
)


class CapabilityCatalogTests(unittest.TestCase):
    def test_catalog_version_and_widget_coverage(self) -> None:
        catalog = get_capability_catalog()
        self.assertGreaterEqual(int(catalog["version"]), 2)
        self.assertIn("button", catalog["widgets"])
        self.assertIn("slider", catalog["widgets"])
        names = editable_property_names("button", generator="v2")
        self.assertIn("text", names)
        self.assertIn("bg_color", names)
        locked = property_support("button", "locked", generator="v2")
        self.assertTrue(locked["editor_only"])
        self.assertTrue(locked["editable"])
        self.assertIn("font_size", editable_property_names("keyboard"))
        self.assertNotIn("font_size", editable_property_names("bar"))

    def test_keyboard_events_match_registry(self) -> None:
        catalog = get_capability_catalog()
        events = set(catalog["widgets"]["keyboard"]["events"])
        self.assertEqual(events, {"ready", "cancel", "value_changed"})
        self.assertNotIn("clicked", events)


class ReachabilityTests(unittest.TestCase):
    def test_mutual_pages_without_entry_are_unreachable(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [
                    {"id": "go", "type": "button", "text": "A", "x": 0, "y": 0, "width": 40, "height": 20,
                     "events": {"clicked": {"action": "navigate", "page": "a"}}},
                ]},
                {"name": "a", "widgets": [
                    {"id": "to_b", "type": "button", "text": "B", "x": 0, "y": 0, "width": 40, "height": 20,
                     "events": {"clicked": {"action": "navigate", "page": "b"}}},
                ]},
                {"name": "b", "widgets": [
                    {"id": "to_a", "type": "button", "text": "A", "x": 0, "y": 0, "width": 40, "height": 20,
                     "events": {"clicked": {"action": "navigate", "page": "a"}}},
                ]},
                {"name": "orphan_x", "widgets": [
                    {"id": "to_y", "type": "button", "text": "Y", "x": 0, "y": 0, "width": 40, "height": 20,
                     "events": {"clicked": {"action": "navigate", "page": "orphan_y"}}},
                ]},
                {"name": "orphan_y", "widgets": [
                    {"id": "to_x", "type": "button", "text": "X", "x": 0, "y": 0, "width": 40, "height": 20,
                     "events": {"clicked": {"action": "navigate", "page": "orphan_x"}}},
                ]},
            ],
        }
        reachable = compute_reachable_pages(spec)
        self.assertEqual(reachable, {"home", "a", "b"})
        issues = diagnose_project(spec, revision=1)
        codes = {item.code for item in issues}
        self.assertIn("page.maybe_unreachable", codes)
        messages = " ".join(item.message for item in issues if item.code == "page.maybe_unreachable")
        self.assertIn("orphan_x", messages)
        self.assertIn("orphan_y", messages)

    def test_component_navigate_counts_for_host_page(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "home",
            "components": [{
                "name": "nav_card",
                "width": 100,
                "height": 40,
                "widgets": [{
                    "id": "go_settings",
                    "type": "button",
                    "text": "Settings",
                    "x": 0,
                    "y": 0,
                    "width": 80,
                    "height": 30,
                    "events": {"clicked": {"action": "navigate", "page": "settings"}},
                }],
            }],
            "pages": [
                {"name": "home", "widgets": [
                    {"id": "card", "type": "component", "component": "nav_card", "x": 0, "y": 0, "width": 100, "height": 40},
                ]},
                {"name": "settings", "widgets": []},
            ],
        }
        reachable = compute_reachable_pages(spec)
        self.assertEqual(reachable, {"home", "settings"})


class DiagnosticsTests(unittest.TestCase):
    def test_missing_event_target_is_error(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "btn", "type": "button", "text": "X", "x": 0, "y": 0, "width": 40, "height": 20,
                 "events": {"clicked": {"action": "toggle", "target": "missing_switch"}}},
            ]}],
        }
        issues = diagnose_project(spec, revision=7)
        self.assertTrue(has_errors(issues))
        hit = next(item for item in issues if item.code == "event.target.missing_widget")
        self.assertEqual(hit.widget_id, "btn")
        self.assertEqual(hit.property, "event_target")
        self.assertEqual(hit.revision, 7)
        self.assertTrue(has_errors(issues))

    def test_event_target_lookup_separates_pages_and_components(self) -> None:
        button = {"type": "button", "x": 0, "y": 0, "width": 40, "height": 20}
        spec = {
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [
                    {**button, "id": "home_btn", "events": {"clicked": {"action": "show", "target": "shared"}}},
                    {**button, "id": "shared"},
                ]},
                {"name": "settings", "widgets": [
                    {**button, "id": "settings_btn", "events": {"clicked": {"action": "hide", "target": "shared"}}},
                ]},
            ],
            "components": [{"name": "home", "widgets": [
                {**button, "id": "card_btn", "events": {
                    "clicked": {"action": "show", "target": "shared"},
                    "pressed": {"action": "hide", "target": "card_btn"},
                }},
            ]}],
        }

        issues = diagnose_project(spec, revision=7)

        self.assertEqual(
            [(item.page_id, item.dsl_path, item.revision) for item in issues if item.code == "event.target.missing_widget"],
            [
                ("settings", "/pages/settings/widgets/0/events/clicked", 7),
                ("component:home", "/components/home/widgets/0/events/clicked", 7),
            ],
        )

    def test_stale_revision_can_be_discarded_by_caller(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": []}],
        }
        old = diagnose_project(spec, revision=1)
        new = diagnose_project(spec, revision=2)
        self.assertTrue(all(item.revision == 1 for item in old))
        self.assertTrue(all(item.revision == 2 for item in new))

    def test_component_issue_carries_component_page_id(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "components": [{
                "name": "card",
                "width": 80,
                "height": 40,
                "widgets": [{
                    "id": "inner",
                    "type": "button",
                    "text": "Go",
                    "x": 0,
                    "y": 0,
                    "width": 40,
                    "height": 20,
                    "events": {"clicked": {"action": "navigate", "page": "missing"}},
                }],
            }],
            "pages": [{"name": "main", "widgets": [
                {"id": "inst", "type": "component", "component": "card", "x": 0, "y": 0, "width": 80, "height": 40},
            ]}],
        }
        issues = diagnose_project(spec)
        hit = next(item for item in issues if item.code == "event.navigate.unknown_page")
        self.assertEqual(hit.page_id, "component:card")
        self.assertEqual(hit.widget_id, "inner")
        self.assertEqual(hit.property, "event_page")

    def test_incremental_hot_change_reuses_untouched_page(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [
                {"name": "main", "widgets": [{"id": "a", "type": "button", "text": "A", "x": 0, "y": 0, "width": 40, "height": 20}]},
                {"name": "other", "widgets": [{
                    "id": "b", "type": "button", "text": "B", "x": 0, "y": 0, "width": 40, "height": 20,
                    "events": {"clicked": {"action": "navigate", "page": "missing"}},
                }]},
            ],
        }
        old_issues = diagnose_project(spec, revision=1)
        changed = {**spec, "pages": [
            {"name": "main", "widgets": [{"id": "a", "type": "button", "text": "updated", "x": 0, "y": 0, "width": 40, "height": 20}]},
            spec["pages"][1],
        ]}
        issues = diagnose_project_incremental(
            changed,
            previous_spec=spec,
            previous_issues=old_issues,
            change_set={"kinds": ["hot"], "pages": ["main"], "widget_ids": ["a"], "hot": True},
            revision=2,
        )
        self.assertEqual(len(issues), len(old_issues))
        self.assertTrue(all(item.revision == 2 for item in issues))
        self.assertTrue(any(item.page_id == "other" and item.code == "event.navigate.unknown_page" for item in issues))

    def test_hot_edit_keeps_project_wide_issues_on_the_edited_page(self) -> None:
        project = {
            "project": "demo", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 320, "height": 240}, "initial_page": "Main",
            "pages": [{"name": "Main", "widgets": []}, {"name": "main", "widgets": [
                {"id": "caption", "type": "label", "text": "old", "width": 60, "height": 20},
            ]}],
        }
        changed = {**project, "pages": [project["pages"][0], {"name": "main", "widgets": [
            {**project["pages"][1]["widgets"][0], "text": "new"},
        ]}]}
        issues = diagnose_project_incremental(
            changed, previous_spec=project, previous_issues=diagnose_project(project, revision=5),
            change_set={"kinds": ["hot"], "pages": ["main"], "widget_ids": ["caption"]}, revision=6,
        )
        codes = {row.code for row in issues if row.page_id == "main"}
        self.assertTrue({"page.maybe_unreachable", "codegen.page_id_collision"}.issubset(codes), codes)
        self.assertCountEqual(issues, diagnose_project(changed, revision=6))


if __name__ == "__main__":
    unittest.main()
