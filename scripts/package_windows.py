"""Build the Windows x64 portable editor with its Native SDK included by default."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.package_diagnostics import kernel_hashes
from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS
from infrastructure.lvgl_simulator import (
    FONT_CONVERTER,
    PORTABLE_TOOLCHAIN,
    SDL2_RUNTIME,
    font_converter_profile_at,
    runtime_profile_at,
)
from infrastructure.native_sdk import (
    NATIVE_SDK_ARTIFACT_NAME,
    NATIVE_SDK_ZIP_NAME,
    SDK_MANIFEST_NAME,
    build_native_sdk_manifest,
    sdk_compat_id,
    validate_manifest_at,
)
from infrastructure.project_assets import ProjectAssets, builtin_asset_names
from scripts.check_dist import validate_dist


APP_NAME = "LVGLGui"
DEFAULT_BUNDLE = "full"
BUILD_ROOT = ROOT / "build" / "windows"
ZIP_NAME = f"{APP_NAME}-windows-x64.zip"
SDK_ARTIFACT_NAME = NATIVE_SDK_ARTIFACT_NAME
SDK_ZIP_NAME = NATIVE_SDK_ZIP_NAME
BASE_ZIP_TARGET_MIB = 100.0
CONFIG_FILE = ROOT / "desktop" / "windows-package.json"
ENTRY_POINT = ROOT / "desktop" / "launcher.py"
PYINSTALLER_VERSION = "6.22.0"
IGNORED_NAMES = frozenset({".git", ".hg", ".svn", "__pycache__", ".cache", ".pytest_cache"})
ARCHIVE_SUFFIXES = (".zip", ".7z", ".tar", ".tar.gz", ".tgz", ".nupkg", ".pyc", ".pyo")


@dataclass(frozen=True)
class RuntimeCopy:
    source: Path
    destination: Path
    exclude_paths: frozenset[str] = frozenset()  # Paths or globs relative to source.


def _workspace_path(relative: str) -> Path:
    path = (ROOT / relative).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError(f"Resource escapes the checkout: {relative}")
    return path


def _managed_path(path: Path, base: Path | None = None) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(base or BUILD_ROOT):
        raise ValueError(f"Build output escapes build/windows: {path}")
    return resolved


def _primary_checkout() -> Path:
    if not (ROOT / ".git").is_file():
        return ROOT
    listing = subprocess.check_output(["git", "worktree", "list", "--porcelain", "-z"], cwd=ROOT)
    first = listing.split(b"\0\0", 1)[0].split(b"\0")
    if b"bare" in first:
        return ROOT
    return Path(os.fsdecode(first[0].removeprefix(b"worktree "))).resolve()


def base_runtime_copies() -> list[RuntimeCopy]:
    """Sidecar runtime shipped inside the lightweight Windows Base Editor package."""
    entries: list[RuntimeCopy] = []

    def add(relative: str, exclude: tuple[str, ...] = ()) -> None:
        entries.append(RuntimeCopy(_workspace_path(relative), Path(relative), frozenset(exclude)))

    node = f"runtime/font_tools/{FONT_CONVERTER['node']['directory']}"
    add(f"{node}/{FONT_CONVERTER['node']['executable']}")
    add(f"{node}/LICENSE")
    add(f"runtime/font_tools/{FONT_CONVERTER['lv_font_conv']['directory']}")
    # Stage the references first so a locked development host can be rebuilt
    # in the isolated package without touching the editor's runtime.
    for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll",
                 "WebView2Loader.dll", "CanvasWebViewHost.exe"):
        add(f"runtime/webview2/sdk/{name}")
    return entries


def _copy_runtime_file(source: Path, destination: Path, relative: Path) -> None:
    try:
        shutil.copy2(source, destination)
    except PermissionError:
        if relative != Path("runtime/webview2/sdk/CanvasWebViewHost.exe") or destination.exists():
            raise
        from desktop.webview2_embed import ensure_webview2_host

        host, status = ensure_webview2_host(sdk_directory=destination.parent)
        if host != destination or not destination.is_file():
            raise RuntimeError(f"Cannot rebuild the staged WebView2 host: {status}")
        print("Rebuilt locked WebView2 host from source in package staging.", flush=True)


def native_sdk_runtime_copies(*, simulator_only: bool = False) -> list[RuntimeCopy]:
    """Companion Native SDK sidecar: both offline LVGL SDKs, LLVM-MinGW, CMake, Ninja, SDL2."""
    entries: list[RuntimeCopy] = []

    def add(relative: str, exclude: tuple[str, ...] = ()) -> None:
        entries.append(RuntimeCopy(_workspace_path(relative), Path(relative), frozenset(exclude)))

    for target in TARGETS.values():
        lvgl = f"runtime/lvgl-{target.release}"
        exclude = ("docs", "tests", ".github", ".devcontainer", "build", "CMakeFiles",
                   "CMakeCache.txt", "build.ninja", ".ninja_deps", ".ninja_log", "cmake_install.cmake",
                   "scripts/built_in_font")
        # LVGL 8's CMake unconditionally declares both targets from their sources.
        if target.major == "8":
            exclude += ("env_support/cmsis-pack/*.pack", "demos/*/screenshot*.gif")
            if simulator_only:
                # Both targets still need their C sources at configure time. These
                # are media used to author/demo them, not the editor's assets.
                exclude += ("src/font/korean.ttf", "demos/**/*.png",
                            *(f"examples/**/*.{ext}" for ext in ("mp4", "png", "bmp", "gif", "fnt", "ttf", "sjpg")))
        else:
            exclude += ("demos", "examples", "env_support/cmsis-pack")
            if simulator_only:
                exclude += ("libs/nema_gfx/lib/core/cortex_*",)
            add(f"{lvgl}/scripts/built_in_font/font_license")
        add(lvgl, exclude)
    for name, tool in PORTABLE_TOOLCHAIN.items():
        relative = f"runtime/toolchain/{tool['directory']}"
        if name == "cmake":
            add(relative, ("doc", "man", "share/cmake-*/Help", "bin/cmake-gui.exe", "bin/cpack.exe", "bin/ctest.exe"))
            # Keep upstream and bundled-library notices even when omitting manuals.
            add(f"{relative}/doc/cmake", ("html", "CMake.qch", "cmake.org.html"))
        elif name == "compiler":
            foreign_arches = ("aarch64", "arm64ec", "armv7", "i686")
            exclude = ("lib/clang/*/lib/linux", "python", "bin/libpython3*.dll", "bin/liblldb.dll", "bin/lldb*.exe",
                       "bin/clangd.exe", "bin/clang-format.exe", "bin/clang-tidy.exe",
                       *(f"{arch}-w64-mingw32" for arch in foreign_arches),
                       *(f"bin/{arch}-*" for arch in foreign_arches))
            if simulator_only:
                # Ninja builds ordinary Windows x64 C and C++ programs. Keep
                # clang++, libc++, the x64 builtins, import libraries and DLLs
                # beside clang.exe, including the Media Foundation/SDL2 path.
                exclude += (
                    "busybox/*.exe", "include/*.idl", "bin/*widl.exe", "bin/mingw32-make.exe",
                    "bin/libclang_rt.asan_dynamic-*.dll", "bin/libomp.dll", "x86_64-w64-mingw32/bin/*.dll",
                    # The pinned desktop compiler uses UCRT and desktop import libraries.
                    *(f"x86_64-w64-mingw32/lib/lib{name}.a" for name in
                      ("msvcr[0-9]*", "onecore*", "windowscoreheadless_apiset", "nanosrv", "windowsapp", "mincore")),
                    "bin/x86_64-w64-mingw32uwp-*", "bin/*readelf.exe", "bin/*addr2line.exe",
                    *(f"bin/llvm-{tool}.exe" for tool in
                      ("cov", "pdbutil", "profdata", "readobj", "symbolizer")),
                    *(f"lib/clang/*/lib/windows/libclang_rt.{name}*" for name in
                      ("asan", "fuzzer", "profile", "stats", "ubsan", "builtins-aarch64", "builtins-arm", "builtins-i386")),
                    "lib/clang/*/lib/windows/liborc_rt-*.a",
                )
            add(relative, exclude)
        else:
            add(relative)
    # The simulator links the x64 import library and ships the SDL2 DLL.
    add(f"runtime/sdl2/{SDL2_RUNTIME['directory']}",
        ("docs", "test", "i686-w64-mingw32", "x86_64-w64-mingw32/lib/libSDL2.a",
         "x86_64-w64-mingw32/lib/libSDL2_test.a"))
    return entries


def runtime_copies() -> list[RuntimeCopy]:
    """Combined runtime copy list (Native SDK + Base Editor) for full bundles and plan tests."""
    return [*native_sdk_runtime_copies(simulator_only=True), *base_runtime_copies()]


def runtime_files(entry: RuntimeCopy):
    if entry.source.is_file():
        yield entry.source, entry.destination
        return
    if not entry.source.is_dir():
        raise FileNotFoundError(f"Missing runtime input: {entry.source}")
    excluded = {path for pattern in entry.exclude_paths for path in entry.source.glob(pattern)}
    for current, directories, filenames in os.walk(entry.source):
        folder = Path(current)
        rel = folder.relative_to(entry.source)
        directories[:] = sorted(name for name in directories
                                if name not in IGNORED_NAMES and folder / name not in excluded)
        for name in sorted(filenames):
            source = folder / name
            if name in IGNORED_NAMES or name.lower().endswith(ARCHIVE_SUFFIXES) or source in excluded:
                continue
            if source.is_symlink():
                raise ValueError(f"Unexpected symlink in portable runtime: {source}")
            yield source, entry.destination / rel / name


def _collect_copy_files(entries: list[RuntimeCopy]) -> list[tuple[Path, Path]]:
    files = [pair for entry in entries for pair in runtime_files(entry)]
    destinations = [destination for _source, destination in files]
    if len(destinations) != len(set(destinations)):
        raise ValueError("Duplicate runtime destinations in package plan")
    return files


def example_assets() -> list[Path]:
    """Include only builtins and image files actually referenced by bundled examples."""
    names = builtin_asset_names(ROOT / "examples")
    image_root = ROOT / "images"
    resources = ProjectAssets(bundled_dir=image_root, legacy_dir=None, builtin_names=names)
    result = []
    for name in sorted(names):
        path = resources.resolve(name)
        if path is None:
            raise FileNotFoundError(f"Missing example image: {image_root / name}")
        result.append(path)
    return result


def build_plan(*, bundle: str = DEFAULT_BUNDLE) -> tuple[dict, list[tuple[Path, Path]], list[Path], list[tuple[Path, Path]]]:
    """Validate inputs and collect copy plans for the requested bundle mode.

    ``bundle`` may be:
    - ``"full"`` (default): Editor and Native SDK in a single portable ZIP.
    - ``"split"``: Base Editor (<=100 MiB target) + Companion Native SDK ZIP.
    - ``"base"``: Base Editor only.
    - ``"sdk"``: Companion Native SDK ZIP only.
    """
    if bundle not in {"split", "base", "sdk", "full"}:
        raise ValueError(f"Unsupported bundle mode: {bundle}")
    config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    if bundle != "sdk":
        for relative in config["readonly_data"]:
            if not _workspace_path(relative).exists():
                raise FileNotFoundError(f"Missing readonly resource: {relative}")
        errors = validate_dist(ROOT / "preview_wasm" / "dist", ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js")
        if errors:
            raise RuntimeError("Invalid WASM publishables:\n" + "\n".join(errors))
    base_files: list[tuple[Path, Path]] = []
    sdk_files: list[tuple[Path, Path]] = []
    if bundle in {"split", "base"}:
        base_files = _collect_copy_files(base_runtime_copies())
    elif bundle == "full":
        base_files = _collect_copy_files(runtime_copies())
    if bundle in {"split", "sdk"}:
        sdk_files = _collect_copy_files(native_sdk_runtime_copies())
    assets = example_assets() if bundle != "sdk" else []
    if base_files:
        label = "Full runtime sidecar" if bundle == "full" else "Base editor runtime sidecar"
        print(f"{label}: {len(base_files)} files, {sum(source.stat().st_size for source, _ in base_files) / 1048576:.1f} MiB", flush=True)
    if sdk_files:
        print(f"Companion Native SDK sidecar: {len(sdk_files)} files, {sum(source.stat().st_size for source, _ in sdk_files) / 1048576:.1f} MiB", flush=True)
    if assets:
        print("Example images: " + ", ".join(path.name for path in assets), flush=True)
    return config, base_files, assets, sdk_files


def _claim_build_directory(output: Path, checkout: Path | None = None) -> None:
    """Permit PyInstaller to replace only this script's previously owned output."""
    package_root = output / "dist" / APP_NAME
    zip_path = output / ZIP_NAME
    sdk_zip_path = output / SDK_ZIP_NAME
    owner_file = output / "package-owner.json"
    for path in (
        output, output / "dist", package_root, output / "pyinstaller", output / "spec",
        output / "cache", owner_file,
        zip_path, zip_path.with_suffix(".zip.sha256"),
        sdk_zip_path, sdk_zip_path.with_suffix(".zip.sha256"),
    ):
        _managed_path(path, (checkout or ROOT) / "build/windows")
    owner = {"schema": 1, "project_root": str(checkout or ROOT), "package_root": str(package_root)}
    if owner_file.exists():
        if json.loads(owner_file.read_text(encoding="utf-8")) != owner:
            raise RuntimeError(f"Build directory belongs to another configuration: {owner_file}")
    elif any(p.exists() for p in (package_root, zip_path, zip_path.with_suffix(".zip.sha256"), sdk_zip_path, sdk_zip_path.with_suffix(".zip.sha256"))):
        raise RuntimeError("Existing unowned package output found; move it aside before building. Nothing was deleted.")
    output.mkdir(parents=True, exist_ok=True)
    if not owner_file.exists():
        owner_file.write_text(json.dumps(owner, indent=2) + "\n", encoding="utf-8")


