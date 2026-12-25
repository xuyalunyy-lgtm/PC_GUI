"""A font_id must resolve to the same symbol in font conversion, the header and every emitter."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from application.project_diagnostics import diagnose_project
from codegen.api import generate
from domain.project import project_named_font_pairs, resolve_named_font, validate_spec
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets

SYMBOL = re.compile(r"\bui_font_[a-z0-9_]+_\d+\b")


def _spec(**overrides) -> dict:
    spec = {
        "project": "named_font_rules",
        "framework": "lvgl",
        "lvgl_version": "9",
        "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240, "font_size": 18},
        "initial_page": "main",
        "project_fonts": [{"id": "title", "label": "标题", "source": "fonts/title.otf", "bpp": 2}],
        "pages": [{"name": "main", "widgets": [
            # No font_size of its own: must use the project default (18), not a hard-coded 14.
            {"id": "heading", "type": "label", "text": "Heading", "x": 8, "y": 8, "width": 160, "height": 32,
             "style": {"font_id": "title"}},
            # A state rule is a style group too.
            {"id": "action", "type": "button", "text": "Go", "x": 8, "y": 60, "width": 120, "height": 40,
             "styles": [{"part": "main", "state": "pressed", "props": {"font_id": "title", "font_size": 22}}]},
        ]}],
    }
    spec.update(overrides)
    return spec


class NamedFontResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "fonts").mkdir()
        self.font_file = self.root / "fonts" / "title.otf"
        shutil.copy2(FONT_DIR / "SourceHanSansSC-Regular.otf", self.font_file)
        self.assets = ProjectAssets(self.root / "images")
        env = mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"})
        env.start()
        self.addCleanup(env.stop)

    def _generated_sources(self, out: Path) -> str:
        fonts = out / "dependencies" / "fonts"
        return "\n".join(path.read_text(encoding="utf-8") for path in sorted(out.rglob("*.c")) if fonts not in path.parents)

    def test_one_rule_decides_the_size(self) -> None:
        self.assertEqual(resolve_named_font({"font_id": "title"}, default_size=18, registered={"title"}), ("title", 18))
        self.assertEqual(resolve_named_font({"font_id": "title", "font_size": 22}, default_size=18), ("title", 22))
        self.assertIsNone(resolve_named_font({"font_id": "ghost"}, default_size=18, registered={"title"}))
        self.assertIsNone(resolve_named_font({"font_size": 22}, default_size=18))

        spec = _spec()
        validate_spec(spec)
        self.assertEqual(project_named_font_pairs(spec), {"title": [18, 22]})

    def test_every_referenced_symbol_is_generated_for_v2_and_v3(self) -> None:
        for api in (2, 3):
            with self.subTest(generator_api_version=api):
                out = self.root / f"gen_v{api}"
                generate({**_spec(), "generator_api_version": api}, out, resources=self.assets)
                referenced = set(SYMBOL.findall(self._generated_sources(out)))
                self.assertEqual(referenced, {"ui_font_title_18", "ui_font_title_22"})
                header = (out / "dependencies" / "fonts" / "ui_project_font.h").read_text(encoding="utf-8")
                for symbol in referenced:
                    self.assertIn(symbol, header)
                    if "extern const lv_font_t" in header:  # converted with lv_font_conv
                        self.assertTrue((out / "dependencies" / "fonts" / f"{symbol}.c").is_file(), symbol)

    def test_unregistered_font_id_is_reported_and_never_emitted(self) -> None:
        spec = _spec(project_fonts=[])
        spec.pop("project_fonts")
        for api in (2, 3):
            with self.subTest(generator_api_version=api):
                out = self.root / f"ghost_v{api}"
                generate({**spec, "generator_api_version": api}, out, resources=self.assets)
                self.assertEqual(SYMBOL.findall(self._generated_sources(out)), [])

        issues = [item for item in diagnose_project(spec, resources=self.assets) if item.code == "font.unknown_font_id"]
        self.assertEqual({(item.level, item.widget_id) for item in issues}, {("error", "heading"), ("error", "action")})
        paths = {item.dsl_path for item in issues}
        self.assertIn("/pages/main/widgets/0/style/font_id", paths)
        self.assertIn("/pages/main/widgets/1/styles/0/props/font_id", paths)

    def test_used_font_adds_one_preview_notice_and_a_missing_file_is_an_error(self) -> None:
        spec = _spec()
        codes = [item.code for item in diagnose_project(spec, resources=self.assets) if item.code.startswith("font.named_")]
        self.assertEqual(codes, ["font.named_preview_fallback"])

        self.font_file.unlink()
        by_code = {item.code: item for item in diagnose_project(spec, resources=self.assets)}
        self.assertEqual(by_code["font.named_font_missing"].level, "error")
        self.assertEqual(by_code["font.named_preview_fallback"].level, "info")

    def test_removing_a_font_clears_state_rule_references(self) -> None:
        project_dir = self.root / "proj"
        project_dir.mkdir()
        with mock.patch.object(editor_service, "SETTINGS_PATH", self.root / "settings.json"):
            svc = editor_service.EditorService()
            try:
                svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                svc.handle_command({"name": "save_as", "payload": {"_picked_save_path": str(project_dir / "demo.json")}})
                added = svc.handle_command({"name": "add_project_font", "payload": {
                    "_picked_font": str(FONT_DIR / "SourceHanSansSC-Regular.otf"), "id": "title", "label": "标题", "bpp": 2}})
                self.assertTrue(added["ok"], added)

                edited = json.loads(json.dumps(svc.read_spec()))
                edited["pages"][0]["widgets"] = [
                    {"id": "action", "type": "button", "text": "Go", "x": 8, "y": 8, "width": 120, "height": 40,
                     "style": {"font_id": "title"},
                     "styles": [{"part": "main", "state": "pressed", "props": {"font_id": "title", "font_size": 22}}]},
                ]
                flushed = svc._flush_pending_edits({
                    "dsl_text": json.dumps(edited, ensure_ascii=False), "dsl_user_edited": True,
                    "dsl_base_revision": svc._document.revision})
                self.assertTrue(flushed["ok"], flushed)

                removed = svc.handle_command({"name": "remove_project_font", "payload": {"id": "title"}})
                self.assertTrue(removed["ok"], removed)
                widget = svc.read_spec()["pages"][0]["widgets"][0]
                self.assertNotIn("font_id", widget.get("style", {}))
                self.assertEqual(widget["styles"][0]["props"], {"font_size": 22})
            finally:
                svc._closing = True

    def test_named_font_travels_with_save_save_as_and_archive(self) -> None:
        project_dir, copy_dir = self.root / "proj", self.root / "copy"
        project_dir.mkdir()
        copy_dir.mkdir()
        font_bytes = (FONT_DIR / "SourceHanSansSC-Regular.otf").read_bytes()
        with mock.patch.object(editor_service, "SETTINGS_PATH", self.root / "settings.json"):
            svc = editor_service.EditorService()
            try:
                svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "blank"}})
                saved = svc.handle_command({"name": "save_as", "payload": {"_picked_save_path": str(project_dir / "demo.json")}})
                self.assertTrue(saved["ok"], saved)
                added = svc.handle_command({"name": "add_project_font", "payload": {
                    "_picked_font": str(FONT_DIR / "SourceHanSansSC-Regular.otf"), "id": "title", "label": "标题"}})
                self.assertTrue(added["ok"], added)
                source = svc.read_spec()["project_fonts"][0]["source"]

                saved = svc.handle_command({"name": "save", "payload": {}})
                self.assertTrue(saved["ok"], saved)
                saved = svc.handle_command({"name": "save_as", "payload": {"_picked_save_path": str(copy_dir / "demo.json")}})
                self.assertTrue(saved["ok"], saved)
                self.assertEqual((copy_dir / source).read_bytes(), font_bytes)

                archive = self.root / "demo.lvglproj.zip"
                packed = svc.handle_command({"name": "pack_project", "payload": {"_picked_archive_dst": str(archive)}})
                self.assertTrue(packed["ok"], packed)
                with zipfile.ZipFile(archive) as zipped:
                    self.assertEqual(sorted(zipped.namelist()), sorted(["project.json", source]))

                unpacked = svc.handle_command({"name": "unpack_project", "payload": {
                    "_picked_archive_src": str(archive), "_picked_archive_dest": str(self.root / "unpacked")}})
                self.assertTrue(unpacked["ok"], unpacked)
                self.assertEqual((self.root / "unpacked" / source).read_bytes(), font_bytes)
                self.assertEqual(svc.read_spec()["project_fonts"][0]["source"], source)
            finally:
                svc._closing = True


if __name__ == "__main__":
    unittest.main()
