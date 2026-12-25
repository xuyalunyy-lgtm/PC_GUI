from base64 import b64encode
from copy import deepcopy
from io import BytesIO
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from application.offline_design import propose
from application.dsl_patch import apply_ops
from application.editor_service import EditorService
from application.project_diagnostics import diagnose_project, diagnose_project_incremental
from application.resource_budget import resource_report
from domain.project import validate_spec
from domain.translations import export_strings, import_strings, string_catalog, translated_project
from infrastructure.lvgl_simulator import project_text
from infrastructure.project_assets import ProjectAssets


def project():
    return {"framework": "lvgl", "lvgl_version": "9", "screen": {"width": 96, "height": 64}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "edit", "type": "textarea", "text": "名字", "text_key": "name", "placeholder": "请输入"},
                {"id": "go", "type": "button", "text": "设置", "events": {
                    "clicked": {"action": "set", "property": "text", "target": "edit", "value": "已设置"}}},
                {"id": "card", "type": "component", "component": "badge", "props": {"caption": "风速"}},
                {"id": "other", "type": "component", "component": "badge"}]}],
            "components": [{"name": "badge", "width": 80, "height": 30, "props": {"caption": "温度"},
                            "widgets": [{"id": "title", "type": "label", "text": "{{caption}}"}]}],
            "translations": {"ja": {"name": "名前", "pages.main.card.props.caption": "風速",
                                    "components.badge.props.caption": "温かい", "pages.main.go.events.clicked.value": "完了",
                                    "unused": "", "extra": "\\0"}, "en": {"name": 'Name,\n"English"'}}}


