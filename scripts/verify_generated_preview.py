"""Compile copied v2 firmware at 16/32 bits, then compare the RGB565 displays to WASM."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application.firmware_delivery import publish_firmware_delivery
from application.project_export import prepare_export
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from domain.lvgl_targets import TARGETS
from infrastructure.lvgl_simulator import find_embedded_runtime, generate_preview_font_bins
from infrastructure.project_assets import ProjectAssets
from infrastructure.publication import publish_files
from preview_wasm.ssim import compare_screenshots
from ui_productivity import generate, verify_source

ARTIFACTS = ROOT / "artifacts" / "rgb565-firmware"
BACKDROPS = (("dark", 256, "#101828"), ("light", 364, "#F0F4FC"))
FRAMES = ("", "_pressed", "_settings", "_returned")
TOP, BOTTOM = (241, 76, 33), (35, 173, 211)


def alpha_widgets(auto: bool):
    for name, x, color in BACKDROPS:
        yield {"id": name, "type": "container", "x": x, "y": 100, "width": 72, "height": 48,
               "style": {"bg_color": color, "radius": 12, "border_width": 0}}
        yield {"id": f"{name}_image", "type": "image", "asset": "stripe.png",
               "x": x + 10, "y": 110, "width": 31, "height": 17}
        if auto:
            yield {"id": f"{name}_solid", "type": "image", "asset": "solid.png",
                   "x": x + 10, "y": 130, "width": 31, "height": 11}


def panel_assets(root: Path, auto: bool) -> ProjectAssets:
    images = root / "images"
    images.mkdir(exist_ok=True)
    assets = ProjectAssets(images, legacy_dir=None)
    shutil.copyfile(assets.bundled_dir / "placeholder.png", images / "placeholder.png")
    stripe = Image.new("RGBA", (31, 17))
    for y in range(stripe.height):
        for x in range(stripe.width):
            alpha = 0 if x < 5 else 128 if x < 20 else 255
            stripe.putpixel((x, y), (*(TOP if y < 8 else BOTTOM), alpha))
    stripe.save(images / "stripe.png")
    if auto:
        solid = Image.new("RGB", (31, 11), TOP)
        solid.paste(BOTTOM, (0, 5, 31, 11))
        solid.save(images / "solid.png")
    return assets


def panel(release: str, auto: bool = False) -> dict:
    return {
        "project": "preview_panel", "schema_version": 2, "framework": "lvgl",
        **({"image_format": "auto"} if auto else {}),
        "lvgl_release": release, "lvgl_version": TARGETS[release].major, "generator_api_version": 2,
        "screen": {"width": 480, "height": 320}, "initial_page": "home",
        "pages": [
            {"name": "home", "widgets": [
                {"id": "title", "type": "label", "text": "设备参数", "x": 16, "y": 12, "width": 180, "height": 30},
                {"id": "level", "type": "slider", "x": 24, "y": 64, "width": 180, "height": 12,
                 "min_value": 0, "max_value": 100, "value": 50},
                {"id": "power", "type": "switch", "x": 24, "y": 120, "width": 50, "height": 26, "checked": True},
                {"id": "icon", "type": "image", "x": 280, "y": 24, "width": 64, "height": 64, "asset": "placeholder.png"},
                *alpha_widgets(auto),
                {"id": "save", "type": "button", "x": 32, "y": 220, "width": 140, "height": 48, "text": "保存参数",
                 "style": {"bg_color": "#2266AA", "radius": 12},
                 "styles": [{"part": "main", "state": "pressed", "props": {"bg_color": "#CC4422"}}],
                 "events": {"clicked": {"action": "callback", "name": "on_save"}}},
                {"id": "locked_box", "type": "container", "x": 300, "y": 160,
                 "width": 120, "height": 76, "locked": True},
                {"id": "status", "type": "label", "text": "运行", "parent": "locked_box",
                 "x": 8, "y": 8, "width": 64, "height": 24},
            ]},
            {"name": "settings", "widgets": [
                {"id": "back", "type": "button", "x": 16, "y": 16, "width": 90, "height": 36, "text": "返回",
                 "events": {"clicked": {"action": "back"}}},
            ]},
        ],
    }


def verify_auto_descriptors(ui: Path) -> dict:
    """Validate the copied C assets independently of the exporter's metadata."""
    descriptors = {}
    for name, fmt, h, size in (("solid", "RGB565", 11, 682), ("stripe", "RGB565A8", 17, 1581)):
        path = ui / "dependencies/lvgl_assets" / f"ui_img_{name}.c"
        text = path.read_text(encoding="utf-8")
        fields = {"cf": f"LV_COLOR_FORMAT_{fmt}", "w": 31, "h": h, "stride": 62, "data_size": size}
        for field, value in fields.items():
            if f".{field} = {value}," not in text:
                raise AssertionError(f"{path}: expected {field}={value}")
        descriptors[name] = {**fields, "path": path.relative_to(ui.parent).as_posix(),
                             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return descriptors


def verify(release: str, depth: int = 16, *, native_only: bool = False, auto: bool = False) -> dict:
    profile = find_embedded_runtime(release)
    if not profile:
        raise RuntimeError(f"LVGL {release} SDK missing")
    spec = panel(release, auto)
    root = ARTIFACTS / release / ("auto" if auto else "") / str(depth)
    root.mkdir(parents=True, exist_ok=True)
    (root / "panel.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    assets = panel_assets(root, auto)
    output = root / "generated"
    with prepare_export(output, spec, emit=lambda stage: generate(spec, stage, resources=assets),
                        verify=verify_source) as export:
        publish_files(export.files, output=output)
        delivery = publish_firmware_delivery(output, export)
        if not delivery.get("delivery_path"):
            raise RuntimeError(str(delivery))
    folder = Path(delivery["delivery_path"])
    ui = root / "ui"
    for src, dst in (("firmware", ui), ("board", ui), ("user_template", ui / "user")):
        shutil.copytree(folder / src, dst, dirs_exist_ok=True)
    descriptors = verify_auto_descriptors(ui) if auto else {}

    # Use the package's CMake sources, with no preview_host object or preview headers.
    conf = root / "lv_conf.h"
    # Exercise the v9 partial flush with two bytes of row padding for a 31 px RGB565 image.
    target = "#define LV_COLOR_16_SWAP 0" if release == "8.4.0" else "#define LV_DRAW_BUF_STRIDE_ALIGN 4"
    config = (f"#ifndef LV_CONF_H\n#define LV_CONF_H\n#define LV_COLOR_DEPTH {depth}\n"
              f"{target}\n"
              "#define LV_MEM_SIZE (8*1024*1024)\n#define LV_USE_FONT_COMPRESSED 1\n"
              "#define LV_USE_SNAPSHOT 1\n#endif\n")
    if not conf.exists() or conf.read_text(encoding="ascii") != config:
        conf.write_text(config, encoding="ascii")
    conf_key = "LV_CONF_PATH" if release == "8.4.0" else "LV_BUILD_CONF_PATH"
    (root / "CMakeLists.txt").write_text(f"""cmake_minimum_required(VERSION 3.20)
project(panel C CXX)
add_subdirectory("{Path(profile['lvgl_root']).as_posix()}" sdk EXCLUDE_FROM_ALL)
add_subdirectory(ui)
add_executable(panel "{(ROOT / 'tests/fixtures/generated_preview.c').as_posix()}")
target_compile_definitions(panel PRIVATE EXPECTED_COLOR_DEPTH={depth})
target_link_libraries(panel PRIVATE ui_generated)
""", encoding="utf-8")
    subprocess.run([profile["cmake"], "-S", ".", "-B", "build", "-G", "Ninja",
                    f"-DCMAKE_MAKE_PROGRAM={profile['ninja']}", f"-DCMAKE_C_COMPILER={profile['compiler']}",
                    f"-DCMAKE_CXX_COMPILER={Path(profile['compiler']).with_name('clang++.exe')}",
                    f"-D{conf_key}={conf.as_posix()}", "-DCONFIG_LV_BUILD_EXAMPLES=OFF",
                    "-DCONFIG_LV_BUILD_DEMOS=OFF"], check=True, cwd=root, timeout=120)
    subprocess.run([profile["cmake"], "--build", "build", "--target", "panel", "--parallel", "6"],
                   check=True, cwd=root, timeout=300)
    run = subprocess.run([root / "build/panel.exe", "native.rgba"], cwd=root, check=True,
                         capture_output=True, text=True, timeout=30)
    stride = 31 * (depth // 8)
    if release == "9.5.0":
        stride = (stride + 3) & ~3
    if f"LVGL {release} clicks=2 depth={depth} patch_stride={stride}" not in run.stdout:
        raise RuntimeError(run.stdout)
    print(run.stdout.strip(), "auto" if auto else "legacy", flush=True)
    result = {"firmware": run.stdout.strip(), "depth": depth, "release": release,
              "image_format": spec.get("image_format", "legacy"), "descriptors": descriptors,
              "native_sha256": hashlib.sha256((root / "build/panel.exe").read_bytes()).hexdigest()}
    try:
        result["frames"] = check_frames(root, "native", depth, auto)
        if depth == 16 and not native_only:
            compare_wasm(spec, root, assets, profile, result)
    except Exception as exc:
        result["error"] = str(exc)
        raise
    finally:
        result["passed"] = "error" not in result
        (root / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def display_color(rgb, depth):
    if depth == 32:
        return rgb
    r, g, b = rgb
    return (r & 248 | r >> 5, g & 252 | g >> 6, b & 248 | b >> 5)


def asset_color(rgb, depth, auto):
    if auto and depth == 32:
        # 9.5's RGB565 -> XRGB8888 software blender uses rounded channel scaling.
        r, g, b = rgb
        return ((r >> 3) * 2106 >> 8, (g >> 2) * 1037 >> 8, (b >> 3) * 2106 >> 8)
    return display_color(rgb, depth)


def check_frames(root: Path, renderer: str, depth: int, auto: bool = False) -> dict:
    samples = {}
    for suffix in FRAMES:
        name = renderer + suffix
        raw = (root / f"{name}.rgba").read_bytes()
        if len(raw) != 480 * 320 * 4:
            raise AssertionError(f"{name}: malformed RGBA buffer")
        frame = Image.frombytes("RGBA", (480, 320), raw)
        frame.save(root / f"{name}.png")
        probes = samples[suffix.lstrip("_") or "home"] = {}

        def probe(label, point, rgb, tolerance=0):
            actual = frame.getpixel(point)
            probes[label] = actual[:3]
            if actual[3] != 255 or any(abs(a - b) > tolerance for a, b in zip(actual, rgb)):
                raise AssertionError(f"{name}: {label} at {point}, got {actual}, expected {rgb} ±{tolerance}")

        if suffix == "_settings":
            probe("back", (28, 30), display_color((33, 150, 243), depth))
            probe("removed_button", (54, 240), display_color((245, 245, 245), depth))
            continue
        if suffix == "_pressed":
            # The default theme additionally darkens the pressed color on both SDKs.
            probe("pressed", (54, 240), (176, 58, 29), 8)
        else:
            probe("save", (54, 240), display_color((34, 102, 170), depth))
            probe("rounded_edge", (35, 223), (151, 181, 211), 8)
        # A small hidden child can pass the global SSIM threshold.
        child = frame.crop((308, 168, 372, 192)).convert("L")
        if child.getextrema()[0] > 100:
            raise AssertionError(f"{name}: missing text inside locked container")
        for key, x, hex_color in BACKDROPS:
            base = tuple(bytes.fromhex(hex_color[1:]))
            probe(f"{key}_transparent", (x + 11, 111), display_color(base, depth))
            probe(f"{key}_outside", (x + 41, 126), display_color(base, depth))
            for y, color in ((110, TOP), (126, BOTTOM)):
                probe(f"{key}_opaque_{y}", (x + 40, y), asset_color(color, depth, auto))
                # Blend and quantization order differ between LVGL 8 and 9.
                source = asset_color(color, depth, auto) if depth == 32 else color
                half = tuple((a * 128 + b * 127) // 255 for a, b in zip(source, base))
                probe(f"{key}_half_{y}", (x + 17, y), half, 10 if depth == 16 else 2)
            if auto:
                probe(f"{key}_solid_top", (x + 10, 130), asset_color(TOP, depth, auto))
                probe(f"{key}_solid_bottom", (x + 40, 140), asset_color(BOTTOM, depth, auto))
                probe(f"{key}_below_solid", (x + 40, 141), display_color(base, depth))
    return samples


def compare_wasm(spec, root, assets, profile, result):
    fonts = generate_preview_font_bins(spec, root / "font-cache", profile)
    project = lower_project(spec)
    metadata = [{key: entry[key] for key in ("asset", "size", "family") if key in entry} for entry in fonts]
    program = emit_preview_program(project, generation=1, page_name="home", fonts=metadata).to_dict()
    settings = emit_preview_program(project, generation=2, page_name="settings", fonts=metadata).to_dict()
    settings["lvgl_release"] = program["lvgl_release"] = spec["lvgl_release"]
    program["_fixture"] = {"pointer_down": {"x": 54, "y": 240}, "navigate_to": settings}
    (root / "preview.json").write_text(json.dumps(program, ensure_ascii=False), encoding="utf-8")
    if spec.get("image_format") == "auto":
        images = [op for op in program["ops"] if op["op"] == "load_image"]
        if not images or any(op.get("pixel_format") != "auto" for op in images):
            raise AssertionError("The preview program did not forward automatic image formats")
    dist = ROOT / "preview_wasm/dist" / ("lvgl8" if spec["lvgl_release"] == "8.4.0" else "")
    result["wasm_sha256"] = hashlib.sha256((dist / "lvgl_preview.wasm").read_bytes()).hexdigest()
    subprocess.run([profile["font_node"], ROOT / "preview_wasm/tests/capture_program.mjs",
                    "preview.json", "wasm.rgba", "--asset-dir", assets.image_dir,
                    "--font-dir", fonts[0]["path"].parent], cwd=root, check=True, timeout=30)
    result["wasm_frames"] = check_frames(root, "wasm", 16, spec.get("image_format") == "auto")
    comparisons = result["comparisons"] = {}
    failures = []
    for suffix in FRAMES:
        name = suffix.lstrip("_") or "home"
        native, wasm = [root / f"{renderer}{suffix}.png" for renderer in ("native", "wasm")]
        report = root / f"report{suffix}"
        metrics = comparisons[name] = compare_screenshots(native, wasm, report, threshold=0.98)
        print(f"{result['firmware']} {result['image_format']} {name} firmware/WASM SSIM {metrics['ssim']:.6f}",
              flush=True)
        metrics["ssim_passed"] = metrics["passed"]
        metrics["probes_match"] = result["frames"][name] == result["wasm_frames"][name]
        if not metrics["ssim_passed"] or not metrics["probes_match"]:
            failures.append(f"{name}: firmware/WASM comparison failed")
        # Check entire local regions, including AA ramps and the row past each PNG.
        areas = {key: (x, 100, x + 72, 148) for key, x, _ in BACKDROPS}
        areas["button"] = (32, 220, 55, 266)
        areas["scaled_image"] = (280, 24, 344, 88)
        metrics["regions"] = {}
        with Image.open(native) as left, Image.open(wasm) as right:
            metrics["identical_rgba"] = left.tobytes() == right.tobytes()
            diff = ImageChops.difference(left.convert("RGB"), right.convert("RGB"))
            for label, area in areas.items():
                region = diff.crop(area)
                error = max(high for _, high in region.getextrema())
                changed = sum(n for n, rgb in region.getcolors(region.width * region.height) if any(rgb))
                metrics["regions"][label] = {"rect": area, "max_channel_error": error, "changed_pixels": changed}
                if error:
                    failures.append(f"{name}: firmware/WASM pixel mismatch inside {area} (max={error})")
        metrics["passed"] = (metrics["ssim_passed"] and metrics["probes_match"]
                             and not any(region["changed_pixels"] for region in metrics["regions"].values()))
        (report / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    if failures:
        raise AssertionError("\n".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-only", action="store_true", help="run the independent C checks without Node/WASM")
    parser.add_argument("--release", choices=TARGETS, help="limit to a single SDK")
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument("--auto-only", action="store_true", help="only run the LVGL 9.5 new-project auto case")
    cases.add_argument("--legacy-only", action="store_true", help="only run the original projects without image_format")
    options = parser.parse_args()
    if options.auto_only and options.release == "8.4.0":
        parser.error("automatic asset formats only apply to LVGL 9.5")
    if not options.auto_only:
        for version in (options.release,) if options.release else TARGETS:
            for bits in (16, 32):
                verify(version, bits, native_only=options.native_only)
    if not options.legacy_only and options.release != "8.4.0":
        for bits in (16, 32):
            verify("9.5.0", bits, native_only=options.native_only, auto=True)
