"""Build the Windows x64 portable editor, then attach its native sidecar tools."""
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

from domain.lvgl_targets import TARGETS
from infrastructure.project_assets import ProjectAssets, builtin_asset_names
from infrastructure.lvgl_simulator import FONT_CONVERTER, PORTABLE_TOOLCHAIN, SDL2_RUNTIME, runtime_profile_at
from scripts.check_dist import validate_dist


APP_NAME = "LVGLGui"
BUILD_ROOT = ROOT / "build" / "windows"
ZIP_NAME = f"{APP_NAME}-windows-x64.zip"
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


def runtime_copies() -> list[RuntimeCopy]:
    """Bundle the Windows x64 simulator toolchain and both offline LVGL SDKs."""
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
        else:
            exclude += ("demos", "examples", "env_support/cmsis-pack")
            add(f"{lvgl}/scripts/built_in_font/font_license")
        add(lvgl, exclude)
    for name, tool in PORTABLE_TOOLCHAIN.items():
        relative = f"runtime/toolchain/{tool['directory']}"
        if name == "cmake":
            add(relative, ("doc", "man", "bin/cmake-gui.exe", "bin/cpack.exe", "bin/ctest.exe"))
            # Keep upstream and bundled-library notices even when omitting manuals.
            add(f"{relative}/doc/cmake", ("html", "CMake.qch", "cmake.org.html"))
        elif name == "compiler":
            foreign_arches = ("aarch64", "arm64ec", "armv7", "i686")
            add(relative, ("lib/clang/*/lib/linux", "python", "bin/libpython3*.dll", "bin/liblldb.dll", "bin/lldb*.exe",
                           "bin/clangd.exe", "bin/clang-format.exe", "bin/clang-tidy.exe",
                           *(f"{arch}-w64-mingw32" for arch in foreign_arches),
                           *(f"bin/{arch}-*" for arch in foreign_arches)))
        else:
            add(relative)
    # The simulator links the x64 import library and ships the SDL2 DLL.
    add(f"runtime/sdl2/{SDL2_RUNTIME['directory']}",
        ("docs", "test", "i686-w64-mingw32", "x86_64-w64-mingw32/lib/libSDL2.a",
         "x86_64-w64-mingw32/lib/libSDL2_test.a"))
    node = f"runtime/font_tools/{FONT_CONVERTER['node']['directory']}"
    add(f"{node}/{FONT_CONVERTER['node']['executable']}")
    add(f"{node}/LICENSE")
    add(f"runtime/font_tools/{FONT_CONVERTER['lv_font_conv']['directory']}")
    for name in ("CanvasWebViewHost.exe", "Microsoft.Web.WebView2.Core.dll",
                 "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
        add(f"runtime/webview2/sdk/{name}")
    return entries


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


def build_plan() -> tuple[dict, list[tuple[Path, Path]], list[Path]]:
    config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    for relative in config["readonly_data"]:
        if not _workspace_path(relative).exists():
            raise FileNotFoundError(f"Missing readonly resource: {relative}")
    errors = validate_dist(ROOT / "preview_wasm" / "dist", ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js")
    if errors:
        raise RuntimeError("Invalid WASM publishables:\n" + "\n".join(errors))
    files = [pair for entry in runtime_copies() for pair in runtime_files(entry)]
    destinations = [destination for _source, destination in files]
    if len(destinations) != len(set(destinations)):
        raise ValueError("Duplicate runtime destinations in package plan")
    assets = example_assets()
    print(f"Runtime sidecar: {len(files)} files, {sum(source.stat().st_size for source, _ in files) / 1048576:.1f} MiB", flush=True)
    print("Example images: " + ", ".join(path.name for path in assets), flush=True)
    return config, files, assets


def _claim_build_directory(output: Path, checkout: Path | None = None) -> None:
    """Permit PyInstaller to replace only this script's previously owned output."""
    package_root = output / "dist" / APP_NAME
    zip_path = output / ZIP_NAME
    owner_file = output / "package-owner.json"
    for path in (output, output / "dist", package_root, output / "pyinstaller", output / "spec",
                 output / "cache", owner_file, zip_path, zip_path.with_suffix(".zip.sha256")):
        _managed_path(path, (checkout or ROOT) / "build/windows")
    owner = {"schema": 1, "project_root": str(checkout or ROOT), "package_root": str(package_root)}
    if owner_file.exists():
        if json.loads(owner_file.read_text(encoding="utf-8")) != owner:
            raise RuntimeError(f"Build directory belongs to another configuration: {owner_file}")
    elif package_root.exists() or zip_path.exists() or zip_path.with_suffix(".zip.sha256").exists():
        raise RuntimeError("Existing unowned package output found; move it aside before building. Nothing was deleted.")
    output.mkdir(parents=True, exist_ok=True)
    if not owner_file.exists():
        owner_file.write_text(json.dumps(owner, indent=2) + "\n", encoding="utf-8")


def _verify_package(package_root: Path, source_wasm_sha256: str) -> None:
    required = {"lvgl_root", "cmake", "ninja", "compiler", "font_node", "font_converter", "sdl_dll", "sdl_import", "sdl_include"}
    for release in TARGETS:
        profile = runtime_profile_at(package_root / "runtime", release)
        if required - profile.keys():
            raise RuntimeError(f"Incomplete LVGL {release} portable runtime: missing {sorted(required - profile.keys())}")
    for relative in (f"{APP_NAME}.exe", "_internal/canvas_web/index.html", "_internal/fonts/SourceHanSansSC-Regular.otf",
                     "_internal/desktop/canvas_webview_host.cs", "_internal/infrastructure/simulator_mp4.cpp",
                     "runtime/webview2/sdk/CanvasWebViewHost.exe"):
        if not (package_root / relative).is_file():
            raise RuntimeError(f"Missing package output: {relative}")
    preview = package_root / "_internal" / "preview_wasm"
    dist = preview / "dist"
    errors = validate_dist(dist, preview / "js" / "lvgl_preview_runtime.js")
    if errors:
        raise RuntimeError("Packaged WASM validation failed:\n" + "\n".join(errors))
    if hashlib.sha256((dist / "lvgl_preview.wasm").read_bytes()).hexdigest() != source_wasm_sha256:
        raise RuntimeError("Packaged WASM does not match the checkout used for the build")


def _write_user_documentation(package_root: Path) -> None:
    readme = """LVGLGui Windows x64 便携版

使用方法
1. 完整解压本目录，保留 LVGLGui.exe、_internal/ 和 runtime/ 的相对位置。
2. 双击 LVGLGui.exe。目标电脑无需安装 Python。
3. 需要 Windows x64、.NET Framework 4.6.2+ 和 Microsoft Edge WebView2 Runtime。
   WebView2 SDK DLL 已包含；浏览器运行时使用系统 Evergreen。
   若系统未安装，请使用微软官方入口：https://developer.microsoft.com/microsoft-edge/webview2/

数据位置
图片、生成代码、缓存、设置、日志和恢复草稿默认位于：
%LOCALAPPDATA%\\LVGLGui
应用目录不需要可写。设置环境变量 AGENT_GUI_DATA_DIR 可指定其他可写数据目录。
关闭应用后可备份此数据目录；用户自行选择保存位置的工程文件也应分别备份。

功能与故障排查
包含 WASM 即时预览、中文字体工具、代码生成和 Windows x64 Native 模拟器编译工具链。
随包工具链不提供其他目标架构的交叉编译环境。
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
        if source.is_file():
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


def _build_staged(config: dict, runtime: list[tuple[Path, Path]], assets: list[Path], output: Path) -> None:
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        raise RuntimeError("Build with 64-bit Python on Windows")
    if not ENTRY_POINT.is_file():
        raise FileNotFoundError(f"Missing packaging entry point: {ENTRY_POINT}")
    installed = importlib.metadata.version("PyInstaller")
    if installed != PYINSTALLER_VERSION:
        raise RuntimeError(f"Need PyInstaller {PYINSTALLER_VERSION}, found {installed}; install requirements-build.txt")
    source_commit = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, text=True).strip()
    source_dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).strip())
    wasm_sha256 = hashlib.sha256((ROOT / "preview_wasm/dist/lvgl_preview.wasm").read_bytes()).hexdigest()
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
        shutil.copy2(source, destination)
    _verify_package(package_root, wasm_sha256)
    _write_user_documentation(package_root)
    manifest = {
        "app": APP_NAME, "python": sys.version.split()[0], "pyinstaller": installed,
        "source_commit": source_commit, "source_dirty": source_dirty,
        "preview_wasm_sha256": wasm_sha256,
        "readonly_data": config["readonly_data"],
        "images": [str(path.relative_to(ROOT)).replace("\\", "/") for path in assets],
        "runtime_files": [relative.as_posix() for _source, relative in runtime],
        "license_index": "licenses/INDEX.txt",
        "system_requirements": ["Windows x64", ".NET Framework 4.6.2+", "Microsoft Edge WebView2 Runtime (Evergreen)"],
    }
    (package_root / "package-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(package_root.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(dist).as_posix())
    digest = hashlib.sha256()
    with zip_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    zip_path.with_suffix(".zip.sha256").write_text(f"{digest.hexdigest()}  {zip_path.name}\n", encoding="ascii")
    print(f"Built {zip_path} ({zip_path.stat().st_size / 1048576:.1f} MiB)", flush=True)


def _publish_package(stage: Path, output: Path) -> None:
    paths = (Path("dist") / APP_NAME, Path(ZIP_NAME), Path(ZIP_NAME + ".sha256"))
    (output / "dist").mkdir(exist_ok=True)
    previous = output / ".publish-previous"
    # Also serializes publishers. After a process crash leave the backup for recovery.
    previous.mkdir(exist_ok=False)
    saved: list[Path] = []
    installed: list[Path] = []
    try:
        for path in paths:
            if (output / path).exists():
                (output / path).rename(previous / path.name)
                saved.append(path)
        for path in paths:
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


def build(config: dict, runtime: list[tuple[Path, Path]], assets: list[Path], *, output: Path,
          checkout: Path | None = None) -> None:
    _claim_build_directory(output, checkout)
    with tempfile.TemporaryDirectory(prefix=".package-", dir=output) as stage:
        _build_staged(config, runtime, assets, Path(stage))
        _publish_package(Path(stage), output)
    print(f"Published {output / ZIP_NAME}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true", help="Validate inputs and show the copy plan without writing output")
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
    config, runtime, assets = build_plan()
    print(f"Portable directory: {output / 'dist' / APP_NAME}", flush=True)
    print(f"ZIP: {output / ZIP_NAME}", flush=True)
    if not args.plan:
        build(config, runtime, assets, output=output, checkout=checkout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