def _verify_common_editor_files(package_root: Path, source_wasm_sha256: dict[str, str]) -> None:
    font_profile = font_converter_profile_at(package_root / "runtime")
    if {"font_node", "font_converter"} - font_profile.keys():
        raise RuntimeError(f"Incomplete packaged font converter: missing {sorted({'font_node', 'font_converter'} - font_profile.keys())}")
    for relative in (
        f"{APP_NAME}.exe",
        "_internal/canvas_web/index.html",
        "_internal/canvas_web/editor.js",
        "_internal/canvas_web/resource_workbench.js",
        "_internal/canvas_web/resource_workbench.css",
        "_internal/canvas_web/stage_pan.js",
        "_internal/canvas_web/command_dispatch.js",
        "_internal/canvas_web/file_dialogs.js",
        "_internal/canvas_web/issues_panel.js",
        "_internal/canvas_web/export_dialog.js",
        "_internal/canvas_web/value_sources.js",
        "_internal/canvas_web/preview_mode_commands.js",
        "_internal/canvas_web/widget_palette.js",
        "_internal/canvas_web/project_wizard.js",
        "_internal/canvas_web/widget_tree_ops.js",
        "_internal/canvas_web/widget_tree_view.js",
        "_internal/canvas_web/symbol_picker.js",
        "_internal/canvas_web/theme_editor.js",
        "_internal/canvas_web/state_preview_timeline.js",
        "_internal/canvas_web/workspace_guidance.js",
        "_internal/canvas_web/app.js",
        "_internal/canvas_web/run_input.js",
        "_internal/fonts/SourceHanSansSC-Regular.otf",
        "_internal/desktop/canvas_webview_host.cs",
        "_internal/desktop/check_preview.cjs",
        "_internal/infrastructure/simulator_mp4.cpp",
        "_internal/infrastructure/simulator_demo.h",
        "runtime/webview2/sdk/CanvasWebViewHost.exe",
    ):
        if not (package_root / relative).is_file():
            raise RuntimeError(f"Missing package output: {relative}")
    preview = package_root / "_internal" / "preview_wasm"
    dist = preview / "dist"
    errors = validate_dist(dist, preview / "js" / "lvgl_preview_runtime.js")
    if errors:
        raise RuntimeError("Packaged WASM validation failed:\n" + "\n".join(errors))
    if kernel_hashes(dist) != source_wasm_sha256:
        raise RuntimeError("Packaged WASM does not match the checkout used for the build")


