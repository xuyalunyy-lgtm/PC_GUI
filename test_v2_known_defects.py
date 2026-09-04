#!/usr/bin/env python3
"""Regression tests for known Generator API v2 defects (pre-v3 hardening)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from codegen.generate_v2 import _creator, emit_page_files, emit_router_files
from codegen.ir import PixelSize, ProjectIR, PageIR, WidgetIR
from codegen.lower import lower_project
from ui_productivity import generate, validate_spec


ROOT = Path(__file__).resolve().parent


def _minimal_multi() -> dict:
    return {
        "project": "hist",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": 120, "height": 80},
        "initial_page": "home",
        "pages": [
            {"name": "home", "widgets": [
                {"id": "go", "type": "button", "text": "Go",
                 "events": {"clicked": {"action": "navigate", "page": "settings"}}},
            ]},
            {"name": "settings", "widgets": [
                {"id": "back", "type": "button", "text": "Back",
                 "events": {"clicked": {"action": "back"}}},
            ]},
        ],
    }


class V2RouterHistoryTests(unittest.TestCase):
    def test_navigate_pushes_previous_page_before_clearing_has_page(self) -> None:
        project = lower_project(_minimal_multi())
        _header, source = emit_router_files(project)
        # Must capture previous/had_page before deinit clears has_page.
        self.assertIn("had_page", source)
        self.assertIn("previous", source)
        self.assertRegex(
            source,
            r"push_history\s*&&\s*(had_page|router->had)",
        )
        self.assertIn("router->history[router->history_len++] = previous", source)
        # Must not gate history on has_page after it was cleared.
        self.assertNotIn("if (push_history && router->has_page)", source)


class V2SilentFallbackTests(unittest.TestCase):
    def test_unknown_widget_type_does_not_silently_become_obj(self) -> None:
        widget = WidgetIR(
            dsl_path="/w",
            user_id="weird",
            c_ident="weird",
            type="not_a_real_widget",
            parent_id=None,
            sibling_index=0,
            x=PixelSize(0),
            y=PixelSize(0),
            width=PixelSize(10),
            height=PixelSize(10),
            style=None,
            layout=None,
            grid=None,
            events=(),
            bindings=(),
            props={},
        )
        with self.assertRaises(ValueError):
            _creator(widget, "9")

    def test_validate_rejects_unknown_widget_type(self) -> None:
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 80, "height": 80},
            "widgets": [{"id": "x", "type": "foobar", "x": 0, "y": 0, "width": 10, "height": 10}],
        }
        with self.assertRaises(ValueError):
            validate_spec(spec)


class V2ComponentHierarchyTests(unittest.TestCase):
    def test_component_preserves_nested_parent(self) -> None:
        spec = {
            "project": "comp",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 160, "height": 120},
            "initial_page": "main",
            "components": [{
                "name": "card",
                "width": 100,
                "height": 60,
                "widgets": [
                    {"id": "box", "type": "container", "x": 0, "y": 0, "width": 100, "height": 60},
                    {"id": "title", "type": "label", "parent": "box", "text": "Hi", "x": 4, "y": 4, "width": 80, "height": 20},
                ],
            }],
            "pages": [{"name": "main", "widgets": [
                {"id": "c1", "type": "component", "component": "card", "x": 0, "y": 0, "width": 100, "height": 60},
            ]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            generate(spec, out)
            source = (out / "components" / "ui_component_card.c").read_text(encoding="utf-8")
            self.assertIn("lv_label_create(box)", source)
            self.assertNotIn("lv_label_create(root)", source)


class V2GalleryCompileGateTests(unittest.TestCase):
    def test_golden_baseline_gate_is_strict_when_runtime_present(self) -> None:
        """Document that gallery_compile_baseline.json must not soft-pass a failed build."""
        text = (ROOT / "test_golden_v1_stable.py").read_text(encoding="utf-8")
        self.assertIn('self.assertEqual(note["build_returncode"], 0', text)
        self.assertIn("runtime_profile_present", text)


if __name__ == "__main__":
    unittest.main()
