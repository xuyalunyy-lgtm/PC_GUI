#!/usr/bin/env python3
"""运行 SSIM fixture 包：WASM 捕获 +（可选）Native 对照。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image

from infrastructure.lvgl_simulator import find_embedded_runtime
from infrastructure.project_assets import ProjectAssets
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
# A GIF colour counts as shown once it covers this many pixels of the widget.
GIF_COLOUR_MIN_PIXELS = 16


def find_node(profile: dict[str, str]) -> Path | None:
    """The pinned embedded Node first; PATH or an activated emsdk serve WASM-only runs elsewhere."""
    candidates = (
        ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe",
        profile.get("font_node"),
        shutil.which("node"),
        os.environ.get("EMSDK_NODE"),
    )
    return next((Path(item) for item in candidates if item and Path(item).is_file()), None)


def _node(profile: dict[str, str]) -> Path:
    node = find_node(profile)
    if node is None:
        raise FileNotFoundError("未找到 Node（runtime/emsdk、font_node、PATH 或 EMSDK_NODE）")
    return node


def fixture_asset_dir(program: dict, *, require_all: bool = True) -> Path:
    """Resolve load_image assets as the app does; return the directory both captures read them from.

    A fixture has no project directory, so its images must be packaged builtins.
    """
    assets = ProjectAssets(None)
    for op in program["ops"]:
        if op["op"] != "load_image":
            continue
        path = assets.resolve(op["asset"])
        if path is None and not require_all:
            continue
        if path is None or path != assets.bundled_dir / op["asset"]:
            raise FileNotFoundError(f"image {op['asset']!r} is not a packaged image in {assets.bundled_dir}")
    return assets.bundled_dir


def _clear_frames(fixture: SsimFixture, out_rgba: Path) -> dict[int, Path]:
    """Frames both capture programs write, keyed by ms since apply; an earlier run's are deleted
    so that a capture which writes nothing cannot pass on old pixels."""
    if fixture.checkpoints_ms:
        frames = {at: out_rgba.with_name(f"{out_rgba.stem}_t{at}.rgba") for at in fixture.checkpoints_ms}
    else:
        frames = {fixture.tick_ms: out_rgba}
    for path in frames.values():
        path.unlink(missing_ok=True)
    return frames


def _capture_wasm(fixture: SsimFixture, program: dict, out_rgba: Path, node: Path, asset_dir: Path) -> dict[int, Path]:
    program_path = out_rgba.with_suffix(".json")
    program_path.write_text(json.dumps(program, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    frames = _clear_frames(fixture, out_rgba)
    command = [
        str(node),
        str(HERE / "tests" / "capture_program.mjs"),
        str(program_path),
        str(out_rgba),
        str(int(fixture.tick_ms)),
        "--asset-dir",
        str(asset_dir),
    ]
    if fixture.checkpoints_ms:
        command += ["--ticks", ",".join(str(at) for at in fixture.checkpoints_ms)]
    if fixture.tick_step_ms:
        command += ["--step", str(fixture.tick_step_ms)]
    subprocess.check_call(command, cwd=str(ROOT))
    return frames


def _capture_native(
    fixture: SsimFixture, program: dict, out_rgba: Path, profile: dict[str, str], asset_dir: Path
) -> dict[int, Path]:
    cmake = str(profile["cmake"])
    ninja = str(profile["ninja"])
    compiler = str(profile["compiler"])
    lvgl = str(profile["lvgl_root"])
    # All scenes share one LVGL build per release. Only the small capture program varies.
    release = program.get("lvgl_release", "9.5.0")
    build = HERE / "native-build-fixtures" / release
    build.mkdir(parents=True, exist_ok=True)
    gen_c = build / "capture.gen.c"
    gen_c.write_text(emit_native_capture_c(program), encoding="utf-8", newline="\n")
    cmake_lists = build / "CMakeLists.txt"
    cmake_lists.write_text(
        f'''cmake_minimum_required(VERSION 3.20)
project(lvgl_preview_fixture C)
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(LV_BUILD_CONF_PATH "{(HERE / "lv_conf.h").as_posix()}" CACHE STRING "" FORCE)
if("{release}" STREQUAL "8.4.0")
  set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
  set(LV_CONF_PATH "{(HERE / "lv_conf.h").as_posix()}" CACHE FILEPATH "" FORCE)
  add_compile_definitions(PREVIEW_LVGL8=1)
endif()
add_subdirectory("{Path(lvgl).as_posix()}" "${{CMAKE_BINARY_DIR}}/lvgl" EXCLUDE_FROM_ALL)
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
    subprocess.check_call([cmake, "--build", str(out_dir), "--parallel", "6"])
    executable = next(out_dir.rglob("preview_fixture_capture.exe"))
    frames = _clear_frames(fixture, out_rgba)
    subprocess.check_call([str(executable), str(out_rgba)], env={**os.environ, "PREVIEW_ASSET_DIR": str(asset_dir)})
    return frames


def _image_asset(program: dict, widget: str) -> str:
    handles = {op["handle"] for op in program["ops"] if op["op"] == "create" and op.get("object_id") == widget}
    assets = [op["asset"] for op in program["ops"] if op["op"] == "load_image" and op["handle"] in handles]
    if len(assets) != 1 or not assets[0].lower().endswith(".gif"):
        raise ValueError(f"GIF check {widget!r} does not name exactly one GIF image widget: {assets}")
    return assets[0]


def _screen_rect(program: dict, handle: int) -> tuple[int, int, int, int] | None:
    """Pixel rectangle of a widget placed directly on the screen; None when it is not that simple."""
    attach = next((op for op in program["ops"] if op["op"] == "attach" and op["handle"] == handle), None)
    geometry = next((op for op in program["ops"] if op["op"] == "set_geometry" and op["handle"] == handle), None)
    if attach is None or attach.get("parent") or geometry is None:
        return None
    parts = [geometry[key] for key in ("x", "y", "w", "h")]
    if any(part["kind"] != "px" for part in parts):
        return None
    x, y, w, h = (int(part.get("value") or 0) for part in parts)
    return x, y, w, h


def _check_masks(fixture: SsimFixture, program: dict) -> None:
    """SSIM copies masked pixels from Native into WASM, so a mask must not hide an image nothing else checks."""
    if not fixture.masks:
        return
    checked = {widget for widget, _ in fixture.gif_checks}
    widgets = {op["handle"]: op.get("object_id") for op in program["ops"] if op["op"] == "create"}
    for op in program["ops"]:
        if op["op"] != "load_image" or widgets.get(op["handle"]) in checked:
            continue
        rect = _screen_rect(program, op["handle"])
        if rect is None or any(
            rect[0] < mx + mw and mx < rect[0] + rect[2] and rect[1] < my + mh and my < rect[1] + rect[3]
            for mx, my, mw, mh in fixture.masks
        ):
            raise ValueError(
                f"{fixture.id}: a mask may hide image {widgets.get(op['handle'])!r} ({op['asset']}), "
                "which has no content check"
            )


def _display_rgb(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Reference colours after RGB565 quantization and the RGBA readback."""
    r, g, b = rgb
    return (r & 0xf8) | (r >> 5), (g & 0xfc) | (g >> 6), (b & 0xf8) | (b >> 5)


