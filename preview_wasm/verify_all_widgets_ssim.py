#!/usr/bin/env python3
"""双版本全控件同屏 Native/WASM 固定帧 SSIM 验证。"""
from __future__ import annotations

import argparse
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
)
from preview_wasm.ssim import compare_screenshots
from preview_wasm.fixtures.pack import SsimFixture
from preview_wasm.verify_fixture_pack import _capture_native, _capture_wasm, _node, fixture_asset_dir


def verify_all_widgets(*, threshold: float = 0.98, release: str = "9.5.0") -> dict:
    profile = find_embedded_runtime(release)
    if not profile:
        raise RuntimeError(f"LVGL {release} SDK missing")
    program = build_all_widgets_program(generation=1, release=release)
    asset_dir = fixture_asset_dir(program)
    artifacts = ROOT / "artifacts" / "preview_consistency" / "all_widgets" / release
    artifacts.mkdir(parents=True, exist_ok=True)
    fixture = SsimFixture("all_widgets", "全控件", "normal", threshold, 32, (SCREEN_W, SCREEN_H), {})
    native_raw = artifacts / "native.rgba"
    wasm_raw = artifacts / "wasm.rgba"
    _capture_wasm(fixture, program, wasm_raw, _node(profile), asset_dir)
    _capture_native(fixture, program, native_raw, profile, asset_dir)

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
    print(f"LVGL {release} all-widgets Native/WASM SSIM: {result['ssim']:.6f}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", choices=("8.4.0", "9.5.0"))
    args = parser.parse_args()
    for version in ([args.release] if args.release else ("8.4.0", "9.5.0")):
        verify_all_widgets(release=version)