def _verify_base_package(package_root: Path, source_wasm_sha256: dict[str, str]) -> None:
    _verify_common_editor_files(package_root, source_wasm_sha256)
    rt = package_root / "runtime"
    leaked = [name for name in ("toolchain", "sdl2", *(f"lvgl-{rel}" for rel in TARGETS)) if (rt / name).exists()]
    if leaked:
        raise RuntimeError(f"Base editor package must not include Native SDK directories: {leaked}")


def _verify_package(package_root: Path, source_wasm_sha256: dict[str, str]) -> None:
    _verify_common_editor_files(package_root, source_wasm_sha256)
    required = {"lvgl_root", "cmake", "ninja", "compiler", "font_node", "font_converter", "sdl_dll", "sdl_import", "sdl_include"}
    for release in TARGETS:
        profile = runtime_profile_at(package_root / "runtime", release)
        if required - profile.keys():
            raise RuntimeError(f"Incomplete LVGL {release} portable runtime: missing {sorted(required - profile.keys())}")


def _verify_native_sdk(sdk_root: Path, expected_compat_id: str) -> None:
    runtime_root = sdk_root / "runtime"
    ok_manifest, reason, errors, _manifest = validate_manifest_at(
        runtime_root, expected_compat_id=expected_compat_id, verify_all_files=True,
    )
    if not ok_manifest:
        raise RuntimeError(f"Native SDK manifest verification failed ({reason}): " + "; ".join(errors))
    required = {"lvgl_root", "cmake", "ninja", "compiler", "sdl_dll", "sdl_import", "sdl_include"}
    for release in TARGETS:
        profile = runtime_profile_at(runtime_root, release)
        if required - profile.keys():
            raise RuntimeError(f"Incomplete LVGL {release} Native SDK: missing {sorted(required - profile.keys())}")
    for relative in ("README-SDK.txt", "licenses/SDK-INDEX.txt", f"runtime/{SDK_MANIFEST_NAME}"):
        if not (sdk_root / relative).is_file():
            raise RuntimeError(f"Missing Native SDK output: {relative}")


