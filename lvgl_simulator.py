"""Build and run a local LVGL 9 Windows Driver simulator project."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ui_productivity import generate, normalize_project, validate_spec


LVGL9_SIMULATOR_TAG = "v9.5.0"
LVGL_GITHUB_URL = "https://github.com/lvgl/lvgl.git"
DOWNLOAD_HEADERS = {
    "User-Agent": "UI-Productivity-Tool/1.0 (+https://github.com)",
    "Accept": "application/octet-stream,application/zip;q=0.9,*/*;q=0.1",
}

# These are portable, pinned Windows x64 packages.  Keeping the versions here
# makes a simulator build reproducible and avoids modifying the user's PATH.
PORTABLE_TOOLCHAIN = {
    "cmake": {
        "version": "4.4.3",
        "url": "https://github.com/Kitware/CMake/releases/download/v4.4.3/cmake-4.4.3-windows-x86_64.zip",
        "directory": "cmake-4.4.3",
        "executable": "bin/cmake.exe",
    },
    "ninja": {
        "version": "1.13.2",
        "url": "https://github.com/ninja-build/ninja/releases/download/v1.13.2/ninja-win.zip",
        "directory": "ninja-1.13.2",
        "executable": "ninja.exe",
    },
    "compiler": {
        "version": "20260616",
        "url": "https://github.com/mstorsjo/llvm-mingw/releases/download/20260616/llvm-mingw-20260616-ucrt-x86_64.zip",
        "directory": "llvm-mingw-20260616-ucrt-x86_64",
        "executable": "bin/clang.exe",
    },
}


@dataclass(frozen=True)
class PreflightFinding:
    level: str
    message: str


@dataclass(frozen=True)
class SimulatorProject:
    root: Path
    generated_dir: Path
    build_dir: Path
    executable_name: str = "ui_lvgl_simulator.exe"


def _write_text_if_changed(path: Path, content: str) -> bool:
    """Avoid invalidating Ninja's dependency graph for unchanged inputs."""
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


