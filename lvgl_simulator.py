"""Build and run a local LVGL 9 Windows Driver simulator project."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tarfile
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

FONT_CONVERTER = {
    "node": {
        "version": "24.11.1",
        "url": "https://nodejs.org/dist/v24.11.1/node-v24.11.1-win-x64.zip",
        "directory": "node-v24.11.1-win-x64",
        "executable": "node.exe",
    },
    "lv_font_conv": {
        "version": "1.5.3",
        "url": "https://registry.npmjs.org/lv_font_conv/-/lv_font_conv-1.5.3.tgz",
        "directory": "lv_font_conv-1.5.3",
        "executable": "lv_font_conv.js",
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
    result = {key: str(path) for key, path in paths.items()}
    optional = {
        "font_node": root / "font_tools" / str(FONT_CONVERTER["node"]["directory"]) / str(FONT_CONVERTER["node"]["executable"]),
        "font_converter": root / "font_tools" / str(FONT_CONVERTER["lv_font_conv"]["directory"]) / str(FONT_CONVERTER["lv_font_conv"]["executable"]),
    }
    if all(path.is_file() for path in optional.values()):
        result.update({key: str(path) for key, path in optional.items()})
    return result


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


def download_font_converter(destination: Path) -> tuple[dict[str, str], list[str]]:
    """Prepare the bundled Node + lv_font_conv pair used for project fonts."""
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    profile: dict[str, str] = {}
    status: list[str] = []
    node = FONT_CONVERTER["node"]
    node_root = destination / str(node["directory"])
    node_exe = node_root / str(node["executable"])
    if not node_exe.is_file():
        archive = destination / ".node.zip"
        _download_zip(str(node["url"]), archive)
        try:
            _extract_zip(archive, node_root, str(node["executable"]))
            status.append("字体转换器 Node: 下载完成")
        finally:
            if archive.exists(): archive.unlink()
    else:
        status.append("字体转换器 Node: 已有缓存")
    converter = FONT_CONVERTER["lv_font_conv"]
    converter_root = destination / str(converter["directory"])
    converter_script = converter_root / str(converter["executable"])
    if not converter_script.is_file():
        archive = destination / ".lv_font_conv.tgz"
        request = urllib.request.Request(str(converter["url"]), headers=DOWNLOAD_HEADERS)
        with urllib.request.urlopen(request, timeout=120) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        try:
            destination_root = destination.resolve()
            with tarfile.open(archive, "r:gz") as bundle:
                for member in bundle.getmembers():
                    target = (destination_root / member.name).resolve()
                    if not str(target).startswith(str(destination_root) + "\\"):
                        raise ValueError("字体转换器压缩包包含不安全路径")
                bundle.extractall(destination)
            extracted = destination / "package"
            if extracted.is_dir() and not converter_root.exists():
                extracted.rename(converter_root)
            if not converter_script.is_file():
                raise FileNotFoundError("字体转换器压缩包中未找到 lv_font_conv.js")
            status.append("lv_font_conv: 下载完成")
        finally:
            if archive.exists(): archive.unlink()
    else:
        status.append("lv_font_conv: 已有缓存")
    profile.update({"font_node": str(node_exe), "font_converter": str(converter_script)})
    return profile, status


def prepare_embedded_runtime(destination: Path) -> tuple[dict[str, str], list[str]]:
    """Populate a distributable runtime directory with all simulator prerequisites."""
    destination = destination.resolve()
    lvgl, method = download_lvgl9(destination / f"lvgl-{LVGL9_SIMULATOR_TAG.removeprefix('v')}")
    tools, result = download_portable_toolchain(destination / "toolchain")
    font_tools, font_result = download_font_converter(destination / "font_tools")
    profile = {"lvgl_root": str(lvgl), **tools, **font_tools}
    source = "已有缓存" if method == "reuse" else "下载完成"
    return profile, [f"lvgl: {source}", *result, *font_result]


def project_text(spec: dict[str, Any]) -> str:
    """Collect visible text from widget properties and declared components.

    The GUI edits widget properties, while imported/component-based projects
    may keep them under a nested ``properties``/``attrs`` object.  Walking the
    normalized project prevents the generated subset font from silently
    omitting those labels.
    """
    project = normalize_project(spec)
    values: list[str] = []
    visible_keys = {"text", "title", "placeholder", "hint"}

    def collect(value: Any, key: str | None = None) -> None:
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                collect(child_value, str(child_key))
        elif isinstance(value, list):
            for child in value:
                collect(child, key)
        elif key in visible_keys and value is not None:
            values.append(str(value))

    collect(project)
    return "".join(sorted(set("".join(values) + "\x20")))


def project_font_manifest(spec: dict[str, Any]) -> str:
    """Return an auditable one-codepoint-per-line manifest for visible DSL text."""
    chars = project_text(spec)
    lines = ["# UI font manifest; generated from visible DSL text", f"# glyphs: {len(chars)}"]
    lines.extend(f"U+{ord(char):04X}\t{char if char != ' ' else '<space>'}" for char in chars)
    return "\n".join(lines) + "\n"


def generate_project_font(spec: dict[str, Any], generated_dir: Path, profile: dict[str, str]) -> Path | None:
    """Convert only DSL characters with the bundled lv_font_conv executable."""
    node, converter = profile.get("font_node"), profile.get("font_converter")
    font = application_directory() / "fonts" / "SourceHanSansSC-Regular.otf"
    header = generated_dir / "dependencies" / "fonts" / "ui_project_font.h"
    header.parent.mkdir(parents=True, exist_ok=True)
    destination = generated_dir / "dependencies" / "fonts" / "ui_project_font.c"
    destination.parent.mkdir(parents=True, exist_ok=True)
    manifest = project_font_manifest(spec)
    chars_path = header.with_suffix(".chars.txt")
    if destination.is_file() and header.is_file() and chars_path.is_file() and chars_path.read_text(encoding="utf-8") == manifest:
        return destination
    _write_text_if_changed(chars_path, manifest)
    if not (node and converter and Path(node).is_file() and Path(converter).is_file() and font.is_file()):
        _write_text_if_changed(header, "#pragma once\n#include \"lvgl.h\"\n#define ui_project_font lv_font_source_han_sans_sc_14_cjk\n")
        return None
    # LVGL's Windows simulator keeps compressed-font support off by default.
    # Emit plain bitmaps so the generated subset works in both the simulator
    # and ordinary LVGL 9 projects without an extra lv_conf requirement.
    command = [node, converter, "--font", str(font), "--size", "14", "--bpp", "4", "--no-compress", "--format", "lvgl", "-o", str(destination)]
    for char in project_text(spec):
        command.extend(["--range", f"0x{ord(char):X}"])
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("LVGL 字体转换失败: " + (result.stderr or result.stdout).strip())
    # lv_font_conv records its command line in a comment. Keep generated
    # sources relocatable and compatible with the absolute-path verifier.
    generated_text = destination.read_text(encoding="utf-8")
    generated_text = generated_text.replace(str(font), font.name).replace(str(destination), destination.name)
    if ".fallback =" in generated_text:
        generated_text = re.sub(
            r"\s*\.fallback\s*=\s*[^,]+,",
            "\n    .fallback = LV_FONT_DEFAULT, /* Use the built-in CJK font for text outside this UI subset. */",
            generated_text,
            count=1,
        )
    else:
        generated_text = generated_text.replace(
            "    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */",
            "    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */\n"
            "    .fallback = LV_FONT_DEFAULT, /* Use the built-in CJK font for text outside this UI subset. */",
        )
    destination.write_text(generated_text, encoding="utf-8", newline="\n")
    _write_text_if_changed(header, "#pragma once\n#include \"lvgl.h\"\nextern const lv_font_t ui_project_font;\n")
    return destination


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
    assets_dir = Path(str(profile.get("assets_dir", "")))
    compiler_line = f'set(CMAKE_C_COMPILER "{Path(str(profile["compiler"])).as_posix()}")\n' if profile.get("compiler") and Path(str(profile["compiler"])).exists() else ""
    generated_sources = []
    for folder in ("pages", "components", "router"):
        root = project.generated_dir / folder
        if root.is_dir():
            generated_sources.extend(sorted(path.relative_to(project.root).as_posix() for path in root.glob("*.c")))
    font_dir = project.generated_dir / "dependencies" / "fonts"
    if font_dir.is_dir():
        generated_sources.extend(sorted(path.relative_to(project.root).as_posix() for path in font_dir.glob("*.c")))
    source_lines = "\n    ".join(f'"{item}"' for item in generated_sources) or ""
    asset_sources = []
    if assets_dir.is_dir():
        asset_sources = sorted(path.as_posix() for path in assets_dir.glob("*.c"))
    asset_lines = "\n    ".join(f'"{item}"' for item in asset_sources)
    assets_set = f"set(UI_ASSET_SOURCES\n    {asset_lines}\n)" if asset_lines else "set(UI_ASSET_SOURCES)"
    return f'''cmake_minimum_required(VERSION 3.20)
{compiler_line}project(ui_lvgl_simulator C)
set(LV_BUILD_CONF_PATH "${{CMAKE_CURRENT_SOURCE_DIR}}/lv_conf.h")
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "Simulator does not build LVGL demos" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "Simulator does not build LVGL examples" FORCE)
add_subdirectory("{lvgl_root}" lvgl_build)
set(UI_GENERATED_SOURCES
    {source_lines}
)
{assets_set}
add_executable({project.executable_name[:-4]} simulator_main.c ${{UI_GENERATED_SOURCES}} ${{UI_ASSET_SOURCES}})
target_include_directories({project.executable_name[:-4]} PRIVATE
    "${{CMAKE_CURRENT_SOURCE_DIR}}/generated/pages"
    "${{CMAKE_CURRENT_SOURCE_DIR}}/generated/components"
    "${{CMAKE_CURRENT_SOURCE_DIR}}/generated/router"
    "${{CMAKE_CURRENT_SOURCE_DIR}}/generated/dependencies/fonts"
    "{assets_dir.as_posix() if assets_dir.as_posix() != "." else ""}")
target_compile_definitions({project.executable_name[:-4]} PRIVATE UI_LIVE_PREVIEW=1)
target_link_libraries({project.executable_name[:-4]} PRIVATE lvgl ws2_32)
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
#define LV_USE_SNAPSHOT 1
/* Match the desktop preview's bundled Source Han Sans family.  LVGL ships
 * this compact CJK subset, so no filesystem font loading is needed at run time. */
#define LV_FONT_SOURCE_HAN_SANS_SC_14_CJK 1
#define LV_FONT_DEFAULT &lv_font_source_han_sans_sc_14_cjk
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#endif
'''


def _main_text(project: dict[str, Any]) -> str:
    width, height = int(project["screen"]["width"]), int(project["screen"]["height"])
    return f'''#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "lvgl.h"
#include "ui_router.h"
#include "ui_project_font.h"

#define UI_LIVE_MAX_OBJECTS 128
#define UI_FRAME_MAGIC 0x55494652U
typedef struct {{ char id[64]; lv_obj_t *obj; }} ui_live_object_t;
typedef struct {{
    uint32_t magic, width, height, stride, sequence, data_size;
    uint8_t pixels[{width * height * 4}];
}} ui_frame_mapping_t;
static ui_live_object_t ui_live_objects[UI_LIVE_MAX_OBJECTS];
static unsigned ui_live_object_count = 0;
static SOCKET ui_live_socket = INVALID_SOCKET;
static HANDLE ui_frame_handle = NULL;
static ui_frame_mapping_t *ui_frame_mapping = NULL;

static void ui_live_apply_font_tree(lv_obj_t *obj) {{
    if (!obj) return;
    /* The generated project font contains every visible DSL character.  Its
       fallback covers any text added later by user slots. */
    lv_obj_set_style_text_font(obj, &ui_project_font, LV_PART_MAIN);
    /* A page is generated with remove_style_all(); make text explicitly
       opaque so it cannot inherit an invisible text style from that page. */
    lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
    uint32_t child_count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < child_count; index++) {{
        ui_live_apply_font_tree(lv_obj_get_child(obj, (int32_t)index));
    }}
}}

void ui_live_register(const char *id, lv_obj_t *obj) {{
    if (!id || !obj) return;
    /* Apply the project font directly to every registered control.  Generated
       pages may clear their local styles, so relying only on screen inheritance
       can otherwise make text disappear after a page refresh. */
    /* Buttons and containers can create labels as children.  Apply the font
       recursively so child labels do not fall back to an unavailable font. */
    ui_live_apply_font_tree(obj);
    for (unsigned index = 0; index < ui_live_object_count; index++) {{
        if (strcmp(ui_live_objects[index].id, id) == 0) {{ ui_live_objects[index].obj = obj; return; }}
    }}
    if (ui_live_object_count >= UI_LIVE_MAX_OBJECTS) return;
    strncpy(ui_live_objects[ui_live_object_count].id, id, sizeof(ui_live_objects[0].id) - 1);
    ui_live_objects[ui_live_object_count].id[sizeof(ui_live_objects[0].id) - 1] = '\\0';
    ui_live_objects[ui_live_object_count++].obj = obj;
}}

static lv_obj_t *ui_live_find(const char *id) {{
    for (unsigned index = 0; index < ui_live_object_count; index++) {{
        if (strcmp(ui_live_objects[index].id, id) == 0) return ui_live_objects[index].obj;
    }}
    return NULL;
}}

static void ui_live_set_text(lv_obj_t *obj, const char *text) {{
    if (!obj) return;
    text = text ? text : "";
    if (lv_obj_check_type(obj, &lv_label_class)) {{
        lv_label_set_text(obj, text);
        return;
    }}
    uint32_t count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < count; index++) {{
        lv_obj_t *child = lv_obj_get_child(obj, (int32_t)index);
        if (lv_obj_check_type(child, &lv_label_class)) {{
            lv_label_set_text(child, text);
            return;
        }}
    }}
}}

static uint32_t ui_live_color(const char *value) {{
    if (!value) return 0;
    return (uint32_t)strtoul(value[0] == '#' ? value + 1 : value, NULL, 16);
}}

static void ui_live_set_style(lv_obj_t *obj, const char *property, const char *value) {{
    if (!obj || !property || !value) return;
    if (strcmp(property, "bg_color") == 0) lv_obj_set_style_bg_color(obj, lv_color_hex(ui_live_color(value)), LV_PART_MAIN);
    else if (strcmp(property, "text_color") == 0) lv_obj_set_style_text_color(obj, lv_color_hex(ui_live_color(value)), LV_PART_MAIN);
    else if (strcmp(property, "border_color") == 0) lv_obj_set_style_border_color(obj, lv_color_hex(ui_live_color(value)), LV_PART_MAIN);
    else if (strcmp(property, "border_width") == 0) lv_obj_set_style_border_width(obj, atoi(value), LV_PART_MAIN);
    else if (strcmp(property, "radius") == 0) lv_obj_set_style_radius(obj, atoi(value), LV_PART_MAIN);
    else if (strcmp(property, "opa") == 0) lv_obj_set_style_opa(obj, (lv_opa_t)atoi(value), LV_PART_MAIN);
    else if (strcmp(property, "pad_all") == 0) lv_obj_set_style_pad_all(obj, atoi(value), LV_PART_MAIN);
    else if (strcmp(property, "indicator_color") == 0) lv_obj_set_style_bg_color(obj, lv_color_hex(ui_live_color(value)), LV_PART_INDICATOR);
    else if (strcmp(property, "knob_color") == 0) lv_obj_set_style_bg_color(obj, lv_color_hex(ui_live_color(value)), LV_PART_KNOB);
}}

static void ui_live_clear_style(lv_obj_t *obj, const char *property) {{
    if (!obj || !property) return;
    if (strcmp(property, "bg_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_MAIN);
    else if (strcmp(property, "text_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_TEXT_COLOR, LV_PART_MAIN);
    else if (strcmp(property, "border_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BORDER_COLOR, LV_PART_MAIN);
    else if (strcmp(property, "border_width") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BORDER_WIDTH, LV_PART_MAIN);
    else if (strcmp(property, "radius") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_RADIUS, LV_PART_MAIN);
    else if (strcmp(property, "opa") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_OPA, LV_PART_MAIN);
    else if (strcmp(property, "pad_all") == 0) {{
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_TOP, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_BOTTOM, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_LEFT, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_RIGHT, LV_PART_MAIN);
    }}
    else if (strcmp(property, "indicator_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_INDICATOR);
    else if (strcmp(property, "knob_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_KNOB);
}}

static void ui_frame_open(const char *name) {{
    if (!name || !name[0]) return;
    wchar_t wide_name[160];
    if (!MultiByteToWideChar(CP_UTF8, 0, name, -1, wide_name, (int)(sizeof(wide_name) / sizeof(wide_name[0])))) return;
    ui_frame_handle = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(ui_frame_mapping_t), wide_name);
    if (!ui_frame_handle) return;
    ui_frame_mapping = (ui_frame_mapping_t *)MapViewOfFile(ui_frame_handle, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(ui_frame_mapping_t));
    if (ui_frame_mapping) memset(ui_frame_mapping, 0, sizeof(ui_frame_mapping_t));
}}

static bool ui_frame_publish(void) {{
    if (!ui_frame_mapping) return false;
    lv_refr_now(NULL);
    lv_draw_buf_t *snapshot = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_ARGB8888);
    if (!snapshot || snapshot->header.w != {width} || snapshot->header.h != {height}) {{
        if (snapshot) lv_draw_buf_destroy(snapshot);
        return false;
    }}
    const uint32_t row_bytes = {width}U * 4U;
    for (uint32_t row = 0; row < {height}U; row++)
        memcpy(ui_frame_mapping->pixels + row * row_bytes, snapshot->data + row * snapshot->header.stride, row_bytes);
    ui_frame_mapping->width = {width}U;
    ui_frame_mapping->height = {height}U;
    ui_frame_mapping->stride = row_bytes;
    ui_frame_mapping->data_size = row_bytes * {height}U;
    ui_frame_mapping->sequence++;
    MemoryBarrier();
    ui_frame_mapping->magic = UI_FRAME_MAGIC;
    lv_draw_buf_destroy(snapshot);
    return true;
}}

static void ui_live_open(unsigned short port) {{
    if (!port || WSAStartup(MAKEWORD(2, 2), &(WSADATA){{0}}) != 0) return;
    ui_live_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (ui_live_socket == INVALID_SOCKET) return;
    u_long nonblocking = 1;
    ioctlsocket(ui_live_socket, FIONBIO, &nonblocking);
    struct sockaddr_in address = {{0}};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(port);
    if (bind(ui_live_socket, (struct sockaddr *)&address, sizeof(address)) == SOCKET_ERROR) {{ closesocket(ui_live_socket); ui_live_socket = INVALID_SOCKET; }}
}}

static void ui_live_reply(const struct sockaddr_in *peer, int peer_size, const char *state, const char *sequence) {{
    char reply[96];
    _snprintf_s(reply, sizeof(reply), _TRUNCATE, "%s %s", state, sequence ? sequence : "0");
    sendto(ui_live_socket, reply, (int)strlen(reply), 0, (const struct sockaddr *)peer, peer_size);
}}

static void ui_live_poll(void) {{
    if (ui_live_socket == INVALID_SOCKET) return;
    char buffer[1024];
    while (1) {{
        struct sockaddr_in peer = {{0}};
        int peer_size = sizeof(peer);
        int length = recvfrom(ui_live_socket, buffer, sizeof(buffer) - 1, 0, (struct sockaddr *)&peer, &peer_size);
        if (length <= 0) break;
        buffer[length] = '\\0';
        char *context = NULL;
        char *op = strtok_s(buffer, " \\t\\r\\n", &context);
        char *sequence = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!op || !sequence) continue;
        if (strcmp(op, "FRAME") == 0) {{
            ui_live_reply(&peer, peer_size, ui_frame_publish() ? "ACK" : "ERR", sequence);
            continue;
        }}
        char *id = strtok_s(NULL, " \\t\\r\\n", &context);
        lv_obj_t *obj = id ? ui_live_find(id) : NULL;
        bool handled = false;
        if (obj && strcmp(op, "TEXT") == 0) {{
            const char *text = context ? context : "";
            while (*text == ' ' || *text == '\\t') text++;
            ui_live_set_text(obj, text);
            handled = true;
        }} else {{
            char *first = strtok_s(NULL, " \\t\\r\\n", &context);
            char *second = strtok_s(NULL, " \\t\\r\\n", &context);
            if (obj && first && strcmp(op, "MOVE") == 0 && second) {{ lv_obj_set_pos(obj, atoi(first), atoi(second)); handled = true; }}
            else if (obj && first && strcmp(op, "SIZE") == 0 && second) {{ lv_obj_set_size(obj, atoi(first), atoi(second)); handled = true; }}
            else if (obj && first && strcmp(op, "STYLE") == 0 && second) {{ ui_live_set_style(obj, first, second); handled = true; }}
            else if (obj && first && strcmp(op, "STYLE_CLEAR") == 0) {{ ui_live_clear_style(obj, first); handled = true; }}
            else if (obj && first && second && strcmp(op, "SLIDER") == 0) {{
                char *third = strtok_s(NULL, " \\t\\r\\n", &context);
                if (third) {{
                    lv_slider_set_range(obj, atoi(first), atoi(second));
                    lv_slider_set_value(obj, atoi(third), LV_ANIM_OFF);
                    handled = true;
                }}
            }}
        }}
        if (!handled) {{ ui_live_reply(&peer, peer_size, "ERR", sequence); continue; }}
        lv_obj_invalidate(obj);
        ui_live_reply(&peer, peer_size, "ACK", sequence);
    }}
}}

static void ui_simulator_write_diagnostics(ui_router_t *router) {{
    FILE *file = fopen("diagnostic.log", "w");
    if (!file) return;
    lv_obj_t *page = ui_router_current(router);
    fprintf(file, "page=%p children=%d\\n", (void *)page, page ? (int)lv_obj_get_child_count(page) : 0);
    const lv_font_t *page_font = page ? lv_obj_get_style_text_font(page, LV_PART_MAIN) : NULL;
    lv_font_glyph_dsc_t glyph = {{0}};
    bool glyph_d = page_font && lv_font_get_glyph_dsc(page_font, &glyph, 'D', 0);
    fprintf(file, "font_project=%p font_simulator=%p page_font=%p glyph_D=%d glyph_box=%dx%d\\n",
            (void *)&ui_project_font, (void *)LV_FONT_DEFAULT, (void *)page_font, (int)glyph_d,
            glyph_d ? (int)glyph.box_w : 0, glyph_d ? (int)glyph.box_h : 0);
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

int main(int argc, char **argv) {{
    unsigned short ipc_port = 0;
    const char *frame_map_name = NULL;
    for (int index = 1; index + 1 < argc; index++) {{
        if (strcmp(argv[index], "--ipc-port") == 0) ipc_port = (unsigned short)atoi(argv[++index]);
        else if (strcmp(argv[index], "--frame-map") == 0) frame_map_name = argv[++index];
    }}
    lv_init();
    /* Application mode refreshes reliably with the LVGL 9 Windows driver.  Make
       its native window fixed-size instead of using the driver's simulator mode. */
    lv_display_t *display = lv_windows_create_display(L"UI Productivity LVGL Simulator ({width}x{height})", {width}, {height}, 100, false, false);
    if (!display) return 2;
    HWND hwnd = lv_windows_get_display_window_handle(display);
    if (hwnd) {{
        LONG_PTR style = GetWindowLongPtr(hwnd, GWL_STYLE);
        SetWindowLongPtr(hwnd, GWL_STYLE, style & ~(WS_THICKFRAME | WS_MAXIMIZEBOX));
        /* Keep the running device above the editor without activating it.
           This makes a generated popup usable while the main tool is maximized. */
        SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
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
        ui_live_apply_font_tree(lv_display_get_screen_active(display));
        lv_obj_invalidate(ui_router_current(router));
        lv_refr_now(display);
        ui_simulator_write_diagnostics(router);
    }}
    lv_unlock();
    if (!router) return 4;
    ui_frame_open(frame_map_name);
    ui_live_open(ipc_port);
    while (1) {{
        lv_lock();
        ui_live_poll();
        lv_unlock();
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
    generate(project_spec, generated_dir, embed_lvgl_font=True, live_preview=True)
    generate_project_font(project_spec, generated_dir, profile)
    project = SimulatorProject(root=root, generated_dir=generated_dir, build_dir=build_dir)
    delivery_profile = dict(profile)
    delivery_profile["assets_dir"] = str(generated_dir / "dependencies" / "lvgl_assets")
    _write_text_if_changed(root / "CMakeLists.txt", _cmake_text(project, delivery_profile))
    width, height = int(project_spec["screen"]["width"]), int(project_spec["screen"]["height"])
    _write_text_if_changed(root / "lv_conf.h", _lv_conf_text(width, height))
    _write_text_if_changed(root / "simulator_main.c", _main_text(project_spec))
    _write_text_if_changed(root / "profile.json", json.dumps(delivery_profile, ensure_ascii=False, indent=2) + "\n")
    return project


def _needs_cmake_configure(project: SimulatorProject) -> bool:
    cache = project.build_dir / "CMakeCache.txt"
    if not cache.is_file():
        return True
    cache_mtime = cache.stat().st_mtime
    for path in (project.root / "CMakeLists.txt", project.root / "lv_conf.h"):
        if path.is_file() and path.stat().st_mtime > cache_mtime + 1e-3:
            return True
    return False


def configure_and_build(project: SimulatorProject, profile: dict[str, Any]) -> tuple[int, str]:
    cmake = str(profile.get("cmake", "cmake"))
    output = ""
    if _needs_cmake_configure(project):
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
    else:
        output = "skip cmake configure: existing build directory\n"
    build = subprocess.run([cmake, "--build", str(project.build_dir), "--config", "Debug"], capture_output=True, text=True)
    return build.returncode, output + build.stdout + build.stderr


def find_executable(project: SimulatorProject) -> Path | None:
    candidates = sorted(project.build_dir.rglob(project.executable_name), key=lambda item: len(item.parts))
    return candidates[0] if candidates else None
