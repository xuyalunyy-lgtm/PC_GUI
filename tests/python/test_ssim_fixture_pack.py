#!/usr/bin/env python3
"""SSIM fixture 包元数据 / 可选像素验收。"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class SsimFixturePackTests(unittest.TestCase):
    TEST_SUITES = {
        "test_optional_ssim_pack_smoke": "e2e",
        "test_gif_fixture_wasm_frames_follow_gif_timeline": "integration",
        "test_lvgl8_gif_first_frame_is_static": "integration",
    }

    def test_fixture_catalog_thresholds(self) -> None:
        from preview_wasm.fixtures.pack import all_fixtures, build_program

        fixtures = all_fixtures()
        ids = {item.id for item in fixtures}
        self.assertEqual(
            ids,
            {"dark_cjk", "flex_grid", "multi_component", "states", "focused", "gif_animated", "failure_paths"},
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

    def test_gif_fixture_wasm_frames_follow_gif_timeline(self) -> None:
        from infrastructure.lvgl_simulator import find_embedded_runtime
        from preview_wasm.fixtures.pack import build_program, fixture_gif_animated
        from preview_wasm.verify_fixture_pack import _capture_wasm, check_gif_frames, find_node, fixture_asset_dir

        node = find_node(find_embedded_runtime() or {})
        if node is None or not (ROOT / "preview_wasm" / "dist" / "lvgl_preview.wasm").is_file():
            self.skipTest("Node and preview_wasm/dist are required")
        fixture = fixture_gif_animated()
        self.assertFalse(fixture.masks)
        program = build_program(fixture)
        asset_dir = fixture_asset_dir(program)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            frames = _capture_wasm(fixture, program, root / "wasm.rgba", node, asset_dir)
            self.assertEqual(sorted(frames), list(fixture.checkpoints_ms))
            check_gif_frames(fixture, program, frames, asset_dir, "wasm")
            # Each checkpoint must show its own frame, not just some GIF pixels.
            times = sorted(frames)
            shifted = {at: frames[later] for at, later in zip(times, times[1:])}
            with self.assertRaisesRegex(AssertionError, "should show GIF frame"):
                check_gif_frames(fixture, program, shifted, asset_dir, "wasm")
            # Without an asset directory the capture fails instead of drawing an empty widget.
            program_path = root / "program.json"
            program_path.write_text(json.dumps(program), encoding="utf-8")
            completed = subprocess.run(
                [str(node), str(ROOT / "preview_wasm" / "tests" / "capture_program.mjs"),
                 str(program_path), str(root / "no_assets.rgba")],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
            )
            self.assertEqual(completed.returncode, 3, completed.stdout + completed.stderr)
            self.assertIn("ASSET_LOAD_FAILED", completed.stderr)
            self.assertFalse((root / "no_assets.rgba").exists())

    def test_lvgl8_gif_first_frame_is_static(self) -> None:
        from infrastructure.lvgl_simulator import find_embedded_runtime
        from preview_wasm.fixtures.pack import build_program, fixture_gif_animated
        from preview_wasm.verify_fixture_pack import _capture_wasm, find_node, fixture_asset_dir

        node = find_node(find_embedded_runtime("8.4.0") or {})
        if node is None:
            self.skipTest("Node is required")
        fixture = fixture_gif_animated()
        program = build_program(fixture, release="8.4.0")
        asset_dir = fixture_asset_dir(program)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            animated = _capture_wasm(fixture, program, root / "animated.rgba", node, asset_dir)
            self.assertNotEqual(animated[100].read_bytes(), animated[370].read_bytes())
            for op in program["ops"]:
                if op["op"] == "load_image":
                    op["first_frame"] = True
            still = _capture_wasm(fixture, program, root / "static.rgba", node, asset_dir)
            for path in still.values():
                self.assertEqual(path.read_bytes(), animated[100].read_bytes())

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