def application_directory() -> Path:
    """Return the install directory, including a frozen application build."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_runtime_directory() -> Path:
    """Sidecar directory that a release package ships with the application."""
    return application_directory() / "runtime"


def runtime_profile_at(root: Path) -> dict[str, str]:
    """Discover a complete runtime directory without changing files."""
    root = root.resolve()
    lvgl = root / f"lvgl-{LVGL9_SIMULATOR_TAG.removeprefix('v')}"
    tools = root / "toolchain"
    paths = {
        "lvgl_root": lvgl,
        "cmake": tools / str(PORTABLE_TOOLCHAIN["cmake"]["directory"]) / str(PORTABLE_TOOLCHAIN["cmake"]["executable"]),
        "ninja": tools / str(PORTABLE_TOOLCHAIN["ninja"]["directory"]) / str(PORTABLE_TOOLCHAIN["ninja"]["executable"]),
        "compiler": tools / str(PORTABLE_TOOLCHAIN["compiler"]["directory"]) / str(PORTABLE_TOOLCHAIN["compiler"]["executable"]),
    }
    if not (paths["lvgl_root"] / "lvgl.h").is_file() or not all(path.is_file() for key, path in paths.items() if key != "lvgl_root"):
        return {}
    return {key: str(path) for key, path in paths.items()}


def find_embedded_runtime() -> dict[str, str]:
    """Discover a complete sidecar runtime without changing files."""
    return runtime_profile_at(bundled_runtime_directory())


def _tool_available(command: str) -> bool:
    return bool(command and (shutil.which(command) or Path(command).exists()))


def _download_zip(url: str, archive: Path) -> None:
    """Download a GitHub release archive and reject HTML/error responses early."""
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            if archive.exists():
                archive.unlink()
            request = urllib.request.Request(url, headers=DOWNLOAD_HEADERS)
            with urllib.request.urlopen(request, timeout=120) as response, archive.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            with archive.open("rb") as downloaded:
                if downloaded.read(4) != b"PK\x03\x04":
                    raise ValueError("下载内容不是 ZIP 文件")
            return
        except (OSError, ValueError) as exc:
            last_error = exc
            if archive.exists():
                archive.unlink()
    raise OSError(f"下载失败（已重试 3 次）: {last_error}")


def download_lvgl9(destination: Path, tag: str = LVGL9_SIMULATOR_TAG) -> tuple[Path, str]:
    """Fetch a pinned LVGL 9 release from GitHub without overwriting an existing SDK."""
    destination = destination.resolve()
    if (destination / "lvgl.h").is_file():
        return destination, "reuse"
    legacy_destination = destination.parent / f"lvgl-{tag.removeprefix('v')}"
    if (legacy_destination / "lvgl.h").is_file():
        return legacy_destination.resolve(), "reuse"
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f"目标目录非空，拒绝覆盖: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    git = shutil.which("git")
    if git:
        result = subprocess.run([git, "clone", "--depth", "1", "--branch", tag, LVGL_GITHUB_URL, str(destination)], capture_output=True, text=True)
        if result.returncode == 0 and (destination / "lvgl.h").is_file():
            return destination, "git"
        if destination.exists():
            shutil.rmtree(destination)
    archive_url = f"https://github.com/lvgl/lvgl/archive/refs/tags/{tag}.zip"
    archive = destination.parent / f"{destination.name}-{tag}.zip"
    try:
        _download_zip(archive_url, archive)
        with zipfile.ZipFile(archive) as bundle:
            extract_root = destination.parent.resolve()
            for item in bundle.infolist():
                target = (extract_root / item.filename).resolve()
                if not str(target).startswith(str(extract_root) + "\\") and target != extract_root:
                    raise ValueError("GitHub 压缩包包含不安全路径")
            bundle.extractall(extract_root)
            top_level = next((Path(item.filename).parts[0] for item in bundle.infolist() if item.filename), None)
        extracted = destination.parent / str(top_level)
        if not extracted.is_dir() or not (extracted / "lvgl.h").is_file():
            raise FileNotFoundError("下载的 LVGL 压缩包中未找到 lvgl.h")
        if extracted != destination:
            extracted.rename(destination)
        return destination, "zip"
    finally:
        if archive.exists():
            archive.unlink()


def _extract_zip(archive: Path, destination: Path, expected_file: str) -> None:
    """Safely unpack an archive into destination, accepting one top directory."""
    staging = destination.parent / f".{destination.name}.extracting"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive) as bundle:
            staging_root = staging.resolve()
            for item in bundle.infolist():
                target = (staging_root / item.filename).resolve()
                if not str(target).startswith(str(staging_root) + "\\") and target != staging_root:
                    raise ValueError("下载的工具链压缩包包含不安全路径")
            bundle.extractall(staging)
        source = staging
        if not (source / expected_file).is_file():
            children = [item for item in staging.iterdir() if item.is_dir()]
            if len(children) == 1 and (children[0] / expected_file).is_file():
                source = children[0]
        if not (source / expected_file).is_file():
            raise FileNotFoundError(f"工具链压缩包中未找到 {expected_file}")
        if destination.exists():
            raise FileExistsError(f"目标目录非空，拒绝覆盖: {destination}")
        shutil.move(str(source), str(destination))
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def download_portable_toolchain(destination: Path) -> tuple[dict[str, str], list[str]]:
    """Download or reuse portable CMake, Ninja and LLVM-MinGW.

    The return value is ready to merge into the simulator profile and a list
    describing whether each dependency was downloaded or reused.
    """
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    profile: dict[str, str] = {}
    status: list[str] = []
    for key, item in PORTABLE_TOOLCHAIN.items():
        target = destination / str(item["directory"])
        executable = target / str(item["executable"])
        if executable.is_file():
            profile[key] = str(executable)
            status.append(f"{key}: 已有缓存")
            continue
        if target.exists() and any(target.iterdir()):
            raise FileExistsError(f"工具链目录不完整，拒绝覆盖: {target}")
        archive = destination / f".{item['directory']}.zip"
        try:
            _download_zip(str(item["url"]), archive)
            _extract_zip(archive, target, str(item["executable"]))
            profile[key] = str(executable)
            status.append(f"{key}: 下载完成")
        finally:
            if archive.exists():
                archive.unlink()
    return profile, status


def prepare_embedded_runtime(destination: Path) -> tuple[dict[str, str], list[str]]:
    """Populate a distributable runtime directory with all simulator prerequisites."""
    destination = destination.resolve()
    lvgl, method = download_lvgl9(destination / f"lvgl-{LVGL9_SIMULATOR_TAG.removeprefix('v')}")
    tools, result = download_portable_toolchain(destination / "toolchain")
    profile = {"lvgl_root": str(lvgl), **tools}
    source = "已有缓存" if method == "reuse" else "下载完成"
    return profile, [f"lvgl: {source}", *result]


def _image_symbol(asset: str) -> str:
    import re
    return "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(asset).stem)


def preflight(spec: dict[str, Any], profile: dict[str, Any]) -> list[PreflightFinding]:
    """Check only local prerequisites; this function never changes files."""
    findings: list[PreflightFinding] = []
    try:
        validate_spec(spec)
    except ValueError as exc:
        return [PreflightFinding("错误", f"DSL 无效: {exc}")]
    project = normalize_project(spec)
    if project.get("framework") != "lvgl":
        findings.append(PreflightFinding("错误", "真实模拟器第一版仅支持 LVGL 项目"))
    if str(project.get("lvgl_version", "8")) != "9":
        findings.append(PreflightFinding("错误", "真实模拟器第一版仅支持 LVGL 9"))
    if profile.get("backend", "windows") != "windows":
        findings.append(PreflightFinding("错误", "当前实现仅支持 Windows Driver 后端"))
    lvgl_root = Path(str(profile.get("lvgl_root", "")))
    if not lvgl_root.is_dir() or not (lvgl_root / "lvgl.h").is_file():
        findings.append(PreflightFinding("错误", "LVGL 根目录无效：需要选择包含 lvgl.h 的 LVGL 9 源码目录"))
    cmake = str(profile.get("cmake", "cmake"))
    if not _tool_available(cmake):
        findings.append(PreflightFinding("错误", f"找不到 CMake: {cmake}"))
    compiler = str(profile.get("compiler", ""))
    if compiler and not _tool_available(compiler):
        findings.append(PreflightFinding("错误", f"找不到编译器: {compiler}"))
    ninja = str(profile.get("ninja", ""))
    if ninja and not _tool_available(ninja):
        findings.append(PreflightFinding("错误", f"找不到 Ninja: {ninja}"))
    assets_dir = Path(str(profile.get("assets_dir", "")))
    image_assets = [str(widget.get("asset")) for page in project["pages"] for widget in page.get("widgets", []) if widget.get("type") == "image"]
    if image_assets:
        if not assets_dir.is_dir():
            findings.append(PreflightFinding("错误", "项目使用图片：请配置已转换的 LVGL C 图片资源目录"))
        else:
            for asset in image_assets:
                symbol = _image_symbol(asset)
                if not (assets_dir / f"{symbol}.c").is_file():
                    findings.append(PreflightFinding("错误", f"缺少转换资源: {assets_dir / (symbol + '.c')}"))
    if not findings:
        findings.append(PreflightFinding("通过", "LVGL 9 Windows Driver 模拟器预检通过"))
    return findings


def _cmake_text(project: SimulatorProject, profile: dict[str, Any]) -> str:
    lvgl_root = Path(str(profile["lvgl_root"])).as_posix()
    assets_dir = Path(str(profile.get("assets_dir", ""))).as_posix()
    compiler_line = f'set(CMAKE_C_COMPILER "{Path(str(profile["compiler"])).as_posix()}")\n' if profile.get("compiler") and Path(str(profile["compiler"])).exists() else ""
    assets_glob = f'file(GLOB UI_ASSET_SOURCES "{assets_dir}/*.c")' if assets_dir else "set(UI_ASSET_SOURCES)"
    return f'''cmake_minimum_required(VERSION 3.20)
{compiler_line}project(ui_lvgl_simulator C)
set(LV_BUILD_CONF_PATH "${{CMAKE_CURRENT_SOURCE_DIR}}/lv_conf.h")
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "Simulator does not build LVGL demos" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "Simulator does not build LVGL examples" FORCE)
add_subdirectory("{lvgl_root}" lvgl_build)
file(GLOB UI_GENERATED_SOURCES "${{CMAKE_CURRENT_SOURCE_DIR}}/generated/*.c")
{assets_glob}
add_executable({project.executable_name[:-4]} simulator_main.c ${{UI_GENERATED_SOURCES}} ${{UI_ASSET_SOURCES}})
target_include_directories({project.executable_name[:-4]} PRIVATE "${{CMAKE_CURRENT_SOURCE_DIR}}/generated" "{assets_dir}")
target_link_libraries({project.executable_name[:-4]} PRIVATE lvgl)
'''


def simulator_memory_budget(width: int, height: int) -> int:
    """Return simulator heap bytes for double buffering plus GIF/layer headroom."""
    frame_bytes = max(1, int(width)) * max(1, int(height)) * 4  # XRGB/ARGB8888
    double_buffer_bytes = frame_bytes * 2
    # A third frame covers GIF decode/transform work; 2 MiB covers widgets,
    # styles and temporary layers on small screens.  Never use less than 4 MiB.
    return max(4 * 1024 * 1024, double_buffer_bytes + frame_bytes + 2 * 1024 * 1024)


def _lv_conf_text(width: int, height: int) -> str:
    frame_bytes = width * height * 4
    memory_bytes = simulator_memory_budget(width, height)
    return f'''#ifndef LV_CONF_H
#define LV_CONF_H
#define LV_USE_WINDOWS 1
#define LV_USE_OS LV_OS_WINDOWS
/* Generated from the configured {width} x {height} screen.
 * The heap covers two display buffers, one GIF/decode frame, and 2 MiB UI headroom. */
#define UI_SIMULATOR_FRAME_BYTES ({frame_bytes}U)
#define UI_SIMULATOR_DOUBLE_BUFFER_BYTES ({frame_bytes * 2}U)
#define LV_USE_STDLIB_MALLOC LV_STDLIB_BUILTIN
#define LV_MEM_SIZE ({memory_bytes}U)
#define LV_USE_GIF 1
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#endif
'''


def _main_text(project: dict[str, Any]) -> str:
    width, height = int(project["screen"]["width"]), int(project["screen"]["height"])
    return f'''#include <windows.h>
#include <stdio.h>
#include "lvgl.h"
#include "ui_router.h"

static void ui_simulator_write_diagnostics(ui_router_t *router) {{
    FILE *file = fopen("diagnostic.log", "w");
    if (!file) return;
    lv_obj_t *page = ui_router_current(router);
    fprintf(file, "page=%p children=%d\\n", (void *)page, page ? (int)lv_obj_get_child_count(page) : 0);
#if LV_USE_GIF
    if (page) {{
        uint32_t count = lv_obj_get_child_count(page);
        for (uint32_t index = 0; index < count; index++) {{
            lv_obj_t *child = lv_obj_get_child(page, (int32_t)index);
            if (lv_obj_check_type(child, &lv_gif_class)) {{
                fprintf(file, "gif[%u]: loaded=%d frames=%d frame=%d\\n", (unsigned)index,
                        (int)lv_gif_is_loaded(child), (int)lv_gif_get_frame_count(child),
                        (int)lv_gif_get_current_frame_index(child));
            }}
        }}
    }}
#endif
    fclose(file);
}}

int main(void) {{
    lv_init();
    /* Application mode refreshes reliably with the LVGL 9 Windows driver.  Make
       its native window fixed-size instead of using the driver's simulator mode. */
    lv_display_t *display = lv_windows_create_display(L"UI Productivity LVGL Simulator ({width}x{height})", {width}, {height}, 100, false, false);
    if (!display) return 2;
    HWND hwnd = lv_windows_get_display_window_handle(display);
    if (hwnd) {{
        LONG_PTR style = GetWindowLongPtr(hwnd, GWL_STYLE);
        SetWindowLongPtr(hwnd, GWL_STYLE, style & ~(WS_THICKFRAME | WS_MAXIMIZEBOX));
        SetWindowPos(hwnd, NULL, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED);
    }}
    lv_lock();
    lv_display_set_default(display);
    lv_indev_t *pointer = lv_windows_acquire_pointer_indev(display);
    lv_indev_t *keypad = lv_windows_acquire_keypad_indev(display);
    lv_indev_t *encoder = lv_windows_acquire_encoder_indev(display);
    if (!pointer || !keypad || !encoder) {{
        lv_unlock();
        return 3;
    }}
    ui_router_t *router = ui_router_create(lv_display_get_screen_active(display));
    if (router) {{
        lv_obj_invalidate(ui_router_current(router));
        lv_refr_now(display);
        ui_simulator_write_diagnostics(router);
    }}
    lv_unlock();
    if (!router) return 4;
    while (1) {{
        uint32_t delay = lv_timer_handler();
        if (delay == LV_NO_TIMER_READY) delay = LV_DEF_REFR_PERIOD;
        Sleep(delay);
    }}
}}
'''


def create_project(spec: dict[str, Any], output_dir: Path, profile: dict[str, Any]) -> SimulatorProject:
    """Generate a self-contained CMake simulator project under output_dir/.ui_simulator."""
    findings = preflight(spec, profile)
    errors = [item.message for item in findings if item.level == "错误"]
    if errors:
        raise ValueError("\n".join(errors))
    project_spec = normalize_project(spec)
    root = output_dir / ".ui_simulator"
    generated_dir = root / "generated"
    build_dir = root / "build"
    root.mkdir(parents=True, exist_ok=True)
    generate(project_spec, generated_dir)
    project = SimulatorProject(root=root, generated_dir=generated_dir, build_dir=build_dir)
    _write_text_if_changed(root / "CMakeLists.txt", _cmake_text(project, profile))
    width, height = int(project_spec["screen"]["width"]), int(project_spec["screen"]["height"])
    _write_text_if_changed(root / "lv_conf.h", _lv_conf_text(width, height))
    _write_text_if_changed(root / "simulator_main.c", _main_text(project_spec))
    _write_text_if_changed(root / "profile.json", json.dumps(profile, ensure_ascii=False, indent=2) + "\n")
    return project


def configure_and_build(project: SimulatorProject, profile: dict[str, Any]) -> tuple[int, str]:
    cmake = str(profile.get("cmake", "cmake"))
    configure_command = [cmake, "-S", str(project.root), "-B", str(project.build_dir)]
    ninja = str(profile.get("ninja", ""))
    if ninja and _tool_available(ninja):
        configure_command.extend(["-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={ninja}"])
    compiler = str(profile.get("compiler", ""))
    if compiler and _tool_available(compiler):
        configure_command.append(f"-DCMAKE_C_COMPILER={compiler}")
    configure = subprocess.run(configure_command, capture_output=True, text=True)
    output = configure.stdout + configure.stderr
    if configure.returncode:
        return configure.returncode, output
    build = subprocess.run([cmake, "--build", str(project.build_dir), "--config", "Debug"], capture_output=True, text=True)
    return build.returncode, output + build.stdout + build.stderr


def find_executable(project: SimulatorProject) -> Path | None:
    candidates = sorted(project.build_dir.rglob(project.executable_name), key=lambda item: len(item.parts))
    return candidates[0] if candidates else None