def gif_timeline(path: Path) -> tuple[list[int], list[set[tuple[int, int, int]]]]:
    """Frame delays of an endlessly looping GIF and, per frame, the colours no other frame contains."""
    with Image.open(path) as image:
        if image.info.get("loop") != 0:
            raise ValueError(f"{path.name}: the frame timeline check needs an endlessly looping GIF")
        durations: list[int] = []
        colours: list[set[tuple[int, int, int]]] = []
        for index in range(image.n_frames):
            image.seek(index)
            durations.append(int(image.info.get("duration") or 0))
            colours.append({_display_rgb(colour) for _, colour in image.convert("RGB").getcolors(image.width * image.height)})
    # LVGL 9.5 keeps the previous frame's delay while the last frame shows.
    if len(durations) < 2 or min(durations) <= 0 or durations[-1] != durations[-2]:
        raise ValueError(f"{path.name}: needs 2+ frames with positive delays and equal last two delays: {durations}")
    unique = [
        frame - set().union(*(other for j, other in enumerate(colours) if j != i))
        for i, frame in enumerate(colours)
    ]
    if not all(unique):
        raise ValueError(f"{path.name}: every frame needs a colour that no other frame has")
    return durations, unique


def expected_gif_frame(at_ms: int, durations: list[int]) -> int:
    elapsed = at_ms % sum(durations)
    for index, duration in enumerate(durations):
        if elapsed < duration:
            return index
        elapsed -= duration
    raise AssertionError("unreachable")