def _write_user_documentation(package_root: Path, *, edition: str = DEFAULT_BUNDLE, compat_id: str = "") -> None:
    if edition == "base":
        feature_section = f"""功能与配套 Native SDK
本基础包包含 LVGL 8.4.0 和 9.5.0 两版 WASM 即时预览、中文字体及字体转换工具（Node + lv_font_conv）、图片/GIF 转换与全系列 C 代码生成。
在离线且无系统 Python/Node 的 Windows 上，可直接编辑、中文预览、保存、迁出工程并导出源码。

PC 原生模拟器验证需要配套的 Windows Native SDK（{SDK_ZIP_NAME}，兼容标识 {compat_id}）：
- 本基础包启动时不会自动下载工具链。
- 在欢迎页或「更多」中点击「安装 Native SDK」，选择配套的 ZIP 离线包，保留旁边的 .sha256 校验文件。
- 获取配套离线 SDK 包后，可在命令行安装到可写用户目录（不修改只读应用目录）：
  LVGLGui.exe install-sdk {SDK_ZIP_NAME}
- 或查看当前 SDK 状态：
  LVGLGui.exe sdk-status
- 配套 Native SDK 仅用于 PC 原生验证，不提供其他目标架构的板卡交叉编译环境。"""
    else:
        feature_section = f"""内置 Native SDK
本包包含 LVGL 8.4.0 和 9.5.0 两版 WASM 即时预览、中文字体工具、代码生成和 Windows x64 原生模拟器编译工具链。
完整解压后即可使用「原生验证」，无需单独安装 SDK。分享时只需发送 {ZIP_NAME}。
随包工具链不提供其他目标架构的交叉编译环境。"""

    readme = f"""LVGLGui Windows x64 便携版（{"基础编辑器版" if edition == "base" else "完整一体版"}）

使用方法
1. 完整解压本目录，保留 LVGLGui.exe、_internal/ 和 runtime/ 的相对位置。
2. 双击 LVGLGui.exe。目标电脑无需安装 Python 或 Node.js。
3. 需要 Windows x64、.NET Framework 4.6.2+ 和 Microsoft Edge WebView2 Runtime。
   WebView2 SDK DLL 已包含；浏览器运行时使用系统 Evergreen。
   若系统未安装，请使用微软官方入口：https://developer.microsoft.com/microsoft-edge/webview2/

首次使用
在欢迎页点击「打开示例，开始引导」，拖动「保存参数」按钮，保存 JSON 工程，再选择目录导出 C。
按 Ctrl+K 搜索「新手引导」可再次打开。

数据位置
图片、生成代码、缓存、设置、日志和恢复草稿的默认位置为
%LOCALAPPDATA%\\LVGLGui
应用目录不需要可写。设置环境变量 AGENT_GUI_DATA_DIR 可指定其他可写数据目录。
关闭应用后可备份此数据目录；用户自行选择保存位置的工程文件也应分别备份。

{feature_section}

切换目标与离线自检
画布与离线改稿请参阅 _internal/docs/editor_movement_and_drafts.md，固件接入请参阅 _internal/docs/firmware_delivery.md。
在新建工程向导或「适配与组件 → 设备 SDK」中选择目标版本。切换后请确认画布已显示对应版本。
在可写目录运行 LVGLGui.exe --self-test-json report.json，可验证两版内核、中文、首次点击和 C 代码生成。
{"基础版安装配套 SDK 后，" if edition == "base" else ""}增加 --verify-native-compile 可分别编译两版 Windows 原生模拟器。

故障排查
不要只复制 EXE，也不要删除 runtime/ 或 _internal/。
启动异常时检查数据目录中的 ui_productivity_gui.log。
重新解压应用包不会删除以上独立用户数据。

许可证
项目许可证见 _internal/LICENSE。
第三方许可索引见 licenses/INDEX.txt，完整通知保留在索引列出的目录中。
构建清单见 package-manifest.json。
"""
    (package_root / "README.txt").write_text(readme, encoding="utf-8-sig")
    notice_root = package_root / "licenses"
    notice_root.mkdir(exist_ok=True)
    for source in sorted((ROOT / "desktop" / "licenses").iterdir()):
        if not source.is_file():
            continue
        if edition == "base" and source.name.lower().startswith("ninja"):
            continue
        shutil.copy2(source, notice_root / source.name)
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, notice_root / "Python-LICENSE.txt")
    for package_name in ("Pillow", "PyInstaller"):
        distribution = importlib.metadata.distribution(package_name)
        for entry in distribution.files or ():
            if not any(part.lower() == "licenses" for part in entry.parts) and not entry.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                continue
            source = Path(distribution.locate_file(entry))
            if source.is_file():
                destination = notice_root / package_name / Path(*entry.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
    for source in (Path(sys.base_prefix) / "tcl").glob("*/license.terms"):
        shutil.copy2(source, notice_root / f"{source.parent.name}-license.terms")
    notices = []
    for path in package_root.rglob("*"):
        if path.is_file() and (path.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "COPYRIGHT", "NOTICE")) or path.parent == notice_root):
            notices.append(path.relative_to(package_root).as_posix())
    (notice_root / "INDEX.txt").write_text("Third-party notices and license files\n\n" + "\n".join(sorted(notices)) + "\n", encoding="utf-8")


