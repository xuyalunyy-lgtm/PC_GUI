"""Regression tests for authored coordinates and validation before native preview."""
import json
import unittest

from application.editor_service import EditorService
from domain.project import validate_editable_widget_values, validate_spec, widget_abs_xy


def project():
    return {
        "project": "geometry", "framework": "lvgl", "lvgl_version": "8",
        "initial_page": "main", "screen": {"width": 480, "height": 300},
        "pages": [{"name": "main", "widgets": [
            {"id": "parent", "type": "container", "x": "10%", "y": 20, "width": "50%", "height": 160},
            {"id": "a", "type": "slider", "parent": "parent", "x": "10%", "y": "25%",
             "width": 30, "height": 20, "value": 10},
            {"id": "b", "type": "button", "parent": "parent", "x": 70, "y": 70,
             "width": 60, "height": 20},
            {"id": "arc", "type": "arc", "x": 350, "y": 150, "width": 60, "height": 60},
        ]}],
    }


class GeometrySafetyTests(unittest.TestCase):
    def setUp(self):
        self.app = EditorService()
        self.app._load_text(json.dumps(project()), mark_saved=True)
        self.app.grid_enabled.set(False)

    def widgets(self):
        return self.app._active_widgets(self.app._document.spec)

    def position(self, name):
        widgets = self.widgets()
        return widget_abs_xy(next(w for w in widgets if w["id"] == name), widgets,
                             self.app._document.spec["screen"])

    def test_drag_nudge_group_and_ungroup_in_percent_parent(self):
        app = self.app
        self.assertEqual(self.position("a"), (72, 60))
        app._select_ids(["a"])
        app.nudge("Right")
        self.assertEqual(self.position("a"), (73, 60))
        self.assertEqual(self.widgets()[1]["y"], "25%")
        app._apply_canvas_geometry_intent({"type": "move", "id": "a", "x": 80})
        self.assertEqual(self.position("a"), (80, 60))
        self.assertEqual(self.widgets()[1]["y"], "25%")
        app._apply_canvas_move_many({"items": [{"id": "a", "y": 66}, {"id": "b", "x": 126}]})
        self.assertEqual(self.position("a"), (80, 66))
        self.assertEqual(self.position("b"), (126, 90))
        app._select_ids(["a", "b"])
        app._group_selected()
        self.assertEqual(self.position("group"), (80, 66))
        self.assertEqual(self.position("a"), (80, 66))
        self.assertEqual(self.position("b"), (126, 90))
        app._ungroup_selected()
        self.assertEqual(self.position("a"), (80, 66))
        self.assertEqual(self.position("b"), (126, 90))

    def test_align_and_resize_leave_untouched_percent_axis(self):
        app = self.app
        app._select_ids(["a"])
        app.align_target_var.set("b")
        app.align_widgets("left")
        self.assertEqual(self.position("a"), (118, 60))
        self.assertEqual(self.widgets()[1]["y"], "25%")
        app._apply_canvas_geometry_intent({"type": "resize", "id": "a", "x": 100, "width": 45})
        self.assertEqual(self.position("a"), (100, 60))
        self.assertEqual(self.widgets()[1]["y"], "25%")

    def test_bad_ranges_blocked_in_page_and_optimistic_editor(self):
        for target, patch in (("a", {"min_value": 50}), ("a", {"min_value": 10, "max_value": 10}),
                              ("arc", {"max_value": 100000}), ("arc", {"value": False})):
            with self.subTest(target=target, patch=patch):
                previous = self.app._document.revision
                with self.assertRaises(ValueError):
                    self.app._apply_hot_widget_patch_cow(patch, [target], record_history=True)
                self.assertEqual(self.app._document.revision, previous)
        for version in ("8", "9"):
            for kind in ("slider", "bar", "arc"):
                widget = {"id": "w", "type": kind, "min_value": 5, "max_value": 5, "value": 5}
                with self.assertRaises(ValueError):
                    validate_editable_widget_values(widget, lvgl_major=version)
        validate_editable_widget_values({"type": "arc", "max_value": 100000}, lvgl_major="9")

    def test_non_finite_geometry_unsafe_styles_grids_and_cycles(self):
        for updates in ({"x": float("nan")}, {"y": float("inf")}, {"x": "nan%"}, {"x": "content"},
                        {"style": {"outline_width": 1000}},
                        {"styles": [{"state": "focused", "props": {"shadow_width": 1000}}]},
                        *({"layout": {"type": "grid", "columns": [bad]}}
                          for bad in ("nanfr", "0fr", "abc", -1, None, True))):
            spec = project()
            spec["pages"][0]["widgets"][0].update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                validate_spec(spec)
        spec = project()
        spec["components"] = [{"name": name, "widgets": [{"id": "loop", "type": "component",
                                "component": other}]} for name, other in (("one", "two"), ("two", "one"))]
        with self.assertRaisesRegex(ValueError, "循环引用"):
            validate_spec(spec)
