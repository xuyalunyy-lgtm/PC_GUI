"""Fixed-display projection through the public generator and editor entry points."""
import base64
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image

from application.canvas_scene import build_scene
from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from domain.display_profile import project_for_display
from domain.project import validate_project
from infrastructure.project_assets import iter_asset_refs


def design():
    return {
        "project": "dashboard", "framework": "lvgl", "lvgl_version": "9",
        "screen": {"width": 480, "height": 320}, "initial_page": "home",
        "pages": [{"name": "home", "widgets": [
            {"id": "panel", "type": "custom_container", "x": 20, "y": 10,
             "width": "50%", "height": 80, "style": {"radius": 6}},
            {"id": "icon", "parent": "panel", "type": "image", "asset": "power.png",
             "image_align": "center", "x": 8, "y": 4, "width": 24, "height": 24},
        ]}, {"name": "other", "widgets": []}],
        "image_variants": {"power.png": {"2": "power2.png", "4": "power4.png"}},
    }


class DisplayProfileTests(unittest.TestCase):
    TEST_SUITES = {"test_resource_import_save_as_reopen_and_target_export": "integration"}

    def test_manual_preflight_missing_sdk_keeps_unchecked_export_available(self):
        with tempfile.TemporaryDirectory() as tmp, patch("application.editor_service.SETTINGS_PATH", Path(tmp) / "settings.json"):
            editor = EditorService()
            try:
                spec = design()
                spec.pop("image_variants")
                spec["pages"][0]["widgets"] = [{"id": "title", "type": "label", "text": "Ready"}]
                spec.update(lvgl_release="9.5.0", generator_api_version=2)
                editor._load_text(json.dumps(spec))
                out = Path(tmp) / "ui"
                with patch("application.compile_check.find_embedded_runtime", return_value=None):
                    check = editor._preflight_export({"compile_check": True})
                    self.assertEqual(check["compile_check"], "unavailable")
                    self.assertEqual(check["compile_scope"]["config"], "required_lvgl_config")
                    self.assertIn("prepare_runtime", check["compile_message"])
                    self.assertFalse(out.exists())
                    failed = editor._publish_export(editor._capture_export(str(out), {"compile_check": True}))
                    self.assertFalse(failed["ok"])
                    self.assertFalse(out.exists())
                    self.assertTrue(editor.generate_files(str(out))["ok"])
            finally:
                editor.shutdown_lifecycle()

    def test_export_preflight_checks_gallery_and_draft_without_applying_either(self):
        editor = EditorService()
        self.addCleanup(editor.shutdown_lifecycle)
        path = Path(__file__).resolve().parents[2] / "examples/lvgl_control_gallery.json"
        self.assertTrue(editor._command_open_file({"path": str(path), "discard": True})["ok"])
        original = copy.deepcopy(editor.read_spec())
        revision = editor._document.revision

        def check(**payload):
            result = editor.handle_command({"name": "preflight_export", "payload": dict(request_id="p", **payload)})
            self.assertEqual(result["result"]["request_id"], "p")
            return result["result"]

        eight = check(lvgl_release="8.4.0")["issues"]
        self.assertTrue(any(i["level"] == "error" and i["widget_id"] and "scale" in i["message"] for i in eight))
        self.assertTrue(any(i["level"] == "warning" and i["widget_id"] == "anim" and "LV_USE_GIF=1" in i["message"] for i in eight))
        self.assertFalse(any(i["level"] == "error" for i in check()["issues"]))
        draft = design()
        draft.pop("image_variants")
        draft["pages"][0]["widgets"] = [{"id": "draft_anim", "type": "image", "asset": "demo.gif"}]
        body = dict(dsl_user_edited=True, dsl_base_revision=revision, lvgl_release="8.4.0")
        issues = check(**body, dsl_text=json.dumps(draft))["issues"]
        self.assertFalse(any(i["level"] == "error" for i in issues))
        self.assertTrue(any(i["widget_id"] == "draft_anim" and "LV_USE_GIF=1" in i["message"] for i in issues))
        draft["lvgl8_gif_mode"] = "first_frame"
        static = check(**body, dsl_text=json.dumps(draft))["issues"]
        self.assertTrue(any(i["widget_id"] == "draft_anim" and "静态首帧" in i["message"] for i in static))
        self.assertFalse(check(**body, dsl_text="{")["ok"])
        self.assertFalse(check(**{**body, "dsl_base_revision": revision - 1}, dsl_text="{}")["ok"])
        self.assertEqual(editor.read_spec(), original)
        self.assertEqual(editor._document.revision, revision)

    def test_undeclared_component_label_placeholder_stays_literal(self):
        from ui_productivity import generate
        spec = design()
        spec.pop("image_variants")
        spec["components"] = [{"name": "caption", "widgets": [
            {"id": "title", "type": "label", "text": "{{not-a-field}}", "width": 80, "height": 20}
        ]}]
        spec["pages"][0]["widgets"] = [
            {"id": "one", "type": "component", "component": "caption", "width": 80, "height": 20}
        ]
        program = emit_preview_program(lower_project(spec)).to_dict()
        self.assertIn("{{not-a-field}}", [op.get("text") for op in program["ops"]])
        with tempfile.TemporaryDirectory() as tmp:
            for api in (2, 3, 4):
                out = Path(tmp) / str(api)
                generate(spec, out, generator_api_version=api)
                source = (out / "components/ui_component_caption.c").read_text("utf-8")
                self.assertIn("{{not-a-field}}", source)
                self.assertNotIn("props->not-a-field", source)

    def test_resource_import_save_as_reopen_and_target_export(self):
        spec = design()
        del spec["image_variants"]
        with tempfile.TemporaryDirectory() as tmp, patch("application.editor_service.RecoveryStore",
                side_effect=lambda: RecoveryStore(root=Path(tmp) / "recovery")):
            root = Path(tmp)
            original = root / "source" / "test.json"
            images = original.parent / "images"
            images.mkdir(parents=True)
            Image.new("RGB", (24, 24)).save(images / "power.png")
            original.write_text(json.dumps(spec), encoding="utf-8")
            editor = EditorService()
            editor._desktop_file_io = True
            self.assertTrue(editor._command_open_file({"path": str(original)})["ok"])
            editor._select_ids(["icon"])
            for density in (2, 4):
                encoded = io.BytesIO()
                Image.new("RGB", (24 * density, 24 * density)).save(encoded, "PNG")
                editor._import_image({"base_asset": "power.png", "filename": f"power{density}.png",
                                      "data": base64.b64encode(encoded.getvalue()), "density": density})
            editor._set_display_target({"target": {"width": 800, "height": 480}, "lvgl_release": "8.4.0"})
            editor._undo_edit()
            self.assertEqual(editor.read_spec()["lvgl_version"], "9")
            editor._redo_edit()
            self.assertTrue(editor._canvas_options_payload()["wasm_preview"])
            self.assertEqual(editor._canvas_options_payload()["lvgl_release"], "8.4.0")
            saved = root / "copy" / "test.json"
            result = editor._command_save({"_picked_save_path": str(saved)}, save_as=True)
            self.assertTrue(result["ok"], result)
            self.assertEqual({p.name for p in (saved.parent / "images").iterdir()},
                             {"power.png", "power2.png", "power4.png"})
            self.assertTrue(editor._command_open_file({"path": str(saved)})["ok"])
            self.assertEqual(editor.read_spec()["lvgl_release"], "8.4.0")
            program = editor.build_preview_scene(run_mode=True)["preview_program"]
            self.assertEqual(program["lvgl_release"], "8.4.0")
            self.assertEqual(program["screen"], {"width": 800, "height": 480})
            self.assertTrue(any(op["op"] == "load_image" and op["asset"].endswith("power2.png")
                                for op in program["ops"]))
            output = root / "delivery"
            result = editor.generate_files(str(output))
            self.assertTrue(result["ok"], result)
            self.assertEqual([p.name for p in (output / "dependencies/images").iterdir()], ["power2.png"])
            manifest = json.loads((output / "ui_manifest.json").read_text("utf-8"))
            self.assertEqual((manifest["lvgl_version"], manifest["lvgl_release"]), ("8", "8.4.0"))
            self.assertTrue((output / "ui_lvgl8.h").is_file())
            editor._set_display_target({"target": None, "lvgl_release": "9.5.0"})
            scene = editor.build_preview_scene(run_mode=True)
            self.assertEqual(scene["preview_program"]["lvgl_release"], "9.5.0")
            self.assertNotIn("preview_delta", scene)
            result = editor.generate_files(str(output))
            self.assertTrue(result["ok"], result)
            self.assertEqual([p.name for p in (output / "dependencies/images").iterdir()], ["power.png"])
            self.assertFalse((output / "ui_lvgl8.h").exists())

    def test_device_geometry_assets_and_center_anchor(self):
        spec = design()
        for w, h, left, side, asset, image_scale in [
            (480, 320, 0, 24, "power.png", 256),
            (800, 480, 40, 36, "power2.png", 192),
            (960, 640, 0, 48, "power2.png", 256),
        ]:
            spec["display_target"] = {"width": w, "height": h}
            original = copy.deepcopy(spec)
            projected = project_for_display(spec)
            validate_project(projected)
            self.assertEqual(spec, original)
            self.assertIs(project_for_display(projected), projected)
            scene = build_scene(projected, run_mode=True)
            nodes = {n["id"]: n for n in scene["nodes"]}
            self.assertEqual(nodes["panel"]["w"], side * 10)
            self.assertEqual(nodes["icon"]["x"], left + 28 * side // 24)
            self.assertEqual(nodes["icon"]["w"], side)
            self.assertEqual({name for _, _, name in iter_asset_refs(projected)}, {asset})
            program = emit_preview_program(lower_project(projected)).to_dict()
            image = next(op for op in program["ops"] if op["op"] == "load_image")
            self.assertEqual((image["asset"], image.get("image_scale", 256)), (asset, image_scale))

    def test_single_image_and_layout_units(self):
        spec = design()
        del spec["image_variants"]
        self.assertIs(project_for_display(spec), spec)
        spec["display_target"] = {"width": 800, "height": 480}
        spec["pages"][0]["widgets"][0]["layout"] = {
            "type": "grid", "columns": [20, "1fr"], "rows": ["content"], "column_gap": 4,
        }
        projected = project_for_display(spec)
        panel, image = projected["pages"][0]["widgets"][-2:]
        self.assertEqual(panel["layout"]["columns"], [30, "1fr"])
        self.assertEqual(panel["layout"]["column_gap"], 6)
        self.assertEqual(panel["style"]["radius"], 9)
        self.assertEqual(image["asset"], "power.png")
        self.assertEqual(image["image_scale"], 384)
        build_scene(projected, run_mode=True)

    def test_font_sizes_and_state_rules_scale_together(self):
        spec = design()
        spec["display_target"] = {"width": 960, "height": 640}
        panel = spec["pages"][0]["widgets"][0]
        panel["style"]["font_size"] = 36
        panel["style"].update(radius=32767, border_width=160)
        panel["styles"] = [{"part": "main", "state": "pressed", "props": {"pad_all": 3, "radius": 4}}]
        projected = project_for_display(spec)
        validate_project(projected)
        panel = projected["pages"][0]["widgets"][0]
        self.assertEqual(panel["style"]["font_size"], 72)
        self.assertEqual((panel["style"]["radius"], panel["style"]["border_width"]), (32767, 255))
        self.assertEqual(panel["styles"][0]["props"], {"pad_all": 6, "radius": 8})

    def test_editor_component_reuse_and_saved_design(self):
        spec = design()
        with tempfile.TemporaryDirectory() as tmp, patch("application.editor_service.RecoveryStore",
                side_effect=lambda: RecoveryStore(root=Path(tmp) / "recovery")):
            editor = EditorService()
            editor._load_text(json.dumps(spec), mark_saved=True)
            editor._select_ids(["panel"])
            editor._save_component_definition({"definition": {"name": "card"}, "from_selection": True})
            editor._select_ids([])
            editor._insert_component_definition({"component": "card"})
            editor._insert_component_definition({"component": "card"})
            editor._select_page("other")
            editor._insert_component_definition({"component": "card"})
            editor._select_page("home")
            editor._set_display_target({"target": {"width": 800, "height": 480}})
            saved = editor.read_spec()
            self.assertEqual(saved["screen"], spec["screen"])
            self.assertEqual(saved["components"][0]["widgets"][1]["x"], 8)
            self.assertEqual(saved["components"][0]["width"], 240)
            editor._load_text(json.dumps(saved), mark_saved=True)
            scene = editor.build_preview_scene(run_mode=True, include_program=False)
            self.assertEqual(scene["screen"]["width"], 800)
            nodes = {n["id"]: n for n in scene["nodes"]}
            self.assertEqual(nodes["component/icon"]["asset"], "power2.png")
            self.assertIn("component_2/icon", nodes)
            self.assertEqual(editor.build_preview_scene(run_mode=False, include_program=False)["screen"]["width"], 480)
