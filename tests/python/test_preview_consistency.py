#!/usr/bin/env python3
"""PreviewProgram / Native-WASM 覆盖与一致性测试。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import WidgetKind
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import PREVIEW_PROGRAM_VERSION, PREVIEW_WIDGET_CODES, emit_preview_program
from domain.layout_engine import resolve_page_layout
from preview_wasm.fixtures.all_widgets import (
    ALL_WIDGET_KINDS,
    build_all_widgets_dsl,
    build_all_widgets_program,
    emit_native_capture_c,
)
from preview_wasm.ssim import compare_screenshots, structural_similarity
from ui_productivity import WIDGET_TYPES, generate


ROOT = Path(__file__).resolve().parents[2]


class PreviewConsistencyScaffoldTests(unittest.TestCase):
    def test_capability_registry_covers_every_dsl_widget(self) -> None:
        self.assertEqual({kind.value for kind in DEFAULT_REGISTRY.kinds()}, set(WIDGET_TYPES))
        self.assertTrue({"spinbox", "line", "spangroup"}.issubset(ALL_WIDGET_KINDS))
        self.assertEqual(set(ALL_WIDGET_KINDS), set(WIDGET_TYPES))

    def test_preview_widget_codes_match_js_runtime(self) -> None:
        runtime = (ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js").read_text(encoding="utf-8")
        compressed = runtime.replace(" ", "").replace("\n", "")
        for kind, code in PREVIEW_WIDGET_CODES.items():
            self.assertIn(f"{kind}:{code}", compressed)
        self.assertEqual(PREVIEW_WIDGET_CODES[WidgetKind.LED.value], 23)

    def test_preview_handles_cover_layout_widgets(self) -> None:
        spec = {
            "project": "demo",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 200, "height": 120},
            "initial_page": "main",
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "root", "type": "container", "x": 0, "y": 0, "width": "100%", "height": "100%"},
                    {"id": "title", "type": "label", "parent": "root", "text": "Hi", "x": 8, "y": 8, "width": 80, "height": 20},
                ],
            }],
        }
        ir = lower_project(spec)
        program = emit_preview_program(ir)
        object_ids = {
            op["object_id"]
            for op in program.ops
            if op["op"] == "create" and op.get("object_id")
        }
        layout = resolve_page_layout(spec, "main")
        for wid in layout.widgets:
            self.assertIn(wid, object_ids)

    def test_runtime_js_protocol_version_matches_python(self) -> None:
        runtime = (ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js").read_text(encoding="utf-8")
        self.assertIn(f"PROTOCOL_VERSION = {PREVIEW_PROGRAM_VERSION}", runtime)
        self.assertIn("validateProgram", runtime)
        kernel = (ROOT / "preview_wasm" / "kernel" / "preview_host.h").read_text(encoding="utf-8")
        self.assertIn("preview_host_create_object", kernel)
        self.assertNotIn("preview_host_apply_op_json", kernel)

    def test_ssim_is_exact_for_identical_dark_frames(self) -> None:
        from PIL import Image

        image = Image.new("RGBA", (32, 24), (12, 18, 28, 255))
        self.assertAlmostEqual(structural_similarity(image, image.copy()), 1.0, places=8)

    def test_ssim_writes_diagnostics_for_visible_difference(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            native = root / "native-source.png"
            wasm = root / "wasm-source.png"
            Image.new("RGB", (32, 24), (20, 20, 20)).save(native)
            changed = Image.new("RGB", (32, 24), (20, 20, 20))
            for x in range(8, 24):
                for y in range(6, 18):
                    changed.putpixel((x, y), (220, 30, 30))
            changed.save(wasm)
            result = compare_screenshots(native, wasm, root / "report", threshold=0.98)
            self.assertFalse(result["passed"])
            self.assertLess(result["ssim"], 0.98)
            self.assertTrue((root / "report" / "difference.png").is_file())
            self.assertTrue((root / "report" / "metrics.json").is_file())


class AllWidgetsCoverageTests(unittest.TestCase):
    TEST_SUITES = {"test_all_widgets_native_wasm_ssim": "e2e"}

    def test_all_widgets_lower_and_preview_program(self) -> None:
        spec = build_all_widgets_dsl()
        types = {widget["type"] for widget in spec["pages"][0]["widgets"]}
        self.assertEqual(types, set(WIDGET_TYPES))
        ir = lower_project(spec)
        self.assertEqual(len(ir.pages[0].widgets), len(ALL_WIDGET_KINDS))
        program = build_all_widgets_program()
        self.assertEqual(program["version"], PREVIEW_PROGRAM_VERSION)
        object_ids = {
            op["object_id"]
            for op in program["ops"]
            if op["op"] == "create" and op.get("object_id")
        }
        for kind in ALL_WIDGET_KINDS:
            self.assertIn(f"w_{kind}", object_ids)
        create_ops = [op for op in program["ops"] if op["op"] == "create"]
        self.assertGreaterEqual(len(create_ops), len(ALL_WIDGET_KINDS))
        # Native C 生成器应覆盖 create/attach/geometry/commit。
        native_c = emit_native_capture_c(program)
        self.assertIn("preview_host_create_object", native_c)
        self.assertIn("preview_host_commit", native_c)
        self.assertIn(str(program["screen"]["width"]), native_c)

    def test_all_widgets_generate_v2_and_v3(self) -> None:
        from application.editor_core import ensure_placeholder_image

        ensure_placeholder_image()
        spec = build_all_widgets_dsl()
        with tempfile.TemporaryDirectory() as folder:
            out_v2 = Path(folder) / "v2"
            out_v3 = Path(folder) / "v3"
            generate(spec, out_v2)  # default remains v2
            generate(spec, out_v3, generator_api_version=3)
            self.assertTrue((out_v2 / "pages" / "ui_page_main.c").is_file())
            self.assertTrue((out_v3 / "pages" / "ui_page_main.c").is_file())
            self.assertTrue((out_v3 / "preview" / "preview_program.json").is_file())
            v3_program = json.loads((out_v3 / "preview" / "preview_program.json").read_text(encoding="utf-8"))
            ids = {op.get("object_id") for op in v3_program["ops"] if op.get("op") == "create"}
            for kind in ALL_WIDGET_KINDS:
                self.assertIn(f"w_{kind}", ids)
            # 旧路由 create API 仍在 v2；v3 使用 ui_project_init。
            v2_router = (out_v2 / "router" / "ui_router.c").read_text(encoding="utf-8")
            v3_router = (out_v3 / "router" / "ui_router.c").read_text(encoding="utf-8")
            self.assertIn("ui_router_create", v2_router)
            self.assertIn("ui_project_init", v3_router)
            self.assertNotIn("calloc", v3_router)

    def test_all_widgets_native_wasm_ssim(self) -> None:
        from infrastructure.lvgl_simulator import find_embedded_runtime

        if not find_embedded_runtime():
            self.skipTest("no embedded runtime")
        wasm = ROOT / "preview_wasm" / "dist" / "lvgl_preview.wasm"
        if not wasm.is_file():
            self.skipTest("preview wasm artifact missing")
        from preview_wasm.verify_all_widgets_ssim import verify_all_widgets

        result = verify_all_widgets(threshold=0.98)
        self.assertGreaterEqual(result["ssim"], 0.98)
        self.assertTrue(result["passed"])


if __name__ == "__main__":
    unittest.main()