class ProjectWorkbenchTests(unittest.TestCase):
    def test_translation_roundtrip_and_projected_component_props(self):
        spec = project()
        for fmt in ("csv", "json"):
            self.assertEqual(import_strings("\ufeff" + export_strings(spec, fmt), fmt), spec["translations"])
        with self.assertRaises(ValueError):
            import_strings("key,source,ja,ja\na,x,y,z\n", "csv")
        self.assertIn("pages.main.edit.placeholder", string_catalog(spec))
        self.assertNotIn("components.badge.title.text", string_catalog(spec))
        translated = translated_project(spec, "ja")
        self.assertEqual(translated["pages"][0]["widgets"][0]["text"], "名前")
        self.assertEqual(translated["pages"][0]["widgets"][1]["text"], "设置")
        self.assertEqual(translated["components"][0]["props"]["caption"], "温かい")
        self.assertEqual(translated["pages"][0]["widgets"][2]["props"]["caption"], "風速")
        self.assertTrue(set("名字名前風速温かいEnglish完了") <= set(project_text(spec)))
        self.assertEqual(spec, project())

    def test_canvas_locale_runtime_text_and_source_are_independent(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        service._load_text(json.dumps(project()))
        source = service._document.spec
        service._set_canvas_locale({"locale": "ja"})
        self.assertFalse(service._dirty)
        service.run_mode = True
        service._run_canvas_event("go", "clicked", render=False)
        self.assertEqual(service._runtime_page_state["main"]["edit"]["text"], "完了")
        service._run_canvas_event("edit", "value_changed", "名字", render=False)
        self.assertEqual(service._runtime_page_state["main"]["edit"]["text"], "名字")
        service._set_canvas_locale({"locale": "en"})
        self.assertEqual(service._interaction_view()["pages"][0]["widgets"][0]["text"], "名字")
        self.assertIs(source, service._document.spec)
        self.assertFalse(service._history)

    def test_budget_deduplicates_assets_counts_instances_and_clears_stale_findings(self):
        spec = project()
        widgets = spec["pages"][0]["widgets"]
        widgets.extend([{"id": "cover", "type": "custom_container", "width": "100%", "height": "100%",
                         "style": {"opa": 100, "shadow_width": 8}},
                        {"id": "pic", "type": "image", "asset": "icon.png"}])
        spec["components"][0]["widgets"].extend([
            {"id": "copy", "type": "image", "asset": "icon.png"}, {"id": "gif", "type": "image", "asset": "motion.gif"}])
        spec["pages"].append({"name": "small", "widgets": []})
        spec["resource_budget"] = {"flash_kb": 1, "ram_kb": 1}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with Image.new("RGB", (16, 8), "red") as image:
                image.save(path / "icon.png")
                image.save(path / "motion.gif")
            assets = ProjectAssets(path)
            report = resource_report(spec, assets)
            by_asset = {r["name"]: r["bytes"] for r in report["assets"]}
            self.assertEqual(by_asset, {"icon.png": 512, "motion.gif": (path / "motion.gif").stat().st_size})
            self.assertEqual(report["ram"], report["pages"][0]["ram"])
            self.assertEqual(report["pages"][0]["animations"], 2)
            self.assertEqual(report["flash"], sum(f["bytes"] for f in report["fonts"]) +
                             sum(by_asset.values()) + report["styles"]["flash"])
            before = diagnose_project(spec, resources=assets)
            self.assertTrue({"budget.shadow", "budget.opacity", "budget.ram", "budget.flash"} <= {r.code for r in before})
            previous = deepcopy(spec)
            widgets[-2]["width"] = 4
            after = diagnose_project_incremental(spec, resources=assets, previous_spec=previous, previous_issues=before,
                change_set={"kinds": ["geometry"], "pages": ["main"], "widget_ids": ["cover"]})
            self.assertFalse({"budget.shadow", "budget.opacity"} & {r.code for r in after})

    def test_ai_drafts_are_bound_to_revision_and_selection_and_undo_once(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        service._load_text(json.dumps(project()))
        before = service._document.spec
        target = {"revision": service._document.revision, "asset_context_token": service._resources.token}
        def preview():
            response = service.handle_command({"name": "preview_ai_patch", "payload": {
                **target, "prompt": "在 480×320 车载深蓝主题下生成空调控制页", "request_id": "proposal"}})["result"]
            self.assertTrue(response["ok"], response)
            self.assertEqual(response["request_id"], "proposal")
            return response
        draft = preview()
        self.assertIs(service._document.spec, before)
        self.assertEqual({row["property"] for row in draft["changes"] if row["page"] is None},
                         {"width", "height"})
        service._select_ids(["edit"])
        with self.assertRaises(ValueError):
            service._apply_ai_patch(draft)
        draft = preview()
        draft["patch"].clear()
        service._apply_ai_patch(draft)
        self.assertEqual(service.current_page, "hvac")
        self.assertEqual(service._document.spec["pages"][-1]["theme"], "automotive_navy")
        self.assertEqual(service._document.spec["screen"]["width"], 480)
        validate_spec(service._document.spec)
        with self.assertRaises(ValueError):
            service._apply_ai_patch(draft)
        self.assertEqual(len(service._history), 1)
        service._undo_edit()
        self.assertEqual(service._document.spec, before)
        self.assertEqual(service.current_page, "main")

    def test_button_size_and_move_are_local_reviewable_and_atomic(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                spec = project()
                spec.update(lvgl_release=release, lvgl_version=release[0])
                spec["pages"][0]["widgets"][1].update(width=110, height=38, x=4)
                service._load_text(json.dumps(spec))
                service._select_ids(["go"])
                before = deepcopy(service._document.spec)
                payload = {"revision": service._document.revision, "asset_context_token": service._resources.token,
                           "prompt": "按钮改为 140×48，右移 8，背景改为 #123456"}
                draft = service.handle_command({"name": "preview_offline_draft", "payload": payload})["result"]
                self.assertTrue(draft["ok"], draft)
                self.assertEqual(before, service._document.spec)
                self.assertEqual({(r["page"], r["widget"]) for r in draft["changes"]}, {("main", "go")})
                self.assertEqual({r["property"]: (r["before"], r["after"]) for r in draft["changes"]},
                                 {"width": (110, 140), "height": (38, 48), "x": (4, 12), "bg_color": (None, "#123456")})
                self.assertTrue(all(op["path"].startswith("/pages/0/widgets/1/") for op in draft["patch"]))
                self.assertTrue(service.handle_command({"name": "apply_offline_draft", "payload": draft})["ok"])
                self.assertEqual(service._document.spec["screen"], before["screen"])
                self.assertEqual(service._document.spec["pages"][0]["widgets"][1]["x"], 12)
                self.assertEqual(len(service._history), 1)
                self.assertFalse(service.handle_command({"name": "apply_offline_draft", "payload": draft})["ok"])
                service._undo_edit()
                self.assertEqual(before, service._document.spec)

    def test_offline_target_conflicts_and_unparsed_clauses_do_not_apply_partially(self):
        spec = project()
        spec["pages"][0]["widgets"].append({"id": "go_2", "type": "button"})
        for prompt in ("改为 140×48，右移 8 并删除其他控件", "按钮改为 140×48，位置自动居中",
                       "画布改为 320×240", "go 右移 8，edit 右移 3", "按钮改为 0×48，右移 8"):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                propose(spec, "main", ["go"], {"prompt": prompt})
        with self.assertRaisesRegex(ValueError, "冲突"):
            propose(spec, "main", ["go"], {"prompt": "go_2 右移8"})
        with self.assertRaisesRegex(ValueError, "目标按钮"):
            propose(spec, "main", [], {"prompt": "按钮改为 140×48，右移 8"})
        ops, _ = propose(spec, "main", [], {"prompt": "go_2 右移8"})
        self.assertEqual(ops, [{"op": "add", "path": "/pages/0/widgets/4/x", "value": 8}])
        spec["pages"][0]["widgets"][4]["locked"] = True
        with self.assertRaisesRegex(ValueError, "锁定"):
            propose(spec, "main", ["go", "go_2"], {"prompt": "右移8"})

    def test_hvac_widget_id_does_not_trigger_global_template(self):
        spec = project()
        spec["pages"][0]["widgets"].append({"id": "hvac", "type": "button"})
        ops, _ = propose(spec, "main", [], {"prompt": "hvac 140×48"})
        self.assertEqual({op["path"] for op in ops}, {"/pages/0/widgets/4/width", "/pages/0/widgets/4/height"})
        with self.assertRaisesRegex(ValueError, "冲突"):
            propose(spec, "main", ["go"], {"prompt": "hvac 140×48"})

    def test_offline_cancel_and_switch_back_expire_draft_without_changing_document(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        service._load_text(json.dumps(project()))
        service._select_ids(["go"])
        before = service._document.spec
        payload = {"revision": service._document.revision, "asset_context_token": service._resources.token,
                   "prompt": "右移 8"}
        def preview():
            return service.handle_command({"name": "preview_offline_draft", "payload": payload})["result"]
        draft = preview()
        self.assertTrue(service.handle_command({"name": "discard_offline_draft", "payload": draft})["ok"])
        with self.assertRaisesRegex(ValueError, "过期"):
            service._apply_ai_patch(draft)
        fresh = preview()
        service._discard_offline_draft(draft)
        self.assertEqual(service._ai_draft[0], fresh["draft_id"])
        service._select_ids(["edit"])
        service._select_ids(["go"])
        with self.assertRaisesRegex(ValueError, "过期"):
            service._apply_ai_patch(fresh)
        self.assertIs(before, service._document.spec)
        self.assertFalse(service._history)

    def test_sketch_geometry_and_model_patch_validation(self):
        image = Image.new("RGB", (96, 64), "white")
        ImageDraw.Draw(image).rectangle((10, 14, 39, 24), fill="#123456")
        buf = BytesIO()
        image.save(buf, "PNG")
        spec = project()
        ops, name = propose(spec, "main", [], {"image": b64encode(buf.getvalue()).decode()})
        rect = apply_ops(spec, ops)["pages"][-1]["widgets"][0]
        self.assertEqual((name, rect["x"], rect["y"], rect["width"], rect["height"], rect["style"]["bg_color"]),
                         ("sketch", 10, 14, 30, 11, "#123456"))
        with self.assertRaisesRegex(ValueError, "纯离线"):
            propose(spec, "main", ["go"], {"model": "local", "prompt": "换色"})
        self.assertEqual(spec, project())

    def test_selector_merge_inherit_and_mixed_part_rejection_are_atomic(self):
        service = EditorService()
        self.addCleanup(service.destroy)
        service._load_text(json.dumps(project()))
        service._select_ids(["edit", "go"])
        edit = {"state": "focused", "part": "main", "property": "outline_width", "value": 3}
        service.apply_widget_patch({"selector_style": edit})
        styled = service._document.spec
        for w in styled["pages"][0]["widgets"][:2]:
            self.assertEqual(w["styles"][0], {"state": "focused", "part": "main", "props": {"outline_width": 3}})
        with self.assertRaisesRegex(ValueError, "部件"):
            service.apply_widget_patch({"selector_style": {**edit, "part": "cursor"}})
        self.assertIs(service._document.spec, styled)
        service.apply_widget_patch({"selector_style": {**edit, "value": None}})
        self.assertFalse(any(w.get("styles") for w in service._document.spec["pages"][0]["widgets"][:2]))
