"""Compare a copied v2 firmware UI to the corresponding WASM frame on both SDKs."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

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


def panel(release: str) -> dict:
    return {
        "project": "preview_panel", "schema_version": 2, "framework": "lvgl",
        "lvgl_release": release, "lvgl_version": TARGETS[release].major, "generator_api_version": 2,
        "screen": {"width": 480, "height": 320}, "initial_page": "home",
        "pages": [
            {"name": "home", "widgets": [
                {"id": "title", "type": "label", "text": "设备参数", "x": 16, "y": 12, "width": 180, "height": 30},
                {"id": "level", "type": "slider", "x": 24, "y": 64, "width": 180, "height": 12,
                 "min_value": 0, "max_value": 100, "value": 50},
                {"id": "power", "type": "switch", "x": 24, "y": 120, "width": 50, "height": 26, "checked": True},
                {"id": "icon", "type": "image", "x": 280, "y": 24, "width": 64, "height": 64, "asset": "placeholder.png"},
                {"id": "save", "type": "button", "x": 32, "y": 220, "width": 140, "height": 48, "text": "保存参数",
                 "style": {"bg_color": "#2266AA"},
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


def verify(release: str) -> dict:
    profile = find_embedded_runtime(release)
    if not profile:
        raise RuntimeError(f"LVGL {release} SDK missing")
    spec = panel(release)
    root = ROOT / "artifacts" / "preview_consistency" / "firmware" / release
    root.mkdir(parents=True, exist_ok=True)
    (root / "panel.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    assets = ProjectAssets(None)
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

    # Use the package's CMake sources, with no preview_host object or preview headers.
    conf = root / "lv_conf.h"
    config = ("#ifndef LV_CONF_H\n#define LV_CONF_H\n#define LV_COLOR_DEPTH 32\n"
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
    if f"LVGL {release} clicks=2" not in run.stdout:
        raise RuntimeError(run.stdout)
    fonts = generate_preview_font_bins(spec, root / "font-cache", profile)
    program = emit_preview_program(lower_project(spec), generation=1, page_name="home",
                                   fonts=[{key: entry[key] for key in ("asset", "size", "family") if key in entry}
                                          for entry in fonts]).to_dict()
    program["lvgl_release"] = release
    (root / "preview.json").write_text(json.dumps(program, ensure_ascii=False), encoding="utf-8")
    subprocess.run([profile["font_node"], ROOT / "preview_wasm/tests/capture_program.mjs",
                    "preview.json", "wasm.rgba", "--asset-dir", assets.bundled_dir,
                    "--font-dir", fonts[0]["path"].parent], cwd=root, check=True, timeout=30)
    for name in ("native", "wasm"):
        frame = Image.frombytes("RGBA", (480, 320), (root / f"{name}.rgba").read_bytes())
        if frame.getpixel((54, 240))[:3] != (34, 102, 170):
            raise AssertionError(f"{name}: missing blue Save button")
        # A small hidden child can pass the global SSIM threshold.
        child = frame.crop((308, 168, 372, 192)).convert("L")
        if child.getextrema()[0] > 100:
            raise AssertionError(f"{name}: missing text inside locked container")
        frame.save(root / f"{name}.png")
    result = compare_screenshots(root / "native.png", root / "wasm.png", root / "report", threshold=0.98)
    print(f"{run.stdout.strip()}  firmware/WASM SSIM {result['ssim']:.6f}")
    if not result["passed"]:
        raise AssertionError(f"LVGL {release} firmware/WASM comparison failed")
    return result


if __name__ == "__main__":
    for version in TARGETS:
        verify(version)
