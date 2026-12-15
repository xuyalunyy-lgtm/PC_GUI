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
from codegen.api import generate


LVGL9_SIMULATOR_TAG = f"v{DEFAULT_RELEASE}"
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

PREVIEW_BACKEND_SDL = "sdl"
PREVIEW_BACKEND_WINDOWS = "windows_legacy"
DEFAULT_PREVIEW_BACKEND = PREVIEW_BACKEND_SDL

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

LIVE_GEOMETRY_FIELDS = {"x", "y", "width", "height"}
LIVE_HOT_FIELDS = LIVE_GEOMETRY_FIELDS | {"text", "style", "styles", "min_value", "max_value", "value"}


def normalize_preview_backend(value: str | None) -> str:
    raw = str(value or DEFAULT_PREVIEW_BACKEND).strip().lower()
    if raw in {"windows", "windows_legacy", "win32", "windows_driver"}:
        return PREVIEW_BACKEND_WINDOWS
    if raw in {"sdl", "sdl2"}:
        return PREVIEW_BACKEND_SDL
    return raw


def live_hot_fields_for(widget: dict[str, Any]) -> set[str]:
    """Fields that leaf widgets may mutate over IPC.  Containers rebuild instead."""
    if widget.get("type") in CONTAINER_TYPES:
        return LIVE_HOT_FIELDS - LIVE_GEOMETRY_FIELDS
    return LIVE_HOT_FIELDS


