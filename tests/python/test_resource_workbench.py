"""Desktop command-level resource trials and isolated LVGL comparison frames."""
import base64
import json
import logging
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService
from infrastructure.font_tools import find_font_converter
from infrastructure.paths import FONT_DIR


ROOT = Path(__file__).resolve().parents[2]


def _design(release):
    component = dict(type="component", component="badge", width=44, height=30, x=100, y=20)
    return dict(
        project="workbench", project_id="trial-project", framework="lvgl", lvgl_version=release[0],
        lvgl_release=release, screen={"width": 160, "height": 96}, initial_page="main",
        pages=[
            dict(name="main", widgets=[
                dict(type="image", id="mark", asset="mark.png", x=4, y=8, width=40, height=20),
                dict(type="label", id="caption", text="温度 20", x=8, y=40, width=80, height=30,
                     style={"font_size": 18}),
                dict(component, id="first"),
            ]),
            dict(name="detail", widgets=[dict(component, id="second")]),
        ],
        components=[dict(name="badge", width=44, height=30, widgets=[
            dict(id="stripe", type="line", width=30, height=4, points=[[0, 0], [30, 0]]),
            dict(id="title", type="label", text="OK", width=30, height=20, y=6),
        ])],
    )


class ResourceWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("infrastructure.publication._registry_path", return_value=self.root / "journal"))
        self.enterContext(patch.object(EditorService, "_settings_path", return_value=self.root / "settings.json"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                side_effect=lambda: RecoveryStore(root=self.root / "recovery")))
        logger = logging.Logger("isolated-workbench")
        logger.addHandler(logging.NullHandler())
        self.enterContext(patch("application.editor_service.configure_runtime_log", return_value=logger))
        self.editor = EditorService()
        self.addCleanup(self.editor.shutdown_lifecycle)
        self.editor.new_blank_project()

    def command(self, name, *, success=True, **payload):
        request = {"name": name, "payload": {"request_id": "check-" + name, **payload}}
        response = self.editor.handle_command(request)
        result = response["result"]
        self.assertEqual(result["ok"], success, result.get("error"))
        self.assertEqual(result["request_id"], request["payload"]["request_id"])
        return result

    def open_project(self, release="9.5.0"):
        self.document = self.root / release / "demo.json"
        self.image = self.document.parent / "images/mark.png"
        self.image.parent.mkdir(parents=True)
        self.original = Image.new("RGB", (40, 20), "#123456")
        self.original.save(self.image)
        self.document.write_text(json.dumps(_design(release), ensure_ascii=False), encoding="utf-8")
        self.command("open_file", path=str(self.document), discard=True)
        overview = self.command("resource_overview", color_depth=16)
        self.context = {key: overview[key] for key in ("revision", "asset_context_token")}
        self.assertEqual(overview["release"], release)
        self.assertIsNone(overview["report"]["delta"])
        self.assertEqual(overview["options"]["sizes"], [14, 18])
        self.changes = [
            dict(kind="image", asset="mark.png", width=12),
            dict(kind="font", font_id="default", bpp=2, compress=True),
            dict(kind="merge_size", from_size=18, to_size=14),
            dict(kind="remove", component="badge", widget="stripe"),
        ]
        if release.startswith("9"):
            self.changes[0]["format"] = "I4"
        return overview

    def draft(self):
        result = self.command("resource_trial", **self.context, changes=self.changes)
        self.assertEqual(result["pages"], ["main", "detail"])
        self.assertEqual(len(result["impacts"]), 4)
        self.token = dict(self.context, trial_id=result["trial_id"])
        image = next(item for item in result["impacts"] if item["kind"] == "image")
        self.generated = self.image.parent / image["result_asset"]
        self.assertFalse(self.generated.exists())
        return result

    def test_combined_apply_is_one_undo_redo_step_and_never_implicitly_saves(self):
        overview = self.open_project()
        original_doc, original_image = self.document.read_bytes(), self.image.read_bytes()
        spec = self.editor.read_spec()
        draft = self.draft()
        self.assertLess(draft["report"]["flash"], overview["report"]["flash"])
        self.assertLess(draft["report"]["peak_ram"], overview["report"]["peak_ram"])
        pair = self.command("resource_preview", **self.token, asset="mark.png")["pair"]
        self.assertEqual(base64.b64decode(pair["before"]), original_image)
        self.assertNotEqual(pair["after"], pair["before"])
        self.assertEqual(self.editor.read_spec(), spec)
        self.assertFalse(self.editor._history)
        self.command("apply_resource_trial", **self.token)
        self.assertEqual(len(self.editor._history), 1)
        self.assertIsNone(self.editor._resource_trial)
        changed = self.editor.read_spec()
        self.assertEqual(changed["project_font"], dict(bpp=2, compress=True))
        self.assertEqual(changed["pages"][0]["widgets"][1]["style"]["font_size"], 14)
        self.assertEqual([w["id"] for w in changed["components"][0]["widgets"]], ["title"])
        self.assertEqual(self.editor._resources.resolve(changed["pages"][0]["widgets"][0]["asset"]), self.generated)
        self.assertEqual(self.document.read_bytes(), original_doc)
        self.command("undo")
        self.assertEqual(self.editor.read_spec(), spec)
        self.assertEqual(self.image.read_bytes(), original_image)
        self.command("redo")
        self.assertEqual(self.editor.read_spec(), changed)
        self.assertTrue(self.generated.exists())
        self.command("apply_resource_trial", **self.token, success=False)
        self.assertEqual(self.editor.read_spec(), changed)

    def test_preview_and_apply_reject_stale_inputs_or_replaced_trial(self):
        self.open_project()
        self.command("resource_trial", changes=self.changes, success=False)
        self.draft()
        previous = self.token
        self.draft()
        self.command("apply_resource_trial", **previous, success=False)
        self.command("resource_preview", **self.token, page="unknown", success=False)
        self.command("resource_preview", **self.token, asset="../demo.json", success=False)
        Image.new("RGB", (40, 20), "red").save(self.image)
        self.command("resource_preview", **self.token, asset="mark.png", success=False)
        self.command("apply_resource_trial", **self.token, success=False)
        self.assertFalse(self.generated.exists())
        self.assertFalse(self.editor._history)
        self.command("discard_resource_trial", **self.token)
        self.assertIsNone(self.editor._resource_trial)
        self.command("resource_trial", changes=self.changes, **self.context, success=False)
        self.command("resource_overview")
        self.draft()
        self.command("set_asset_settings", **self.context, image_format="RGB565")
        self.command("apply_resource_trial", **self.token, success=False)
        self.assertFalse(self.generated.exists())
        self.assertEqual(self.editor.read_spec()["image_format"], "RGB565")

    def _render(self, node, release, side, frame):
        directory = self.root / release / side
        directory.mkdir()
        program = frame["program"]
        self.assertEqual(program["lvgl_release"], release)
        self.assertNotEqual(program["resource_scope"], self.context["asset_context_token"])
        self.assertEqual({op["asset"] for op in program["ops"] if op["op"] == "load_image"}, set(frame["images"]))
        self.assertTrue(frame["fonts"])
        self.assertEqual({op["asset"] for op in program["ops"] if op["op"] == "load_font"}, set(frame["fonts"]))
        for name, encoded in {**frame["images"], **frame["fonts"]}.items():
            dest = directory / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(base64.b64decode(encoded, validate=True))
        source, rgba = directory / "program.json", directory / "frame.rgba"
        source.write_text(json.dumps(program), encoding="utf-8")
        result = subprocess.run([node, ROOT / "preview_wasm/tests/capture_program.mjs", source, rgba,
                                 "--font-dir", directory, "--asset-dir", directory],
                                capture_output=True, timeout=45, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(rgba.stat().st_size, (320 * 116 if "size" in frame else 160 * 96) * 4)
        return rgba.read_bytes()

    def test_both_releases_build_real_wasm_frames_using_isolated_fonts_and_assets(self):
        profile = find_font_converter()
        if not profile.get("font_node") or not profile.get("font_converter") or not (FONT_DIR / "SourceHanSansSC-Regular.otf").exists():
            self.skipTest("requires Node, lv_font_conv and Source Han Sans")
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                self.open_project(release)
                self.draft()
                frame = self.command("resource_preview", **self.token, page="main")
                self.assertNotEqual(frame["before"]["fonts"], frame["after"]["fonts"])
                before, after = [self._render(profile["font_node"], release, side, frame[side])
                                 for side in ("before", "after")]
                self.assertNotEqual(before, after)
                detail = self.command("resource_preview", **self.token, page="detail")
                self.assertNotEqual(detail["before"]["program"]["ops"], detail["after"]["program"]["ops"])
                self.assertEqual(detail["after"]["fonts"], frame["after"]["fonts"])
                sample = self.command("resource_preview", **self.token, sample={"font_id": "default", "size": 18})
                self.assertEqual((sample["before"]["size"], sample["after"]["size"]), (18, 14))
                self.assertNotEqual(*(self._render(profile["font_node"], release, "sheet-" + side, sample[side])
                                      for side in ("before", "after")))
                self.assertFalse(self.generated.exists())
                self.command("apply_resource_trial", **self.token)
                self.assertTrue(self.generated.exists())
                self.command("undo")
                self.assertEqual(self.editor.read_spec()["pages"][0]["widgets"][0]["asset"], "mark.png")
                self.command("redo")
                self.assertNotEqual(self.editor.read_spec()["pages"][0]["widgets"][0]["asset"], "mark.png")
