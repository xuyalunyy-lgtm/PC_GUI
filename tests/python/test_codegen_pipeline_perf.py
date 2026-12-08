#!/usr/bin/env python3
"""Tests for unified codegen pipeline, v3/v4 ROM const styles, warm mtime stability, and perf caches."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from application.editor_capabilities import editable_property_names, known_property_names, property_support
from application.project_diagnostics import diagnose_project
from codegen.cwriter import CWriter
from codegen.generate_v2 import generate_v2
from codegen.pipeline import emit_const_style_tables, format_line_array_json
from codegen.v3.generate_v3 import generate_v3
from codegen.v4.generate_v4 import generate_v4


def _styled_project(*, include_second_page: bool = True, api_version: int = 3) -> dict:
    pages = [
        {
            "name": "home",
            "widgets": [
                {
                    "id": "card_a",
                    "type": "container",
                    "x": 16,
                    "y": 16,
                    "width": 200,
                    "height": 96,
                    "style": {
                        "bg_color": "#1E293B",
                        "border_color": "#334155",
                        "border_width": 2,
                        "radius": 10,
                        "pad_all": 8,
                        "shadow_width": 12,
                        "shadow_color": "#000000",
                    },
                },
                {
                    "id": "card_b",
                    "type": "container",
                    "x": 16,
                    "y": 124,
                    "width": 200,
                    "height": 96,
                    "style": {
                        "bg_color": "#1E293B",
                        "border_color": "#334155",
                        "border_width": 2,
                        "radius": 10,
                        "pad_all": 8,
                        "shadow_width": 12,
                        "shadow_color": "#000000",
                    },
                },
                {
                    "id": "btn_go",
                    "type": "button",
                    "text": "Apply",
                    "x": 240,
                    "y": 24,
                    "width": 120,
                    "height": 44,
                    "style": {
                        "bg_color": "#2563EB",
                        "text_color": "#FFFFFF",
                        "radius": 8,
                        "outline_width": 1,
                        "outline_color": "#60A5FA",
                    },
                },
                {
                    "id": "badge_inst",
                    "type": "component",
                    "component": "status_badge",
                    "x": 240,
                    "y": 90,
                    "width": 140,
                    "height": 40,
                    "props": {"caption": "OK"},
                },
            ],
        },
    ]
    if include_second_page:
        pages.append(
            {
                "name": "details",
                "widgets": [
                    {"id": "lbl_detail", "type": "label", "text": "Details", "x": 10, "y": 10, "width": 120, "height": 28},
                ],
            }
        )
    return {
        "project": "pipeline_perf_demo",
        "framework": "lvgl",
        "schema_version": 2,
        "generator_api_version": api_version,
        "screen": {"width": 480, "height": 320},
        "target": {"lvgl_version": "9.5.0"},
        "initial_page": "home",
        "components": [
            {
                "name": "status_badge",
                "width": 140,
                "height": 40,
                "props": {"caption": "READY"},
                "widgets": [
                    {
                        "id": "bg_pill",
                        "type": "label",
                        "text": "{{caption}}",
                        "x": 4,
                        "y": 4,
                        "width": 132,
                        "height": 32,
                        "style": {"bg_color": "#0F172A", "text_color": "#38BDF8", "radius": 6, "pad_all": 4},
                    }
                ],
            }
        ],
        "pages": pages,
    }


class TestCodegenPipelineAndPerf(unittest.TestCase):
    def test_const_style_table_lvgl8_and_lvgl9_shadow_offset(self) -> None:
        pools = {
            "abcd1234": {
                "bg_color": "#112233",
                "pad_all": 6,
                "shadow_ofs_x": 3,
                "shadow_ofs_y": 5,
            }
        }
        w9 = CWriter()
        emit_const_style_tables(w9, pools, lvgl_version="9")
        c9 = w9.text()
        self.assertIn("static const lv_style_const_prop_t ui_style_abcd1234_props[]", c9)
        self.assertIn("LV_STYLE_SHADOW_OFFSET_X", c9)
        self.assertIn("LV_STYLE_SHADOW_OFFSET_Y", c9)
        self.assertIn("LV_STYLE_PAD_LEFT", c9)
        self.assertIn("LV_STYLE_PAD_BOTTOM", c9)
        self.assertIn("LV_STYLE_CONST_PROPS_END", c9)
        self.assertIn("static LV_STYLE_CONST_INIT(ui_style_abcd1234, (void *)ui_style_abcd1234_props);", c9)

        w8 = CWriter()
        emit_const_style_tables(w8, pools, lvgl_version="8")
        c8 = w8.text()
        self.assertIn("LV_STYLE_SHADOW_OFS_X", c8)
        self.assertIn("LV_STYLE_SHADOW_OFS_Y", c8)
        self.assertNotIn("LV_STYLE_CONST_PROPS_END", c8)
        self.assertIn("static LV_STYLE_CONST_INIT(ui_style_abcd1234, ui_style_abcd1234_props);", c8)

    def test_v3_and_v4_emit_zero_ram_const_styles_and_deduplicate_pools(self) -> None:
        for gen_fn, api in ((generate_v3, 3), (generate_v4, 4)):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as td:
                out = Path(td) / f"out_v{api}"
                gen_fn(_styled_project(api_version=api), out)
                page_c = (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
                comp_c = (out / "components" / "ui_component_status_badge.c").read_text(encoding="utf-8")

                for src in (page_c, comp_c):
                    self.assertIn("static const lv_style_const_prop_t ui_style_", src)
                    self.assertIn("static LV_STYLE_CONST_INIT(ui_style_", src)
                    self.assertNotIn("static lv_style_t ui_style_", src)
                    self.assertNotIn("lv_style_init(", src)
                    self.assertNotIn("ui_styles_init(", src)

                # card_a and card_b share identical pooled style props -> only 2 pools total on home page
                # (1 for card_a/card_b + 1 for btn_go)
                self.assertEqual(page_c.count("static LV_STYLE_CONST_INIT("), 2)

    def test_v3_warm_regeneration_preserves_mtimes_and_cleans_stale_pages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "v3_warm"
            spec = _styled_project(include_second_page=True, api_version=3)
            generate_v3(spec, out)

            tracked = [
                out / "pages" / "ui_page_home.c",
                out / "preview" / "preview_program.json",
                out / "ui_warnings.json",
                out / "ui_budget_report.json",
                out / "ui_source_map.json",
                out / "user" / "v2_to_v3_migration_report.json",
                out / "ui_manifest.json",
            ]
            old_ts = 1_700_000_000.0
            for path in tracked:
                self.assertTrue(path.is_file(), f"missing {path}")
                os.utime(path, (old_ts, old_ts))

            # Warm regenerate identical spec -> zero mtime churn across ALL tracked artifacts
            generate_v3(spec, out)
            for path in tracked:
                self.assertEqual(
                    int(path.stat().st_mtime),
                    int(old_ts),
                    f"warm regeneration unnecessarily rewrote unchanged file: {path.name}",
                )

            # Remove second page -> stale files removed automatically
            self.assertTrue((out / "pages" / "ui_page_details.c").is_file())
            generate_v3(_styled_project(include_second_page=False, api_version=3), out)
            self.assertFalse((out / "pages" / "ui_page_details.c").exists())
            self.assertFalse((out / "pages" / "ui_page_details.h").exists())

    def test_format_line_array_json_roundtrip(self) -> None:
        payload = {
            "version": 1,
            "screen": {"width": 800, "height": 480},
            "ops": [
                {"op": "reset"},
                {"op": "create", "handle": 1, "kind": "button", "text": "中文按钮"},
                {"op": "commit"},
            ],
            "handles": {"btn": 1},
        }
        text = format_line_array_json(payload, "ops")
        self.assertEqual(json.loads(text), payload)
        self.assertGreaterEqual(len(text.splitlines()), 7)

    def test_cached_capability_lookups_and_diagnostics_consistency(self) -> None:
        spec = _styled_project(api_version=3)
        issues_a = diagnose_project(spec, revision=1)
        issues_b = diagnose_project(spec, revision=1)
        self.assertEqual(issues_a, issues_b)
        self.assertIn("text", known_property_names("button"))
        self.assertTrue(property_support("button", "text", generator="v3")["editable"])
        names = editable_property_names("button", generator="v3")
        names.add("__mutated_local__")
        self.assertNotIn("__mutated_local__", editable_property_names("button", generator="v3"))

    def test_v2_and_v3_parity_with_shared_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_v2 = Path(td) / "v2"
            spec = _styled_project(api_version=2)
            generate_v2(spec, out_v2)
            page_c = (out_v2 / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
            self.assertIn("static const lv_style_const_prop_t ui_style_", page_c)
            self.assertIn("static LV_STYLE_CONST_INIT(ui_style_", page_c)

    def test_v3_const_styles_compile_against_bundled_lvgl95(self) -> None:
        root = Path(__file__).resolve().parents[2]
        runtime_candidates = [
            root / "build" / "windows" / "dist" / "LVGLGui" / "runtime",
            root / "build" / "release-src" / "runtime",
        ]
        lvgl9 = next((rt / "lvgl-9.5.0" for rt in runtime_candidates if (rt / "lvgl-9.5.0").is_dir()), None)
        clang = None
        for rt in runtime_candidates:
            matches = sorted((rt / "toolchain").glob("llvm-mingw*/bin/clang.exe")) if (rt / "toolchain").is_dir() else []
            if matches:
                clang = matches[0]
                break
        if lvgl9 is None or clang is None:
            self.skipTest("bundled LVGL 9.5 / clang not present in this checkout")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "v3_compile"
            generate_v3(_styled_project(api_version=3), out)
            lv_conf = Path(td) / "lv_conf.h"
            lv_conf.write_text("#define LV_CONF_INCLUDE_SIMPLE 1\n#define LV_COLOR_DEPTH 32\n", encoding="utf-8")
            for rel in ("pages/ui_page_home.c", "components/ui_component_status_badge.c"):
                cmd = [
                    str(clang),
                    "-fsyntax-only",
                    "-std=c99",
                    "-Wall",
                    "-Wextra",
                    "-Wno-unused-parameter",
                    "-DLV_CONF_INCLUDE_SIMPLE",
                    f"-I{td}",
                    f"-I{lvgl9.parent}",
                    f"-I{lvgl9}",
                    f"-I{out}",
                    f"-I{out / 'pages'}",
                    f"-I{out / 'components'}",
                    f"-I{out / 'router'}",
                    f"-I{out / 'data'}",
                    str(out / rel),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, f"clang failed on {rel}:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
