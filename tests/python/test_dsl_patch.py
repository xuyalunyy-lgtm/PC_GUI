#!/usr/bin/env python3
"""Tests for JSON Pointer DSL patches."""
from __future__ import annotations

import unittest

from application.dsl_patch import apply_ops, diff_docs, get_value, make_pointer


class DslPatchTests(unittest.TestCase):
    def test_replace_nested(self) -> None:
        doc = {"pages": [{"name": "main", "widgets": [{"id": "a", "value": 1}]}]}
        out = apply_ops(doc, [{"op": "replace", "path": "/pages/0/widgets/0/value", "value": 42}])
        self.assertEqual(get_value(out, "/pages/0/widgets/0/value"), 42)
        self.assertEqual(doc["pages"][0]["widgets"][0]["value"], 1)

    def test_add_and_remove(self) -> None:
        doc = {"widgets": [{"id": "a"}]}
        out = apply_ops(doc, [{"op": "add", "path": "/widgets/-", "value": {"id": "b"}}])
        self.assertEqual(len(out["widgets"]), 2)
        out = apply_ops(out, [{"op": "remove", "path": "/widgets/0"}])
        self.assertEqual(out["widgets"][0]["id"], "b")

    def test_diff_docs(self) -> None:
        before = {"screen": {"width": 320}, "x": 1}
        after = {"screen": {"width": 480}, "x": 1, "y": 2}
        ops = diff_docs(before, after)
        restored = apply_ops(before, ops)
        self.assertEqual(restored, after)
        self.assertTrue(any(op["path"] == make_pointer(["screen", "width"]) for op in ops))

    def test_nested_numeric_to_boolean_change_survives_roundtrip(self) -> None:
        before = {"points": [{"default": 1}]}
        edited = apply_ops(before, diff_docs(before, {"points": [{"default": True}]}))
        self.assertIs(edited["points"][0]["default"], True)
        self.assertIs(type(before["points"][0]["default"]), int)

    def test_apply_ops_copy_on_write_shares_untouched_branches(self) -> None:
        left = {"name": "left", "value": 1}
        right = {"name": "right", "value": 2}
        doc = {"pages": [left, right]}
        out = apply_ops(doc, [{"op": "replace", "path": "/pages/0/value", "value": 9}])
        self.assertEqual(doc["pages"][0]["value"], 1)
        self.assertEqual(out["pages"][0]["value"], 9)
        self.assertIs(out["pages"][1], right)
        self.assertIs(out["pages"][0]["name"], left["name"])


if __name__ == "__main__":
    unittest.main()