def check_gif_frames(fixture: SsimFixture, program: dict, frames: dict[int, Path], asset_dir: Path, label: str) -> None:
    """Each GIF check shows the frame its timeline expects at every checkpoint, and consecutive frames differ."""
    width, height = fixture.screen
    for widget, (x, y, w, h) in fixture.gif_checks:
        durations, unique = gif_timeline(asset_dir / _image_asset(program, widget))
        for at, path in sorted(frames.items()):
            image = Image.frombytes("RGBA", (width, height), path.read_bytes()).convert("RGB")
            counts = image.crop((x, y, x + w, y + h)).getcolors(w * h)
            shown = {colour for count, colour in counts if count >= GIF_COLOUR_MIN_PIXELS}
            want = expected_gif_frame(at, durations)
            missing = unique[want] - shown
            foreign = shown & set().union(*(colours for index, colours in enumerate(unique) if index != want))
            if missing or foreign:
                raise AssertionError(
                    f"{label} {fixture.id} at {at} ms: {widget!r} should show GIF frame {want}; "
                    f"missing colours {sorted(missing)}, colours of other frames {sorted(foreign)}"
                )
    times = sorted(frames)
    for before, after in zip(times, times[1:]):
        if frames[before].read_bytes() == frames[after].read_bytes():
            raise AssertionError(f"{label} {fixture.id}: frames at {before} and {after} ms are identical")


