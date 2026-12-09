import json
import unittest
from copy import deepcopy

from application.design_review import compare_designs, review_appearance
from application.editor_service import EditorService


def fixture():
    button = {"id": "start", "type": "button", "x": 8, "y": 12, "width": 100, "height": 32,
              "style": {"radius": 4}, "text": "Start"}
    return {"framework": "lvgl", "lvgl_version": "9", "screen": {"width": 320, "height": 240},
            "initial_page": "main", "pages": [
                {"name": "main", "widgets": [deepcopy(button), {"id": "left", "type": "component", "component": "card"},
                                              {"id": "right", "type": "component", "component": "card"}]},
                {"name": "other", "widgets": [deepcopy(button)]}],
            "components": [{"name": "card", "width": 100, "height": 32, "widgets": [button]}]}


class DesignReviewTests(unittest.TestCase):
    def test_conflicts_match_scoped_identity_and_preserve_wiring_and_local_edits(self):
        old = fixture()
        new, live = deepcopy(old), deepcopy(old)
        new["pages"][0]["widgets"][0].update(y=16, text="Run")
        new["components"][0]["widgets"][0]["style"]["radius"] = 12
        button = live["pages"][0]["widgets"][0]
        button.update(y=20, events={"clicked": {"action": "navigate", "page": "other"}},
                      external_control={"properties": ["text"]})
        button["style"]["bg_color"] = "#345678"
        live["pages"][0]["widgets"][1]["data_bindings"] = {"sensor": {"point": "device.temp"}}
        live["pages"][0]["widgets"].reverse()
        review = compare_designs(old, new, live)
        self.assertEqual(len(review.changes), 3)
        conflict = next(r for r in review.changes if r["conflict"])
        self.assertEqual((conflict["field"], conflict["old"], conflict["current"], conflict["new"]), (("y",), 12, 20, 16))
        expected = deepcopy(live)
        expected["components"][0]["widgets"][0]["style"]["radius"] = 12
        expected["pages"][0]["widgets"][-1]["text"] = "Run"
        accepted = [i for i, row in enumerate(review.changes) if not row["conflict"]]
        self.assertEqual(review.candidate(live, accepted), expected)
        expected["pages"][0]["widgets"][-1]["y"] = 16
        merged = review.candidate(live, list(range(3)))
        self.assertEqual(merged, expected)
        self.assertFalse(compare_designs(old, new, merged).changes)
        self.assertEqual(button["text"], "Start")

    def test_reuses_explicit_styles_and_merges_same_selector_without_replacing_other_rules(self):
        old = fixture()
        src = old["components"][0]["widgets"][0]
        src["styles"] = [{"part": "main", "state": "pressed", "props": {"bg_color": "#FF0000"}}]
        target = old["pages"][0]["widgets"][0]
        target.update(x=66, text="Local", styles=[
            {"state": "pressed", "props": {"bg_color": "#111111", "opa": 255}},
            {"state": "pressed", "props": {"bg_color": "#333333"}},
            {"state": "disabled", "props": {"bg_color": "#444444"}}])
        target["style"]["text_color"] = "#123456"
        review = review_appearance(old, {"group": "components", "scope": "card", "id": "start"}, ("pages", "main"), ["start"])
        self.assertEqual(len(review.changes), 1)
        edited = review.candidate(old, [0])
        expected = deepcopy(old)
        expected["pages"][0]["widgets"][0]["styles"][1]["props"]["bg_color"] = "#FF0000"
        self.assertEqual(edited, expected)
        revised = deepcopy(old)
        rules = revised["pages"][0]["widgets"][0]["styles"]
        del rules[0]["props"]["bg_color"]
        del rules[1]
        review = compare_designs(old, revised, edited)
        self.assertTrue(review.changes[0]["conflict"])
        self.assertEqual(review.candidate(edited, [0]), revised)

    def test_blocks_missing_retyped_locked_and_layout_managed_targets(self):
        old = fixture()
        widgets = old["pages"][0]["widgets"]
        widgets.append({"id": "root", "type": "container", "layout": {"type": "flex", "row_gap": 1}})
        widgets[0]["parent"] = "root"
        new, live = deepcopy(old), deepcopy(old)
        new["pages"][0]["widgets"][0]["y"] = 108
        new["pages"][0]["widgets"][-1]["layout"]["row_gap"] = 8
        new["pages"][0]["widgets"].pop(1)
        new["components"][0]["widgets"][0]["type"] = "label"
        new["pages"][1]["widgets"][0]["x"] = 20
        live["pages"][1]["widgets"][0]["locked"] = True
        review = compare_designs(old, new, live)
        self.assertEqual(len(review.skipped), 2)
        self.assertEqual(sum(bool(row["blocked"]) for row in review.changes), 2)
        ok = [i for i, row in enumerate(review.changes) if not row["blocked"]]
        self.assertEqual(review.candidate(live, ok)["pages"][0]["widgets"][-1]["layout"]["row_gap"], 8)
        for selection in ([True], [-1], [1000], [], [*ok, *ok], list(range(len(review.changes)))):
            with self.assertRaises(ValueError):
                review.candidate(live, selection)
        self.assertEqual(live["pages"][0]["widgets"][-1]["layout"]["row_gap"], 1)

    def test_service_rejects_stale_or_replayed_reviews_and_undo_restores_exact_document(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        legacy = {"framework": "lvgl", "lvgl_version": "8", "page": "main", "screen": {"width": 320, "height": 240},
                  "widgets": [{"id": "start", "type": "button", "x": 10, "text": "go"}]}
        service._load_text(json.dumps(legacy))
        original = service._document.spec
        new = deepcopy(legacy)
        new["widgets"][0].update(x=14, text="Run")

        def preview():
            return service._preview_design_review({"original": json.dumps(legacy), "updated": json.dumps(new),
                                                   "revision": service._document.revision, "asset_context_token": service._resources.token})

        review = preview()
        self.assertIs(original, service._document.spec)
        self.assertFalse(service._dirty)
        self.assertFalse(service._history)
        apply = {"review_id": review["review_id"], "selected": [0, 1]}
        service._discard_design_review(apply)
        with self.assertRaisesRegex(ValueError, "重新比较"):
            service._apply_design_review(apply)
        apply["review_id"] = preview()["review_id"]
        service._load_text(json.dumps(legacy))
        # Each path-less load is a separate document with its own project_id;
        # undo must restore exactly the document the review was applied to.
        original = service._document.spec
        with self.assertRaisesRegex(ValueError, "重新比较"):
            service._apply_design_review(apply)
        confirmed = preview()
        apply["review_id"] = confirmed["review_id"]
        # A client can choose rows but cannot alter what those rows will apply.
        confirmed["changes"][0]["field"] = ("events",)
        service._discard_design_review({"review_id": review["review_id"]})
        self.assertEqual(service._apply_design_review(apply)["applied"], 2)
        self.assertEqual(len(service._history), 1)
        self.assertEqual(service._document.spec["pages"][0]["widgets"][0], new["widgets"][0])
        with self.assertRaises(ValueError):
            service._apply_design_review(apply)
        service._undo_edit()
        self.assertEqual(original, service._document.spec)
        apply["review_id"] = preview()["review_id"]
        service._redo_edit()
        with self.assertRaisesRegex(ValueError, "重新比较"):
            service._apply_design_review(apply)
