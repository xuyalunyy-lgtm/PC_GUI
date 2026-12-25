#!/usr/bin/env python3
"""Tests for LVGL theme presets, rich widget defaults, and composite templates."""
from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from application.editor_service import EditorService
from application.project_diagnostics import diagnose_project
from codegen.generate_v2 import generate_v2
from codegen.v3.generate_v3 import generate_v3
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import PreviewProgramEmitter
from domain.lvgl_themes import (
    COMPOSITE_TEMPLATES,
    LVGL_THEME_PRESETS,
    active_theme_id,
    apply_theme_to_spec,
)
from domain.project import validate_spec


ROOT = Path(__file__).resolve().parents[2]


def _two_page_project() -> dict:
    return {
        "schema_version": 2,
        "project": "theme_demo",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": 480, "height": 320},
        "initial_page": "home",
        "pages": [
            {
                "name": "home",
                "widgets": [
                    {"id": "card", "type": "container", "x": 16, "y": 16, "width": 200, "height": 120},
                    {"id": "title", "type": "label", "parent": "card", "text": "状态监控", "x": 12, "y": 12, "width": 120, "height": 24},
                    {"id": "btn", "type": "button", "parent": "card", "text": "确定", "x": 12, "y": 50, "width": 96, "height": 34},
                    {"id": "sld", "type": "slider", "x": 240, "y": 40, "width": 180, "height": 10, "min_value": 0, "max_value": 100, "value": 60},
                    {"id": "sw", "type": "switch", "x": 240, "y": 80, "width": 50, "height": 26, "checked": True},
                    {"id": "chk", "type": "checkbox", "text": "启用", "x": 310, "y": 80, "width": 90, "height": 26, "checked": True},
                    {"id": "arc", "type": "arc", "x": 240, "y": 130, "width": 96, "height": 96, "min_value": 0, "max_value": 100, "value": 70},
                    {"id": "dd", "type": "dropdown", "text": "标准\n节能", "x": 16, "y": 160, "width": 140, "height": 36, "value": 0},
                    {"id": "rl", "type": "roller", "text": "低\n中\n高", "x": 16, "y": 210, "width": 100, "height": 90, "value": 1},
                    {"id": "ch", "type": "chart", "x": 350, "y": 130, "width": 110, "height": 90},
                    {"id": "tb", "type": "table", "text": "参数", "x": 140, "y": 210, "width": 140, "height": 90},
                    {"id": "tv", "type": "tabview", "text": "概览", "x": 300, "y": 230, "width": 160, "height": 80},
                ],
            },
            {
                "name": "settings",
                "widgets": [
                    {"id": "sub_title", "type": "label", "text": "设置", "x": 20, "y": 20, "width": 100, "height": 24},
                    {"id": "sub_btn", "type": "button", "text": "返回", "x": 20, "y": 60, "width": 96, "height": 34},
                ],
            },
        ],
    }


