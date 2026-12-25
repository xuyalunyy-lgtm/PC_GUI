#!/usr/bin/env python3
"""End-to-end: subset bin → WASM load_font → non-empty framebuffer."""
from __future__ import annotations

import json
import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from infrastructure.lvgl_simulator import find_embedded_runtime, generate_preview_font_bins
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate


TEST_SUITE = "e2e"
ROOT = Path(__file__).resolve().parents[2]


class WasmLoadFontE2E(unittest.TestCase):
    def test_imported_ttf_otf_match_device_subsets_at_each_bpp(self):
        profile = find_embedded_runtime("9.5.0") or {}
        sources = (ROOT / "runtime/lvgl-8.4.0/scripts/built_in_font/Montserrat-Medium.ttf",
                   ROOT / "fonts/SourceHanSansSC-Regular.otf")
        if not profile.get("font_node") or not all(p.is_file() for p in sources):
            self.skipTest("requires offline SDK font fixtures and lv_font_conv")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fonts").mkdir()
            assets = ProjectAssets(root / "images")
            frames = set()
            for font in sources:
                src = Path("fonts") / font.name
                shutil.copyfile(font, root / src)
                for bpp in (1, 2, 4):
                    with self.subTest(font=font.suffix, bpp=bpp):
                        spec = {"framework": "lvgl", "lvgl_version": "9", "initial_page": "main",
                                "screen": {"width": 160, "height": 48},
                                "project_font": {"source": src.as_posix(), "bpp": bpp, "characters": "0-9.%:-"},
                                "pages": [{"name": "main", "widgets": [{"id": "readout", "type": "label",
                                           "text": "0123456789.%:-", "width": 160, "height": 48}]}]}
                        device, preview = root / "device", root / "preview"
                        generate(spec, device, resources=assets)
                        bins = generate_preview_font_bins(spec, preview, profile, resources=assets)
                        self.assertEqual([(f["size"], f["bpp"]) for f in bins], [(14, bpp)])
                        manifests = [(out / "dependencies/fonts/ui_project_font.chars.txt").read_text("utf-8")
                                     for out in (device, preview)]
                        self.assertEqual(*[re.sub(r"# formats: .*\n", "", text) for text in manifests])
                        self.assertIn(hashlib.sha256(font.read_bytes()).hexdigest(), manifests[0])
                        self.assertEqual(re.findall(r"^U\+([0-9A-F]+)", manifests[0], re.M),
                                         [f"{ord(c):04X}" for c in "%-.0123456789:"])
                        source = (device / "dependencies/fonts/ui_project_font_14.c").read_text("utf-8")
                        self.assertRegex(source, rf"\.bpp\s*=\s*{bpp}\b")
                        blob = bins[0]["path"].read_bytes()
                        self.assertEqual(blob[4:8], b"head")
                        self.assertEqual((int.from_bytes(blob[14:16], "little"), blob[37]), (14, bpp))
                        program = emit_preview_program(lower_project(spec), fonts=bins)
                        path = preview / "program.json"
                        path.write_text(program.to_json(), "utf-8")
                        frame = preview / "frame.rgba"
                        run = subprocess.run([profile["font_node"], ROOT / "preview_wasm/tests/capture_program_fonts.mjs",
                                              path, frame, bins[0]["path"].parent], capture_output=True, timeout=30)
                        self.assertEqual(run.returncode, 0, run.stderr)
                        self.assertEqual(frame.stat().st_size, 160 * 48 * 4)
                        frames.add(hashlib.sha256(frame.read_bytes()).digest())
            self.assertEqual(len(frames), 6, "font changes must reach actual rendered glyphs")

    def test_chinese_subset_loads_in_wasm(self) -> None:
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                self._chinese_subset(release)

    def _chinese_subset(self, release: str) -> None:
        profile = find_embedded_runtime(release) or {}
        node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
        if not node.is_file():
            node = Path(str(profile.get("font_node") or ""))
        wasm = ROOT / "preview_wasm" / "dist" / ("lvgl8" if release == "8.4.0" else "") / "lvgl_preview.wasm"
        if not node.is_file() or not wasm.is_file():
            self.skipTest("node/wasm runtime missing")

        spec = {
            "project": "font_probe",
            "framework": "lvgl",
            "lvgl_version": release[0],
            "screen": {"width": 320, "height": 80},
            "pages": [{
                "name": "main",
                "widgets": [
                    {"id": "t", "type": "label", "text": "基础交互控件", "x": 8, "y": 8, "width": 300, "height": 32},
                    {"id": "b", "type": "button", "text": "进入编辑", "x": 8, "y": 44, "width": 120, "height": 28},
                ],
            }],
        }
        with tempfile.TemporaryDirectory(prefix="preview_font_e2e_") as tmp:
            cache = Path(tmp)
            fonts = generate_preview_font_bins(spec, cache, profile)
            self.assertTrue(fonts)
            program = emit_preview_program(
                lower_project(spec),
                generation=1,
                fonts=[{"size": f["size"], "asset": f["asset"], "family": "cjk"} for f in fonts],
            )
            program_path = cache / "program.json"
            program_path.write_text(json.dumps({**program.to_dict(), "lvgl_release": release}, ensure_ascii=False, indent=2), encoding="utf-8")
            rgba_path = cache / "wasm.rgba"
            font_dir = (cache / "dependencies" / "fonts").resolve()
            js = ROOT / "preview_wasm" / "tests" / "capture_program_fonts.mjs"
            result = subprocess.run(
                [str(node), str(js), str(program_path), str(rgba_path), str(font_dir)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr or result.stdout)
            self.assertEqual(rgba_path.stat().st_size, 320 * 80 * 4)
            data = rgba_path.read_bytes()
            self.assertTrue(any(b != 0 for b in data[::4]))


if __name__ == "__main__":
    unittest.main()
