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

                # New EditorService reloads recent_projects, and scopes last_export_settings per project
                svc2 = editor_service.EditorService()
                try:
                    self.assertIn(str(proj_path.absolute()), svc2.recent_projects)
                    self.assertEqual(svc2.last_export_settings, {})
                    reopened = svc2.handle_command({"name": "open_recent", "payload": {"path": str(proj_path), "discard": True}})
                    self.assertTrue(reopened["ok"], reopened)
                    self.assertEqual(svc2.last_export_settings.get("board_target"), "esp_idf")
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


    def test_regenerate_last_isolated_across_projects_and_rejects_foreign_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_path = root / "settings.json"
            proj_a = root / "proj_a.json"
            proj_b = root / "proj_b.json"
            dir_a = root / "out_a"

            def _make_spec(name: str, release: str) -> dict:
                return normalize_project({
                    "project": name,
                    "framework": "lvgl",
                    "lvgl_version": "8" if release.startswith("8.") else "9",
                    "lvgl_release": release,
                    "screen": {"width": 320, "height": 240},
                    "initial_page": "main",
                    "pages": [{"name": "main", "widgets": [
                        {"id": "title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24, "text": name}
                    ]}],
                })

            proj_a.write_text(json.dumps(_make_spec("alpha_app", "9.5.0"), indent=2) + "\n", encoding="utf-8")
            proj_b.write_text(json.dumps(_make_spec("beta_app", "8.4.0"), indent=2) + "\n", encoding="utf-8")

            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    self.assertTrue(svc.handle_command({"name": "open_file", "payload": {"path": str(proj_a), "discard": True}})["ok"])
                    gen_a = svc.handle_command({"name": "generate", "payload": {"folder": str(dir_a), "board_target": "esp_idf"}})
                    self.assertTrue(gen_a["ok"], gen_a)
                    receipt = json.loads((dir_a / ".agent-gui" / "export-ownership.json").read_text(encoding="utf-8"))
                    self.assertEqual(receipt.get("project"), "alpha_app")
                    # Without explicit lvgl_release override, project A must NOT store a sticky lvgl_release
                    self.assertNotIn("lvgl_release", svc.last_export_settings)

                    # Switch to Project B: regenerate_last must refuse and NOT overwrite dir_a
                    self.assertTrue(svc.handle_command({"name": "open_file", "payload": {"path": str(proj_b), "discard": True}})["ok"])
                    self.assertEqual(svc.last_export_settings, {})
                    regen_b = svc.handle_command({"name": "regenerate_last", "payload": {}})
                    self.assertFalse(regen_b["result"]["ok"])
                    self.assertTrue(regen_b["result"].get("needs_export_dialog"))
                    self.assertIn("alpha_app", (dir_a / "pages" / "ui_page_main.c").read_text(encoding="utf-8"))

                    # Even if settings pointed at dir_a, receipt project identity blocks overwriting Project A
                    svc._record_export_settings(folder=dir_a, board_target="generic_cmake")
                    regen_foreign = svc.handle_command({"name": "regenerate_last", "payload": {}})
                    self.assertFalse(regen_foreign["result"]["ok"])
                    self.assertTrue(regen_foreign["result"].get("project_mismatch"))
                    self.assertIn("alpha_app", (dir_a / "pages" / "ui_page_main.c").read_text(encoding="utf-8"))

                    # Exporting Project B to its own folder uses Project B's own 8.4.0 SDK
                    dir_b = root / "out_b"
                    gen_b = svc.handle_command({"name": "generate", "payload": {"folder": str(dir_b)}})
                    self.assertTrue(gen_b["ok"], gen_b)
                    self.assertTrue((dir_b / "ui_lvgl8.h").is_file())
                finally:
                    svc.shutdown_lifecycle()

    def test_diagnostics_report_page_id_and_control_field_collisions(self) -> None:
        from application.project_diagnostics import diagnose_project
        from codegen.generate_v2 import generate_v2

        page_collision_spec = normalize_project({
            "project": "page_collision",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "Main",
            "pages": [
                {"name": "Main", "widgets": []},
                {"name": "main", "widgets": []},
            ],
        })
        issues = diagnose_project(page_collision_spec)
        self.assertTrue(any(i.code == "codegen.page_id_collision" and i.level == "error" for i in issues), issues)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "UI_PAGE_ID_MAIN"):
                generate_v2(page_collision_spec, Path(tmp))

        field_collision_spec = normalize_project({
            "project": "field_collision",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "a",
            "pages": [
                {"name": "a", "widgets": [
                    {"id": "b_c", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                     "text": "X", "external_control": {"properties": ["text"]}},
                ]},
                {"name": "a_b", "widgets": [
                    {"id": "c", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                     "text": "Y", "external_control": {"properties": ["text"]}},
                ]},
            ],
        })
        field_issues = diagnose_project(field_collision_spec)
        self.assertTrue(any(i.code == "codegen.control_field_collision" and i.widget_id == "c" for i in field_issues), field_issues)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "a_b_c_text"):
                generate_v2(field_collision_spec, Path(tmp))

    def test_sync_rejects_v2_router_component_and_non_v1_files(self) -> None:
        from ui_productivity import sync

        with tempfile.TemporaryDirectory() as tmp:
            router = Path(tmp) / "ui_router.c"
            router.write_text('#include "ui_router.h"\nui_router_t *ui_router_create(void) { return NULL; }\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "仅支持旧版 v1"):
                sync(router, Path(tmp) / "r.json")

            comp = Path(tmp) / "ui_component_card.c"
            comp.write_text("lv_obj_t *ui_component_card_create_with_props(lv_obj_t *p, int w, int h, const void *pr) { return NULL; }\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "仅支持旧版 v1"):
                sync(comp, Path(tmp) / "c.json")

            random_c = Path(tmp) / "helper.c"
            random_c.write_text("int add(int a, int b) { return a + b; }\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "仅支持旧版 v1"):
                sync(random_c, Path(tmp) / "h.json")

    def test_pressed_const_style_with_theme_token_and_component_pooling(self) -> None:
        from codegen.generate_v2 import generate_v2

        spec = normalize_project({
            "project": "token_pressed_test",
            "framework": "lvgl",
            "lvgl_version": "9",
            "lvgl_release": "9.5.0",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "design_tokens": {"primary": "#2563EB", "surface": "#FFFFFF"},
            "themes": {
                "day": {"primary": "#2563EB", "surface": "#FFFFFF"},
                "night": {"primary": "#1E40AF", "surface": "#0F172A"},
            },
            "components": [{
                "name": "badge",
                "width": 80,
                "height": 30,
                "widgets": [{
                    "id": "pill",
                    "type": "button",
                    "x": 0, "y": 0, "width": 80, "height": 30,
                    "text": "OK",
                    "style": {"bg_color": "#0EA5E9", "radius": 8},
                    "styles": [{"part": "main", "state": "pressed", "props": {"bg_color": "#0284C7"}}],
                }],
            }],
            "pages": [{"name": "main", "widgets": [
                {
                    "id": "btn",
                    "type": "button",
                    "x": 20, "y": 20, "width": 120, "height": 40,
                    "text": "Press",
                    "style": {"bg_color": "$primary", "radius": 8},
                    "styles": [{"part": "main", "state": "pressed", "props": {"bg_color": "#DC2626"}}],
                },
                {"id": "b1", "type": "component", "component": "badge", "x": 20, "y": 80, "width": 80, "height": 30},
            ]}],
        })
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            generate_v2(spec, out)
            page_c = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            # Default token style and pressed ROM const style coexist cleanly via project-wide ui_styles.c
            styles_c = (out / "ui_styles.c").read_text(encoding="utf-8")
            styles_h = (out / "ui_styles.h").read_text(encoding="utf-8")
            self.assertIn('#include "ui_styles.h"', page_c)
            self.assertIn("ui_style_token_bg_color__primary", page_c)
            self.assertIn("LV_PART_MAIN | LV_STATE_PRESSED", page_c)
            self.assertIn("LV_STYLE_CONST_INIT(ui_style_", styles_c)
            self.assertIn("extern const lv_style_t ui_style_", styles_h)
            # Component default & pressed styles share the same project-wide ROM const style pool
            comp_c = (out / "components" / "ui_component_badge.c").read_text(encoding="utf-8")
            self.assertIn('#include "ui_styles.h"', comp_c)
            self.assertIn("LV_PART_MAIN | LV_STATE_PRESSED", comp_c)
            self.assertNotIn("lv_obj_set_style_bg_color(pill, lv_color_hex(0x0284C7)", comp_c)

    def test_portable_project_id_allows_rename_and_move_blocks_foreign_and_supports_takeover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_path = root / "settings.json"
            dir_a_proj = root / "workspace_a"
            dir_moved = root / "teammate_clone"
            dir_b_proj = root / "workspace_b"
            for d in (dir_a_proj, dir_moved, dir_b_proj):
                d.mkdir()
            proj_a = dir_a_proj / "app.json"
            proj_moved_renamed = dir_moved / "app.json"
            proj_b = dir_b_proj / "app.json"
            out_a = root / "out_a"

            base_spec = {
                "project": "motor_ui",
                "project_id": "proj-alpha-0001",
                "framework": "lvgl",
                "lvgl_version": "9",
                "lvgl_release": "9.5.0",
                "screen": {"width": 320, "height": 240},
                "initial_page": "main",
                "pages": [{"name": "main", "widgets": [
                    {"id": "title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24, "text": "Hello"}
                ]}],
            }
            proj_a.write_text(json.dumps(normalize_project(base_spec), indent=2) + "\n", encoding="utf-8")
            # Moved to another directory AND renamed in project settings, keeping same project_id
            moved_spec = {**base_spec, "project": "motor_ui_v2"}
            proj_moved_renamed.write_text(json.dumps(normalize_project(moved_spec), indent=2) + "\n", encoding="utf-8")
            # Distinct project with same display name but different project_id
            foreign_spec = {**base_spec, "project_id": "proj-beta-0002"}
            proj_b.write_text(json.dumps(normalize_project(foreign_spec), indent=2) + "\n", encoding="utf-8")

            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    # 1. Export Project A: receipt records portable project_id and NO local absolute path
                    self.assertTrue(svc.handle_command({"name": "open_file", "payload": {"path": str(proj_a), "discard": True}})["ok"])
                    gen_a = svc.handle_command({"name": "generate", "payload": {"folder": str(out_a)}})
                    self.assertTrue(gen_a["ok"], gen_a)
                    receipt = json.loads((out_a / ".agent-gui" / "export-ownership.json").read_text(encoding="utf-8"))
                    self.assertEqual(receipt.get("project_id"), "proj-alpha-0001")
                    self.assertNotIn("project_path", receipt)

                    # 2. Moved + renamed project with same project_id exports to out_a cleanly (never locked out!)
                    self.assertTrue(svc.handle_command({"name": "open_file", "payload": {"path": str(proj_moved_renamed), "discard": True}})["ok"])
                    gen_moved = svc.handle_command({"name": "generate", "payload": {"folder": str(out_a)}})
                    self.assertTrue(gen_moved["result"]["ok"], gen_moved)
                    receipt_after_rename = json.loads((out_a / ".agent-gui" / "export-ownership.json").read_text(encoding="utf-8"))
                    self.assertEqual(receipt_after_rename.get("project"), "motor_ui_v2")
                    self.assertEqual(receipt_after_rename.get("project_id"), "proj-alpha-0001")

                    # 3. Foreign Project B: default folder is <project_dir>/generated, NOT out_a
                    self.assertTrue(svc.handle_command({"name": "open_file", "payload": {"path": str(proj_b), "discard": True}})["ok"])
                    ui = svc.ui_state(lean=True)
                    self.assertEqual(ui["last_generated_dir"], str(dir_b_proj / "generated"))

                    # 4. Normal generate into out_a blocked with project_mismatch + owner_project
                    blocked = svc.handle_command({"name": "generate", "payload": {"folder": str(out_a)}})
                    self.assertFalse(blocked["result"]["ok"])
                    self.assertTrue(blocked["result"].get("project_mismatch"), blocked)
                    self.assertEqual(blocked["result"].get("owner_project"), "motor_ui_v2")

                    # 5. Explicit takeover_output=True succeeds and rewrites receipt ownership to Project B
                    taken = svc.handle_command({"name": "generate", "payload": {"folder": str(out_a), "takeover_output": True}})
                    self.assertTrue(taken["result"]["ok"], taken)
                    receipt_taken = json.loads((out_a / ".agent-gui" / "export-ownership.json").read_text(encoding="utf-8"))
                    self.assertEqual(receipt_taken.get("project_id"), "proj-beta-0002")
                finally:
                    svc.shutdown_lifecycle()

    def test_unsaved_project_save_migrates_export_settings_and_sdk_change_clears_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_path = root / "settings.json"
            out_dir = root / "out"
            saved_path = root / "saved_app.json"

            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                try:
                    # 1. Unsaved project generates with explicit SDK override (8.4.0 on 9.5.0 project)
                    self.assertTrue(svc.handle_command({"name": "new_project", "payload": {"discard": True}})["ok"])
                    gen1 = svc.handle_command({
                        "name": "generate",
                        "payload": {"folder": str(out_dir), "lvgl_release": "8.4.0"},
                    })
                    self.assertTrue(gen1["ok"], gen1)
                    self.assertEqual(svc.last_export_settings.get("folder"), str(out_dir.absolute()))
                    self.assertEqual(svc.last_export_settings.get("lvgl_release"), "8.4.0")

                    # 2. First save migrates session export settings to saved_path key
                    with mock.patch("application.project_io.pick_save_json_file", return_value=saved_path):
                        saved = svc.handle_command({"name": "save_as", "payload": {}})
                    self.assertTrue(saved["ok"], saved)
                    self.assertEqual(svc.last_export_settings.get("folder"), str(out_dir.absolute()))
                    self.assertEqual(svc.last_export_settings.get("lvgl_release"), "8.4.0")

                    # 3. Changing project SDK via set_display_target clears the stale override
                    svc.handle_command({"name": "set_display_target", "payload": {"lvgl_release": "9.5.0", "target": None}})
                    self.assertNotIn("lvgl_release", svc.last_export_settings)
                    regen = svc.handle_command({"name": "regenerate_last", "payload": {}})
                    self.assertTrue(regen["ok"], regen)
                    self.assertEqual(regen["result"].get("lvgl_release"), "9.5.0")
                finally:
                    svc.shutdown_lifecycle()

    def test_diagnostics_catch_singular_binding_and_cname_registry_collisions(self) -> None:
        from application.project_diagnostics import diagnose_project

        # Singular "binding" field collision (the real DSL field!)
        binding_spec = normalize_project({
            "project": "bind_diag",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "a", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20, "text": "A", "binding": {"text": "Temp"}},
                {"id": "b", "type": "label", "x": 0, "y": 30, "width": 80, "height": 20, "text": "B", "binding": {"text": "temp"}},
            ]}],
        })
        issues = diagnose_project(binding_spec)
        self.assertTrue(
            any(i.code == "codegen.binding_enum_collision" and i.widget_id == "b" for i in issues),
            issues,
        )

        # CNameRegistry.sanitize rule: widget id "b-c" sanitizes to "w_b_c", matching page "a_w_b" + widget "c"
        hyphen_spec = normalize_project({
            "project": "hyphen_diag",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "a",
            "pages": [
                {"name": "a", "widgets": [
                    {"id": "b-c", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                     "text": "X", "external_control": {"properties": ["text"]}},
                ]},
                {"name": "a_w_b", "widgets": [
                    {"id": "c", "type": "label", "x": 0, "y": 0, "width": 80, "height": 20,
                     "text": "Y", "external_control": {"properties": ["text"]}},
                ]},
            ],
        })
        hyphen_issues = diagnose_project(hyphen_spec)
        self.assertTrue(
            any(i.code == "codegen.control_field_collision" and i.widget_id == "c" for i in hyphen_issues),
            hyphen_issues,
        )

    def test_cwriter_block_context_manager_and_exception_safety(self) -> None:
        from codegen.cwriter import CWriter

        w = CWriter()
        with w.block("static void demo(void)"):
            with w.block("if (ok)"):
                w.line("return;")
        self.assertEqual(w.text(), "static void demo(void) {\n    if (ok) {\n        return;\n    }\n}\n")

        w2 = CWriter()
        with self.assertRaises(RuntimeError):
            with w2.block("typedef struct", suffix=" foo_t;"):
                w2.line("int x;")
                raise RuntimeError("abort")
        self.assertEqual(w2._indent, 0)
        self.assertIn("} foo_t;", w2.text())

    def test_v2_project_wide_style_pool_deduplicates_across_pages_and_components(self) -> None:
        from codegen.generate_v2 import generate_v2

        shared_style = {"bg_color": "#1E293B", "radius": 10, "border_color": "#38BDF8", "border_width": 1}
        spec = normalize_project({
            "project": "dedup_styles",
            "framework": "lvgl",
            "lvgl_version": "9",
            "lvgl_release": "9.5.0",
            "screen": {"width": 320, "height": 240},
            "initial_page": "p1",
            "components": [{
                "name": "chip",
                "width": 80, "height": 30,
                "widgets": [{"id": "bg", "type": "container", "x": 0, "y": 0, "width": 80, "height": 30, "style": shared_style}],
            }],
            "pages": [
                {"name": "p1", "widgets": [{"id": "c1", "type": "container", "x": 0, "y": 0, "width": 100, "height": 40, "style": shared_style}]},
                {"name": "p2", "widgets": [{"id": "c2", "type": "container", "x": 0, "y": 0, "width": 100, "height": 40, "style": shared_style}]},
            ],
        })
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            generate_v2(spec, out)
            styles_c = (out / "ui_styles.c").read_text(encoding="utf-8")
            pooled = styles_c.count("LV_STYLE_CONST_INIT(ui_style_") - styles_c.count("LV_STYLE_CONST_INIT(ui_style_center,")
            self.assertEqual(pooled, 1)
            for rel in ("pages/ui_page_p1.c", "pages/ui_page_p2.c", "components/ui_component_chip.c"):
                src = (out / rel).read_text(encoding="utf-8")
                self.assertIn('#include "ui_styles.h"', src, rel)
                self.assertNotIn("LV_STYLE_CONST_INIT(", src, rel)

    def test_tk_file_dialog_runs_outside_command_lock(self) -> None:
        import threading

        svc = editor_service.EditorService()
        dialog_open = threading.Event()
        release_dialog = threading.Event()
        open_result: dict = {}

        def fake_open_dialog(**_kwargs):
            dialog_open.set()
            release_dialog.wait(timeout=5)
            return None

        try:
            with mock.patch("application.project_io.pick_open_json_file", side_effect=fake_open_dialog):
                worker = threading.Thread(
                    target=lambda: open_result.update(svc.handle_command({"name": "open_file", "payload": {"discard": True}}))
                )
                worker.start()
                self.assertTrue(dialog_open.wait(timeout=5), "dialog never opened")
                # While the Tk dialog is open, _command_lock MUST NOT be held
                acquired = svc._command_lock.acquire(blocking=False)
                self.assertTrue(acquired, "Tk file dialog blocked _command_lock!")
                svc._command_lock.release()
                # Concurrent commands complete immediately without waiting for the dialog
                val_res = svc.handle_command({"name": "validate", "payload": {}})
                self.assertTrue(val_res["ok"])
                release_dialog.set()
                worker.join(timeout=5)
            self.assertTrue(open_result["result"].get("cancelled"))
        finally:
            release_dialog.set()
            svc.shutdown_lifecycle()

    def test_v2_lowering_uses_v3_typed_ir_lowerer(self) -> None:
        import codegen.lower as v2_lower

        spec = normalize_project({
            "project": "v2_on_v3",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "btn", "type": "button", "x": 10, "y": 10, "width": 80, "height": 30, "text": "Go"}
            ]}],
        })
        with mock.patch.object(v2_lower, "lower_v3_project", wraps=v2_lower.lower_v3_project) as spy:
            ir = v2_lower.lower_project(spec, generator_api_version=2)
        spy.assert_called_once()
        self.assertEqual(ir.generator_api_version, 2)
        self.assertEqual(ir.pages[0].widgets[0].user_id, "btn")

    def test_canvas_http_preferred_port_and_ephemeral_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            web_root = Path(tmp)
            (web_root / "index.html").write_text("<html>ok</html>", encoding="utf-8")
            probe = CanvasHttpBridge(web_root)
            probe.start()
            chosen_port = probe.port
            probe.stop()

            first = CanvasHttpBridge(web_root, preferred_port=chosen_port)
            second = CanvasHttpBridge(web_root, preferred_port=chosen_port)
            try:
                first.start()
                self.assertEqual(first.port, chosen_port)
                second.start()
                self.assertNotEqual(second.port, first.port)
                self.assertGreater(second.port, 0)
            finally:
                second.stop()
                first.stop()

    def test_welcome_preference_persists_in_workspace_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_file):
                svc1 = editor_service.EditorService()
                try:
                    self.assertTrue(svc1._workspace_layout.get("show_welcome"))
                    svc1.handle_command({"name": "set_workspace_layout", "payload": {"show_welcome": False}})
                    self.assertFalse(svc1._workspace_layout.get("show_welcome"))
                finally:
                    svc1.shutdown_lifecycle()

                svc2 = editor_service.EditorService()
                try:
                    self.assertFalse(svc2._workspace_layout.get("show_welcome"))
                    self.assertFalse(svc2.ui_state(include_scene=False, include_code=False)["workspace_layout"]["show_welcome"])
                finally:
                    svc2.shutdown_lifecycle()

    def test_concurrent_file_dialog_mutex_rejects_second_dialog(self) -> None:
        import threading

        svc = editor_service.EditorService()
        dialog_open = threading.Event()
        release_dialog = threading.Event()
        first_result: dict = {}

        def fake_open_dialog(**_kwargs):
            dialog_open.set()
            release_dialog.wait(timeout=5)
            return None

        try:
            with mock.patch("application.project_io.pick_open_json_file", side_effect=fake_open_dialog),                  mock.patch("application.project_io.pick_save_json_file") as save_picker:
                worker = threading.Thread(
                    target=lambda: first_result.update(svc.handle_command({"name": "open_file", "payload": {"discard": True}}))
                )
                worker.start()
                self.assertTrue(dialog_open.wait(timeout=5))
                second = svc.handle_command({"name": "save_as", "payload": {}})
                self.assertFalse(second["ok"])
                self.assertTrue(second["result"].get("busy"))
                self.assertTrue(second["result"].get("cancelled"))
                save_picker.assert_not_called()
                release_dialog.set()
                worker.join(timeout=5)
            self.assertTrue(first_result["result"].get("cancelled"))
        finally:
            release_dialog.set()
            svc.shutdown_lifecycle()

    def test_project_id_backfill_on_open_and_regenerate_on_save_as(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_path = root / "legacy_proj.json"
            copy_path = root / "copied_proj.json"
            out_dir = root / "generated"
            legacy_spec = {
                "project": "shared_name",
                "framework": "lvgl",
                "lvgl_version": "9",
                "lvgl_release": "9.5.0",
                "screen": {"width": 320, "height": 240},
                "initial_page": "main",
                "pages": [{"name": "main", "widgets": [
                    {"id": "title", "type": "label", "x": 10, "y": 10, "width": 120, "height": 24, "text": "A"}
                ]}],
            }
            legacy_path.write_text(json.dumps(legacy_spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            svc = editor_service.EditorService()
            try:
                # Example opened on startup already has a generated project_id
                self.assertTrue(str(svc._document.spec.get("project_id") or "").strip())

                # Opening legacy file without project_id backfills a stable ID in memory without dirtying or rewriting disk
                res_open = svc.handle_command({"name": "open_file", "payload": {"path": str(legacy_path), "discard": True}})
                self.assertTrue(res_open["ok"])
                self.assertFalse(svc._dirty)
                id_first_open = str(svc._document.spec.get("project_id") or "")
                self.assertEqual(len(id_first_open), 16)
                self.assertNotIn("project_id", json.loads(legacy_path.read_text(encoding="utf-8")))

                # Reopening the same legacy file yields the exact same deterministic project_id
                res_reopen = svc.handle_command({"name": "open_file", "payload": {"path": str(legacy_path), "discard": True}})
                self.assertTrue(res_reopen["ok"])
                self.assertEqual(svc._document.spec.get("project_id"), id_first_open)

                # Exporting original writes receipt with id_first_open
                import os
                with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                    exp1 = svc.generate_files(str(out_dir))
                    self.assertTrue(exp1["ok"], exp1)

                    # Save-As to a new path generates a brand-new distinct project_id
                    res_copy = svc._command_save({"_picked_save_path": str(copy_path)}, save_as=True)
                    self.assertTrue(res_copy["ok"], res_copy)
                    copy_id = str(svc._document.spec.get("project_id") or "")
                    self.assertEqual(len(copy_id), 16)
                    self.assertNotEqual(copy_id, id_first_open)
                    self.assertEqual(json.loads(copy_path.read_text(encoding="utf-8")).get("project_id"), copy_id)

                    # Exporting the Save-As copy into original's folder is blocked as a foreign project!
                    exp2 = svc.generate_files(str(out_dir))
                    self.assertFalse(exp2["ok"])
                    self.assertTrue(exp2.get("project_mismatch"))
            finally:
                svc.shutdown_lifecycle()

if __name__ == "__main__":
    unittest.main()