def _run_failure_fixture(fixture: SsimFixture, node: Path, release: str) -> dict:
    """缺资源软失败 + 旧 generation 丢弃。"""
    program = build_program(fixture, generation=2, release=release)
    script = HERE / "tests" / "failure_fixture_smoke.mjs"
    program_path = ARTIFACTS / release / fixture.id / "program.json"
    program_path.parent.mkdir(parents=True, exist_ok=True)
    program_path.write_text(json.dumps(program, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    asset_dir = fixture_asset_dir(program, require_all=False)
    result = subprocess.run(
        [str(node), str(script), str(program_path), "--asset-dir", str(asset_dir)],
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


def verify_fixture(fixture: SsimFixture, *, with_native: bool = True, release: str = "9.5.0") -> dict:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    profile = find_embedded_runtime(release) or {}
    node = _node(profile)
    wasm_dist = HERE / "dist" / ("lvgl8" if release == "8.4.0" else "") / "lvgl_preview.wasm"
    if not wasm_dist.is_file():
        raise FileNotFoundError("缺少 preview_wasm/dist；请先 python preview_wasm/build.py")

    if fixture.wasm_only:
        return _run_failure_fixture(fixture, node, release)

    program = build_program(fixture, generation=1, release=release)
    _check_masks(fixture, program)
    asset_dir = fixture_asset_dir(program)
    out_dir = ARTIFACTS / release / fixture.id
    out_dir.mkdir(parents=True, exist_ok=True)
    wasm_frames = _capture_wasm(fixture, program, out_dir / "wasm.rgba", node, asset_dir)
    width, height = fixture.screen
    expected = width * height * 4
    for path in wasm_frames.values():
        if path.stat().st_size != expected:
            raise RuntimeError(f"{fixture.id}: wasm rgba size {path.stat().st_size} != {expected}")
    check_gif_frames(fixture, program, wasm_frames, asset_dir, "wasm")

    suffixes = {at: f"_t{at}" if fixture.checkpoints_ms else "" for at in wasm_frames}
    if not with_native or not profile:
        for at, path in wasm_frames.items():
            Image.frombytes("RGBA", (width, height), path.read_bytes()).save(out_dir / f"wasm-source{suffixes[at]}.png")
        return {
            "passed": True,
            "fixture": fixture.id,
            "wasm_only_capture": True,
            "threshold": fixture.threshold,
        }

    native_frames = _capture_native(fixture, program, out_dir / "native.rgba", profile, asset_dir)
    for path in native_frames.values():
        if path.stat().st_size != expected:
            raise RuntimeError(f"{fixture.id}: native rgba size {path.stat().st_size} != {expected}")
    check_gif_frames(fixture, program, native_frames, asset_dir, "native")
    if fixture.focused_widget:
        for capture in (*native_frames.values(), *wasm_frames.values()):
            image = Image.frombytes("RGBA", (width, height), capture.read_bytes())
            colors = image.convert("RGB").getcolors(width * height)
            if not any(count >= 32 and color == _display_rgb((255, 0, 204)) for count, color in colors):
                raise AssertionError(f"{capture}: missing focused outline pixels")
    results = []
    for at in sorted(wasm_frames):
        name = fixture.id + suffixes[at]
        native_png = out_dir / f"native-source{suffixes[at]}.png"
        wasm_png = out_dir / f"wasm-source{suffixes[at]}.png"
        Image.frombytes("RGBA", (width, height), native_frames[at].read_bytes()).save(native_png)
        Image.frombytes("RGBA", (width, height), wasm_frames[at].read_bytes()).save(wasm_png)
        result = compare_screenshots(
            native_png,
            wasm_png,
            out_dir / f"report{suffixes[at]}",
            threshold=fixture.threshold,
            masks=list(fixture.masks),
        )
        if not result["passed"]:
            raise RuntimeError(f"{name} SSIM {result['ssim']:.6f} < {fixture.threshold}")
        print(f"{name}: SSIM {result['ssim']:.6f} (threshold {fixture.threshold})")
        results.append({**result, "at_ms": at})
    worst = min(results, key=lambda item: item["ssim"])
    return {**worst, "fixture": fixture.id, "category": fixture.category, "checkpoints": results}


def verify_pack(*, ids: list[str] | None = None, with_native: bool = True, release: str = "9.5.0") -> list[dict]:
    selected = [item for item in all_fixtures() if ids is None or item.id in ids]
    results = []
    for fixture in selected:
        results.append(verify_fixture(fixture, with_native=with_native, release=release))
    summary = ARTIFACTS / release / "summary.json"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", action="append", dest="ids", help="只跑指定 fixture id，可重复")
    parser.add_argument("--wasm-only", action="store_true", help="只捕获 WASM，不做 Native SSIM")
    parser.add_argument("--release", choices=("8.4.0", "9.5.0"))
    args = parser.parse_args(argv)
    with_native = not args.wasm_only and os.environ.get("SSIM_WASM_ONLY", "").strip() not in {"1", "true", "yes"}
    for release in ([args.release] if args.release else ("8.4.0", "9.5.0")):
        print(f"LVGL {release}")
        if with_native and not find_embedded_runtime(release):
            raise RuntimeError(f"LVGL {release} SDK missing")
        verify_pack(ids=args.ids, with_native=with_native, release=release)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
