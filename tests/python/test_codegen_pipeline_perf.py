#!/usr/bin/env python3
"""Tests for unified codegen pipeline, v3/v4 ROM const styles, warm mtime stability, and perf caches."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from application.editor_capabilities import editable_property_names, known_property_names, property_support
from application.project_diagnostics import diagnose_project
from application.resource_budget import resource_report
from codegen.cwriter import CWriter
from codegen.generate_v2 import generate_v2
from codegen.pipeline import emit_const_style_tables, format_line_array_json
from codegen.v3.generate_v3 import generate_v3
from codegen.v4.generate_v4 import generate_v4
from infrastructure.project_assets import ProjectAssets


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
                spec = _styled_project(api_version=api)
                rule = {"part": "knob", "state": "focused", "props": {"bg_color": "#3476A0"}}
                indicator = {"part": "indicator", "state": "default", "props": {"bg_color": "#3476A0"}}
                for scope in [*spec["pages"], *spec["components"]]:
                    scope["widgets"].append({"id": "dial", "type": "slider", "styles": [rule, indicator],
                                             "animation": {"value_ms": 100}})
                gen_fn(spec, out)
                page_c = (out / "pages" / "ui_page_home.c").read_text(encoding="utf-8")
                comp_c = (out / "components" / "ui_component_status_badge.c").read_text(encoding="utf-8")

                other = (out / "pages/ui_page_details.c").read_text("utf-8")
                shared = (out / "ui_styles.c").read_text("utf-8")
                header = (out / "ui_styles.h").read_text("utf-8")
                symbol, = re.findall(r"&(\w+), LV_PART_KNOB \| LV_STATE_FOCUSED", comp_c)
                track, = re.findall(r"&(\w+), LV_PART_INDICATOR\)", comp_c)
                self.assertNotEqual(symbol, track)
                for src in (page_c, comp_c, other):
                    self.assertIn("&" + symbol, src)
                    self.assertIn("&" + track, src)
                    self.assertNotIn("lv_style_const_prop_t", src)
                    self.assertNotIn("lv_style_init(", src)
                    self.assertNotIn("ui_styles_init(", src)

                self.assertIn(f"extern const lv_style_t {symbol};", header)
                self.assertEqual(shared.count(f"LV_STYLE_CONST_INIT({symbol},"), 1)
                # Five pooled styles plus the shared label-centering style.
                self.assertEqual(shared.count("LV_STYLE_CONST_INIT("), 6)
                self.assertEqual(shared.count("LV_STYLE_CONST_INIT(ui_style_center,"), 1)
                exported = json.loads((out / "ui_budget_report.json").read_bytes())["styles"]
                panel = resource_report(spec, ProjectAssets())["styles"]
                self.assertEqual(exported, {key: panel[key] for key in exported})
                self.assertEqual(exported["dynamic_inline"], 3)
                self.assertEqual(exported["const_heap"], 0)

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
            styles_c = (out_v2 / "ui_styles.c").read_text(encoding="utf-8")
            self.assertIn('#include "ui_styles.h"', page_c)
            self.assertIn("static const lv_style_const_prop_t ui_style_", styles_c)
            self.assertIn("LV_STYLE_CONST_INIT(ui_style_", styles_c)

    def test_v3_const_styles_compile_against_bundled_lvgl95(self) -> None:
        from application.compile_check import check_generated_c
        from infrastructure.lvgl_simulator import find_embedded_runtime
        if not find_embedded_runtime("9.5.0"):
            self.skipTest("bundled LVGL 9.5 / clang not present in this checkout")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "v3_compile"
            spec = _styled_project(api_version=3)
            generate_v3(spec, out)
            check_generated_c(out, spec)


if __name__ == "__main__":
    unittest.main()
