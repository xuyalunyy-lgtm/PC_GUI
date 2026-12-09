"""Regression tests for editor UX, caching, logging, and quick-regenerate."""
from __future__ import annotations

import json
import logging
import logging.handlers
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import application.editor_core as editor_core
import application.editor_service as editor_service
from desktop.canvas_http import CanvasHttpBridge
from domain.project import normalize_project


class EditorUxAndCacheTests(unittest.TestCase):
    def test_configure_runtime_log_uses_rotating_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "runtime.log"
            with mock.patch.object(editor_core, "LOG_PATH", log_path):
                logger = editor_core.configure_runtime_log()
                try:
                    self.assertTrue(
                        any(isinstance(h, logging.handlers.RotatingFileHandler) for h in logger.handlers)
                    )
                    logger.info("first-session")
                    for h in logger.handlers:
                        h.flush()
                    # Re-initializing must append, not truncate previous session logs.
                    logger2 = editor_core.configure_runtime_log()
                    logger2.info("second-session")
                    for h in logger2.handlers:
                        h.flush()
                    text = log_path.read_text(encoding="utf-8")
                    self.assertIn("first-session", text)
                    self.assertIn("second-session", text)
                finally:
                    for h in list(logger.handlers):
                        logger.removeHandler(h)
                        h.close()

    def test_recent_projects_and_regenerate_last_persist_across_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_path = root / "settings.json"
            proj_path = root / "demo.json"
            export_dir = root / "out"
            spec = normalize_project({
                "project": "recent_demo",
                "framework": "lvgl",
                "lvgl_version": "9",
                "lvgl_release": "9.5.0",
                "screen": {"width": 320, "height": 240},
                "initial_page": "main",
                "pages": [{"name": "main", "widgets": [
                    {"id": "title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24, "text": "Hello"}
                ]}],
            })
            proj_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    opened = svc.handle_command({"name": "open_file", "payload": {"path": str(proj_path), "discard": True}})
                    self.assertTrue(opened["ok"], opened)
                    self.assertIn(str(proj_path.absolute()), svc.recent_projects)

                    gen = svc.handle_command({
                        "name": "generate",
                        "payload": {"folder": str(export_dir), "board_target": "esp_idf", "lvgl_release": "9.5.0"},
                    })
                    self.assertTrue(gen["ok"], gen)
                    self.assertEqual(svc.last_export_settings.get("board_target"), "esp_idf")
                    self.assertEqual(svc.last_export_settings.get("folder"), str(export_dir.absolute()))
                finally:
                    svc.shutdown_lifecycle()

                # New EditorService reloads recent_projects & last_export_settings
                svc2 = editor_service.EditorService()
                try:
                    self.assertIn(str(proj_path.absolute()), svc2.recent_projects)
                    self.assertEqual(svc2.last_export_settings.get("board_target"), "esp_idf")
                    reopened = svc2.handle_command({"name": "open_recent", "payload": {"path": str(proj_path), "discard": True}})
                    self.assertTrue(reopened["ok"], reopened)
                    regen = svc2.handle_command({"name": "regenerate_last", "payload": {}})
                    self.assertTrue(regen["ok"], regen)
                    self.assertTrue((export_dir / "CMakeLists.txt").is_file())
                finally:
                    svc2.shutdown_lifecycle()

    def test_command_exception_logs_traceback_and_marks_error_severity(self) -> None:
        svc = editor_service.EditorService()
        try:
            with mock.patch.object(svc, "validate", side_effect=RuntimeError("boom-trace")):
                with mock.patch.object(svc.logger, "exception") as log_exc:
                    res = svc.handle_command({"name": "validate", "payload": {}})
            self.assertFalse(res["ok"])
            self.assertEqual(res["result"].get("severity"), "error")
            self.assertIn("boom-trace", res["error"])
            log_exc.assert_called_once()
        finally:
            svc.shutdown_lifecycle()

    def test_canvas_http_etag_caching_and_conditional_automation_injection(self) -> None:
        web_root = Path(__file__).resolve().parents[2] / "canvas_web"
        server = CanvasHttpBridge(web_root, on_message=lambda _msg: None)
        server.start()
        try:
            # 1. Normal index.html omits automation.js and adds version query params
            with urllib.request.urlopen(server.base_url) as resp:
                html = resp.read().decode("utf-8")
                self.assertNotIn("automation.js", html)
                self.assertIn("editor.js?v=", html)

            # 2. Automation query injects automation scripts
            auto_url = server.base_url + "?automation=1"
            with urllib.request.urlopen(auto_url) as resp:
                auto_html = resp.read().decode("utf-8")
                self.assertIn("automation.js?v=", auto_html)
                self.assertIn("automation_selection.js?v=", auto_html)

            # 3. Versioned static asset returns immutable Cache-Control and ETag -> 304
            base = server.base_url.rstrip("/")
            js_url = f"{base}/editor.js?v=test"
            with urllib.request.urlopen(js_url) as resp:
                etag = resp.headers.get("ETag")
                cc = resp.headers.get("Cache-Control", "")
                self.assertTrue(etag)
                self.assertIn("immutable", cc)

            req = urllib.request.Request(js_url, headers={"If-None-Match": etag})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 304)
        finally:
            server.stop()

    def test_no_native_window_confirm_in_canvas_web(self) -> None:
        root = Path(__file__).resolve().parents[2] / "canvas_web"
        for js_file in root.glob("*.js"):
            if js_file.name == "automation.js":
                continue
            text = js_file.read_text(encoding="utf-8")
            self.assertNotIn("window.confirm(", text, f"Found native window.confirm in {js_file.name}")

    def test_v2_and_v3_reject_folded_enum_token_collisions(self) -> None:
        from codegen.generate_v2 import generate_v2
        from codegen.v3.generate_v3 import generate_v3

        spec = normalize_project({
            "project": "collision_test",
            "framework": "lvgl",
            "lvgl_version": "9",
            "lvgl_release": "9.5.0",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "a", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                 "text": "A", "binding": {"text": "Temp"}},
                {"id": "b", "type": "label", "x": 0, "y": 30, "width": 80, "height": 20,
                 "text": "B", "binding": {"text": "temp"}},
            ]}],
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "冲突"):
                generate_v2(spec, Path(tmp) / "v2")
            with self.assertRaisesRegex(ValueError, "冲突"):
                generate_v3({**spec, "generator_api_version": 3}, Path(tmp) / "v3")

    def test_project_text_collects_cjk_from_options_tabs_and_table_rows(self) -> None:
        from infrastructure.font_subset import project_text

        spec = normalize_project({
            "project": "cjk_subset",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "l1", "type": "label", "x": 0, "y": 0, "width": 80, "height": 24, "text": "最终状态"},
                {"id": "d1", "type": "dropdown", "x": 0, "y": 30, "width": 100, "height": 30, "options": "制冷\n制热"},
                {"id": "tv1", "type": "tabview", "x": 0, "y": 70, "width": 160, "height": 80, "tabs": ["概览", "参数"]},
                {"id": "tb1", "type": "table", "x": 0, "y": 160, "width": 160, "height": 60, "rows": [["电压", "正常"]]},
            ]}],
        })
        chars = project_text(spec)
        for ch in "最终状态制冷制热概览参数电压正常":
            self.assertIn(ch, chars)

    def test_sync_rejects_v2_generated_files_clearly(self) -> None:
        from ui_productivity import sync

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ui_page_main.c"
            src.write_text("/* Generated page source v2: main */\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "仅支持旧版 v1"):
                sync(src, Path(tmp) / "out.json")

    def test_preview_offline_draft_alias_works(self) -> None:
        svc = editor_service.EditorService()
        try:
            res = svc.handle_command({"name": "preview_offline_draft", "payload": {
                "prompt": "空调界面",
                "page": svc.current_page,
                "revision": svc._document.revision,
                "asset_context_token": svc._resources.token,
            }})
            self.assertIn("result", res)
            self.assertTrue(res["result"].get("ok"), res)
        finally:
            svc.shutdown_lifecycle()

    def test_control_gallery_covers_all_widgets_cleanly_without_overlap(self) -> None:
        from application.project_diagnostics import diagnose_project
        from domain.widget_schema import ALL_WIDGET_TYPES

        root = Path(__file__).resolve().parents[2]
        spec = json.loads((root / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8"))
        used = {w["type"] for pg in spec["pages"] for w in pg["widgets"]}
        self.assertEqual(used, ALL_WIDGET_TYPES)
        self.assertEqual(diagnose_project(spec, image_dir=root / "images"), [])
        for page in spec["pages"]:
            top_level = [w for w in page["widgets"] if not w.get("parent") and w.get("type") != "keyboard"]
            for i, a in enumerate(top_level):
                ax1, ay1 = int(a["x"]), int(a["y"])
                ax2, ay2 = ax1 + int(a["width"]), ay1 + int(a["height"])
                for b in top_level[i + 1:]:
                    bx1, by1 = int(b["x"]), int(b["y"])
                    bx2, by2 = bx1 + int(b["width"]), by1 + int(b["height"])
                    overlaps = ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2
                    self.assertFalse(overlaps, f"Overlap on {page['name']}: {a['id']} vs {b['id']}")


if __name__ == "__main__":
    unittest.main()
