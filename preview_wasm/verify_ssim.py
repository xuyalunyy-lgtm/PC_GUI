#!/usr/bin/env python3
"""运行 Native/WASM 固定帧并生成 SSIM 诊断产物。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image

from infrastructure.lvgl_simulator import find_embedded_runtime
from preview_wasm.ssim import compare_screenshots


def verify(release: str = "9.5.0") -> dict:
    profile = find_embedded_runtime(release)
    if not profile:
        raise RuntimeError(f"LVGL {release} SDK missing")
    cmake = str(profile["cmake"])
    ninja = str(profile["ninja"])
    compiler = str(profile["compiler"])
    lvgl = str(profile["lvgl_root"])
    build = HERE / "native-build" / release
    subprocess.check_call([
        cmake, "-S", str(HERE / "tests"), "-B", str(build), "-G", "Ninja",
        f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}",
        f"-DCMAKE_C_COMPILER={Path(compiler).as_posix()}",
        f"-DPREVIEW_RELEASE={release}", f"-DLVGL_DIR={Path(lvgl).as_posix()}", "-DCMAKE_BUILD_TYPE=Release",
    ])
    subprocess.check_call([cmake, "--build", str(build), "--target", "preview_native_capture", "--parallel", "4"])
    executable = next(build.rglob("preview_native_capture.exe"))
    artifacts = ROOT / "artifacts" / "preview_consistency" / "smoke" / release
    artifacts.mkdir(parents=True, exist_ok=True)
    native_raw = artifacts / "native.rgba"
    wasm_raw = artifacts / "wasm.rgba"
    subprocess.check_call([str(executable), str(native_raw)])
    node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
    if not node.is_file():
        node = Path(profile["font_node"])
    subprocess.check_call([str(node), str(HERE / "tests" / "capture.mjs"), str(wasm_raw), release])
    expected = 160 * 80 * 4
    if native_raw.stat().st_size != expected or wasm_raw.stat().st_size != expected:
        raise RuntimeError("Native/WASM framebuffer 尺寸不正确")
    native_png = artifacts / "native-source.png"
    wasm_png = artifacts / "wasm-source.png"
    Image.frombytes("RGBA", (160, 80), native_raw.read_bytes()).save(native_png)
    Image.frombytes("RGBA", (160, 80), wasm_raw.read_bytes()).save(wasm_png)
    result = compare_screenshots(native_png, wasm_png, artifacts / "report", threshold=0.98)
    if not result["passed"]:
        raise RuntimeError(f"Native/WASM SSIM {result['ssim']:.6f} < 0.98")
    print(f"LVGL {release} Native/WASM SSIM: {result['ssim']:.6f}")
    return result


if __name__ == "__main__":
    for version in ("8.4.0", "9.5.0"):
        verify(version)
