#!/usr/bin/env python3
"""24 类控件同屏 Native/WASM 固定帧 SSIM 验证。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image

from infrastructure.lvgl_simulator import find_embedded_runtime
from preview_wasm.fixtures.all_widgets import (
    SCREEN_H,
    SCREEN_W,
    build_all_widgets_program,
    emit_native_capture_c,
)
from preview_wasm.ssim import compare_screenshots
from preview_wasm.verify_fixture_pack import fixture_asset_dir


def verify_all_widgets(*, threshold: float = 0.98) -> dict:
    profile = find_embedded_runtime() or {}
    if not profile:
        raise RuntimeError("embedded runtime missing")
    cmake = str(profile["cmake"])
    ninja = str(profile["ninja"])
    compiler = str(profile["compiler"])
    lvgl = str(profile["lvgl_root"])

    program = build_all_widgets_program(generation=1)
    asset_dir = fixture_asset_dir(program)
    artifacts = ROOT / "artifacts" / "preview_consistency" / "all_widgets"
    artifacts.mkdir(parents=True, exist_ok=True)
    program_path = artifacts / "preview_program.json"
    program_path.write_text(json.dumps(program, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    gen_c = HERE / "tests" / "all_widgets_capture.gen.c"
    gen_c.write_text(emit_native_capture_c(program), encoding="utf-8", newline="\n")

    # Pass the selected SDK to the portable native capture target.
    build = HERE / "native-build-all-widgets"
    subprocess.check_call([
        cmake, "-S", str(build), "-B", str(build / "out"), "-G", "Ninja",
        f"-DLVGL_DIR={Path(lvgl).as_posix()}",
        f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}",
        f"-DCMAKE_C_COMPILER={Path(compiler).as_posix()}",
        "-DCMAKE_BUILD_TYPE=Release",
    ])
    subprocess.check_call([cmake, "--build", str(build / "out"), "--parallel"])
    executable = next((build / "out").rglob("preview_all_widgets_capture.exe"))

    native_raw = artifacts / "native.rgba"
    wasm_raw = artifacts / "wasm.rgba"
    subprocess.check_call([str(executable), str(native_raw)], env={**os.environ, "PREVIEW_ASSET_DIR": str(asset_dir)})

    node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
    if not node.is_file():
        node = Path(profile["font_node"])
    subprocess.check_call([
        str(node),
        str(HERE / "tests" / "capture_program.mjs"),
        str(program_path),
        str(wasm_raw),
        "--asset-dir",
        str(asset_dir),
    ])

    expected = SCREEN_W * SCREEN_H * 4
    if native_raw.stat().st_size != expected or wasm_raw.stat().st_size != expected:
        raise RuntimeError(
            f"framebuffer size mismatch: native={native_raw.stat().st_size} wasm={wasm_raw.stat().st_size} expected={expected}"
        )
    native_png = artifacts / "native-source.png"
    wasm_png = artifacts / "wasm-source.png"
    Image.frombytes("RGBA", (SCREEN_W, SCREEN_H), native_raw.read_bytes()).save(native_png)
    Image.frombytes("RGBA", (SCREEN_W, SCREEN_H), wasm_raw.read_bytes()).save(wasm_png)
    result = compare_screenshots(native_png, wasm_png, artifacts / "report", threshold=threshold)
    if not result["passed"]:
        raise RuntimeError(f"all-widgets Native/WASM SSIM {result['ssim']:.6f} < {threshold}")
    print(f"all-widgets Native/WASM SSIM: {result['ssim']:.6f}")
    return result


if __name__ == "__main__":
    verify_all_widgets()