def lvgl_structure_key(spec: dict[str, Any]) -> str:
    """Fingerprint generated C structure; hot leaf fields stay out of the hash."""
    project = normalize_project(project_for_display(spec))
    pages = []
    for page in project.get("pages", []):
        widgets = [{key: widget.get(key) for key in widget if key not in live_hot_fields_for(widget)} for widget in page.get("widgets", [])]
        pages.append({"name": page.get("name"), "widgets": widgets})
    relevant = {
        "lvgl_target": project_target(project).release,
        "screen": project.get("screen"),
        "components": project.get("components"),
        "pages": pages,
        "font_sizes": project_font_sizes(project),
    }
    return hashlib.sha256(json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def dsl_ipc_fingerprint(spec: dict[str, Any]) -> str:
    return lvgl_structure_key(spec)[:16]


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


class OperationCancelled(RuntimeError):
    """Raised when a GUI preview operation has been superseded or stopped."""


ProgressCallback = Callable[[str], None]


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("操作已取消")


def _report(callback: ProgressCallback | None, message: str) -> None:
    if callback is not None:
        callback(message)


def _kill_process_tree(pid: int) -> None:
    """Stop a helper and every child.  Windows terminate() leaves ninja holding .ninja_log."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, timeout=15,
                       **consoleless_process_options())
        return
    try:
        subprocess.run(["kill", "-TERM", str(pid)], capture_output=True, timeout=5)
    except OSError:
        pass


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


def _run_cancellable(command: list[str], *, cancel_event: threading.Event | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a tool while giving the UI a cooperative, polling cancellation point."""
    _check_cancel(cancel_event)
    process = subprocess.Popen(
        command, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace",
        **consoleless_process_options(),
    )
    while True:
        try:
            # communicate() drains both pipes, unlike poll(), so verbose
            # compilers cannot deadlock once their stdout buffer fills.
            stdout, stderr = process.communicate(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            if cancel_event is not None and cancel_event.is_set():
                _kill_process_tree(process.pid)
                try:
                    stdout, stderr = process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
                raise OperationCancelled("操作已取消")
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _write_text_if_changed(path: Path, content: str) -> bool:
    """Avoid invalidating Ninja's dependency graph for unchanged inputs."""
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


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


def font_converter_profile_at(root: Path) -> dict[str, str]:
    """Discover font tools independently of the optional native C toolchain."""
    optional = {
        "font_node": root / "font_tools" / str(FONT_CONVERTER["node"]["directory"]) / str(FONT_CONVERTER["node"]["executable"]),
        "font_converter": root / "font_tools" / str(FONT_CONVERTER["lv_font_conv"]["directory"]) / str(FONT_CONVERTER["lv_font_conv"]["executable"]),
    }
    if all(path.is_file() for path in optional.values()):
        return {key: str(path) for key, path in optional.items()}
    return {}


def find_embedded_runtime(release: str = DEFAULT_RELEASE) -> dict[str, str]:
    """Discover a complete sidecar runtime without changing files."""
    for root in runtime_search_roots():
        profile = runtime_profile_at(root, release)
        if profile:
            return profile
    return {}


def find_font_converter() -> dict[str, str]:
    for root in runtime_search_roots():
        profile = font_converter_profile_at(root)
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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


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


# Bump when the layout or post-processing of generated font files changes, so
# output directories and the export cache written by an older build are redone.
_FONT_OUTPUT_FORMAT = 2


def generate_project_font(spec: dict[str, Any], generated_dir: Path, profile: dict[str, str], *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None, formats: tuple[str, ...] = ("lvgl",), sizes: list[int] | None = None, resources: ProjectAssets | None = None) -> Path | None:
    """Convert DSL characters at every requested pixel size with lv_font_conv.

    ``formats`` may include ``\"lvgl\"`` (``.c`` for delivery/simulator) and/or
    ``\"bin\"`` (``.bin`` for WASM ``load_font`` / ``lv_binfont_create_from_buffer``).
    """
    wanted_formats = tuple(dict.fromkeys(formats))  # preserve order, drop dupes
    if not wanted_formats:
        wanted_formats = ("lvgl",)
    unknown = [item for item in wanted_formats if item not in {"lvgl", "bin"}]
    if unknown:
        raise ValueError(f"unsupported font formats: {unknown}")

    node, converter = profile.get("font_node"), profile.get("font_converter")
    settings = spec.get("project_font", {})
    font = (resources or ProjectAssets()).font_path(settings["source"]) if settings.get("source") else FONT_DIR / "SourceHanSansSC-Regular.otf"
    bpp = str(settings.get("bpp", 4))
    font_dir = generated_dir / "dependencies" / "fonts"
    font_dir.mkdir(parents=True, exist_ok=True)
    header = font_dir / "ui_project_font.h"
    sizes = sizes if sizes is not None else _generation_font_sizes(spec, generated_dir)
    dest_c_files = [font_dir / f"{project_font_symbol(size)}.c" for size in sizes]
    dest_bin_files = [font_dir / f"{project_font_symbol(size)}.bin" for size in sizes]
    manifest = project_font_manifest(spec, sizes)
    # Cache key includes requested output formats so enabling bin does not reuse a C-only tree.
    cache_manifest = manifest + (f"# formats: {','.join(wanted_formats)}\n# default: {project_default_font_size(spec)}\n"
                                 f"# output_format: {_FONT_OUTPUT_FORMAT}\n")
    if settings:
        cache_manifest += f"# bpp: {bpp}\n# font: {font.name}\n# sha256: {_sha256_file(font)}\n"
    named_reg = project_named_fonts(spec)
    named_pairs = project_named_font_pairs(spec)
    dest_named_c_files = [
        font_dir / f"{named_font_symbol(fid, sz)}.c"
        for fid, nf_sizes in named_pairs.items()
        for sz in nf_sizes
    ]
    dest_named_bin_files = [path.with_suffix(".bin") for path in dest_named_c_files]
    for fid, nf_sizes in named_pairs.items():
        entry = named_reg.get(fid) or {}
        # The file's bytes and its character set decide the output, not its name.
        try:
            nf_digest = _sha256_file((resources or ProjectAssets()).font_path(entry["source"]))
        except (KeyError, OSError, ValueError):
            nf_digest = "missing"
        nf_charset = hashlib.sha256(str(entry.get("characters") or "").encode("utf-8")).hexdigest()[:16]
        cache_manifest += (f"# named_font: {fid} {entry.get('source', '')} bpp={entry.get('bpp', 4)} "
                           f"sizes={','.join(str(s) for s in nf_sizes)} sha256={nf_digest} characters={nf_charset}\n")
    chars_path = header.with_suffix(".chars.txt")
    need_c = "lvgl" in wanted_formats
    need_bin = "bin" in wanted_formats
    required = (([] if not need_c else [*dest_c_files, *dest_named_c_files])
                + ([] if not need_bin else [*dest_bin_files, *dest_named_bin_files]))
    manifest_ok = chars_path.is_file() and chars_path.read_text(encoding="utf-8") == cache_manifest
    header_ok = (not need_c) or header.is_file()
    if manifest_ok and header_ok and required and all(path.is_file() for path in required):
        if need_c:
            # The header is derived text: write it from the current generator
            # instead of trusting a copy left by an older build.
            _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
        return (dest_c_files[0] if need_c else dest_bin_files[0])
    converter_ready = bool(node and converter and Path(node).is_file() and Path(converter).is_file() and font.is_file())
    font_cache_dir: Path | None = None
    if converter_ready and os.environ.get("AGENT_GUI_EXPORT_CACHE_DIR") != "0":
        from infrastructure.paths import PREVIEW_CACHE_DIR
        cache_base = Path(os.environ["AGENT_GUI_EXPORT_CACHE_DIR"]) if os.environ.get("AGENT_GUI_EXPORT_CACHE_DIR") else (PREVIEW_CACHE_DIR / "export_cache")
        try:
            font_digest = _sha256_file(font)
            conv_digest = _sha256_file(Path(converter))
            cache_key = hashlib.sha256((cache_manifest + f"# font_sha256: {font_digest}\n# conv_sha256: {conv_digest}\n").encode("utf-8")).hexdigest()
            font_cache_dir = cache_base / "fonts" / cache_key
            cached_manifest_file = font_cache_dir / "ui_project_font.chars.txt"
            cached_expected = [font_cache_dir / p.name for p in required]
            if (cached_manifest_file.is_file()
                    and cached_manifest_file.read_text(encoding="utf-8") == cache_manifest
                    and all(p.is_file() for p in cached_expected)):
                for src_f, dst_f in zip([font_cache_dir / p.name for p in required], required):
                    shutil.copy2(src_f, dst_f)
                if need_c:
                    # Only converter output is cached; the header is always regenerated.
                    _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
                _write_text_if_changed(chars_path, cache_manifest)
                try:
                    os.utime(font_cache_dir, None)
                except OSError:
                    pass
                return (dest_c_files[0] if need_c else dest_bin_files[0])
        except OSError:
            pass
    if not converter_ready:
        if settings:
            raise ValueError("生成工程自定义字库需要字体文件和随包 lv_font_conv")
        _write_text_if_changed(chars_path, cache_manifest)
        if need_c:
            _write_text_if_changed(header, _project_font_header_text(spec, converted=False, sizes=sizes))
        return None
    range_args = _font_range_args(project_text(spec), font)
    chars_path.unlink(missing_ok=True)
    for size, destination_c, destination_bin in zip(sizes, dest_c_files, dest_bin_files):
        _check_cancel(cancel_event)
        if need_c:
            _report(progress_callback, f"生成 {size}px 项目字体")
            command = [node, converter, "--font", str(font), "--size", str(size), "--bpp", bpp, "--no-compress", "--format", "lvgl", "-o", str(destination_c), *range_args]
            result = _run_cancellable(command, cancel_event=cancel_event)
            if result.returncode:
                raise RuntimeError(f"LVGL 字体转换失败（{size}px）: " + (result.stderr or result.stdout).strip())
            destination_c.write_text(_patch_converted_font_c(destination_c.read_text(encoding="utf-8"), font, destination_c), encoding="utf-8", newline="\n")
        if need_bin:
            _report(progress_callback, f"生成 {size}px 预览字体 bin")
            command = [node, converter, "--font", str(font), "--size", str(size), "--bpp", bpp, "--no-compress", "--format", "bin", "-o", str(destination_bin), *range_args]
            result = _run_cancellable(command, cancel_event=cancel_event)
            if result.returncode:
                raise RuntimeError(f"LVGL 预览字体 bin 转换失败（{size}px）: " + (result.stderr or result.stdout).strip())
    leftover = font_dir / "ui_project_font.c"
    if leftover.is_file():
        leftover.unlink()
    if need_c:
        wanted = {path.name for path in dest_c_files}
        for stale in font_dir.glob("ui_project_font_*.c"):
            if stale.name not in wanted:
                stale.unlink()
        _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
    _convert_named_fonts(spec, font_dir, font, node, converter, named_reg, named_pairs,
                         need_c=need_c, need_bin=need_bin, resources=resources, cancel_event=cancel_event)
    if need_bin:
        wanted_bins = {path.name for path in dest_bin_files}
        for stale in font_dir.glob("ui_project_font_*.bin"):
            if stale.name not in wanted_bins:
                stale.unlink()
    _write_text_if_changed(chars_path, cache_manifest)
    if font_cache_dir is not None:
        try:
            font_cache_dir.mkdir(parents=True, exist_ok=True)
            for dst_f in required:
                if dst_f.is_file():
                    shutil.copy2(dst_f, font_cache_dir / dst_f.name)
            _write_text_if_changed(font_cache_dir / "ui_project_font.chars.txt", cache_manifest)
            fonts_root = font_cache_dir.parent
            entries = sorted(
                (entry for entry in fonts_root.iterdir() if entry.is_dir()),
                key=lambda entry: entry.stat().st_mtime,
                reverse=True,
            )
            for stale_dir in entries[64:]:
                shutil.rmtree(stale_dir, ignore_errors=True)
        except OSError:
            pass
    if need_c:
        return dest_c_files[0]
    return dest_bin_files[0] if dest_bin_files else None


def _convert_named_fonts(spec, font_dir, default_font, node, converter, named_reg, named_pairs, *,
                         need_c: bool, need_bin: bool, resources, cancel_event) -> None:
    """Convert each named project font at its used sizes: .c for devices, .bin for the WASM preview."""
    formats = [fmt for fmt, wanted in (("lvgl", need_c), ("bin", need_bin)) if wanted]
    wanted_files: set[str] = set()
    for fid, nf_sizes in named_pairs.items():
        entry = named_reg.get(fid) or {}
        try:
            nf_path = (resources or ProjectAssets()).font_path(entry["source"]) if entry.get("source") else default_font
        except (OSError, ValueError):
            if need_c:
                raise  # device code references this font: the export must not pass silently
            continue  # preview only: diagnostics report the missing file
        nf_bpp = str(entry.get("bpp", 4))
        nf_chars = entry.get("characters") or project_text(spec)
        if entry.get("characters"):
            from domain.asset_settings import subset_characters
            nf_chars = subset_characters(entry["characters"])
        nf_ranges = _font_range_args(nf_chars, nf_path)
        for sz in nf_sizes:
            sym = named_font_symbol(fid, sz)
            for fmt in formats:
                dest_nf = font_dir / f"{sym}.{'c' if fmt == 'lvgl' else 'bin'}"
                wanted_files.add(dest_nf.name)
                if not nf_path.is_file():
                    continue
                _check_cancel(cancel_event)
                include = ["--lv-include", "lvgl.h"] if fmt == "lvgl" else []
                cmd = [str(node), str(converter), "--font", str(nf_path), "--size", str(sz), "--bpp", nf_bpp,
                       "--format", fmt, "--no-compress", *include, "-o", str(dest_nf), *nf_ranges]
                res = _run_cancellable(cmd, cancel_event=cancel_event)
                if res.returncode != 0 or not dest_nf.is_file():
                    raise RuntimeError(f"命名字体 {fid}({sz}px) 转换失败: {(res.stderr or res.stdout or '').strip()}")
                if fmt == "lvgl":
                    dest_nf.write_text(_patch_converted_font_c(dest_nf.read_text(encoding="utf-8"), nf_path, dest_nf), encoding="utf-8")
    for fmt in formats:
        for stale in font_dir.glob("ui_font_*." + ("c" if fmt == "lvgl" else "bin")):
            if stale.name not in wanted_files:
                stale.unlink()


def materialize_display_fonts(spec: dict, out: Path, *, resources: ProjectAssets | None = None) -> list[Path]:
    """Include the same exact bitmap sizes used by interactive preview in a hardware export."""
    sizes = project_font_sizes(spec)
    if generate_project_font(spec, out, find_font_converter(), sizes=sizes, resources=resources) is None:
        raise ValueError("等比适配导出需要项目字体与 lv_font_conv 转换工具")
    root = out / "dependencies" / "fonts"
    named_files = [
        root / f"{named_font_symbol(fid, sz)}.c"
        for fid, nf_sizes in project_named_font_pairs(spec).items()
        for sz in nf_sizes
        if (root / f"{named_font_symbol(fid, sz)}.c").is_file()
    ]
    return [root / "ui_project_font.h", root / "ui_project_font.chars.txt",
            *(root / f"{project_font_symbol(size)}.c" for size in sizes), *named_files]


def generate_preview_font_bins(
    spec: dict[str, Any],
    out_dir: Path,
    profile: dict[str, str] | None = None,
    *,
    resources: ProjectAssets | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> list[dict[str, Any]]:
    """Build WASM-loadable project subset fonts; returns ``[{size, asset, path}, ...]``."""
    selected_profile = find_font_converter()
    if profile:
        selected_profile.update(profile)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Reuse the simulator layout: out_dir/dependencies/fonts/ui_project_font_N.bin
    try:
        generate_project_font(
            spec,
            out_dir,
            selected_profile,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            formats=("bin",),
            resources=resources,
        )
    except Exception:
        if spec.get("project_font"):
            raise
        return []
    sizes = project_font_sizes(spec)
    fonts: list[dict[str, Any]] = []
    font_dir = out_dir / "dependencies" / "fonts"
    for size in sizes:
        path = font_dir / f"{project_font_symbol(size)}.bin"
        if path.is_file() and path.stat().st_size > 0:
            fonts.append({
                "size": int(size),
                "asset": path.name,
                "path": path,
                "family": "cjk",
                "digest": _sha256_file(path),
                "bpp": spec.get("project_font", {}).get("bpp", 4),
            })
    named_reg = project_named_fonts(spec)
    for fid, nf_sizes in project_named_font_pairs(spec).items():
        for size in nf_sizes:
            path = font_dir / f"{named_font_symbol(fid, size)}.bin"
            if path.is_file() and path.stat().st_size > 0:
                fonts.append({
                    "size": int(size),
                    "asset": path.name,
                    "path": path,
                    "family": f"font:{fid}",
                    "digest": _sha256_file(path),
                    "bpp": (named_reg.get(fid) or {}).get("bpp", 4),
                })
    return fonts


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


def _cmake_text(project: SimulatorProject, profile: dict[str, Any], sources: list[Path], include_dirs: list[Path],
                *, interlude: bool = False) -> str:
    lvgl_root = Path(str(profile["lvgl_root"])).as_posix()
    compiler_line = f'set(CMAKE_C_COMPILER "{Path(str(profile["compiler"])).as_posix()}")\n' if profile.get("compiler") and Path(str(profile["compiler"])).exists() else ""
    source_lines = "\n    ".join(f'"{path.relative_to(project.root).as_posix()}"' for path in sources)
    include_lines = "\n    ".join(f'"${{CMAKE_CURRENT_SOURCE_DIR}}/{path.relative_to(project.root).as_posix()}"'
                                  for path in include_dirs)
    backend = normalize_preview_backend(str(profile.get("backend", DEFAULT_PREVIEW_BACKEND)))
    extra_includes = ""
    extra_defs = "UI_LIVE_PREVIEW=1"
    extra_libs = "lvgl ws2_32 user32"
    post_build = ""
    if backend == PREVIEW_BACKEND_SDL or interlude:
        include = Path(str(profile.get("sdl_include", ""))).as_posix()
        import_lib = Path(str(profile.get("sdl_import", ""))).as_posix()
        dll = Path(str(profile.get("sdl_dll", ""))).as_posix()
        extra_includes = f'\n    "{include}"'
        extra_libs = f'lvgl "{import_lib}" ws2_32 user32'
        post_build = f'''
add_custom_command(TARGET {project.executable_name[:-4]} POST_BUILD
    COMMAND ${{CMAKE_COMMAND}} -E copy_if_different "{dll}" "$<TARGET_FILE_DIR:{project.executable_name[:-4]}>")
'''
    if backend == PREVIEW_BACKEND_SDL:
        # The display driver belongs to lvgl; the video scaler only needs SDL
        # in the simulator executable, including with the legacy Windows driver.
        lvgl_sdl_includes = f'target_include_directories(lvgl PUBLIC "{include}")\n'
        extra_defs += " SDL_MAIN_HANDLED=1 UI_PREVIEW_SDL=1"
    else:
        lvgl_sdl_includes = ""
        extra_defs += " UI_PREVIEW_WINDOWS=1"
    v8 = profile.get("lvgl_major") == "8"
    languages = "C"
    video_source = ""
    if interlude:
        languages = "C CXX"
        compiler = Path(str(profile.get("compiler") or "clang"))
        if compiler.name == "clang.exe" and compiler.with_name("clang++.exe").is_file():
            compiler_line += f'set(CMAKE_CXX_COMPILER "{compiler.with_name("clang++.exe").as_posix()}")\n'
        video_source = " simulator_mp4.cpp"
        extra_defs += " UI_PREVIEW_MP4=1"
        extra_libs += " mfreadwrite mfplat mfuuid ole32"
        post_build += f'''
target_compile_features({project.executable_name[:-4]} PRIVATE cxx_std_17)
if(MINGW)
    target_link_options({project.executable_name[:-4]} PRIVATE -static)
endif()
'''
    config = 'set(LV_CONF_PATH "${CMAKE_CURRENT_SOURCE_DIR}/lv_conf.h" CACHE FILEPATH "" FORCE)' if v8 else ""
    return f'''cmake_minimum_required(VERSION 3.20)
{compiler_line}project(ui_lvgl_simulator {languages})
{config}
set(LV_BUILD_CONF_PATH "${{CMAKE_CURRENT_SOURCE_DIR}}/lv_conf.h")
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "Simulator does not build LVGL demos" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "Simulator does not build LVGL examples" FORCE)
add_subdirectory("{lvgl_root}" lvgl_build EXCLUDE_FROM_ALL)
{lvgl_sdl_includes}set(UI_GENERATED_SOURCES
    {source_lines}
)
add_executable({project.executable_name[:-4]} simulator_main.c{video_source} ${{UI_GENERATED_SOURCES}})
target_include_directories({project.executable_name[:-4]} PRIVATE
    {include_lines}{extra_includes})
target_compile_definitions({project.executable_name[:-4]} PRIVATE {extra_defs})
target_link_libraries({project.executable_name[:-4]} PRIVATE {extra_libs})
{post_build}'''


def simulator_memory_budget(width: int, height: int) -> int:
    """Return simulator heap bytes for double buffering plus GIF/layer headroom."""
    frame_bytes = max(1, int(width)) * max(1, int(height)) * 4  # XRGB/ARGB8888
    double_buffer_bytes = frame_bytes * 2
    # Snapshot needs a full extra frame plus layer scratch; Windows driver
    # already keeps two display buffers.  Never use less than 8 MiB.
    return max(8 * 1024 * 1024, double_buffer_bytes + frame_bytes * 3 + 4 * 1024 * 1024)


def _lv_conf_text(width: int, height: int, backend: str = DEFAULT_PREVIEW_BACKEND) -> str:
    frame_bytes = width * height * 4
    memory_bytes = simulator_memory_budget(width, height)
    backend = normalize_preview_backend(backend)
    if backend == PREVIEW_BACKEND_SDL:
        driver = '''#define LV_USE_SDL 1
#define LV_SDL_INCLUDE_PATH <SDL2/SDL.h>
#define LV_SDL_RENDER_MODE LV_DISPLAY_RENDER_MODE_DIRECT
#define LV_SDL_BUF_COUNT 1
#define LV_SDL_ACCELERATED 1
#define LV_SDL_FULLSCREEN 0
#define LV_SDL_DIRECTEXIT 0
#define LV_USE_WINDOWS 0
#define LV_USE_OS LV_OS_NONE'''
    else:
        driver = '''#define LV_USE_WINDOWS 1
#define LV_USE_OS LV_OS_WINDOWS
#define LV_USE_SDL 0'''
    return f'''#ifndef LV_CONF_H
#define LV_CONF_H
{driver}
/* Generated from the configured {width} x {height} screen.
 * The heap covers display buffers, snapshot/GIF frames, and UI headroom. */
#define UI_SIMULATOR_FRAME_BYTES ({frame_bytes}U)
#define UI_SIMULATOR_DOUBLE_BUFFER_BYTES ({frame_bytes * 2}U)
#define LV_USE_STDLIB_MALLOC LV_STDLIB_BUILTIN
#define LV_MEM_SIZE ({memory_bytes}U)
#define LV_USE_GIF 1
#define LV_USE_SNAPSHOT 1
/* Match the desktop preview's bundled Source Han Sans family.  LVGL ships
 * this compact CJK subset, so no filesystem font loading is needed at run time. */
#define LV_FONT_SOURCE_HAN_SANS_SC_14_CJK 1
#define LV_FONT_MONTSERRAT_14 1
#define LV_FONT_DEFAULT &lv_font_source_han_sans_sc_14_cjk
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#endif
'''


def _main_text(project: dict[str, Any], backend: str = DEFAULT_PREVIEW_BACKEND) -> str:
    width, height = int(project["screen"]["width"]), int(project["screen"]["height"])
    font_cases = "\n".join(f"    case {size}: return &{project_font_symbol(size)};" for size in project_font_sizes(project))
    fingerprint = dsl_ipc_fingerprint(project)
    backend_name = normalize_preview_backend(backend)
    api = resolve_generation_target(project)
    includes = '#include "ui_generated.h"\n#include "ui_user_hooks.h"'
    if api == 1:
        includes = '#include "ui_router.h"\n#define ui_router_current_root ui_router_current'
        router_startup = """    ui_router_t *router = ui_router_create(lv_display_get_screen_active(display));
    ui_live_router = router;"""
    elif api >= 3:
        router_startup = """    ui_project_t project;
    ui_project_hooks_t hooks;
    memset(&project, 0, sizeof(project));
    ui_project_hooks_init(&hooks);
    if (!ui_project_init(&project, lv_display_get_screen_active(display), &hooks, NULL)) {
        lv_unlock();
        return 4;
    }
    ui_router_t *router = &project.router;
    ui_live_router = router;"""
    else:
        router_startup = """    ui_project_hooks_t hooks;
    memset(&hooks, 0, sizeof(hooks));
    ui_user_hooks_configure(&hooks);
    ui_router_t *router = ui_router_create(lv_display_get_screen_active(display), &hooks, NULL);
    ui_live_router = router;"""
    return f'''#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef UI_PREVIEW_SDL
#ifndef SDL_MAIN_HANDLED
#define SDL_MAIN_HANDLED
#endif
#include <SDL2/SDL.h>
#endif
#include "lvgl.h"
{includes}
#include "ui_project_font.h"
#ifdef UI_PREVIEW_MP4
#include "video_target.h"
#endif

#define UI_LIVE_MAX_OBJECTS 128
#define UI_FRAME_MAGIC 0x55494652U
#define UI_IPC_QUEUE 64
#define UI_IPC_HISTORY 32
#define UI_DSL_FINGERPRINT "{fingerprint}"
#define UI_PREVIEW_BACKEND "{backend_name}"
typedef struct {{ char id[64]; lv_obj_t *obj; }} ui_live_object_t;
typedef struct {{
    uint32_t magic, width, height, stride, sequence, data_size;
    uint8_t pixels[{width * height * 4}];
}} ui_frame_mapping_t;
typedef struct {{
    char sequence[16];
    char fingerprint[24];
    uint32_t page_gen;
    char op[16];
    char id[64];
    char args[768];
    struct sockaddr_in peer;
    int peer_size;
}} ui_ipc_job_t;
static ui_live_object_t ui_live_objects[UI_LIVE_MAX_OBJECTS];
static unsigned ui_live_object_count = 0;
static SOCKET ui_live_socket = INVALID_SOCKET;
static HANDLE ui_frame_handle = NULL;
static ui_frame_mapping_t *ui_frame_mapping = NULL;
static ui_router_t *ui_live_router = NULL;
static uint32_t ui_page_generation = 1;
static ui_ipc_job_t ui_ipc_queue[UI_IPC_QUEUE];
static unsigned ui_ipc_qhead = 0, ui_ipc_qcount = 0;
static char ui_cmd_hist[UI_IPC_HISTORY][192];
static unsigned ui_cmd_hist_n = 0;
static char ui_last_command[192] = "none";
static const char *ui_current_page_name = "";
static volatile uint32_t ui_crash_frame = 0;

static void ui_cmd_remember(const char *line) {{
    if (!line) return;
    strncpy(ui_last_command, line, sizeof(ui_last_command) - 1);
    ui_last_command[sizeof(ui_last_command) - 1] = '\\0';
    strncpy(ui_cmd_hist[ui_cmd_hist_n % UI_IPC_HISTORY], line, 191);
    ui_cmd_hist[ui_cmd_hist_n % UI_IPC_HISTORY][191] = '\\0';
    ui_cmd_hist_n++;
}}

static LONG WINAPI ui_crash_filter(EXCEPTION_POINTERS *info) {{
    FILE *file = fopen("crash.json", "w");
    if (file) {{
        unsigned code = info && info->ExceptionRecord ? info->ExceptionRecord->ExceptionCode : 0;
        fprintf(file, "{{\\n  \\"exception\\": \\"0x%08X\\",\\n  \\"backend\\": \\"%s\\",\\n  \\"last_command\\": \\"%s\\",\\n  \\"page\\": \\"%s\\",\\n  \\"frame\\": %u\\n}}\\n",
                code, UI_PREVIEW_BACKEND, ui_last_command, ui_current_page_name, ui_crash_frame);
        fclose(file);
    }}
    return EXCEPTION_EXECUTE_HANDLER;
}}

static const lv_font_t *ui_live_font_for_size(int size) {{
    switch (size) {{
{font_cases}
    default: return &ui_project_font;
    }}
}}

static void ui_live_apply_font_tree(lv_obj_t *obj, const lv_font_t *font) {{
    if (!obj) return;
    if (!font) font = &ui_project_font;
    lv_obj_set_style_text_font(obj, font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
    uint32_t child_count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < child_count; index++) {{
        ui_live_apply_font_tree(lv_obj_get_child(obj, (int32_t)index), font);
    }}
}}

static void ui_live_ensure_font_tree(lv_obj_t *obj) {{
    if (!obj) return;
    const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
    if (!font) lv_obj_set_style_text_font(obj, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
    uint32_t child_count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < child_count; index++) {{
        ui_live_ensure_font_tree(lv_obj_get_child(obj, (int32_t)index));
    }}
}}

static void ui_live_fix_dropdown_fonts(lv_obj_t *obj) {{
    if (!obj) return;
    if (lv_obj_check_type(obj, &lv_dropdown_class)) {{
        lv_obj_t *list = lv_dropdown_get_list(obj);
        const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
        if (list) ui_live_apply_font_tree(list, font ? font : &ui_project_font);
    }}
    uint32_t count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < count; index++)
        ui_live_fix_dropdown_fonts(lv_obj_get_child(obj, (int32_t)index));
}}

static void ui_live_fix_overlay_fonts(void) {{
    /* Dropdown lists live on the top layer and otherwise use LV_FONT_DEFAULT. */
    lv_obj_t *top = lv_layer_top();
    lv_obj_t *sys = lv_layer_sys();
    if (top) lv_obj_set_style_text_font(top, &ui_project_font, LV_PART_MAIN);
    if (sys) lv_obj_set_style_text_font(sys, &ui_project_font, LV_PART_MAIN);
    ui_live_fix_dropdown_fonts(lv_screen_active());
}}

static void ui_on_dropdown_font(lv_event_t *event) {{
    lv_obj_t *obj = lv_event_get_current_target(event);
    if (!obj || !lv_obj_check_type(obj, &lv_dropdown_class)) return;
    lv_obj_t *list = lv_dropdown_get_list(obj);
    const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
    if (list) {{
        lv_obj_set_style_text_font(list, font ? font : &ui_project_font, LV_PART_MAIN);
        lv_obj_set_style_text_opa(list, LV_OPA_COVER, LV_PART_MAIN);
    }}
}}

void ui_live_register(const char *id, lv_obj_t *obj) {{
    if (!id || !obj) return;
    if (lv_obj_check_type(obj, &lv_keyboard_class)) {{
        lv_obj_set_style_text_font(obj, &lv_font_montserrat_14, LV_PART_MAIN);
        lv_obj_set_style_text_font(obj, &lv_font_montserrat_14, LV_PART_ITEMS);
        lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
        lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_ITEMS);
    }} else {{
        /* Prefer the project subset font. Tabview/tileview themes often resolve
           to LV_FONT_DEFAULT (compact CJK), which is missing many UI glyphs. */
        const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
        if (!font || font == LV_FONT_DEFAULT) font = &ui_project_font;
        ui_live_apply_font_tree(obj, font);
    }}
    if (lv_obj_check_type(obj, &lv_dropdown_class)) {{
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_CLICKED, NULL);
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_PRESSED, NULL);
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_READY, NULL);
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_VALUE_CHANGED, NULL);
    }}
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
        if (strcmp(ui_live_objects[index].id, id) == 0) {{
            lv_obj_t *obj = ui_live_objects[index].obj;
            if (obj && lv_obj_is_valid(obj)) return obj;
            return NULL;
        }}
    }}
    return NULL;
}}

static bool ui_live_allows(lv_obj_t *obj, const char *op) {{
    if (!obj || !op) return false;
    bool layout_host = lv_obj_check_type(obj, &lv_obj_class) && lv_obj_get_style_layout(obj, LV_PART_MAIN) != 0;
    bool complex = lv_obj_check_type(obj, &lv_list_class) || lv_obj_check_type(obj, &lv_tabview_class)
        || lv_obj_check_type(obj, &lv_tileview_class) || lv_obj_check_type(obj, &lv_table_class);
    if (strcmp(op, "GEOMETRY") == 0) return !layout_host && !complex;
    if (strcmp(op, "STYLE") == 0 || strcmp(op, "STYLE_CLEAR") == 0) return !layout_host && !complex;
    if (strcmp(op, "TEXT") == 0)
        return lv_obj_check_type(obj, &lv_label_class) || lv_obj_check_type(obj, &lv_button_class)
            || lv_obj_check_type(obj, &lv_checkbox_class) || lv_obj_check_type(obj, &lv_textarea_class);
    if (strcmp(op, "SLIDER") == 0) return lv_obj_check_type(obj, &lv_slider_class);
    if (strcmp(op, "ARC") == 0) return lv_obj_check_type(obj, &lv_arc_class);
    if (strcmp(op, "VALUE") == 0)
        return lv_obj_check_type(obj, &lv_slider_class) || lv_obj_check_type(obj, &lv_arc_class) || lv_obj_check_type(obj, &lv_bar_class);
    return false;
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

static lv_style_selector_t ui_live_selector(const char *part, const char *state) {{
    lv_part_t p = LV_PART_MAIN;
    lv_state_t s = LV_STATE_DEFAULT;
    if (part && strcmp(part, "indicator") == 0) p = LV_PART_INDICATOR;
    else if (part && strcmp(part, "knob") == 0) p = LV_PART_KNOB;
    else if (part && strcmp(part, "items") == 0) p = LV_PART_ITEMS;
    else if (part && strcmp(part, "selected") == 0) p = LV_PART_SELECTED;
    else if (part && strcmp(part, "cursor") == 0) p = LV_PART_CURSOR;
    else if (part && strcmp(part, "scrollbar") == 0) p = LV_PART_SCROLLBAR;
    if (state && strcmp(state, "pressed") == 0) s = LV_STATE_PRESSED;
    else if (state && strcmp(state, "focused") == 0) s = LV_STATE_FOCUSED;
    else if (state && strcmp(state, "checked") == 0) s = LV_STATE_CHECKED;
    else if (state && strcmp(state, "disabled") == 0) s = LV_STATE_DISABLED;
    else if (state && strcmp(state, "edited") == 0) s = LV_STATE_EDITED;
    return p | s;
}}

static void ui_live_set_style(lv_obj_t *obj, const char *property, const char *value) {{
    if (!obj || !property || !value) return;
    char token[96]; strncpy(token, property, sizeof(token) - 1); token[sizeof(token) - 1] = '\\0';
    char *part = strchr(token, ':'); char *state = NULL;
    if (part) {{ *part++ = '\\0'; state = strchr(part, ':'); if (state) *state++ = '\\0'; }}
    lv_style_selector_t selector = ui_live_selector(part, state);
    if (strcmp(token, "bg_color") == 0) lv_obj_set_style_bg_color(obj, lv_color_hex(ui_live_color(value)), selector);
    else if (strcmp(token, "text_color") == 0) lv_obj_set_style_text_color(obj, lv_color_hex(ui_live_color(value)), selector);
    else if (strcmp(token, "border_color") == 0) lv_obj_set_style_border_color(obj, lv_color_hex(ui_live_color(value)), selector);
    else if (strcmp(token, "border_width") == 0) lv_obj_set_style_border_width(obj, atoi(value), selector);
    else if (strcmp(token, "radius") == 0) lv_obj_set_style_radius(obj, atoi(value), selector);
    else if (strcmp(token, "opa") == 0) lv_obj_set_style_opa(obj, (lv_opa_t)atoi(value), selector);
    else if (strcmp(token, "pad_all") == 0) lv_obj_set_style_pad_all(obj, atoi(value), selector);
    else if (strcmp(token, "font_size") == 0) lv_obj_set_style_text_font(obj, ui_live_font_for_size(atoi(value)), selector);
}}

static void ui_live_clear_style(lv_obj_t *obj, const char *property) {{
    if (!obj || !property) return;
    char token[96]; strncpy(token, property, sizeof(token) - 1); token[sizeof(token) - 1] = '\\0';
    char *part = strchr(token, ':'); char *state = NULL;
    if (part) {{ *part++ = '\\0'; state = strchr(part, ':'); if (state) *state++ = '\\0'; }}
    lv_style_selector_t selector = ui_live_selector(part, state);
    if (strcmp(token, "bg_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, selector);
    else if (strcmp(token, "text_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_TEXT_COLOR, selector);
    else if (strcmp(token, "border_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BORDER_COLOR, selector);
    else if (strcmp(token, "border_width") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BORDER_WIDTH, selector);
    else if (strcmp(token, "radius") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_RADIUS, selector);
    else if (strcmp(token, "opa") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_OPA, selector);
    else if (strcmp(property, "pad_all") == 0) {{
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_TOP, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_BOTTOM, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_LEFT, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_RIGHT, LV_PART_MAIN);
    }}
    else if (strcmp(property, "indicator_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_INDICATOR);
    else if (strcmp(property, "knob_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_KNOB);
    else if (strcmp(property, "font_size") == 0) {{
        lv_obj_remove_local_style_prop(obj, LV_STYLE_TEXT_FONT, LV_PART_MAIN);
        ui_live_apply_font_tree(obj, lv_obj_get_style_text_font(obj, LV_PART_MAIN));
    }}
}}

static void ui_frame_open(const char *name) {{
    if (!name || !name[0]) return;
    wchar_t wide_name[160];
    if (!MultiByteToWideChar(CP_UTF8, 0, name, -1, wide_name, (int)(sizeof(wide_name) / sizeof(wide_name[0])))) return;
    ui_frame_handle = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, wide_name);
    if (!ui_frame_handle)
        ui_frame_handle = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(ui_frame_mapping_t), wide_name);
    if (!ui_frame_handle) return;
    ui_frame_mapping = (ui_frame_mapping_t *)MapViewOfFile(ui_frame_handle, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(ui_frame_mapping_t));
}}

static bool ui_frame_commit(const uint8_t *src, uint32_t src_stride, uint32_t w, uint32_t h) {{
    if (!src || w == 0 || h == 0) return false;
    if (w > {width}U) w = {width}U;
    if (h > {height}U) h = {height}U;
    const uint32_t dst_stride = {width}U * 4U;
    for (uint32_t row = 0; row < h; row++)
        memcpy(ui_frame_mapping->pixels + row * dst_stride, src + row * src_stride, w * 4U);
    ui_frame_mapping->width = w;
    ui_frame_mapping->height = h;
    ui_frame_mapping->stride = dst_stride;
    ui_frame_mapping->data_size = dst_stride * h;
    ui_frame_mapping->sequence++;
    MemoryBarrier();
    ui_frame_mapping->magic = UI_FRAME_MAGIC;
    return true;
}}

static lv_obj_t *ui_live_snapshot_target(void) {{
    if (ui_live_router) {{
        lv_obj_t *page = ui_router_current_root(ui_live_router);
        if (page) return page;
    }}
    return lv_screen_active();
}}

static bool ui_frame_publish(void) {{
    if (!ui_frame_mapping) return false;
    lv_refr_now(NULL);
    lv_obj_t *screen = ui_live_snapshot_target();
    lv_draw_buf_t *snapshot = screen ? lv_snapshot_take(screen, LV_COLOR_FORMAT_XRGB8888) : NULL;
    if (!snapshot && screen) snapshot = lv_snapshot_take(screen, LV_COLOR_FORMAT_ARGB8888);
    if (snapshot && snapshot->data && snapshot->header.w && snapshot->header.h) {{
        bool ok = ui_frame_commit(snapshot->data, snapshot->header.stride, snapshot->header.w, snapshot->header.h);
        lv_draw_buf_destroy(snapshot);
        return ok;
    }}
    if (snapshot) lv_draw_buf_destroy(snapshot);
    /* Do not copy lv_display_get_buf_active: after Windows double-buffer it is
       often the cleared back buffer (black) while the HWND still shows UI. */
    return false;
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

static bool ui_ipc_enqueue(const ui_ipc_job_t *job) {{
    if (ui_ipc_qcount >= UI_IPC_QUEUE) return false;
    ui_ipc_queue[(ui_ipc_qhead + ui_ipc_qcount) % UI_IPC_QUEUE] = *job;
    ui_ipc_qcount++;
    return true;
}}

static int ui_ipc_dequeue(ui_ipc_job_t *job) {{
    if (ui_ipc_qcount == 0) return 0;
    *job = ui_ipc_queue[ui_ipc_qhead];
    ui_ipc_qhead = (ui_ipc_qhead + 1) % UI_IPC_QUEUE;
    ui_ipc_qcount--;
    return 1;
}}

static void ui_live_recv_enqueue(void) {{
    if (ui_live_socket == INVALID_SOCKET) return;
    char buffer[1024];
    while (1) {{
        ui_ipc_job_t job = {{0}};
        job.peer_size = sizeof(job.peer);
        int length = recvfrom(ui_live_socket, buffer, sizeof(buffer) - 1, 0, (struct sockaddr *)&job.peer, &job.peer_size);
        if (length <= 0) break;
        buffer[length] = '\\0';
        char *context = NULL;
        char *sequence = strtok_s(buffer, " \\t\\r\\n", &context);
        char *fingerprint = strtok_s(NULL, " \\t\\r\\n", &context);
        char *page_gen = strtok_s(NULL, " \\t\\r\\n", &context);
        char *op = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!sequence || !fingerprint || !page_gen || !op) continue;
        strncpy(job.sequence, sequence, sizeof(job.sequence) - 1);
        strncpy(job.fingerprint, fingerprint, sizeof(job.fingerprint) - 1);
        job.page_gen = (uint32_t)strtoul(page_gen, NULL, 10);
        strncpy(job.op, op, sizeof(job.op) - 1);
        char *id = strtok_s(NULL, " \\t\\r\\n", &context);
        if (id) strncpy(job.id, id, sizeof(job.id) - 1);
        if (context) {{
            while (*context == ' ' || *context == '\\t') context++;
            strncpy(job.args, context, sizeof(job.args) - 1);
        }}
        if (!ui_ipc_enqueue(&job)) ui_live_reply(&job.peer, job.peer_size, "ERR", job.sequence);
    }}
}}

static void ui_show_simulator(lv_display_t *display) {{
#ifdef UI_PREVIEW_SDL
    SDL_Window *window = lv_sdl_window_get_window(display);
    if (!window) return;
    SDL_RestoreWindow(window);
    SDL_ShowWindow(window);
    SDL_RaiseWindow(window);
#else
    HWND hwnd = lv_windows_get_display_window_handle(display);
    if (!hwnd) return;
    ShowWindow(hwnd, SW_RESTORE);
    SetForegroundWindow(hwnd);
#endif
}}

static bool ui_live_apply_job(ui_ipc_job_t *job) {{
    char history[192];
    _snprintf_s(history, sizeof(history), _TRUNCATE, "#%s %s %s %s", job->sequence, job->op, job->id, job->args);
    ui_cmd_remember(history);
    if (strcmp(job->fingerprint, UI_DSL_FINGERPRINT) != 0 && strcmp(job->fingerprint, "*") != 0) return false;
    if (job->page_gen != 0 && job->page_gen != ui_page_generation) return false;
    if (strcmp(job->op, "FRAME") == 0) return ui_frame_publish();
    if (strcmp(job->op, "SNAPSHOT_GEOMETRY") == 0) {{
        FILE *file = fopen("geometry_snapshot.json", "w");
        if (!file) return false;
        fprintf(file, "{{\\n");
        unsigned written = 0;
        for (unsigned index = 0; index < ui_live_object_count; index++) {{
            lv_obj_t *item = ui_live_objects[index].obj;
            if (!item || !lv_obj_is_valid(item)) continue;
            if (written) fprintf(file, ",\\n");
            fprintf(file,
                "  \\"%s\\": {{\\"x\\": %d, \\"y\\": %d, \\"w\\": %d, \\"h\\": %d}}",
                ui_live_objects[index].id,
                (int)lv_obj_get_x(item), (int)lv_obj_get_y(item),
                (int)lv_obj_get_width(item), (int)lv_obj_get_height(item));
            written++;
        }}
        fprintf(file, "\\n}}\\n");
        fclose(file);
        return true;
    }}
    if (strcmp(job->op, "WINDOW") == 0) {{
        lv_display_t *display = lv_display_get_default();
        if (!display) return false;
        if (strcmp(job->id, "show") == 0) {{
            ui_show_simulator(display);
        }} else {{
#ifdef UI_PREVIEW_SDL
            SDL_HideWindow(lv_sdl_window_get_window(display));
#else
            ShowWindow(lv_windows_get_display_window_handle(display), SW_HIDE);
#endif
        }}
        return true;
    }}
    lv_obj_t *obj = job->id[0] ? ui_live_find(job->id) : NULL;
    if (!obj || !ui_live_allows(obj, job->op)) return false;
    char args[768];
    strncpy(args, job->args, sizeof(args) - 1);
    args[sizeof(args) - 1] = '\\0';
    char *context = NULL;
    if (strcmp(job->op, "TEXT") == 0) {{
        ui_live_set_text(obj, args);
    }} else if (strcmp(job->op, "GEOMETRY") == 0) {{
        char *x = strtok_s(args, " \\t\\r\\n", &context);
        char *y = strtok_s(NULL, " \\t\\r\\n", &context);
        char *w = strtok_s(NULL, " \\t\\r\\n", &context);
        char *h = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!x || !y || !w || !h) return false;
        lv_obj_set_pos(obj, atoi(x), atoi(y));
        lv_obj_set_size(obj, atoi(w), atoi(h));
    }} else if (strcmp(job->op, "STYLE") == 0) {{
        char *prop = strtok_s(args, " \\t\\r\\n", &context);
        char *value = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!prop || !value) return false;
        ui_live_set_style(obj, prop, value);
    }} else if (strcmp(job->op, "STYLE_CLEAR") == 0) {{
        char *prop = strtok_s(args, " \\t\\r\\n", &context);
        if (!prop) return false;
        ui_live_clear_style(obj, prop);
    }} else if (strcmp(job->op, "SLIDER") == 0 || strcmp(job->op, "ARC") == 0 || strcmp(job->op, "VALUE") == 0) {{
        char *first = strtok_s(args, " \\t\\r\\n", &context);
        char *second = strtok_s(NULL, " \\t\\r\\n", &context);
        char *third = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!first || !second || !third) return false;
        if (lv_obj_check_type(obj, &lv_slider_class)) {{
            lv_slider_set_range(obj, atoi(first), atoi(second));
            lv_slider_set_value(obj, atoi(third), LV_ANIM_OFF);
        }} else if (lv_obj_check_type(obj, &lv_arc_class)) {{
            lv_arc_set_range(obj, atoi(first), atoi(second));
            lv_arc_set_value(obj, atoi(third));
        }} else if (lv_obj_check_type(obj, &lv_bar_class)) {{
            lv_bar_set_range(obj, atoi(first), atoi(second));
            lv_bar_set_value(obj, atoi(third), LV_ANIM_OFF);
        }} else return false;
    }} else return false;
    lv_obj_invalidate(obj);
    return true;
}}

static void ui_live_run_queue(void) {{
    ui_ipc_job_t job;
    while (ui_ipc_dequeue(&job)) {{
        bool ok = ui_live_apply_job(&job);
        ui_live_reply(&job.peer, job.peer_size, ok ? "ACK" : "ERR", job.sequence);
    }}
}}

static void ui_simulator_write_diagnostics(ui_router_t *router) {{
    FILE *file = fopen("diagnostic.log", "w");
    if (!file) return;
    lv_obj_t *page = ui_router_current_root(router);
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
    SetUnhandledExceptionFilter(ui_crash_filter);
    const bool background = ipc_port != 0 || frame_map_name != NULL;
    lv_init();
#ifdef UI_PREVIEW_SDL
    lv_display_t *display = lv_sdl_window_create({width}, {height});
    if (!display) return 2;
    lv_sdl_window_set_title(display, "UI Productivity LVGL Simulator ({width}x{height})");
    lv_sdl_window_set_resizeable(display, false);
    if (background) SDL_HideWindow(lv_sdl_window_get_window(display));
    lv_lock();
    lv_display_set_default(display);
    lv_indev_t *pointer = lv_sdl_mouse_create();
    lv_indev_t *keypad = lv_sdl_keyboard_create();
    lv_indev_t *encoder = lv_sdl_mousewheel_create();
#else
    lv_display_t *display = lv_windows_create_display(L"UI Productivity LVGL Simulator ({width}x{height})", {width}, {height}, 100, false, false);
    if (!display) return 2;
    HWND hwnd = lv_windows_get_display_window_handle(display);
    if (hwnd) {{
        LONG_PTR style = GetWindowLongPtr(hwnd, GWL_STYLE);
        SetWindowLongPtr(hwnd, GWL_STYLE, style & ~(WS_THICKFRAME | WS_MAXIMIZEBOX));
        SetWindowPos(hwnd, NULL, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
        if (background) ShowWindow(hwnd, SW_HIDE);
    }}
    lv_lock();
    lv_display_set_default(display);
    lv_indev_t *pointer = lv_windows_acquire_pointer_indev(display);
    lv_indev_t *keypad = lv_windows_acquire_keypad_indev(display);
    lv_indev_t *encoder = lv_windows_acquire_encoder_indev(display);
#endif
    if (!pointer || !keypad || !encoder) {{
        lv_unlock();
        return 3;
    }}
{router_startup}
    ui_page_generation = 1;
    if (router) {{
        ui_live_ensure_font_tree(lv_display_get_screen_active(display));
        ui_live_fix_overlay_fonts();
        lv_obj_invalidate(ui_router_current_root(router));
        lv_refr_now(display);
        ui_simulator_write_diagnostics(router);
    }}
    lv_unlock();
    if (!router) return 4;
    if (!background) ui_show_simulator(display);
    ui_frame_open(frame_map_name);
    ui_live_open(ipc_port);
    uint32_t frame_tick = lv_tick_get();
    while (1) {{
        ui_live_recv_enqueue();
        lv_lock();
        ui_live_run_queue();
        lv_unlock();
        uint32_t delay = lv_timer_handler();
#ifdef UI_PREVIEW_MP4
        lv_lock();
        if (!lv_display_get_default()) {{
            lv_unlock();
            break;
        }}
        const char *file = NULL;
        lv_obj_t *box = video_target(router, &file);
        if (ui_video_tick(box, file, &delay)) ui_router_back(router);
        lv_unlock();
#endif
        if (lv_tick_elaps(frame_tick) >= 80) {{
            lv_lock();
            ui_live_fix_dropdown_fonts(lv_screen_active());
            ui_frame_publish();
            if (ui_frame_mapping) ui_crash_frame = ui_frame_mapping->sequence;
            lv_unlock();
            frame_tick = lv_tick_get();
        }}
        if (delay == LV_NO_TIMER_READY) delay = LV_DEF_REFR_PERIOD;
#ifdef UI_PREVIEW_SDL
        SDL_Delay(delay);
#else
        Sleep(delay);
#endif
    }}
    return 0;
}}
'''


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
    document_dir: Path | None = None,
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
    emitted = generate(project_spec, generated_dir, embed_lvgl_font=True, live_preview=not v8, resources=resources)
    sources, includes = _native_ui_inputs(generated_dir, api, emitted)
    dependencies = generated_dir / "dependencies"
    font_dir = dependencies / "fonts"
    ui_sources = [path for path in sources if dependencies not in path.parents]
    sizes = _generation_font_sizes(project_spec, generated_dir, sources=ui_sources)
    font_profile = {**find_font_converter(), **profile}
    font = generate_project_font(project_spec, generated_dir, font_profile, sizes=sizes, resources=resources)
    sources = [path for path in sources if path.parent != font_dir]
    if font is not None:
        sources.extend(font_dir / f"{project_font_symbol(size)}.c" for size in sizes)
    if font_dir not in includes:
        includes.append(font_dir)  # Even a preview using LVGL's default font has a generated alias header.
    project = SimulatorProject(root=root, generated_dir=generated_dir, build_dir=build_dir)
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
