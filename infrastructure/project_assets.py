"""Resolve project-owned image paths and the explicit read-only package inventory."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from urllib.parse import quote
from uuid import uuid4

from infrastructure.paths import BUNDLED_IMAGE_DIR, IMAGE_DIR, RESOURCE_ROOT
from infrastructure.publication import PublicationConflict, file_digest, publish_files

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"})
_BUILTIN_SEEDS = frozenset({"demo.gif", "placeholder.png"})
_DOS_SHORT_NAME = re.compile(r"~[0-9]+(?:\.|$)")


class AssetConflict(PublicationConflict):
    """An image path or its competing source cannot be used unambiguously."""


class _CaseConflict(AssetConflict):
    pass


def normalize_asset_name(name: str) -> str:
    """Normalize path separators without accepting OS-specific path aliases."""
    if not isinstance(name, str):
        raise ValueError(f"无效的图片资源路径: {name!r}")
    parts = name.replace("\\", "/").split("/")
    if any(not part or part in {".", ".."} or part.endswith((".", " "))
           or part.casefold() == ".agent-gui" or part.casefold().startswith(".agent-gui-publication-")
           or _DOS_SHORT_NAME.search(part)
           or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF or char in ':<>\"|?*' for char in part)
           or PureWindowsPath(part).is_reserved() for part in parts):
        raise ValueError(f"无效的图片资源路径: {name!r}")
    return "/".join(parts)


def iter_asset_refs(spec: dict) -> Iterator[tuple[str, str, str]]:
    """Yield image references in DSL order, using diagnostic scope identifiers."""
    asset_keys = {c["name"]: [key for key, binding in (c.get("prop_bindings") or {}).items()
                              if isinstance(binding, dict) and binding.get("type") == "asset"]
                  for c in spec.get("components", ()) if isinstance(c, dict) and "name" in c}
    def scan(scope: str, widgets: Iterable) -> Iterator[tuple[str, str, str]]:
        for widget in widgets:
            if isinstance(widget, dict) and widget.get("type") == "image":
                name = widget.get("asset")
                if isinstance(name, str) and name:
                    yield scope, str(widget.get("id") or ""), name
            if isinstance(widget, dict) and widget.get("type") == "component":
                for key in asset_keys.get(widget.get("component"), ()):
                    if name := (widget.get("props") or {}).get(key):
                        yield scope, widget.get("id", ""), name

    if isinstance(spec.get("pages"), list):
        for page in spec["pages"]:
            if isinstance(page, dict):
                yield from scan(str(page.get("name") or ""), page.get("widgets") or ())
    else:
        yield from scan(str(spec.get("page") or "main"), spec.get("widgets") or ())
    for component in spec.get("components") or ():
        if isinstance(component, dict):
            scope = f"component:{component.get('name') or ''}"
            for key in asset_keys.get(component.get("name"), ()):
                yield scope, key, component["props"][key]
            yield from scan(scope, component.get("widgets") or ())
    variants = spec.get("image_variants")
    if not isinstance(variants, dict):
        return
    for base, versions in variants.items():
        yield "image_variants", base, base
        if isinstance(versions, dict):
            for density, source in versions.items():
                yield "image_variants", f"{base}@{density}x", source


def builtin_asset_names(examples_dir: Path) -> frozenset[str]:
    """The exact package inventory: built-in defaults and bundled example references."""
    names = set(_BUILTIN_SEEDS)

    def collect(value: object) -> None:
        if isinstance(value, dict):
            asset = value.get("asset")
            if isinstance(asset, str) and asset:
                try:
                    names.add(normalize_asset_name(asset))
                except ValueError as exc:
                    raise ValueError(f"Example asset escapes images/ or has an invalid filename: {asset!r}") from exc
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    for example in sorted(examples_dir.glob("*.json")):
        collect(json.loads(example.read_text(encoding="utf-8")))
    return frozenset(names)


def english_asset_name(asset_name: str) -> str:
    original = PureWindowsPath(asset_name)
    stem = original.stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    ascii_stem = re.sub(r"[^A-Za-z0-9]+", "_", ascii_stem).strip("_").lower()
    if not ascii_stem:
        ascii_stem = f"image_{hashlib.sha1(stem.encode('utf-8')).hexdigest()[:8]}"
    return ascii_stem + original.suffix.lower()


def _check_entry(path: Path, *, directory: bool) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        raise AssetConflict(f"图片资源路径不是普通{'目录' if directory else '文件'}（不允许链接）: {path}")
    return True


def _checked_path(root: Path, name: str) -> tuple[Path, bool]:
    """Return the exact destination and existence, rejecting traversed links and case aliases."""
    parts = name.split("/")
    target = root.joinpath(*parts)
    for directory in (*reversed(root.parents), root):
        if not _check_entry(directory, directory=True):
            return target, False
    parent = root
    for index, part in enumerate(parts):
        # Do not let Windows open a case alias or an 8.3 short name. Checking
        # the listing also rejects multiple case variants on case-sensitive volumes.
        folded = part.casefold()
        with os.scandir(parent) as entries:
            matches = [entry.name for entry in entries if entry.name.casefold() == folded]
        path = parent / part
        if any(match != part for match in matches):
            raise _CaseConflict(f"图片资源路径存在大小写冲突: {path} / {', '.join(sorted(matches))}")
        if not matches:
            try:
                path.lstat()
            except FileNotFoundError:
                return target, False
            raise AssetConflict(f"图片资源路径使用了文件系统别名: {path}")
        if not _check_entry(path, directory=index < len(parts) - 1):
            return target, False
        parent = path
    return target, True


def project_mp4_path(directory: Path | None, filename: str, *, must_exist: bool = True) -> Path:
    """Resolve a video sidecar only inside the opened project's directory."""
    try:
        name = normalize_asset_name(filename)
    except ValueError as exc:
        raise ValueError(f"无效的 MP4 相对路径: {filename!r}") from exc
    if not name.lower().endswith(".mp4"):
        raise ValueError(f"视频插播需要工程目录中的 .mp4 文件: {name}")
    if directory is None:
        raise ValueError("请先打开或保存工程 JSON，以定位旁边的 MP4 文件")
    path, exists = _checked_path(directory.absolute(), name)
    if must_exist and not exists:
        raise ValueError(f"找不到工程视频: {path}")
    return path