def _write_sdk_documentation(sdk_root: Path, *, compat_id: str) -> None:
    readme = f"""LVGLGui 配套 Windows x64 Native SDK（离线包）

兼容标识（sdk_compat_id）：{compat_id}
包含内容：LVGL 8.4.0 / 9.5.0 源码、LLVM-MinGW x64、CMake、Ninja、SDL2 x64、校验清单与第三方许可证。
本包叠加在 LVGLGui 基础编辑器包上用于 PC 原生模拟器验证，不是板卡 BSP。

推荐离线安装方式（安装到可写用户目录，应用目录保持只读）：
  LVGLGui.exe install-sdk {SDK_ZIP_NAME}

安装前将自动校验压缩包哈希（若同目录存在 .sha256）、清单兼容标识与文件完整性；
版本不匹配或缺文件时将中止安装，不会破坏已有工具链或混用旧缓存。

也可通过环境变量 AGENT_GUI_DATA_DIR 指定安装目标所在的数据目录，或使用：
  LVGLGui.exe install-sdk {SDK_ZIP_NAME} --target <可写runtime目录>

校验与状态查看：
  LVGLGui.exe sdk-status

清单与许可证：
- 清单：runtime/{SDK_MANIFEST_NAME}
- 第三方许可索引：licenses/SDK-INDEX.txt
"""
    (sdk_root / "README-SDK.txt").write_text(readme, encoding="utf-8-sig")
    notice_root = sdk_root / "licenses"
    notice_root.mkdir(exist_ok=True)
    for name in ("Ninja-1.13.2-LICENSE.txt", "SOURCES.txt"):
        source = ROOT / "desktop" / "licenses" / name
        if source.is_file():
            shutil.copy2(source, notice_root / source.name)
    notices = []
    for path in sdk_root.rglob("*"):
        if path.is_file() and (path.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "COPYRIGHT", "NOTICE")) or path.parent == notice_root):
            notices.append(path.relative_to(sdk_root).as_posix())
    (notice_root / "SDK-INDEX.txt").write_text("Native SDK third-party notices and license files\n\n" + "\n".join(sorted(notices)) + "\n", encoding="utf-8")


