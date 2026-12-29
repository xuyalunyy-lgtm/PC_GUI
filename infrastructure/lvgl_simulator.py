"""Build and run a local LVGL 9 simulator project (SDL2 default, Windows Driver optional)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from domain.generation import resolve_generation_target
from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS, project_target
from domain.display_profile import project_for_display
from domain.project import CONTAINER_TYPES, named_font_symbol, normalize_project, project_default_font_size, project_font_sizes, project_font_symbol, project_named_font_pairs, project_named_fonts, validate_spec
from domain.simulator_data import without_simulator_data
from infrastructure import lvgl8_simulator
from infrastructure.assets import resolve_dependencies
from infrastructure.font_subset import (
    _font_range_args, _generation_font_sizes, _patch_converted_font_c, _project_font_header_text,
    project_font_manifest, project_text, referenced_project_font_sizes,
)
from infrastructure.paths import APP_ROOT, FONT_DIR, RESOURCE_ROOT, RUNTIME_DIR, runtime_search_roots
from infrastructure.processes import consoleless_process_options
from infrastructure.project_assets import ProjectAssets
from infrastructure.simulator_video import interlude_dispatch
from infrastructure.simulator_demo import demo_data_header, demo_font_spec, demo_hooks
from codegen.api import generate
# Moved to focused modules; imported back so existing callers and patches keep working.
from infrastructure.tool_runner import (  # noqa: F401
    OperationCancelled, ProgressCallback, _check_cancel, _report, _kill_process_tree, _run_cancellable,
    _write_text_if_changed, _sha256_file,
)
from infrastructure.font_tools import (  # noqa: F401
    FONT_CONVERTER, font_converter_profile_at, find_font_converter, _FONT_OUTPUT_FORMAT, generate_project_font,
    materialize_display_fonts, generate_preview_font_bins,
)
from infrastructure.simulator_sources import (  # noqa: F401
    PREVIEW_BACKEND_SDL, PREVIEW_BACKEND_WINDOWS, DEFAULT_PREVIEW_BACKEND, normalize_preview_backend,
    _cmake_text, simulator_memory_budget, _lv_conf_text, _main_text,
)


LVGL9_SIMULATOR_TAG = f"v{DEFAULT_RELEASE}"
LVGL_GITHUB_URL = "https://github.com/lvgl/lvgl.git"
DOWNLOAD_HEADERS = {
    "User-Agent": "UI-Productivity-Tool/1.0 (+https://github.com)",
    "Accept": "application/octet-stream,application/zip;q=0.9,*/*;q=0.1",
}

# These are portable, pinned Windows x64 packages.  Keeping the versions here
# makes a simulator build reproducible and avoids modifying the user's PATH.
# sha256 of each release asset as GitHub reports it (CMake's also matches its
# published cmake-4.4.3-SHA-256.txt). A download that differs is rejected.
PORTABLE_TOOLCHAIN = {
    "cmake": {
        "version": "4.4.3",
        "url": "https://github.com/Kitware/CMake/releases/download/v4.4.3/cmake-4.4.3-windows-x86_64.zip",
        "sha256": "4d52ebab7193a698651639ed80d8d04fd903358843572cf44c7fd234cb7c26ab",
        "directory": "cmake-4.4.3",
        "executable": "bin/cmake.exe",
    },
    "ninja": {
        "version": "1.13.2",
        "url": "https://github.com/ninja-build/ninja/releases/download/v1.13.2/ninja-win.zip",
        "sha256": "07fc8261b42b20e71d1720b39068c2e14ffcee6396b76fb7a795fb460b78dc65",
        "directory": "ninja-1.13.2",
        "executable": "ninja.exe",
    },
    "compiler": {
        "version": "20260616",
        "url": "https://github.com/mstorsjo/llvm-mingw/releases/download/20260616/llvm-mingw-20260616-ucrt-x86_64.zip",
        "sha256": "b9b68a4d276e16fa25802aaba458e4638f64b3884c290aaccdc2d87083b6ca35",
        "directory": "llvm-mingw-20260616-ucrt-x86_64",
        "executable": "bin/clang.exe",
    },
}

# Official SDL2 2.32.10 MinGW x64 development package.  SHA-256 is of the
# GitHub release asset SDL2-devel-2.32.10-mingw.tar.gz.
SDL2_RUNTIME = {
    "version": "2.32.10",
    "url": "https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-devel-2.32.10-mingw.tar.gz",
    "sha256": "83a5d74012311edc3c0d40ea6faecbe57ad692aa033fa5dc273cc937e3938ff2",
    "directory": "SDL2-2.32.10",
    "header": "x86_64-w64-mingw32/include/SDL2/SDL.h",
    "include": "x86_64-w64-mingw32/include",
    "import_lib": "x86_64-w64-mingw32/lib/libSDL2.dll.a",
    "dll": "x86_64-w64-mingw32/bin/SDL2.dll",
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
    demo_data: bool = False


def _build_helper_pids(build_dir: Path) -> list[int]:
    """Find helpers explicitly targeting this build directory, even with a shared SDK."""
    directory = re.escape(build_dir.resolve().as_posix())
    build_argument = re.compile(
        rf'(?:^|\s)(?:--build\s+|-[BC]\s*)(?:"{directory}/?"|{directory}/?)(?=\s|$)',
        re.IGNORECASE,
    )
    try:
        listing = subprocess.run(
            ["wmic", "process", "where", "\"Name='ninja.exe' or Name='cmake.exe'\"", "get", "ProcessId,CommandLine,ExecutablePath", "/FORMAT:LIST"],
            capture_output=True, text=True, errors="replace", timeout=15,
            **consoleless_process_options(),
        )
        blob = listing.stdout
    except OSError as exc:
        blob = ""
        listing = type("R", (), {"returncode": -1, "stderr": str(exc)})()
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in blob.splitlines():
        if not line.strip():
            if current:
                records.append(current)
                current = {}
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        current[key.strip()] = value.strip()
    if current:
        records.append(current)
    # WMIC is removed from current Windows releases.  It is also commonly
    # absent from the frozen application's PATH, so fall back to the Windows
    # PowerShell installed with the OS rather than silently treating live
    # CMake/Ninja helpers as gone.
    if not records and sys.platform == "win32":
        powershell = Path(__import__("os").environ.get("SystemRoot", r"C:\\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        try:
            fallback = subprocess.run(
                [str(powershell), "-NoProfile", "-Command", "Get-CimInstance Win32_Process -Filter \"Name = 'ninja.exe' OR Name = 'cmake.exe'\" | Select-Object ProcessId,CommandLine,ExecutablePath | ConvertTo-Json -Compress"],
                capture_output=True, text=True, errors="replace", timeout=15,
                **consoleless_process_options(),
            )
            parsed = json.loads(fallback.stdout or "[]")
            if isinstance(parsed, dict):
                parsed = [parsed]
            records = [
                {"ProcessId": str(item.get("ProcessId", "")), "CommandLine": str(item.get("CommandLine", "")), "ExecutablePath": str(item.get("ExecutablePath", ""))}
                for item in parsed if isinstance(item, dict)
            ]
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    pids: list[int] = []
    for record in records:
        # A pathless Ninja is stopped with its owning CMake process tree.
        # Its executable path alone is shared by independent, live builds.
        command = record.get("CommandLine", "").replace("\\", "/")
        if not build_argument.search(command):
            continue
        try:
            pids.append(int(record["ProcessId"]))
        except (KeyError, ValueError):
            continue
    return pids


def _stop_stale_build_processes(build_dir: Path) -> list[int]:
    """Free .ninja_log so CMake restat / Ninja can reopen it."""
    pids = _build_helper_pids(build_dir)
    for pid in pids:
        _kill_process_tree(pid)
    restat = build_dir / ".ninja_log.restat"
    if restat.is_file():
        try:
            restat.unlink()
        except OSError:
            pass
    return pids


def _reset_ninja_metadata(build_dir: Path) -> list[str]:
    """Discard only Ninja's rebuild bookkeeping after a failed recompaction.

    ``ninja -t restat`` rewrites ``.ninja_log`` atomically.  On Windows a
    cancelled/stale Ninja (or an endpoint scanner) can leave that replacement
    unavailable, which makes CMake's *generate* step fail before compilation.
    These files are derived build metadata, so removing them is safe: the
    next Ninja invocation recreates them and rechecks the real inputs.
    """
    removed: list[str] = []
    for name in (".ninja_log.restat", ".ninja_log", ".ninja_deps"):
        path = build_dir / name
        if not path.is_file():
            continue
        try:
            path.unlink()
            removed.append(name)
        except OSError:
            # The retry below remains useful when a short-lived lock clears;
            # keep the original diagnostic if it does not.
            continue
    return removed


def _is_ninja_recompaction_failure(output: str) -> bool:
    return "failed recompaction" in output.lower() and "ninja" in output.lower()


def application_directory() -> Path:
    """Return the install directory, including a frozen application build."""
    return APP_ROOT


def bundled_runtime_directory() -> Path:
    """Writable runtime cache; source checkouts retain their runtime directory."""
    return RUNTIME_DIR


def sdl2_paths_at(root: Path) -> dict[str, str]:
    """Return SDL2 header, import library and runtime DLL paths if they exist."""
    root = root.resolve()
    package = root / "sdl2" / str(SDL2_RUNTIME["directory"])
    header = package / str(SDL2_RUNTIME["header"])
    include = package / str(SDL2_RUNTIME["include"])
    import_lib = package / str(SDL2_RUNTIME["import_lib"])
    dll = package / str(SDL2_RUNTIME["dll"])
    if not (header.is_file() and import_lib.is_file() and dll.is_file() and include.is_dir()):
        return {}
    return {
        "sdl_root": str(package),
        "sdl_include": str(include),
        "sdl_import": str(import_lib),
        "sdl_dll": str(dll),
        "sdl_version": str(SDL2_RUNTIME["version"]),
    }


def runtime_profile_at(root: Path, release: str = DEFAULT_RELEASE) -> dict[str, str]:
    """Discover a complete runtime directory without changing files.

    When a Native SDK manifest (``native-sdk-manifest.json``) is present in
    ``root``, its schema, compatibility ID, and critical file checksums must
    validate; a mismatched or corrupted SDK root is rejected rather than mixed
    with stale cache files.
    """
    root = root.resolve()
    from infrastructure.native_sdk import SDK_MANIFEST_NAME, validate_manifest_at

    if (root / SDK_MANIFEST_NAME).is_file():
        ok_manifest, _reason, _errors, _manifest = validate_manifest_at(root, verify_all_files=False)
        if not ok_manifest:
            return {}
    lvgl = root / f"lvgl-{release}"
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
    result.update(font_converter_profile_at(root))
    result.update(sdl2_paths_at(root))
    return result


def find_embedded_runtime(release: str = DEFAULT_RELEASE) -> dict[str, str]:
    """Discover a complete sidecar runtime without changing files."""
    for root in runtime_search_roots():
        profile = runtime_profile_at(root, release)
        if profile:
            return profile
    return {}


def prepare_target_sdk(destination: Path, release: str, *, reuse_installed: bool = True,
                       cancel_event=None, progress_callback=None) -> Path:
    """Find the pinned sources or publish a completed download into the user cache."""
    if release not in TARGETS:
        raise ValueError(f"未注册的 LVGL SDK：{release}")
    name = f"lvgl-{release}"
    for root in (destination, *(runtime_search_roots() if reuse_installed else ())):
        if (root / name / "lvgl.h").is_file():
            return root / name
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".lvgl-sdk-", dir=destination) as temp:
        stage = Path(temp)
        archive = stage / f"{name}.zip"
        _download_zip(f"https://codeload.github.com/lvgl/lvgl/zip/refs/tags/v{release}", archive,
                      cancel_event=cancel_event, progress_callback=progress_callback)
        _extract_zip(archive, stage / name, "lvgl.h")
        _check_cancel(cancel_event)
        try:
            (stage / name).rename(destination / name)
        except FileExistsError:
            if not (destination / name / "lvgl.h").is_file():
                raise
    return destination / name


def _tool_available(command: str) -> bool:
    return bool(command and (shutil.which(command) or Path(command).exists()))


def _apply_download_mirror(url: str) -> str:
    """Rewrite upstream download URLs when mirror environment variables are configured."""
    github_mirror = os.environ.get("AGENT_GUI_GITHUB_MIRROR", "").strip()
    if github_mirror and url.startswith(("https://github.com/", "https://codeload.github.com/")):
        if "{url}" in github_mirror:
            return github_mirror.format(url=url)
        return github_mirror.rstrip("/") + "/" + url
    node_mirror = os.environ.get("AGENT_GUI_NODE_MIRROR", "").strip()
    if node_mirror and url.startswith("https://nodejs.org/dist/"):
        return node_mirror.rstrip("/") + "/" + url.removeprefix("https://nodejs.org/dist/")
    npm_mirror = os.environ.get("AGENT_GUI_NPM_REGISTRY", "").strip()
    if npm_mirror and url.startswith("https://registry.npmjs.org/"):
        return npm_mirror.rstrip("/") + "/" + url.removeprefix("https://registry.npmjs.org/")
    return url


def _download_file(
    url: str,
    archive: Path,
    *,
    expected_sha256: str | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> None:
    """Download a file with mirror support, HTTP Range resume, and optional SHA-256 verification."""
    import urllib.error

    resolved_url = _apply_download_mirror(url)
    part_path = archive.with_name(archive.name + ".part")
    last_error: Exception | None = None
    for _attempt in range(1, 4):
        try:
            _check_cancel(cancel_event)
            resume_from = part_path.stat().st_size if part_path.is_file() else 0
            headers = dict(DOWNLOAD_HEADERS)
            if resume_from > 0:
                headers["Range"] = f"bytes={resume_from}-"
                _report(progress_callback, f"续传: {archive.name} ({resume_from // 1024} KiB)")
            else:
                _report(progress_callback, f"下载: {archive.name}")
            request = urllib.request.Request(resolved_url, headers=headers)
            try:
                response = urllib.request.urlopen(request, timeout=120)
            except urllib.error.HTTPError as exc:
                if exc.code == 416 and resume_from > 0:
                    part_path.unlink(missing_ok=True)
                    resume_from = 0
                    headers.pop("Range", None)
                    response = urllib.request.urlopen(urllib.request.Request(resolved_url, headers=headers), timeout=120)
                else:
                    raise
            with response:
                status = getattr(response, "status", None)
                if status is None and hasattr(response, "getcode"):
                    status = response.getcode()
                mode = "ab" if (resume_from > 0 and status == 206) else "wb"
                with part_path.open(mode) as output:
                    while chunk := response.read(1024 * 1024):
                        _check_cancel(cancel_event)
                        output.write(chunk)
            if expected_sha256:
                digest = _sha256_file(part_path)
                if digest.lower() != expected_sha256.strip().lower():
                    part_path.unlink(missing_ok=True)
                    raise ValueError(f"{archive.name} 校验失败: 期望 {expected_sha256}，实际 {digest}")
            part_path.replace(archive)
            return
        except OperationCancelled:
            raise
        except (OSError, ValueError) as exc:
            last_error = exc
            if isinstance(exc, ValueError):
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass
    try:
        part_path.unlink(missing_ok=True)
    except OSError:
        pass
    raise OSError(f"下载失败（已重试 3 次）: {last_error}")


def _download_zip(
    url: str,
    archive: Path,
    *,
    expected_sha256: str | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> None:
    """Download a ZIP archive with mirror/resume/hash support and reject non-ZIP payloads early."""
    last_error: Exception | None = None
    for _attempt in range(1, 3):
        try:
            _download_file(
                url,
                archive,
                expected_sha256=expected_sha256,
                cancel_event=cancel_event,
                progress_callback=progress_callback,
            )
            with archive.open("rb") as downloaded:
                if downloaded.read(4) != b"PK\x03\x04":
                    raise ValueError("下载内容不是 ZIP 文件")
            return
        except OperationCancelled:
            raise
        except (OSError, ValueError) as exc:
            last_error = exc
            archive.unlink(missing_ok=True)
            if isinstance(exc, OSError):
                break
    raise OSError(f"下载失败: {last_error}")


def download_lvgl9(destination: Path, tag: str = LVGL9_SIMULATOR_TAG, *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None) -> tuple[Path, str]:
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
        _report(progress_callback, f"下载 LVGL {tag}")
        result = _run_cancellable([git, "clone", "--depth", "1", "--branch", tag, LVGL_GITHUB_URL, str(destination)], cancel_event=cancel_event)
        if result.returncode == 0 and (destination / "lvgl.h").is_file():
            return destination, "git"
        if destination.exists():
            shutil.rmtree(destination)
    archive_url = f"https://github.com/lvgl/lvgl/archive/refs/tags/{tag}.zip"
    archive = destination.parent / f"{destination.name}-{tag}.zip"
    try:
        _download_zip(archive_url, archive, cancel_event=cancel_event, progress_callback=progress_callback)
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


def _extract_tarball(archive: Path, destination: Path, expected_file: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.extracting-", dir=destination.parent))
    try:
        with tarfile.open(archive, "r:gz") as bundle:
            staging_root = staging.resolve()
            for member in bundle.getmembers():
                target = (staging_root / member.name).resolve()
                if not str(target).startswith(str(staging_root) + "\\") and target != staging_root:
                    raise ValueError("下载的 SDL2 压缩包包含不安全路径")
            bundle.extractall(staging)
        source = staging
        if not (source / expected_file).is_file():
            children = [item for item in staging.iterdir() if item.is_dir()]
            if len(children) == 1 and (children[0] / expected_file).is_file():
                source = children[0]
        if not (source / expected_file).is_file():
            raise FileNotFoundError(f"SDL2 压缩包中未找到 {expected_file}")
        if destination.exists():
            raise FileExistsError(f"目标目录非空，拒绝覆盖: {destination}")
        shutil.move(str(source), str(destination))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def prepare_sdl2_runtime(destination: Path, *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None) -> tuple[dict[str, str], list[str]]:
    """Download and cache the pinned SDL2 x64 MinGW runtime used by PC preview."""
    destination = destination.resolve()
    _check_cancel(cancel_event)
    existing = sdl2_paths_at(destination)
    if existing:
        return existing, [f"sdl2 {SDL2_RUNTIME['version']}: 已有缓存"]
    package_root = destination / "sdl2"
    package_root.mkdir(parents=True, exist_ok=True)
    target = package_root / str(SDL2_RUNTIME["directory"])
    if target.exists():
        existing = sdl2_paths_at(destination)
        if existing:
            return existing, [f"sdl2 {SDL2_RUNTIME['version']}: 已有缓存"]
        raise FileExistsError(f"SDL2 目录不完整，拒绝覆盖: {target}")
    # Cancelled workers and separate application instances can overlap.  Each
    # invocation owns its download and extraction paths, and only a complete
    # package is published to the shared cache with a same-volume rename.
    workspace = Path(tempfile.mkdtemp(prefix=f".{SDL2_RUNTIME['directory']}-", dir=package_root))
    archive = workspace / "download.tar.gz"
    extracted = workspace / "sdl2" / str(SDL2_RUNTIME["directory"])
    try:
        _download_file(str(SDL2_RUNTIME["url"]), archive, cancel_event=cancel_event, progress_callback=progress_callback)
        _check_cancel(cancel_event)
        digest = _sha256_file(archive)
        if digest.lower() != str(SDL2_RUNTIME["sha256"]).lower():
            raise ValueError(f"SDL2 校验失败: 期望 {SDL2_RUNTIME['sha256']}，实际 {digest}")
        _extract_tarball(archive, extracted, str(SDL2_RUNTIME["header"]))
        if not sdl2_paths_at(workspace):
            raise FileNotFoundError("SDL2 解压后缺少头文件、导入库或运行 DLL")
        _check_cancel(cancel_event)
        existing = sdl2_paths_at(destination)
        if existing:
            return existing, [f"sdl2 {SDL2_RUNTIME['version']}: 已有缓存"]
        if target.exists():
            existing = sdl2_paths_at(destination)
            if existing:
                return existing, [f"sdl2 {SDL2_RUNTIME['version']}: 已有缓存"]
            raise FileExistsError(f"SDL2 目录不完整，拒绝覆盖: {target}")
        try:
            extracted.rename(target)
        except OSError:
            # Another worker may have published the same verified package
            # after our existence check.  Never overwrite or delete its files.
            existing = sdl2_paths_at(destination)
            if existing:
                return existing, [f"sdl2 {SDL2_RUNTIME['version']}: 已有缓存"]
            raise
    finally:
        # Antivirus/indexer locks can outlive our handles briefly on Windows.
        # Cleanup is confined to this invocation and cannot mask its result.
        shutil.rmtree(workspace, ignore_errors=True)
    paths = sdl2_paths_at(destination)
    if not paths:
        raise FileNotFoundError("SDL2 解压后缺少头文件、导入库或运行 DLL")
    return paths, [f"sdl2 {SDL2_RUNTIME['version']}: 下载完成"]


def download_portable_toolchain(destination: Path, *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None) -> tuple[dict[str, str], list[str]]:
    """Download or reuse portable CMake, Ninja and LLVM-MinGW.

    The return value is ready to merge into the simulator profile and a list
    describing whether each dependency was downloaded or reused.
    """
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    profile: dict[str, str] = {}
    status: list[str] = []
    for key, item in PORTABLE_TOOLCHAIN.items():
        _check_cancel(cancel_event)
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
            _download_zip(str(item["url"]), archive, expected_sha256=item.get("sha256"), cancel_event=cancel_event, progress_callback=progress_callback)
            _extract_zip(archive, target, str(item["executable"]))
            profile[key] = str(executable)
            status.append(f"{key}: 下载完成")
        finally:
            if archive.exists():
                archive.unlink()
    return profile, status


def download_font_converter(destination: Path, *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None) -> tuple[dict[str, str], list[str]]:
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
        _download_zip(str(node["url"]), archive, expected_sha256=node.get("sha256"), cancel_event=cancel_event, progress_callback=progress_callback)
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
        _download_file(str(converter["url"]), archive, expected_sha256=converter.get("sha256"), cancel_event=cancel_event, progress_callback=progress_callback)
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


def prepare_embedded_runtime(destination: Path, *, release: str = DEFAULT_RELEASE, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None) -> tuple[dict[str, str], list[str]]:
    """Populate a distributable runtime directory with all simulator prerequisites."""
    destination = destination.resolve()
    _report(progress_callback, "准备 LVGL 模拟器环境")
    if release != DEFAULT_RELEASE:
        lvgl = prepare_target_sdk(destination, release, cancel_event=cancel_event, progress_callback=progress_callback)
        shared = find_embedded_runtime()
        if shared:
            return {**shared, "lvgl_root": str(lvgl)}, [f"LVGL {release}: {lvgl}"]
        method = "reuse"
    else:
        lvgl, method = download_lvgl9(destination / f"lvgl-{release}", cancel_event=cancel_event, progress_callback=progress_callback)
    tools, result = download_portable_toolchain(destination / "toolchain", cancel_event=cancel_event, progress_callback=progress_callback)
    font_tools, font_result = download_font_converter(destination / "font_tools", cancel_event=cancel_event, progress_callback=progress_callback)
    sdl_tools, sdl_result = prepare_sdl2_runtime(destination, cancel_event=cancel_event, progress_callback=progress_callback)
    profile = {"lvgl_root": str(lvgl), **tools, **font_tools, **sdl_tools}
    source = "已有缓存" if method == "reuse" else "下载完成"
    return profile, [f"lvgl: {source}", *result, *font_result, *sdl_result]


def preflight(
    spec: dict[str, Any],
    profile: dict[str, Any],
    *,
    check_assets: bool = True,
    resources: ProjectAssets | None = None,
    document_dir: Path | None = None,
) -> list[PreflightFinding]:
    """Check only local prerequisites; this function never changes files."""
    findings: list[PreflightFinding] = []
    try:
        validate_spec(spec)
        api = resolve_generation_target(spec)
    except ValueError as exc:
        return [PreflightFinding("错误", f"DSL 无效: {exc}")]
    project = normalize_project(spec)
    if project.get("framework") != "lvgl":
        findings.append(PreflightFinding("错误", "真实模拟器第一版仅支持 LVGL 项目"))
    target = project_target(project)
    backend = normalize_preview_backend(str(profile.get("backend", DEFAULT_PREVIEW_BACKEND)))
    if target.major == "8" and (backend != PREVIEW_BACKEND_SDL or api != 2):
        findings.append(PreflightFinding("错误", "LVGL 8 原生模拟器需要 SDL2 和生成器 API v2，请选择设备 SDK"))
    if backend not in {PREVIEW_BACKEND_SDL, PREVIEW_BACKEND_WINDOWS}:
        findings.append(PreflightFinding("错误", f"未知预览后端: {backend}（支持 sdl 或 windows_legacy）"))
    has_video = any("native_mp4" in widget for page in project["pages"] for widget in page.get("widgets", ()))
    if backend == PREVIEW_BACKEND_SDL or has_video:
        header = Path(str(profile.get("sdl_include", ""))) / "SDL2" / "SDL.h"
        import_lib = Path(str(profile.get("sdl_import", "")))
        dll = Path(str(profile.get("sdl_dll", "")))
        if not header.is_file() or not import_lib.is_file() or not dll.is_file():
            findings.append(PreflightFinding("错误", "SDL2 运行时未就绪：需要头文件、导入库和 SDL2.dll"))
    lvgl_root = Path(str(profile.get("lvgl_root", "")))
    if not lvgl_root.is_dir() or not (lvgl_root / "lvgl.h").is_file():
        findings.append(PreflightFinding("错误", f"需要包含 lvgl.h 的 LVGL {target.release} 源码目录"))
    else:
        version_file = lvgl_root / "lv_version.h"
        if not version_file.is_file():
            version_file = lvgl_root / "lvgl.h"
        macros = dict(re.findall(r"^#define\s+LVGL_VERSION_(MAJOR|MINOR|PATCH)\s+(\d+)",
                                 version_file.read_text("utf-8"), re.MULTILINE))
        actual = ".".join(macros.get(key, "?") for key in ("MAJOR", "MINOR", "PATCH"))
        if actual != target.release:
            findings.append(PreflightFinding("错误", f"工程要求 LVGL {target.release}，SDK 实际为 {actual}：{lvgl_root}"))
    cmake = str(profile.get("cmake", "cmake"))
    if not _tool_available(cmake):
        findings.append(PreflightFinding("错误", f"找不到 CMake: {cmake}"))
    compiler = str(profile.get("compiler", ""))
    if compiler and not _tool_available(compiler):
        findings.append(PreflightFinding("错误", f"找不到编译器: {compiler}"))
    ninja = str(profile.get("ninja", ""))
    if ninja and not _tool_available(ninja):
        findings.append(PreflightFinding("错误", f"找不到 Ninja: {ninja}"))
    if check_assets:
        try:
            resolve_dependencies(project_for_display(project), resources or ProjectAssets())
            interlude_dispatch(project, document_dir, api)
        except (ValueError, OSError) as exc:
            findings.append(PreflightFinding("错误", str(exc)))
    if not findings:
        backend_name = "SDL2" if backend == PREVIEW_BACKEND_SDL else "Windows Driver 兼容"
        findings.append(PreflightFinding("通过", f"LVGL {target.release} {backend_name} 模拟器预检通过"))
    return findings


def _native_ui_inputs(generated: Path, api: int, emitted: list[Path]) -> tuple[list[Path], list[Path]]:
    if api >= 2:
        # Read the manifest generate() just wrote, including preserved user modules.
        build = json.loads((generated / "ui_manifest.json").read_bytes())["build"]
        return [generated / name for name in build["sources"]], [generated / name for name in build["include_dirs"]]
    # V1's public delivery format predates the build inventory.
    includes = [generated / name for name in (".", "pages", "components", "data", "router", "user")]
    source_dirs = {*includes, generated / "dependencies/lvgl_assets"}
    return [path for path in emitted if path.suffix == ".c" and path.parent in source_dirs], includes


def create_project(
    spec: dict[str, Any], output_dir: Path, profile: dict[str, Any], *, resources: ProjectAssets | None = None,
    document_dir: Path | None = None, demo_data: bool = True,
) -> SimulatorProject:
    """Generate a self-contained CMake simulator project under output_dir/.ui_simulator."""
    api = resolve_generation_target(spec)
    spec = project_for_display(spec)
    resources = resources or ProjectAssets()
    findings = preflight(spec, profile, resources=resources, document_dir=document_dir)
    errors = [item.message for item in findings if item.level == "错误"]
    if errors:
        raise ValueError("\n".join(errors))
    # CMake evaluates asset paths from the generated project directory, not the
    # caller's current working directory. Keep this absolute when a caller
    # supplied a relative preview/output directory.
    output_dir = Path(output_dir).resolve()
    project_spec = normalize_project(spec)
    project_spec["generator_api_version"] = api
    v8 = project_target(project_spec).major == "8"
    interlude = interlude_dispatch(project_spec, document_dir, api)
    root = output_dir / (".ui_simulator_v8" if v8 else ".ui_simulator")
    generated_dir = root / "generated"
    build_dir = root / "build"
    # Like the device, each font size holds only the characters that can render at it.
    # live_preview makes the pages call ui_sim_widget_created (simulator_main.c) for every widget.
    hooks = demo_hooks(project_spec) if demo_data else None
    project_spec = without_simulator_data(project_spec)
    emitted = generate(project_spec, generated_dir, embed_lvgl_font=True, live_preview=hooks or not v8, resources=resources,
                       per_size_fonts=True)
    sources, includes = _native_ui_inputs(generated_dir, api, emitted)
    dependencies = generated_dir / "dependencies"
    font_dir = dependencies / "fonts"
    ui_sources = [path for path in sources if dependencies not in path.parents]
    sizes = _generation_font_sizes(project_spec, generated_dir, sources=ui_sources)
    font_profile = {**find_font_converter(), **profile}
    if hooks:
        demo = (RESOURCE_ROOT / "infrastructure" / "simulator_demo.h").read_text(encoding="utf-8")
        _write_text_if_changed(root / "simulator_demo.h", demo)
        _write_text_if_changed(root / "simulator_demo_data.h", demo_data_header(hooks))
    font = generate_project_font(
        demo_font_spec(project_spec, hooks), generated_dir, font_profile, sizes=sizes, resources=resources,
        per_size=True, extra_default_glyphs=hooks.default_glyphs if hooks else "",
    )
    sources = [path for path in sources if path.parent != font_dir]
    if font is not None:
        sources.extend(font_dir / f"{project_font_symbol(size)}.c" for size in sizes)
    if font_dir not in includes:
        includes.append(font_dir)  # Even a preview using LVGL's default font has a generated alias header.
    project = SimulatorProject(root=root, generated_dir=generated_dir, build_dir=build_dir, demo_data=bool(hooks))
    delivery_profile = dict(profile)
    delivery_profile["lvgl_major"] = project_target(project_spec).major
    delivery_profile["assets_dir"] = str(dependencies / "lvgl_assets")
    delivery_profile["backend"] = normalize_preview_backend(str(delivery_profile.get("backend", DEFAULT_PREVIEW_BACKEND)))
    if interlude:
        _write_text_if_changed(root / "video_target.h", interlude)
        source = RESOURCE_ROOT / "infrastructure" / "simulator_mp4.cpp"
        _write_text_if_changed(root / source.name, source.read_text(encoding="utf-8"))
    _write_text_if_changed(root / "CMakeLists.txt", _cmake_text(project, delivery_profile, sources, includes,
                                                               interlude=bool(interlude)))
    width, height = int(project_spec["screen"]["width"]), int(project_spec["screen"]["height"])
    if v8:
        config = lvgl8_simulator.config(width, height, simulator_memory_budget(width, height))
        main = lvgl8_simulator.MAIN
    else:
        config = _lv_conf_text(width, height, delivery_profile["backend"])
        main = _main_text(project_spec, delivery_profile["backend"])
    if hooks:
        main += '\n#include "simulator_demo.h"\n'
    _write_text_if_changed(root / "lv_conf.h", config)
    _write_text_if_changed(root / "simulator_main.c", main)
    _write_text_if_changed(root / "profile.json", json.dumps(delivery_profile, ensure_ascii=False, indent=2) + "\n")
    return project


def _cmake_tool_path(command: str) -> str:
    if not command:
        return ""
    if Path(command).is_file():
        return os.path.abspath(command)
    path = shutil.which(command)
    return os.path.abspath(path) if path else ""


def _cmake_cache_matches(project: SimulatorProject, cmake: str, ninja: str, compiler: str) -> bool:
    """Check whether CMake can safely configure in the existing build tree."""
    cache_path = project.build_dir / "CMakeCache.txt"
    graph = project.build_dir / "build.ninja"
    if (project.build_dir / ".cmake_configure_pending").exists():
        return False
    try:
        text = cache_path.read_text(encoding="utf-8", errors="replace")
        # A legacy failed configure can write a new cache without replacing
        # its old build graph, even when the tool paths still match.
        if graph.is_file() and cache_path.stat().st_mtime > graph.stat().st_mtime + 1e-3:
            return False
    except FileNotFoundError:
        return False
    cache = {}
    for line in text.splitlines():
        if line.startswith("CMAKE_"):
            name, _, entry = line.partition(":")
            _, separator, value = entry.partition("=")
            if separator:
                cache[name] = value

    generator = cache.get("CMAKE_GENERATOR")
    if not generator or (ninja and generator != "Ninja"):
        return False
    for name, path in (("CMAKE_HOME_DIRECTORY", project.root), ("CMAKE_CACHEFILE_DIR", project.build_dir)):
        cached = cache.get(name, "")
        if not cached or Path(os.path.abspath(cached)) != Path(os.path.abspath(path)):
            return False
    tools = [("CMAKE_COMMAND", cmake), ("CMAKE_C_COMPILER", compiler)]
    # Some generators (e.g. Visual Studio) look up the build program on demand.
    if generator.startswith("Ninja") or "CMAKE_MAKE_PROGRAM" in cache:
        tools.append(("CMAKE_MAKE_PROGRAM", ninja))
    for name, expected in tools:
        value = cache.get(name, "")
        if value == "NOTFOUND" or value.endswith("-NOTFOUND"):
            return False
        cached = _cmake_tool_path(value)
        if not cached or (expected and Path(cached) != Path(expected)):
            return False
    # project() reloads the compiler from this generated file. After a failed
    # relocation its path can disagree with an otherwise current CMakeCache.
    if compiler:
        for record in (project.build_dir / "CMakeFiles").glob("*/CMakeCCompiler.cmake"):
            match = re.search(r'^set\(CMAKE_C_COMPILER "([^"]+)"\)', record.read_text("utf-8"), re.MULTILINE)
            if not match or Path(match[1]) != Path(compiler):
                return False
    return True


def _needs_cmake_configure(project: SimulatorProject) -> bool:
    build = project.build_dir
    if not (build / "build.ninja").is_file():
        return True
    try:
        cache_mtime = (build / "CMakeCache.txt").stat().st_mtime
    except FileNotFoundError:
        return True
    for path in (project.root / "CMakeLists.txt", project.root / "lv_conf.h"):
        if path.is_file() and path.stat().st_mtime > cache_mtime + 1e-3:
            return True
    return False


def _reset_cmake_metadata(build_dir: Path) -> None:
    # Like CMake --fresh, but also on CMake 3.20. Never remove the preview
    # directory, simulator executable, runtime files, or generated sources.
    (build_dir / "CMakeCache.txt").unlink(missing_ok=True)
    (build_dir / "build.ninja").unlink(missing_ok=True)
    cmake_files = build_dir / "CMakeFiles"
    if cmake_files.is_dir():
        shutil.rmtree(cmake_files)


def configure_and_build(project: SimulatorProject, profile: dict[str, Any], *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None) -> tuple[int, str]:
    cmake = str(profile.get("cmake", "cmake"))
    cmake_path = _cmake_tool_path(cmake)
    ninja = _cmake_tool_path(str(profile.get("ninja", "")))
    compiler = _cmake_tool_path(str(profile.get("compiler", "")))
    cache_matches = _cmake_cache_matches(project, cmake_path, ninja, compiler)
    output = ""
    if project.build_dir.is_dir():
        _stop_stale_build_processes(project.build_dir)
    if not cache_matches or _needs_cmake_configure(project):
        _report(progress_callback, "配置 CMake 工程")
        configure_command = [cmake, "-S", str(project.root), "-B", str(project.build_dir)]
        if ninja:
            configure_command.extend(["-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={ninja}"])
        if compiler:
            configure_command.append(f"-DCMAKE_C_COMPILER={compiler}")
        pending = project.build_dir / ".cmake_configure_pending"
        try:
            _check_cancel(cancel_event)
            project.build_dir.mkdir(parents=True, exist_ok=True)
            # A failed/cancelled configure can leave a valid-looking cache and
            # graph (including one it has already written). Only success makes
            # that pair eligible for incremental builds again.
            pending.touch()
            if not cache_matches:
                _reset_cmake_metadata(project.build_dir)
            configure = _run_cancellable(configure_command, cancel_event=cancel_event)
        except OperationCancelled as exc:
            return -1, str(exc)
        output = configure.stdout + configure.stderr
        if configure.returncode and _is_ninja_recompaction_failure(output):
            removed = _reset_ninja_metadata(project.build_dir)
            _report(progress_callback, "正在恢复 Ninja 构建缓存并重试")
            retry_note = "\n检测到 Ninja 缓存重整权限冲突"
            if removed:
                retry_note += "，已重置 " + ", ".join(removed)
            retry_note += "，正在重试 CMake 配置。\n"
            try:
                configure = _run_cancellable(configure_command, cancel_event=cancel_event)
            except OperationCancelled as exc:
                return -1, output + retry_note + str(exc)
            output += retry_note + configure.stdout + configure.stderr
        if configure.returncode:
            return configure.returncode, output
        pending.unlink()
    else:
        output = "skip cmake configure: existing build directory\n"
    _report(progress_callback, "编译 LVGL 模拟器")
    try:
        build = _run_cancellable([cmake, "--build", str(project.build_dir), "--config", "Debug"], cancel_event=cancel_event)
    except OperationCancelled as exc:
        return -1, output + str(exc)
    return build.returncode, output + build.stdout + build.stderr


def find_executable(project: SimulatorProject) -> Path | None:
    candidates = sorted(project.build_dir.rglob(project.executable_name), key=lambda item: len(item.parts))
    return candidates[0] if candidates else None