def import_project_mp4(directory: Path, source: Path) -> str:
    """Copy the picked original without going through WebView or replacing another clip."""
    if source.suffix.lower() != ".mp4" or not source.is_file() or not source.stat().st_size:
        raise ValueError("请选择非空的 .mp4 视频文件")
    if source.is_relative_to(directory):
        name = source.relative_to(directory).as_posix()
        project_mp4_path(directory, name)
        return name
    digest = file_digest(source)
    if digest is None:
        raise ValueError(f"找不到所选视频: {source}")
    name = f"videos/{source.name}"
    index = 1
    while True:
        destination = project_mp4_path(directory, name, must_exist=False)
        old = file_digest(destination)
        if old == digest:
            return name
        if old is None:
            publish_files({destination: (None, source)}, output=destination.parent,
                          source_digests={destination: digest})
            return name
        index += 1
        name = f"videos/{source.stem}_{index}{source.suffix}"


@dataclass(frozen=True)
class ProjectAssets:
    image_dir: Path | None = None
    bundled_dir: Path | None = field(default=BUNDLED_IMAGE_DIR, kw_only=True)
    legacy_dir: Path | None = field(default=IMAGE_DIR, kw_only=True)
    builtin_names: frozenset[str] | None = field(default=None, kw_only=True)
    token: str = field(default_factory=lambda: uuid4().hex, kw_only=True)

    def __post_init__(self) -> None:
        for attr in ("image_dir", "bundled_dir", "legacy_dir"):
            value = getattr(self, attr)
            if value is not None:
                root = Path(value)
                if not root.is_absolute() or ".." in root.parts or root.drive.startswith(("\\\\?\\", "\\\\.\\")):
                    raise ValueError(f"图片资源根必须是明确的绝对路径: {root}")
                object.__setattr__(self, attr, root)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.token):
            raise ValueError(f"无效的图片资源上下文标识: {self.token!r}")
        inventory = self.builtin_names
        if inventory is None:
            inventory = builtin_asset_names(RESOURCE_ROOT / "examples") if self.bundled_dir is not None else ()
        names = frozenset(normalize_asset_name(name) for name in inventory)
        if len(names) != len({name.casefold() for name in names}):
            raise AssetConflict("内置图片资源清单存在大小写冲突")
        object.__setattr__(self, "builtin_names", names)

    @property
    def project_dir(self) -> Path | None:
        return self.image_dir.parent if self.image_dir is not None else None

    def font_path(self, name: str, *, must_exist: bool = True) -> Path:
        name = normalize_asset_name(name)
        if not name.startswith("fonts/") or not name.lower().endswith((".ttf", ".otf")):
            raise ValueError("字体必须是工程 fonts/ 下的 .ttf 或 .otf 文件")
        if self.project_dir is None:
            raise ValueError("请先保存工程，以定位工程字体目录")
        path, exists = _checked_path(self.project_dir, name)
        if must_exist and not exists:
            raise ValueError(f"找不到工程字体：{name}")
        return path

    def _builtin(self, name: str) -> Path | None:
        if self.bundled_dir is None or name not in self.builtin_names:
            return None
        path, exists = _checked_path(self.bundled_dir, name)
        return path if exists else None

    def _legacy(self, name: str, builtin: Path | None) -> Path | None:
        # In the checkout, these two roots may coincide. The inventory—not
        # directory membership—distinguishes packaged names from legacy imports.
        if self.legacy_dir is None or self.legacy_dir == self.image_dir:
            return None
        if builtin is not None and self.legacy_dir == self.bundled_dir:
            return None
        path, exists = _checked_path(self.legacy_dir, name)
        return path if exists else None

    def _project(self, name: str) -> Path | None:
        if self.image_dir is None:
            return None
        path, exists = _checked_path(self.image_dir, name)
        return path if exists else None

    def resolve(self, name: str) -> Path | None:
        """Use project files or an allowlisted builtin, never a legacy fallback."""
        try:
            name = normalize_asset_name(name)
        except ValueError:
            return None
        project = self._project(name)
        if project is not None:
            return project
        builtin = self._builtin(name)
        legacy = self._conflicting_legacy(name, builtin) if builtin is not None else None
        if legacy is not None:
            raise AssetConflict(f"同名共享图片与内置图片内容不同，需显式迁入: {name} ({legacy})")
        return builtin

    def _conflicting_legacy(self, name: str, builtin: Path) -> Path | None:
        source = self._legacy(name, builtin)
        if source is None:
            return None
        builtin_digest = file_digest(builtin)
        if builtin_digest is None or file_digest(source) != builtin_digest:
            return source
        return None

    def legacy_source(self, name: str) -> Path | None:
        """Return an unresolved shared candidate for explicit approval, not rendering."""
        try:
            name = normalize_asset_name(name)
        except ValueError:
            return None
        if self._project(name) is not None:
            return None
        builtin = self._builtin(name)
        return self._legacy(name, None) if builtin is None else self._conflicting_legacy(name, builtin)

    def target(self, name: str) -> Path:
        name = normalize_asset_name(name)
        if self.image_dir is None:
            raise AssetConflict(f"工程没有可写的图片资源根: {name}")
        path, _ = _checked_path(self.image_dir, name)
        return path

    def wire_name(self, name: str) -> str:
        return f"{self.token}/{normalize_asset_name(name)}"

    def url(self, name: str) -> str:
        return "/assets/project/" + quote(self.wire_name(name), safe="/")

    def import_image(self, filename: str, data: bytes) -> str:
        """Import original bytes without replacing project or shadowing different builtin bytes."""
        if not data:
            raise ValueError("图片数据为空")
        original = english_asset_name(filename or "image.png")
        stem, suffix = Path(original).stem, Path(original).suffix
        if suffix not in IMAGE_SUFFIXES:
            raise ValueError("仅支持 png / jpg / gif / bmp / webp 图片")
        digest = hashlib.sha256(data).hexdigest()
        aliases = {name.casefold(): name for name in self.builtin_names}
        index = 1
        while True:
            name = original if index == 1 else f"{stem}_{index}{suffix}"
            index += 1
            if PureWindowsPath(name).is_reserved():
                continue
            try:
                target = self.target(name)
            except _CaseConflict:
                continue
            old = file_digest(target)
            if old == digest:
                return name
            if old is not None:
                continue
            alias = aliases.get(name.casefold())
            if alias is not None:
                if alias != name:
                    continue
                builtin = self._builtin(name)
                if builtin is not None and file_digest(builtin) != digest:
                    continue
            publish_files({target: (None, data)}, output=self.image_dir)
            return name
