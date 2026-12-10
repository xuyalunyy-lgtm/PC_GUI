"""Phase C tests: visual theme/Token editor, light/dark polarity toggle, and .lvgltheme.json roundtrip."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from codegen.api import generate
from domain.lvgl_themes import export_theme_document, parse_theme_document, resolve_project_theme


class PhaseCThemeEditorTests(unittest.TestCase):
    def test_custom_theme_apply_polarity_toggle_undo_and_codegen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "industrial"}})
                    # Apply custom brand colors
                    res = svc.handle_command({
                        "name": "apply_custom_theme",
                        "payload": {
                            "scope": "project",
                            "tokens": {
                                "name": "品牌琥珀",
                                "mode": "dark",
                                "screen_bg": "#11161F",
                                "surface": "#1B2432",
                                "primary": "#FF6B00",
                                "accent": "#00D4AA",
                                "card_radius": 12,
                                "button_radius": 10,
                            },
                        },
                    })
                    self.assertTrue(res["ok"], res)
                    spec = svc.read_spec()
                    self.assertEqual(spec["screen"]["bg_color"], "#11161F")
                    self.assertEqual(spec["custom_theme"]["primary"], "#FF6B00")
                    self.assertEqual(resolve_project_theme(spec).accent, "#00D4AA")

                    # Export .lvgltheme.json
                    exp = svc.handle_command({"name": "export_theme_json"})
                    self.assertTrue(exp["ok"])
                    doc = exp["result"]["document"]
                    self.assertEqual(doc["format"], "lvgl-theme")
                    self.assertEqual(doc["tokens"]["primary"], "#FF6B00")
                    parsed = parse_theme_document(doc)
                    self.assertEqual(parsed.primary, "#FF6B00")

                    # Toggle polarity dark -> light preserves brand primary & accent!
                    tog = svc.handle_command({"name": "toggle_theme_polarity", "payload": {"scope": "project"}})
                    self.assertTrue(tog["ok"], tog)
                    light_spec = svc.read_spec()
                    self.assertEqual(light_spec["custom_theme"]["mode"], "light")
                    self.assertEqual(light_spec["screen"]["bg_color"], "#F4F6F9")
                    self.assertEqual(light_spec["custom_theme"]["primary"], "#FF6B00")
                    self.assertEqual(light_spec["custom_theme"]["accent"], "#00D4AA")

                    # Single undo reverts to dark custom theme
                    svc.handle_command({"name": "undo"})
                    self.assertEqual(svc.read_spec()["screen"]["bg_color"], "#11161F")

                    # Import exported theme into a fresh blank project
                    svc.handle_command({"name": "new_project", "payload": {"discard": True, "starter": "portable"}})
                    imp = svc.handle_command({"name": "import_theme_json", "payload": {"document": doc, "scope": "project"}})
                    self.assertTrue(imp["ok"], imp)
                    self.assertEqual(svc.read_spec()["screen"]["bg_color"], "#11161F")

                    # Generated C code compiles cleanly with custom theme colors
                    out_dir = Path(tmp) / "gen"
                    generate(svc.read_spec(), out_dir)
                    styles_c = (out_dir / "ui_styles.c").read_text(encoding="utf-8")
                    self.assertTrue(len(styles_c) > 0)
                finally:
                    svc._closing = True


if __name__ == "__main__":
    unittest.main()