def _zip_sha256(zip_path: Path) -> str:
    digest = hashlib.sha256()
    with zip_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_full_zip(encoder: str, archive_base: Path, files: dict[str, Path], zip_path: Path) -> None:
    """Use the build machine's optional 7-Zip encoder, restricted to standard ZIP Deflate."""
    with tempfile.TemporaryDirectory(dir=zip_path.parent) as tmp:
        listing = Path(tmp).resolve() / "files.txt"
        listing.write_text("\n".join(files) + "\n", encoding="utf-8")
        # A fresh destination prevents the 'a' command from retaining removed files.
        candidate = listing.with_name("release.zip")
        subprocess.run(
            [encoder, "a", "-tzip", "-mm=Deflate", "-mx=9", "-mfb=258", "-mpass=5", "-mmt=8",
             "-mtc=off", "-mcu=on", "-scsUTF-8", "-sse", "-spd", "-bso0", "-bsp0", str(candidate), f"@{listing}"],
            cwd=archive_base, check=True,
        )
        with zipfile.ZipFile(candidate) as archive:
            entries = archive.infolist()
            if len(entries) != len(files) or set(archive.namelist()) != files.keys():
                raise ValueError("ZIP file list differs from the staged editor")
            for item in entries:
                if (item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or item.file_size != files[item.filename].stat().st_size):
                    raise ValueError(f"Unexpected ZIP method or size: {item.filename}")
            corrupt = archive.testzip()
            if corrupt:
                raise ValueError(f"ZIP integrity check failed: {corrupt}")
        candidate.replace(zip_path)


def _zip_directory_with_sha256(
    source_root: Path, archive_base: Path, zip_path: Path, *, compact: bool = False,
) -> str:
    files = {p.relative_to(archive_base).as_posix(): p for p in sorted(source_root.rglob("*")) if p.is_file()}
    encoder = (shutil.which("7z") or shutil.which("7zz")) if compact else None
    if encoder:
        print("Compressing full editor with 7-Zip (standard ZIP Deflate)", flush=True)
        _write_full_zip(encoder, archive_base, files, zip_path)
    else:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9 if compact else 6) as archive:
            for name, path in files.items():
                archive.write(path, name)
    sha256_hex = _zip_sha256(zip_path)
    zip_path.with_suffix(".zip.sha256").write_text(f"{sha256_hex}  {zip_path.name}\n", encoding="ascii")
    return sha256_hex


