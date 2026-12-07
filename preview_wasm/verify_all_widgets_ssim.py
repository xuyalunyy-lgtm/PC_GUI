#!/usr/bin/env python3
"""24 类控件同屏 Native/WASM 固定帧 SSIM 验证。"""
from __future__ import annotations

import json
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


def verify_all_widgets(*, threshold: float = 0.98) -> dict:
    profile = find_embedded_runtime() or {}
    if not profile:
        raise RuntimeError("embedded runtime missing")
    cmake = str(profile["cmake"])
    ninja = str(profile["ninja"])
    compiler = str(profile["compiler"])
    lvgl = str(profile["lvgl_root"])

    program = build_all_widgets_program(generation=1)
    artifacts = ROOT / "artifacts" / "preview_consistency" / "all_widgets"
    artifacts.mkdir(parents=True, exist_ok=True)
    program_path = artifacts / "preview_program.json"
    program_path.write_text(json.dumps(program, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    gen_c = HERE / "tests" / "all_widgets_capture.gen.c"
    gen_c.write_text(emit_native_capture_c(program), encoding="utf-8", newline="\n")

    # Extend native test target via a one-off CMake build dir.
    build = HERE / "native-build-all-widgets"
    cmake_lists = build / "CMakeLists.txt"
    build.mkdir(parents=True, exist_ok=True)
    cmake_lists.write_text(
        f'''cmake_minimum_required(VERSION 3.20)
project(lvgl_preview_all_widgets C)
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(LV_BUILD_CONF_PATH "{(HERE / "lv_conf.h").as_posix()}" CACHE STRING "" FORCE)
add_subdirectory("{Path(lvgl).as_posix()}" "${{CMAKE_BINARY_DIR}}/lvgl")
add_executable(preview_all_widgets_capture "{gen_c.as_posix()}" "{(HERE / "kernel" / "preview_host.c").as_posix()}")
target_link_libraries(preview_all_widgets_capture PRIVATE lvgl)
target_include_directories(preview_all_widgets_capture PRIVATE "{(HERE / "kernel").as_posix()}" "{Path(lvgl).as_posix()}" "{(Path(lvgl) / "src").as_posix()}")
''',
        encoding="utf-8",
        newline="\n",
    )
    subprocess.check_call([
        cmake, "-S", str(build), "-B", str(build / "out"), "-G", "Ninja",
        f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}",
        f"-DCMAKE_C_COMPILER={Path(compiler).as_posix()}",
        "-DCMAKE_BUILD_TYPE=Release",
    ])
    subprocess.check_call([cmake, "--build", str(build / "out"), "--parallel"])
    executable = next((build / "out").rglob("preview_all_widgets_capture.exe"))

    native_raw = artifacts / "native.rgba"
    wasm_raw = artifacts / "wasm.rgba"
    subprocess.check_call([str(executable), str(native_raw)])

    node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
    if not node.is_file():
        node = Path(profile["font_node"])
    subprocess.check_call([
        str(node),
        str(HERE / "tests" / "capture_program.mjs"),
        str(program_path),
        str(wasm_raw),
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
