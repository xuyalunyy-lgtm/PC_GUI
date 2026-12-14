"""Companion Windows Native SDK manifest, strict validation, and offline installer (R5)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS
from infrastructure.paths import APP_ROOT, FROZEN, RUNTIME_DIR, runtime_search_roots

SDK_MANIFEST_SCHEMA = 1
SDK_MANIFEST_NAME = "native-sdk-manifest.json"
NATIVE_SDK_ARTIFACT_NAME = "LVGLGui-native-sdk"
NATIVE_SDK_ZIP_NAME = f"{NATIVE_SDK_ARTIFACT_NAME}-windows-x64.zip"


def _win_long_path(path: Path) -> Path:
    """Apply Windows extended-length path prefix when approaching MAX_PATH."""
    resolved = path.resolve()
    if os.name != "nt":
        return resolved
    raw = str(resolved)
    if len(raw) < 240 or raw.startswith("\\\\?\\"):
        return resolved
    if raw.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + raw[2:])
    return Path("\\\\?\\" + raw)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with _win_long_path(path).open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _toolchain_specs() -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    from infrastructure.lvgl_simulator import PORTABLE_TOOLCHAIN, SDL2_RUNTIME

    return PORTABLE_TOOLCHAIN, SDL2_RUNTIME


def sdk_compat_id() -> str:
    """Deterministic compatibility fingerprint for pinned LVGL + native toolchain + SDL2 versions."""
    toolchain, sdl2 = _toolchain_specs()
    payload = {
        "schema": SDK_MANIFEST_SCHEMA,
        "targets": sorted(TARGETS.keys()),
        "toolchain": {
            key: {
                "version": str(item["version"]),
                "directory": str(item["directory"]),
                "executable": str(item["executable"]),
            }
            for key, item in sorted(toolchain.items())
        },
        "sdl2": {
            "version": str(sdl2["version"]),
            "directory": str(sdl2["directory"]),
            "sha256": str(sdl2.get("sha256", "")),
        },
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def critical_sdk_relative_paths(releases: tuple[str, ...] | None = None) -> list[str]:
    """Key binaries, headers, and import libraries hashed in the Native SDK manifest."""
    toolchain, sdl2 = _toolchain_specs()
    selected = tuple(releases) if releases is not None else tuple(sorted(TARGETS.keys()))
    paths: list[str] = []
    for release in selected:
        paths.append(f"lvgl-{release}/lvgl.h")
        paths.append(f"lvgl-{release}/CMakeLists.txt")
    for key in sorted(toolchain):
        item = toolchain[key]
        paths.append(f"toolchain/{item['directory']}/{item['executable']}")
    sdl_dir = f"sdl2/{sdl2['directory']}"
    paths.append(f"{sdl_dir}/{sdl2['header']}")
    paths.append(f"{sdl_dir}/{sdl2['import_lib']}")
    paths.append(f"{sdl_dir}/{sdl2['dll']}")
    return paths


def native_sdk_top_entries(releases: tuple[str, ...] | None = None) -> tuple[str, ...]:
    selected = tuple(releases) if releases is not None else tuple(sorted(TARGETS.keys()))
    return tuple([*(f"lvgl-{release}" for release in selected), "toolchain", "sdl2", SDK_MANIFEST_NAME])


def build_native_sdk_manifest(
    runtime_root: Path,
    *,
    source_commit: str = "",
    source_dirty: bool = False,
    license_index: str = "licenses/SDK-INDEX.txt",
    releases: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Generate a verifiable native-sdk-manifest.json payload for a staged runtime root."""
    runtime_root = Path(runtime_root).resolve()
    toolchain, sdl2 = _toolchain_specs()
    selected = tuple(releases) if releases is not None else tuple(sorted(TARGETS.keys()))
    files: dict[str, int] = {}
    total_bytes = 0
    for top in (*(f"lvgl-{release}" for release in selected), "toolchain", "sdl2"):
        subdir = runtime_root / top
        if not subdir.is_dir():
            raise FileNotFoundError(f"Missing Native SDK directory: {subdir}")
        for path in sorted(subdir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(runtime_root).as_posix()
                size = path.stat().st_size
                files[rel] = size
                total_bytes += size
    critical_hashes: dict[str, str] = {}
    for rel in critical_sdk_relative_paths(selected):
        target = runtime_root / rel
        if not target.is_file():
            raise FileNotFoundError(f"Missing critical Native SDK file: {rel}")
        critical_hashes[rel] = _sha256_file(target)
    return {
        "schema": SDK_MANIFEST_SCHEMA,
        "artifact": NATIVE_SDK_ARTIFACT_NAME,
        "sdk_compat_id": sdk_compat_id(),
        "source_commit": source_commit,
        "source_dirty": bool(source_dirty),
        "targets": list(selected),
        "tools": {
            "cmake": str(toolchain["cmake"]["version"]),
            "ninja": str(toolchain["ninja"]["version"]),
            "compiler": str(toolchain["compiler"]["version"]),
            "sdl2": str(sdl2["version"]),
        },
        "file_count": len(files),
        "total_bytes": total_bytes,
        "critical_sha256": critical_hashes,
        "files": files,
        "license_index": license_index,
    }


def validate_manifest_at(
    runtime_root: Path,
    *,
    expected_compat_id: str | None = None,
    verify_all_files: bool = True,
) -> tuple[bool, str, list[str], dict[str, Any] | None]:
    """Validate native-sdk-manifest.json at runtime_root if present.

    Returns ``(ok, reason, errors, manifest)`` where ``reason`` is one of:
    ``"no_manifest"``, ``"valid"``, ``"version_mismatch"``, ``"corrupted"``.
    """
    runtime_root = Path(runtime_root).resolve()
    manifest_path = runtime_root / SDK_MANIFEST_NAME
    if not manifest_path.is_file():
        return True, "no_manifest", [], None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, "corrupted", [f"无法读取 Native SDK 清单 {manifest_path}: {exc}"], None
    if not isinstance(manifest, dict) or manifest.get("schema") != SDK_MANIFEST_SCHEMA:
        return False, "corrupted", [f"Native SDK 清单格式无效（schema={manifest.get('schema') if isinstance(manifest, dict) else None}）"], None
    expected = expected_compat_id or sdk_compat_id()
    actual = str(manifest.get("sdk_compat_id") or "")
    if actual != expected:
        return (
            False,
            "version_mismatch",
            [f"Native SDK 清单版本不匹配：期望 {expected}，实际 {actual or '空'}。请安装与当前编辑器匹配的 {NATIVE_SDK_ZIP_NAME}。"],
            manifest,
        )
    errors: list[str] = []
    critical = manifest.get("critical_sha256")
    if not isinstance(critical, dict) or not critical:
        errors.append("Native SDK 清单缺少关键文件校验摘要 critical_sha256")
    else:
        for rel, expected_hash in sorted(critical.items()):
            path = (runtime_root / rel).resolve()
            if not path.is_relative_to(runtime_root) or not path.is_file():
                errors.append(f"Native SDK 缺少关键文件: {rel}")
                continue
            actual_hash = _sha256_file(path)
            if actual_hash.lower() != str(expected_hash).lower():
                errors.append(f"Native SDK 关键文件校验失败: {rel}（期望 {expected_hash}，实际 {actual_hash}）")
    if verify_all_files:
        file_map = manifest.get("files")
        if not isinstance(file_map, dict) or not file_map:
            errors.append("Native SDK 清单缺少文件列表 files")
        else:
            missing_count = 0
            size_mismatch_count = 0
            for rel, expected_size in file_map.items():
                path = _win_long_path(runtime_root / rel)
                if not path.is_file():
                    missing_count += 1
                    if missing_count <= 5:
                        errors.append(f"Native SDK 缺少文件: {rel}")
                    continue
                try:
                    actual_size = path.stat().st_size
                except OSError:
                    missing_count += 1
                    continue
                if int(actual_size) != int(expected_size):
                    size_mismatch_count += 1
                    if size_mismatch_count <= 5:
                        errors.append(f"Native SDK 文件大小不匹配: {rel}（期望 {expected_size}，实际 {actual_size}）")
            if missing_count > 5:
                errors.append(f"Native SDK 另有 {missing_count - 5} 个文件缺失")
            if size_mismatch_count > 5:
                errors.append(f"Native SDK 另有 {size_mismatch_count - 5} 个文件大小不匹配")
    return (not errors), ("valid" if not errors else "corrupted"), errors, manifest


def has_partial_native_sdk_at(runtime_root: Path, releases: tuple[str, ...] | None = None) -> list[str]:
    """Return any native SDK top-level entries that exist at runtime_root."""
    runtime_root = Path(runtime_root).resolve()
    present: list[str] = []
    if not runtime_root.is_dir():
        return present
    for name in native_sdk_top_entries(releases):
        if (runtime_root / name).exists():
            present.append(name)
    return present


def read_package_manifest(app_root: Path | None = None) -> dict[str, Any] | None:
    """Read package-manifest.json adjacent to the packaged executable if present."""
    manifest_path = (app_root or APP_ROOT) / "package-manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def is_frozen_base_edition(app_root: Path | None = None) -> bool:
    """Return True when running from a frozen R5 Base Editor distribution."""
    if not FROZEN:
        return False
    manifest = read_package_manifest(app_root)
    return bool(manifest and manifest.get("edition") == "base")


def _check_single_root_completeness(runtime_root: Path, releases: tuple[str, ...]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Verify every required LVGL release, CMake/Ninja/Clang, and SDL2 exist in THIS single root."""
    from infrastructure.lvgl_simulator import PORTABLE_TOOLCHAIN, sdl2_paths_at

    runtime_root = runtime_root.resolve()
    tools = runtime_root / "toolchain"
    missing: list[str] = []
    base_tools: dict[str, str] = {}
    for key in ("cmake", "ninja", "compiler"):
        item = PORTABLE_TOOLCHAIN[key]
        exe = tools / str(item["directory"]) / str(item["executable"])
        if exe.is_file():
            base_tools[key] = str(exe)
        else:
            missing.append(f"toolchain:{key}")
    sdl = sdl2_paths_at(runtime_root)
    if not sdl:
        missing.append("sdl2")
    profiles: dict[str, dict[str, str]] = {}
    for release in releases:
        lvgl = runtime_root / f"lvgl-{release}"
        if (lvgl / "lvgl.h").is_file():
            profiles[release] = {"lvgl_root": str(lvgl), **base_tools, **sdl}
        else:
            missing.append(f"lvgl-{release}")
    if missing:
        return {}, missing
    return profiles, []


def inspect_native_sdk(
    *,
    roots: tuple[Path, ...] | None = None,
    releases: tuple[str, ...] | None = None,
    expected_compat_id: str | None = None,
    verify_all_files: bool = True,
) -> dict[str, Any]:
    """Inspect runtime roots and classify Native SDK state cleanly.

    Possible ``state`` values:
    - ``"installed"``: a single root contains a complete, valid Native SDK.
    - ``"not_installed"``: no Native SDK files or manifest were found.
    - ``"version_mismatch"``: a Native SDK manifest exists with a different ``sdk_compat_id``.
    - ``"corrupted"``: a Native SDK manifest or partial toolchain/SDK directory is broken or incomplete.
    """
    selected = tuple(releases) if releases is not None else tuple(sorted(TARGETS.keys()))
    search_roots = tuple(roots) if roots is not None else runtime_search_roots()
    expected = expected_compat_id or sdk_compat_id()
    broken_candidates: list[dict[str, Any]] = []

    for root in search_roots:
        resolved = Path(root).resolve()
        ok_manifest, reason, manifest_errors, manifest = validate_manifest_at(
            resolved, expected_compat_id=expected, verify_all_files=verify_all_files,
        )
        if not ok_manifest:
            broken_candidates.append({
                "root": str(resolved),
                "state": reason,
                "errors": manifest_errors,
                "manifest_present": True,
                "sdk_compat_id": manifest.get("sdk_compat_id") if isinstance(manifest, dict) else None,
            })
            continue
        profiles, missing = _check_single_root_completeness(resolved, selected)
        if not missing:
            return {
                "ok": True,
                "state": "installed",
                "root": str(resolved),
                "expected_sdk_compat_id": expected,
                "sdk_compat_id": (manifest or {}).get("sdk_compat_id", expected),
                "manifest_present": manifest is not None,
                "releases": {rel: profiles[rel] for rel in selected},
                "errors": [],
                "message": f"Native SDK 已就绪（{resolved}）",
            }
        present = has_partial_native_sdk_at(resolved, selected)
        if present:
            broken_candidates.append({
                "root": str(resolved),
                "state": "corrupted",
                "errors": [f"目录 {resolved} 中的 Native SDK 不完整（已有 {', '.join(present)}，缺少 {', '.join(missing)}）"],
                "manifest_present": manifest is not None,
                "sdk_compat_id": (manifest or {}).get("sdk_compat_id"),
            })

    if broken_candidates:
        first = broken_candidates[0]
        return {
            "ok": False,
            "state": first["state"],
            "root": first["root"],
            "expected_sdk_compat_id": expected,
            "sdk_compat_id": first.get("sdk_compat_id"),
            "manifest_present": first["manifest_present"],
            "releases": {},
            "errors": [err for item in broken_candidates for err in item["errors"]],
            "candidates": broken_candidates,
            "message": first["errors"][0],
        }

    return {
        "ok": False,
        "state": "not_installed",
        "root": None,
        "expected_sdk_compat_id": expected,
        "sdk_compat_id": None,
        "manifest_present": False,
        "releases": {},
        "errors": [],
        "message": (
            f"未安装配套 Windows Native SDK（期望兼容标识 {expected}）。"
            f"请获取对应版本的 {NATIVE_SDK_ZIP_NAME} 并运行 install-sdk 安装到用户目录。"
        ),
    }


class NativeSdkMissing(RuntimeError):
    """Native validation was requested but no companion Native SDK is installed."""


class NativeSdkChecksumMissing(ValueError):
    """An archive checksum was required but none was supplied or found next to the archive."""


@contextmanager
def _install_lock(destination: Path) -> Iterator[None]:
    """Hold the runtime directory for one installer; the OS releases it if the process dies."""
    handle = open(destination / ".sdk-install.lock", "a+b")
    try:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("另一个 Native SDK 安装正在进行，请等待其完成后重试") from exc
        yield
    finally:
        handle.close()


def recover_interrupted_install(destination: Path) -> list[str]:
    """Undo what an install left behind when its process was killed; call under ``_install_lock``.

    A ``.b-*`` folder holds the previous SDK parts that were moved aside: put
    them back (dropping any half-installed replacement) so the old SDK is whole
    again. ``.s-*`` folders are extraction scratch and are simply removed.
    Returns the names that were restored.
    """
    restored: list[str] = []
    for backup in sorted(destination.glob(".b-*")):
        if not backup.is_dir():
            continue
        for saved in list(backup.iterdir()):
            target = destination / saved.name
            if target.exists():
                shutil.rmtree(_win_long_path(target), ignore_errors=True) if target.is_dir() else target.unlink()
            saved.rename(target)
            restored.append(saved.name)
        shutil.rmtree(_win_long_path(backup), ignore_errors=True)
    for stage in destination.glob(".s-*"):
        if stage.is_dir():
            shutil.rmtree(_win_long_path(stage), ignore_errors=True)
    return restored


def _read_expected_zip_sha256(archive_path: Path, explicit: str | None) -> str | None:
    if explicit:
        return explicit.strip().lower()
    sidecar = archive_path.with_name(archive_path.name + ".sha256")
    if sidecar.is_file():
        token = sidecar.read_text(encoding="ascii", errors="ignore").strip().split()[0:1]
        if token and len(token[0]) == 64:
            return token[0].lower()
    return None


def _safe_extract_sdk_zip(archive_path: Path, stage_dir: Path) -> Path:
    """Safely extract an offline Native SDK archive (with Windows long-path support) and return its staged runtime directory."""
    stage_root = stage_dir.resolve()
    wrapper_prefix = NATIVE_SDK_ARTIFACT_NAME + "/"
    with zipfile.ZipFile(archive_path, "r") as zf:
        infos = zf.infolist()
        strip_wrapper = bool(infos) and all(
            info.filename == NATIVE_SDK_ARTIFACT_NAME or info.filename.startswith(wrapper_prefix)
            for info in infos
        )
        for info in infos:
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"Native SDK 压缩包包含不支持的符号链接: {info.filename}")
            rel_name = info.filename[len(wrapper_prefix):] if (strip_wrapper and info.filename.startswith(wrapper_prefix)) else info.filename
            if not rel_name or rel_name == NATIVE_SDK_ARTIFACT_NAME:
                continue
            target = (stage_root / rel_name).resolve()
            if not target.is_relative_to(stage_root):
                raise ValueError(f"Native SDK 压缩包包含非法路径: {info.filename}")
            if info.is_dir():
                _win_long_path(target).mkdir(parents=True, exist_ok=True)
                continue
            lp_target = _win_long_path(target)
            lp_target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, lp_target.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
    candidates = [
        stage_root / "runtime",
        stage_root / NATIVE_SDK_ARTIFACT_NAME / "runtime",
        stage_root,
    ]
    for candidate in candidates:
        if (candidate / SDK_MANIFEST_NAME).is_file():
            return candidate
    raise FileNotFoundError(f"Native SDK 压缩包中未找到 {SDK_MANIFEST_NAME}")


def install_native_sdk_archive(
    archive_path: Path,
    target_runtime_dir: Path | None = None,
    *,
    expected_sha256: str | None = None,
    expected_compat_id: str | None = None,
    require_checksum: bool = False,
) -> dict[str, Any]:
    """Install an offline Native SDK archive; one installer at a time per runtime directory.

    Leftovers of an install that was killed are cleaned up first. With
    ``require_checksum`` an archive without a supplied or sidecar SHA-256 is
    refused with ``NativeSdkChecksumMissing``.
    """
    destination = Path(target_runtime_dir or RUNTIME_DIR).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with _install_lock(destination):
        recover_interrupted_install(destination)
        return _install_native_sdk_archive_locked(
            archive_path, destination, expected_sha256=expected_sha256,
            expected_compat_id=expected_compat_id, require_checksum=require_checksum,
        )


def _install_native_sdk_archive_locked(
    archive_path: Path,
    target_runtime_dir: Path | None = None,
    *,
    expected_sha256: str | None = None,
    expected_compat_id: str | None = None,
    require_checksum: bool = False,
) -> dict[str, Any]:
    """Install a verified offline Native SDK archive into a writable user runtime directory.

    Validates archive checksum (if provided or sidecar ``.sha256`` exists), manifest
    schema/compatibility, every listed file size, critical file SHA-256 digests, and
    single-root toolchain/LVGL/SDL2 completeness BEFORE atomically swapping into
    ``target_runtime_dir``. Never overwrites ``font_tools/``, ``webview2/``, or ``preview/``.
    """
    archive = Path(archive_path).resolve()
    if not archive.is_file():
        raise FileNotFoundError(f"找不到 Native SDK 离线包: {archive}")
    wanted_zip_hash = _read_expected_zip_sha256(archive, expected_sha256)
    if wanted_zip_hash is None and require_checksum:
        raise NativeSdkChecksumMissing(
            f"没有找到 {archive.name} 的 SHA-256 校验值：请把同名的 .sha256 文件放在压缩包旁边，或显式提供校验值"
        )
    actual_zip_hash = _sha256_file(archive)
    if wanted_zip_hash and actual_zip_hash.lower() != wanted_zip_hash.lower():
        raise ValueError(f"Native SDK 压缩包 SHA-256 校验失败：期望 {wanted_zip_hash}，实际 {actual_zip_hash}")

    destination = Path(target_runtime_dir or RUNTIME_DIR).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    expected_id = expected_compat_id or sdk_compat_id()

    with tempfile.TemporaryDirectory(prefix=".s-", dir=destination) as temp:
        stage_dir = Path(temp)
        staged_runtime = _safe_extract_sdk_zip(archive, stage_dir)
        ok_manifest, reason, errors, manifest = validate_manifest_at(
            staged_runtime, expected_compat_id=expected_id, verify_all_files=True,
        )
        if not ok_manifest or manifest is None:
            raise ValueError("; ".join(errors) or f"Native SDK 校验失败 ({reason})")
        releases = tuple(manifest.get("targets") or sorted(TARGETS.keys()))
        _profiles, missing = _check_single_root_completeness(staged_runtime, releases)
        if missing:
            raise ValueError(f"Native SDK 压缩包内容不完整，缺少: {', '.join(missing)}")

        managed_names = [name for name in native_sdk_top_entries(releases) if (staged_runtime / name).exists()]
        staged_licenses = staged_runtime.parent / "licenses"
        install_licenses = staged_licenses.is_dir() and staged_licenses != destination / "sdk-licenses"

        backup_dir = Path(tempfile.mkdtemp(prefix=".b-", dir=destination))
        backed_up: list[str] = []
        installed: list[str] = []
        try:
            for name in managed_names:
                existing = destination / name
                if existing.exists():
                    existing.rename(backup_dir / name)
                    backed_up.append(name)
            if install_licenses and (destination / "sdk-licenses").exists():
                (destination / "sdk-licenses").rename(backup_dir / "sdk-licenses")
                backed_up.append("sdk-licenses")
            for name in managed_names:
                (staged_runtime / name).rename(destination / name)
                installed.append(name)
            if install_licenses:
                staged_licenses.rename(destination / "sdk-licenses")
                installed.append("sdk-licenses")
        except BaseException:
            for name in reversed(installed):
                target = destination / name
                if target.exists():
                    target.rename(staged_runtime / name if name != "sdk-licenses" else stage_dir / "rollback-licenses")
            for name in reversed(backed_up):
                saved = backup_dir / name
                if saved.exists():
                    saved.rename(destination / name)
            shutil.rmtree(backup_dir, ignore_errors=True)
            raise
        shutil.rmtree(backup_dir, ignore_errors=True)

    return {
        "ok": True,
        "installed_dir": str(destination),
        "archive": str(archive),
        "archive_sha256": actual_zip_hash,
        "sdk_compat_id": manifest["sdk_compat_id"],
        "targets": list(releases),
        "file_count": int(manifest.get("file_count", 0)),
    }
