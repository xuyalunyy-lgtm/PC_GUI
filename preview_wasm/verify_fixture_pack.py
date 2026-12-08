#!/usr/bin/env python3
"""运行 SSIM fixture 包：WASM 捕获 +（可选）Native 对照。"""
from __future__ import annotations

import argparse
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
from preview_wasm.fixtures.all_widgets import emit_native_capture_c
from preview_wasm.fixtures.pack import SsimFixture, all_fixtures, build_program
from preview_wasm.ssim import compare_screenshots


ARTIFACTS = ROOT / "artifacts" / "preview_consistency" / "fixture_pack"
DIST_WHITELIST = (
    "lvgl_preview.js",
    "lvgl_preview.wasm",
    "lvgl_preview_runtime.js",
    "build-info.json",
    "THIRD_PARTY_LICENSES.txt",
)


def _node(profile: dict[str, str]) -> Path:
    node = ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe"
    if node.is_file():
        return node
    font_node = Path(str(profile.get("font_node") or ""))
    if font_node.is_file():
        return font_node
    raise FileNotFoundError("未找到 Node（runtime/emsdk 或 font_node）")


def _capture_wasm(fixture: SsimFixture, program: dict, out_rgba: Path, node: Path) -> None:
    program_path = out_rgba.with_suffix(".json")
    program_path.write_text(json.dumps(program, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tick = int(fixture.tick_ms)
    subprocess.check_call(
        [
            str(node),
            str(HERE / "tests" / "capture_program.mjs"),
            str(program_path),
            str(out_rgba),
            str(tick),
        ],
        cwd=str(ROOT),
    )


def _capture_native(fixture: SsimFixture, program: dict, out_rgba: Path, profile: dict[str, str]) -> None:
    cmake = str(profile["cmake"])
    ninja = str(profile["ninja"])
    compiler = str(profile["compiler"])
    lvgl = str(profile["lvgl_root"])
    build = HERE / "native-build-fixtures" / fixture.id
    build.mkdir(parents=True, exist_ok=True)
    gen_c = build / "capture.gen.c"
    gen_c.write_text(emit_native_capture_c(program), encoding="utf-8", newline="\n")
    cmake_lists = build / "CMakeLists.txt"
    cmake_lists.write_text(
        f'''cmake_minimum_required(VERSION 3.20)
project(lvgl_preview_fixture_{fixture.id} C)
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(LV_BUILD_CONF_PATH "{(HERE / "lv_conf.h").as_posix()}" CACHE STRING "" FORCE)
add_subdirectory("{Path(lvgl).as_posix()}" "${{CMAKE_BINARY_DIR}}/lvgl")
add_executable(preview_fixture_capture "{gen_c.as_posix()}" "{(HERE / "kernel" / "preview_host.c").as_posix()}")
target_link_libraries(preview_fixture_capture PRIVATE lvgl)
target_include_directories(preview_fixture_capture PRIVATE "{(HERE / "kernel").as_posix()}" "{Path(lvgl).as_posix()}" "{(Path(lvgl) / "src").as_posix()}")
''',
        encoding="utf-8",
        newline="\n",
    )
    out_dir = build / "out"
    subprocess.check_call([
        cmake, "-S", str(build), "-B", str(out_dir), "-G", "Ninja",
        f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}",
        f"-DCMAKE_C_COMPILER={Path(compiler).as_posix()}",
        "-DCMAKE_BUILD_TYPE=Release",
    ])
    subprocess.check_call([cmake, "--build", str(out_dir), "--parallel"])
    executable = next(out_dir.rglob("preview_fixture_capture.exe"))
    subprocess.check_call([str(executable), str(out_rgba)])


def _run_failure_fixture(fixture: SsimFixture, node: Path) -> dict:
    """缺资源软失败 + 旧 generation 丢弃。"""
    program = build_program(fixture, generation=2)
    script = HERE / "tests" / "failure_fixture_smoke.mjs"
    program_path = ARTIFACTS / fixture.id / "program.json"
    program_path.parent.mkdir(parents=True, exist_ok=True)
    program_path.write_text(json.dumps(program, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = subprocess.run(
        [str(node), str(script), str(program_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"failure fixture failed: {result.stderr or result.stdout}")
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    return {"passed": True, "wasm_only": True, **payload}


def verify_fixture(fixture: SsimFixture, *, with_native: bool = True) -> dict:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    profile = find_embedded_runtime() or {}
    node = _node(profile)
    wasm_dist = HERE / "dist" / "lvgl_preview.wasm"
    if not wasm_dist.is_file():
        raise FileNotFoundError("缺少 preview_wasm/dist；请先 python preview_wasm/build.py")

    if fixture.wasm_only:
        return _run_failure_fixture(fixture, node)

    program = build_program(fixture, generation=1)
    out_dir = ARTIFACTS / fixture.id
    out_dir.mkdir(parents=True, exist_ok=True)
    wasm_raw = out_dir / "wasm.rgba"
    _capture_wasm(fixture, program, wasm_raw, node)
    width, height = fixture.screen
    expected = width * height * 4
    if wasm_raw.stat().st_size != expected:
        raise RuntimeError(f"{fixture.id}: wasm rgba size {wasm_raw.stat().st_size} != {expected}")

    if not with_native or not profile:
        Image.frombytes("RGBA", (width, height), wasm_raw.read_bytes()).save(out_dir / "wasm-source.png")
        return {
            "passed": True,
            "fixture": fixture.id,
            "wasm_only_capture": True,
            "threshold": fixture.threshold,
        }

    native_raw = out_dir / "native.rgba"
    _capture_native(fixture, program, native_raw, profile)
    if native_raw.stat().st_size != expected:
        raise RuntimeError(f"{fixture.id}: native rgba size {native_raw.stat().st_size} != {expected}")
    if fixture.focused_widget:
        for capture in (native_raw, wasm_raw):
            image = Image.frombytes("RGBA", (width, height), capture.read_bytes())
            colors = image.convert("RGB").getcolors(width * height)
            if not any(count >= 32 and color == (255, 0, 204) for count, color in colors):
                raise AssertionError(f"{capture}: missing focused outline pixels")
    native_png = out_dir / "native-source.png"
    wasm_png = out_dir / "wasm-source.png"
    Image.frombytes("RGBA", (width, height), native_raw.read_bytes()).save(native_png)
    Image.frombytes("RGBA", (width, height), wasm_raw.read_bytes()).save(wasm_png)
    result = compare_screenshots(
        native_png,
        wasm_png,
        out_dir / "report",
        threshold=fixture.threshold,
        masks=list(fixture.masks),
    )
    result["fixture"] = fixture.id
    result["category"] = fixture.category
    if not result["passed"]:
        raise RuntimeError(
            f"{fixture.id} SSIM {result['ssim']:.6f} < {fixture.threshold}"
        )
    print(f"{fixture.id}: SSIM {result['ssim']:.6f} (threshold {fixture.threshold})")
    return result


def verify_pack(*, ids: list[str] | None = None, with_native: bool = True) -> list[dict]:
    selected = [item for item in all_fixtures() if ids is None or item.id in ids]
    results = []
    for fixture in selected:
        results.append(verify_fixture(fixture, with_native=with_native))
    summary = ARTIFACTS / "summary.json"
    summary.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", action="append", dest="ids", help="只跑指定 fixture id，可重复")
    parser.add_argument("--wasm-only", action="store_true", help="只捕获 WASM，不做 Native SSIM")
    args = parser.parse_args(argv)
    with_native = not args.wasm_only and os.environ.get("SSIM_WASM_ONLY", "").strip() not in {"1", "true", "yes"}
    verify_pack(ids=args.ids, with_native=with_native)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
