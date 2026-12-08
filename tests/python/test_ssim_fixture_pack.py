#!/usr/bin/env python3
"""SSIM fixture 包元数据 / 可选像素验收。"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class SsimFixturePackTests(unittest.TestCase):
    TEST_SUITES = {"test_optional_ssim_pack_smoke": "e2e"}

    def test_fixture_catalog_thresholds(self) -> None:
        from preview_wasm.fixtures.pack import all_fixtures, build_program

        fixtures = all_fixtures()
        ids = {item.id for item in fixtures}
        self.assertEqual(
            ids,
            {"dark_cjk", "flex_grid", "multi_component", "states", "focused", "gif_masked", "failure_paths"},
        )
        for item in fixtures:
            program = build_program(item)
            self.assertEqual(program["screen"]["width"], item.screen[0])
            self.assertEqual(program["screen"]["height"], item.screen[1])
            self.assertGreater(len(program["ops"]), 0)
            meta = program["_fixture"]
            self.assertEqual(meta["id"], item.id)
            if item.category == "dark_cjk":
                self.assertLessEqual(item.threshold, 0.97)
            elif item.category != "failure":
                self.assertGreaterEqual(item.threshold, 0.98)

    def test_optional_ssim_pack_smoke(self) -> None:
        if os.environ.get("RUN_SSIM_FIXTURES", "").strip() not in {"1", "true", "yes"}:
            self.skipTest("设置 RUN_SSIM_FIXTURES=1 以运行完整 SSIM fixture 包")
        from preview_wasm.verify_fixture_pack import verify_pack

        wasm_only = os.environ.get("SSIM_WASM_ONLY", "").strip() in {"1", "true", "yes"}
        results = verify_pack(with_native=not wasm_only)
        self.assertTrue(results)
        self.assertTrue(all(item.get("passed") for item in results))


class V3QualityReportTests(unittest.TestCase):
    def test_v3_writes_quality_artifacts(self) -> None:
        import tempfile

        from codegen.v3.generate_v3 import generate_v3

        spec = {
            "project": "quality_demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "generator_api_version": 3,
            "screen": {"width": 240, "height": 160},
            "pages": [
                {
                    "name": "main",
                    "widgets": [
                        {"id": "t", "type": "label", "text": "hi", "x": 8, "y": 8, "width": 100, "height": 24},
                        {"id": "orphan_page_btn", "type": "button", "text": "x", "x": 8, "y": 40, "width": 60, "height": 28},
                    ],
                },
                {"name": "ghost", "widgets": []},
            ],
            "initial_page": "main",
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "gen"
            paths = generate_v3(spec, out)
            names = {path.name for path in paths}
            self.assertIn("ui_warnings.json", names)
            self.assertIn("ui_budget_report.json", names)
            self.assertIn("ui_source_map.json", names)
            warnings = (out / "ui_warnings.json").read_text(encoding="utf-8")
            self.assertIn("unreachable_page", warnings)
            budget = (out / "ui_budget_report.json").read_text(encoding="utf-8")
            self.assertIn("rom_estimate_bytes", budget)
            source_map = (out / "ui_source_map.json").read_text(encoding="utf-8")
            self.assertIn("dsl_path", source_map)
            source_payload = json.loads(source_map)
            self.assertTrue(source_payload["entries"])
            self.assertGreater(source_payload["entries"][0]["end_line"], 0)
            generated_c = (out / source_payload["entries"][0]["file"]).read_text(encoding="utf-8")
            self.assertIn("@ui-source", generated_c)


if __name__ == "__main__":
    unittest.main()