def _build_native_sdk_staged(
    sdk_runtime: list[tuple[Path, Path]],
    output: Path,
    *,
    source_commit: str,
    source_dirty: bool,
) -> dict:
    sdk_stage = output / "sdk-stage"
    sdk_root = sdk_stage / SDK_ARTIFACT_NAME
    sdk_root.mkdir(parents=True, exist_ok=True)
    for source, relative in sdk_runtime:
        destination = _managed_path(sdk_root / relative, sdk_root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    compat_id = sdk_compat_id()
    _write_sdk_documentation(sdk_root, compat_id=compat_id)
    manifest = build_native_sdk_manifest(
        sdk_root / "runtime",
        source_commit=source_commit,
        source_dirty=source_dirty,
        license_index="licenses/SDK-INDEX.txt",
    )
    (sdk_root / "runtime" / SDK_MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    _verify_native_sdk(sdk_root, compat_id)
    sdk_zip = output / SDK_ZIP_NAME
    sha256_hex = _zip_directory_with_sha256(sdk_root, sdk_stage, sdk_zip)
    size_mib = sdk_zip.stat().st_size / 1048576
    print(f"Built {sdk_zip} ({size_mib:.2f} MiB, compat={compat_id})", flush=True)
    return {"zip": sdk_zip, "sha256": sha256_hex, "size_mib": size_mib, "compat_id": compat_id}


def _build_staged(
    config: dict,
    runtime: list[tuple[Path, Path]],
    assets: list[Path],
    output: Path,
    *,
    bundle: str = DEFAULT_BUNDLE,
    sdk_runtime: list[tuple[Path, Path]] | None = None,
) -> tuple[Path, ...]:
    source_commit = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, text=True).strip()
    source_dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).strip())
    published: list[Path] = []
    compat_id = sdk_compat_id()

    if bundle != "sdk":
        if sys.platform != "win32" or struct.calcsize("P") != 8:
            raise RuntimeError("Build with 64-bit Python on Windows")
        if not ENTRY_POINT.is_file():
            raise FileNotFoundError(f"Missing packaging entry point: {ENTRY_POINT}")
        installed = importlib.metadata.version("PyInstaller")
        if installed != PYINSTALLER_VERSION:
            raise RuntimeError(f"Need PyInstaller {PYINSTALLER_VERSION}, found {installed}; install requirements-build.txt")
        wasm_sha256 = kernel_hashes(ROOT / "preview_wasm/dist")
        dist = output / "dist"
        package_root = dist / APP_NAME
        zip_path = output / ZIP_NAME
        command = [sys.executable, "-m", "PyInstaller", "--onedir", "--windowed", "--noconfirm", "--noupx",
                   "--name", APP_NAME, "--contents-directory", "_internal", "--paths", str(ROOT),
                   "--distpath", str(dist), "--workpath", str(output / "pyinstaller"),
                   "--specpath", str(output / "spec")]
        for package in config.get("collect_submodules", []):
            command.extend(["--collect-submodules", package])
        for relative in config["readonly_data"]:
            source = _workspace_path(relative)
            destination = relative if source.is_dir() else str(Path(relative).parent)
            command.extend(["--add-data", f"{source};{destination}"])
        for asset in assets:
            destination = Path("images") / asset.parent.relative_to(ROOT / "images")
            command.extend(["--add-data", f"{asset};{destination}"])
        command.append(str(ENTRY_POINT))
        environment = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                           PYINSTALLER_CONFIG_DIR=str(output / "cache" / "pyinstaller"))
        subprocess.run(command, cwd=ROOT, env=environment, check=True)
        for source, relative in runtime:
            destination = _managed_path(package_root / relative, package_root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            _copy_runtime_file(source, destination, relative)
        edition = "full" if bundle == "full" else "base"
        if edition == "full":
            _verify_package(package_root, wasm_sha256)
        else:
            _verify_base_package(package_root, wasm_sha256)
        _write_user_documentation(package_root, edition=edition, compat_id=compat_id)
        manifest = {
            "app": APP_NAME,
            "edition": edition,
            "expected_sdk_compat_id": compat_id,
            "python": sys.version.split()[0],
            "pyinstaller": installed,
            "source_commit": source_commit,
            "source_dirty": source_dirty,
            "preview_wasm_sha256": wasm_sha256[DEFAULT_RELEASE],
            "preview_wasm_sha256_by_release": wasm_sha256,
            "readonly_data": config["readonly_data"],
            "images": [str(path.relative_to(ROOT)).replace("\\", "/") for path in assets],
            "runtime_files": [relative.as_posix() for _source, relative in runtime],
            "license_index": "licenses/INDEX.txt",
            "system_requirements": ["Windows x64", ".NET Framework 4.6.2+", "Microsoft Edge WebView2 Runtime (Evergreen)"],
        }
        if edition == "base":
            manifest["companion_sdk_artifact"] = SDK_ZIP_NAME
        (package_root / "package-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _zip_directory_with_sha256(package_root, dist, zip_path, compact=edition == "full")
        size_mib = zip_path.stat().st_size / 1048576
        print(f"Built {zip_path} ({size_mib:.2f} MiB, edition={edition})", flush=True)
        if edition == "base" and size_mib > BASE_ZIP_TARGET_MIB:
            print(f"WARNING: Base editor ZIP ({size_mib:.2f} MiB) exceeds R5 target ({BASE_ZIP_TARGET_MIB:.0f} MiB)", flush=True)
        published.extend([Path("dist") / APP_NAME, Path(ZIP_NAME), Path(ZIP_NAME + ".sha256")])

    if bundle in {"split", "sdk"}:
        _build_native_sdk_staged(
            sdk_runtime or [],
            output,
            source_commit=source_commit,
            source_dirty=source_dirty,
        )
        published.extend([Path(SDK_ZIP_NAME), Path(SDK_ZIP_NAME + ".sha256")])

    return tuple(published)


def _previous_sdk_files(output: Path) -> tuple[Path, ...]:
    """Retire only a matching SDK pair in the claimed output, never other ZIPs."""
    sdk = output / SDK_ZIP_NAME
    checksum = output / (SDK_ZIP_NAME + ".sha256")
    if not sdk.exists() and not checksum.exists():
        return ()
    try:
        if all(p.is_file() and not p.is_symlink() for p in (sdk, checksum)):
            expected = checksum.read_text(encoding="ascii").split()
            if expected == [_zip_sha256(sdk), SDK_ZIP_NAME]:
                with zipfile.ZipFile(sdk) as archive:
                    manifest = json.loads(archive.read(f"{SDK_ARTIFACT_NAME}/runtime/{SDK_MANIFEST_NAME}"))
                if isinstance(manifest, dict) and manifest.get("artifact") == SDK_ARTIFACT_NAME:
                    return Path(sdk.name), Path(checksum.name)
    except (OSError, KeyError, ValueError, RuntimeError, zipfile.BadZipFile):
        pass
    print(f"WARNING: Preserving unverified standalone SDK files in {output}", file=sys.stderr)
    return ()


def _publish_package(
    stage: Path, output: Path, *, paths: tuple[Path, ...] | None = None, retire_sdk: bool = False,
) -> None:
    target_paths = paths if paths is not None else (Path("dist") / APP_NAME, Path(ZIP_NAME), Path(ZIP_NAME + ".sha256"))
    if any(p.parts[0] == "dist" for p in target_paths):
        (output / "dist").mkdir(exist_ok=True)
    previous = output / ".publish-previous"
    # Also serializes publishers. After a process crash leave the backup for recovery.
    previous.mkdir(exist_ok=False)
    saved: list[Path] = []
    installed: list[Path] = []
    try:
        # Check under the publisher lock. Restore retired files too if any install fails.
        retired = _previous_sdk_files(output) if retire_sdk else ()
        for path in target_paths + retired:
            if (output / path).exists():
                (output / path).rename(previous / path.name)
                saved.append(path)
        for path in target_paths:
            (stage / path).rename(output / path)
            installed.append(path)
    except BaseException:
        for path in reversed(installed):
            (output / path).rename(stage / path)
        for path in reversed(saved):
            (previous / path.name).rename(output / path)
        previous.rmdir()
        raise
    shutil.rmtree(previous)


def build(
    config: dict,
    runtime: list[tuple[Path, Path]],
    assets: list[Path],
    *,
    output: Path,
    checkout: Path | None = None,
    bundle: str = DEFAULT_BUNDLE,
    sdk_runtime: list[tuple[Path, Path]] | None = None,
) -> None:
    _claim_build_directory(output, checkout)
    with tempfile.TemporaryDirectory(prefix=".package-", dir=output) as stage:
        published = _build_staged(config, runtime, assets, Path(stage), bundle=bundle, sdk_runtime=sdk_runtime)
        _publish_package(Path(stage), output, paths=published, retire_sdk=bundle == "full")
    if bundle != "sdk":
        print(f"Published {output / ZIP_NAME}", flush=True)
    if bundle in {"split", "sdk"}:
        print(f"Published {output / SDK_ZIP_NAME}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true", help="Validate inputs and show the copy plan without writing output")
    parser.add_argument(
        "--bundle",
        choices=("split", "base", "sdk", "full"),
        default=DEFAULT_BUNDLE,
        help="full (default): one editor ZIP with Native SDK included. "
             "Other choices are split (two ZIPs), base (editor only) and sdk (Native SDK only).",
    )
    parser.add_argument("--output", type=Path, help="Default: the primary worktree's build/windows; a named child of the current checkout's build/windows is an isolated candidate")
    args = parser.parse_args(argv)
    checkout = _primary_checkout()
    official = checkout / "build/windows"
    if args.output is None or args.output.absolute() in (BUILD_ROOT, official):
        output = _managed_path(official, official)
    else:
        checkout = ROOT
        output = _managed_path(args.output)
        if output.parent != BUILD_ROOT or output.name.startswith(".") or output.name.lower() in {"dist", "pyinstaller", "spec", "cache"}:
            parser.error("--output must be build/windows or a separate child directory of it")
    config, runtime, assets, sdk_runtime = build_plan(bundle=args.bundle)
    if args.bundle != "sdk":
        print(f"Portable directory: {output / 'dist' / APP_NAME}", flush=True)
        print(f"Editor ZIP: {output / ZIP_NAME}", flush=True)
    if args.bundle in {"split", "sdk"}:
        print(f"Companion Native SDK ZIP: {output / SDK_ZIP_NAME}", flush=True)
    if not args.plan:
        build(config, runtime, assets, output=output, checkout=checkout, bundle=args.bundle, sdk_runtime=sdk_runtime)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