class LvglThemeAndTemplateTests(unittest.TestCase):
    def test_gallery_is_clean_before_and_after_applying_each_theme(self):
        raw = (ROOT / "examples/lvgl_control_gallery.json").read_bytes()
        for theme in (None, *[preset.id for preset in LVGL_THEME_PRESETS]):
            with self.subTest(theme=theme):
                spec = json.loads(raw)
                if theme:
                    apply_theme_to_spec(spec, theme, scope="project")
                self.assertEqual(diagnose_project(spec, image_dir=ROOT / "images"), [])

        # A color alias still needs a matching part on the widget; export rejects it, so it is an error.
        label = spec["pages"][0]["widgets"][0]
        self.assertEqual(label["type"], "label")
        label["style"]["knob_color"] = "#123456"
        issues = diagnose_project(spec, image_dir=ROOT / "images")
        self.assertEqual([(i.level, i.code, i.widget_id, i.property) for i in issues],
                         [("error", "style.part.unsupported", label["id"], "style")])
        self.assertTrue(issues[0].dsl_path.endswith("/style/knob_color"))

    def test_all_four_themes_apply_to_page_and_project_with_codegen_and_wasm_parity(self):
        self.assertEqual(len(LVGL_THEME_PRESETS), 4)
        for preset in LVGL_THEME_PRESETS:
            spec = _two_page_project()
            theme, pages_updated, widgets_updated = apply_theme_to_spec(
                spec, preset.id, scope="page", page_name="home"
            )
            self.assertEqual(theme.id, preset.id)
            self.assertEqual(pages_updated, 1)
            self.assertEqual(widgets_updated, len(spec["pages"][0]["widgets"]))
            self.assertEqual(spec["pages"][0]["style"]["bg_color"], preset.screen_bg)
            self.assertNotIn("style", spec["pages"][1])
            self.assertEqual(active_theme_id(spec, "home"), preset.id)
            validate_spec(spec)

            # Verify WASM PreviewProgram emits full-bleed backdrop matching screen_bg
            ir = lower_project(spec)
            program = PreviewProgramEmitter(ir, page_name="home").emit()
            expected_rgb = int(preset.screen_bg[1:], 16)
            backdrop_styles = [
                op for op in program.ops
                if op.get("op") == "apply_style"
                and op.get("handle") == 1
                and op.get("name") == "bg_color"
                and op.get("value") == {"kind": "color", "rgb": expected_rgb}
            ]
            self.assertTrue(backdrop_styles, f"{preset.id} missing backdrop bg_color in PreviewProgram")

            # Verify C codegen emits matching page->root background for both LVGL 9 and LVGL 8
            for lvgl_ver in ("9", "8"):
                gen_spec = json.loads(json.dumps(spec))
                gen_spec["lvgl_version"] = lvgl_ver
                with tempfile.TemporaryDirectory() as td:
                    out = Path(td)
                    if lvgl_ver == "9":
                        generate_v3(gen_spec, out)
                    else:
                        generate_v2(gen_spec, out)
                    home_c = (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
                    settings_c = (out / "pages" / "ui_page_settings.c").read_text(encoding="utf-8")
                    self.assertIn(f"lv_obj_set_style_bg_color(page->root, lv_color_hex(0x{preset.screen_bg[1:].upper()}), LV_PART_MAIN);", home_c)
                    self.assertIn("lv_obj_set_style_bg_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);", home_c)
                    self.assertNotIn("lv_obj_set_style_bg_color(page->root", settings_c)

            # Project-wide apply updates both pages and screen.bg_color
            apply_theme_to_spec(spec, preset.id, scope="project", page_name="home")
            self.assertEqual(spec["screen"]["bg_color"], preset.screen_bg)
            self.assertEqual(spec["pages"][1]["style"]["bg_color"], preset.screen_bg)
            validate_spec(spec)

    def test_editor_service_apply_theme_undo_and_inherit_on_new_widget(self):
        service = EditorService()
        service.handle_command({"name": "open_text", "text": json.dumps(_two_page_project()), "discard": True})
        ui = service.ui_state(include_scene=False, include_analysis=False, include_code=False)
        self.assertEqual(len(ui["theme_presets"]), 4)
        self.assertEqual(len(ui["composite_templates"]), 4)

        res = service.handle_command({"name": "apply_theme", "theme_id": "automotive_navy", "scope": "project"})
        self.assertTrue(res["ok"])
        spec = service.read_spec()
        self.assertEqual(spec["pages"][0]["style"]["bg_color"], "#0B1220")
        self.assertEqual(spec["pages"][1]["style"]["bg_color"], "#0B1220")

        # Newly added widget inherits active theme automatically
        service.handle_command({"name": "select", "ids": []})
        service.handle_command({"name": "add_widget", "widget_type": "button"})
        added = service.read_spec()["pages"][0]["widgets"][-1]
        self.assertEqual(added["type"], "button")
        self.assertEqual(added["style"]["bg_color"], "#38BDF8")
        self.assertEqual(added["style"]["text_color"], "#08111F")

        # Undo restores before new button, second undo restores before theme apply
        service.handle_command({"name": "undo"})
        service.handle_command({"name": "undo"})
        restored = service.read_spec()
        self.assertNotIn("style", restored["pages"][0])

    def test_rich_widget_defaults_for_complex_controls(self):
        service = EditorService()
        service._load_text(json.dumps({
            "schema_version": 2, "project": "defaults_demo", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 480, "height": 320}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": []}],
        }))
        expected = {
            "dropdown": (140, 36, "标准模式\n节能模式\n性能模式", 0),
            "roller": (112, 96, "低速\n中速\n高速\n自动", 1),
            "tabview": (240, 150, "概览\n参数\n日志", None),
            "table": (200, 112, "参数|数值\n温度|24 °C\n转速|1200", None),
            "chart": (200, 120, None, None),
        }
        for wtype, (w, h, text, value) in expected.items():
            service.handle_command({"name": "select", "ids": []})
            service.handle_command({"name": "add_widget", "widget_type": wtype})
            widget = service.read_spec()["pages"][0]["widgets"][-1]
            self.assertEqual((widget["width"], widget["height"]), (w, h), f"size mismatch for {wtype}")
            if text is not None:
                self.assertEqual(widget.get("text"), text, f"text mismatch for {wtype}")
            if value is not None:
                self.assertEqual(widget.get("value"), value, f"value mismatch for {wtype}")

        spec = service.read_spec()
        validate_spec(spec)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            generate_v3(spec, out)
            main_c = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("lv_dropdown_set_options", main_c)
            self.assertIn("lv_dropdown_set_selected", main_c)
            self.assertIn("lv_roller_set_options", main_c)
            self.assertIn("lv_roller_set_selected", main_c)
            self.assertIn("lv_tabview_add_tab", main_c)
            self.assertIn("lv_table_set_cell_value", main_c)
            self.assertIn("lv_chart_create", main_c)
            self.assertIn("lv_chart_add_series", main_c)

    def test_edit_series_tabs_and_cells_with_native_and_wasm_content(self):
        service = EditorService()
        spec = _two_page_project()
        spec["pages"][0]["widgets"] = [
            {"id": "tabs", "type": "tabview", "width": 300, "height": 100},
            {"id": "trend", "type": "chart", "x": 0, "y": 108, "width": 160, "height": 100},
            {"id": "grid", "type": "table", "x": 175, "y": 108, "width": 160, "height": 100},
        ]
        service._load_text(json.dumps(spec))
        for wid, patch in (("trend", {"samples": [-20, 90, 13]}), ("tabs", {"text": "A\nB\nC"}),
                           ("grid", {"text": 'X\tY\n"Z"|3'})):
            service.handle_command({"name": "select", "ids": [wid]})
            self.assertTrue(service.handle_command({"name": "apply_properties", "patch": patch})["ok"])
        spec = service.read_spec()
        program = PreviewProgramEmitter(lower_project(spec), page_name="home").emit().to_dict()
        content = {op["op"]: op for op in program["ops"]}
        self.assertEqual(content["set_chart_series"]["samples"], [-20, 90, 13])
        self.assertEqual(content["set_tabs"]["titles"], ["A", "B", "C"])
        self.assertEqual(content["set_table"]["rows"], [["X", "Y"], ['"Z"', "3"]])
        for version, generate in (("8", generate_v2), ("9", generate_v2), ("9", generate_v3)):
            with tempfile.TemporaryDirectory() as td:
                generate(dict(spec, lvgl_version=version), Path(td))
                c = (Path(td) / "pages/ui_page_home.c").read_text(encoding="utf-8")
                self.assertIn("-20, 90, 13", c)
                self.assertEqual(c.count("lv_tabview_add_tab("), 3)
                self.assertRegex(c, r'lv_table_set_cell_value\([^\n]+, 1, 1, "3"\);')
        # A real pointer release must select the third LVGL tab. Replaying
        # shorter/ragged content must render exactly like a freshly created host.
        revised = copy.deepcopy(spec)
        items = revised["pages"][0]["widgets"]
        items[0]["text"] = "A\nB"
        items[1]["samples"] = [88, -5, 30, 65]
        items[2]["text"] = "X|Y\nz"
        changed = PreviewProgramEmitter(lower_project(revised), page_name="home", generation=2).emit().to_dict()
        script = """
const assert = require("node:assert/strict"), path = require("node:path");
const dist = path.resolve("preview_wasm/dist");
require(path.join(dist, "lvgl_preview_runtime.js"));
const create = require(path.join(dist, "lvgl_preview.js"));
// A resource that fails to load is only a runtime warning; here it must fail the test.
const apply = async (runtime, program) => {
  const result = await runtime.applyProgram(program);
  assert.deepEqual(result.warnings, []);
  return result;
};
(async () => {
  const [old, next] = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
  const rt = new LvglPreviewRuntime();
  rt.module = await create({ locateFile: n => path.join(dist, n) });
  await apply(rt, old);
  rt.setPointer(248, 18, true); rt.flushInput();
  rt.setPointer(248, 18, false); rt.flushInput();
  assert.equal(rt.getValue("tabs"), 2);
  await apply(rt, next);
  const expected = Buffer.from(rt.copyFrame());
  const hot = structuredClone(next); hot.generation++;
  for (const op of hot.ops) {
    if (op.op === "set_chart_series") op.samples.reverse();
    if (op.op === "set_table") op.rows = [["Q"], ["P", "9"]];
  }
  await apply(rt, hot);
  assert.notDeepEqual(Buffer.from(rt.copyFrame()), expected);
  next.generation = hot.generation + 1;
  assert.equal((await apply(rt, next)).incremental, true);
  assert.ok(Buffer.from(rt.copyFrame()).equals(expected));
  const smaller = structuredClone(next); smaller.generation++;
  smaller.ops.find(op => op.op === "set_table").rows = [["only"]];
  const table = smaller.ops.find(op => op.op === "set_table");
  table.columns = 1; table.column_width = 0;
  smaller.ops = smaller.ops.filter(op => op.op !== "set_chart_series");
  await apply(rt, smaller);
  const fresh = new LvglPreviewRuntime();
  fresh.module = rt.module;
  await apply(fresh, smaller);
  assert.ok(Buffer.from(rt.copyFrame()).equals(Buffer.from(fresh.copyFrame())));
  fresh.destroy();
  rt.destroy();
})().catch(e => { console.error(e); process.exit(1); });
"""
        subprocess.run(["node", "-e", script], cwd=ROOT, check=True,
                       input=json.dumps([program, changed]).encode())

    def test_page_background_only_changes_current_page_and_is_undoable(self):
        service = EditorService()
        service._load_text(json.dumps(_two_page_project()))
        before = service.read_spec()
        command = {"name": "set_page_background", "page": "home", "color": "#0f141b"}
        self.assertTrue(service.handle_command(command)["ok"])
        after = service.read_spec()
        self.assertEqual(after["pages"][0].pop("style"), {"bg_color": "#0F141B"})
        self.assertEqual(after, before)
        self.assertEqual(active_theme_id(service.read_spec(), "home"), "")
        self.assertFalse(service.handle_command(dict(command, page="settings"))["ok"])
        self.assertTrue(service.handle_command({"name": "undo"})["ok"])
        self.assertEqual(service.read_spec(), before)

    def test_starters_and_duplicate_nested_selection_keep_clipboard(self):
        service = EditorService()
        for starter, width, height in (("industrial", 480, 320), ("control", 800, 480),
                                       ("portable", 320, 240), ("blank", 320, 240)):
            self.assertTrue(service.handle_command({"name": "new_project", "starter": starter, "discard": True})["ok"])
            spec = service.read_spec()
            self.assertEqual((spec["screen"]["width"], spec["screen"]["height"]), (width, height))
            self.assertEqual(bool(spec["pages"][0]["widgets"]), starter != "blank")
            validate_spec(spec)
        service._load_text(json.dumps(_two_page_project()))
        service.handle_command({"name": "select", "ids": ["title"]})
        service.handle_command({"name": "copy"})
        service.handle_command({"name": "select", "ids": ["btn"]})
        before = service.read_spec()
        self.assertTrue(service.handle_command({"name": "duplicate"})["ok"])
        duplicate = service.read_spec()["pages"][0]["widgets"][-1]
        self.assertEqual((duplicate["id"], duplicate["parent"], duplicate["x"], duplicate["y"]), ("btn_copy", "card", 20, 58))
        service.handle_command({"name": "undo"})
        self.assertEqual(service.read_spec(), before)
        service.handle_command({"name": "paste"})
        self.assertEqual(service.selected_ids, ["title_copy"])

    def test_composite_templates_insert_themed_unique_groups_with_single_undo(self):
        service = EditorService()
        service._load_text(json.dumps({
            "schema_version": 2, "project": "tpl_demo", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 480, "height": 320}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": []}],
        }))
        service.handle_command({"name": "apply_theme", "theme_id": "industrial_dark", "scope": "page"})

        for tpl in COMPOSITE_TEMPLATES:
            before_count = len(service.read_spec()["pages"][0]["widgets"])
            res = service.handle_command({"name": "insert_template", "template_id": tpl.id})
            self.assertTrue(res["ok"])
            widgets = service.read_spec()["pages"][0]["widgets"]
            self.assertGreater(len(widgets), before_count)
            root_id = service.selected_ids[0]
            self.assertEqual(service.selected_ids, [root_id])
            root_widget = next(w for w in widgets if w["id"] == root_id)
            self.assertEqual(root_widget["style"]["bg_color"], "#18202B")

        # Inserting the same template again produces collision-free IDs and single-step undo
        before_dup = len(service.read_spec()["pages"][0]["widgets"])
        dup = service.handle_command({"name": "insert_template", "template_id": "data_card"})
        self.assertTrue(dup["ok"])
        self.assertNotEqual(service.selected_ids[0], "data_card")
        validate_spec(service.read_spec())
        service.handle_command({"name": "undo"})
        self.assertEqual(len(service.read_spec()["pages"][0]["widgets"]), before_dup)

        # Whole templated page lowers to WASM PreviewProgram and compiles to C cleanly
        spec = service.read_spec()
        program = PreviewProgramEmitter(lower_project(spec), page_name="main").emit()
        self.assertGreater(len(program.ops), 20)
        with tempfile.TemporaryDirectory() as td:
            generate_v3(spec, Path(td))
            main_c = (Path(td) / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            self.assertIn("lv_obj_set_style_bg_color(page->root, lv_color_hex(0x0F141B), LV_PART_MAIN);", main_c)

    def test_wasm_runtime_renders_themed_page_backdrop_pixel_accurately(self):
        spec = {
            "schema_version": 2, "project": "wasm_theme", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 120, "height": 80}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "ok", "type": "button", "text": "OK", "x": 10, "y": 10, "width": 50, "height": 28},
            ]}],
        }
        apply_theme_to_spec(spec, "automotive_navy", scope="page", page_name="main")
        program = PreviewProgramEmitter(lower_project(spec), page_name="main").emit().to_dict()
        script = f"""
const path = require("node:path");
const root = {json.dumps(str(ROOT))};
require(path.join(root, "preview_wasm/js/lvgl_preview_runtime.js"));
const createModule = require(path.join(root, "preview_wasm/dist/lvgl_preview.js"));
const program = {json.dumps(program)};
(async () => {{
  const rt = new globalThis.LvglPreviewRuntime();
  rt.module = await createModule({{ locateFile: (n) => path.join(root, "preview_wasm/dist", n) }});
  try {{
    const result = await rt.applyProgram(program);
    if (result.warnings.length) throw new Error("applyProgram warnings: " + JSON.stringify(result.warnings));
    const frame = rt.copyFrame();
    const idx = (70 * 120 + 100) * 4;
    console.log(JSON.stringify(Array.from(frame.subarray(idx, idx + 4))));
  }} finally {{
    rt.destroy();
  }}
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
        out = subprocess.check_output(["node", "-e", script], cwd=ROOT, text=True).strip()
        rgba = json.loads(out.splitlines()[-1])
        # #0B1220 becomes (1, 4, 4) on RGB565, then expands for browser display.
        self.assertEqual(rgba, [8, 16, 33, 255])


if __name__ == "__main__":
    unittest.main()
