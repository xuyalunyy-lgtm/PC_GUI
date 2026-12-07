#!/usr/bin/env python3
"""Static checks for preview_wasm/build.py output wiring."""
from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "preview_wasm"


class PreviewWasmBuildConfigTests(unittest.TestCase):
    def test_cmake_accepts_out_dir_variable(self) -> None:
        cmake = (HERE / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("PREVIEW_WASM_OUT_DIR", cmake)
        self.assertIn('RUNTIME_OUTPUT_DIRECTORY "${PREVIEW_WASM_OUT_DIR}"', cmake)
        self.assertNotIn('RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/dist"', cmake)

    def test_build_py_passes_out_dir_to_cmake(self) -> None:
        build_py = (HERE / "build.py").read_text(encoding="utf-8")
        self.assertIn("PREVIEW_WASM_OUT_DIR", build_py)
        self.assertIn("lvgl_preview_runtime.js", build_py)
        self.assertIn('runtime_out.name', build_py)

    def test_host_exports_adopt_generation(self) -> None:
        cmake = (HERE / "CMakeLists.txt").read_text(encoding="utf-8")
        header = (HERE / "kernel" / "preview_host.h").read_text(encoding="utf-8")
        runtime = (HERE / "js" / "lvgl_preview_runtime.js").read_text(encoding="utf-8")
        self.assertIn("_js_preview_host_adopt_generation", cmake)
        self.assertIn("preview_host_adopt_generation", header)
        self.assertIn("canIncremental", runtime)
        self.assertIn("AbortController", runtime)
        self.assertIn("classifyProgramUpdate", runtime)
        self.assertIn("getDiagnostics", runtime)
        self.assertIn("setPointer", runtime)
        self.assertIn("_js_preview_host_set_pointer", cmake)
        self.assertIn("preview_host_set_pointer", header)
        self.assertIn("preview_host_poll_event", header)
        self.assertIn("_js_preview_host_get_text", cmake)
        self.assertIn("preview_host_get_text", header)
        self.assertIn("getText", runtime)


if __name__ == "__main__":
    unittest.main()
