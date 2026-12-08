"""Materialize project image dependencies without importing CLI or editor code."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from domain.identifiers import image_symbol
from domain.asset_settings import selected_image_format
from infrastructure.project_assets import ProjectAssets, iter_asset_refs, normalize_asset_name
from infrastructure.publication import file_digest


def missing_image_message(resources: ProjectAssets, scope: str, widget_id: str, name: str) -> str:
    location = f"{scope}.{widget_id}.asset"
    legacy = resources.legacy_source(name)
    if legacy is not None:
        return f"{location}: 图片仅存在于旧共享目录 {legacy}，请先显式迁入 images/{name}"
    return f"{location}: 图片未找到 images/{name}"


def image_output_conflicts(project: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Find colliding portable paths or LVGL C symbols across pages and components."""
    names: set[str] = set()
    paths: dict[str, tuple[str, bool, str]] = {}
    symbols: dict[str, str] = {}
    conflicts = []
    for scope, widget_id, raw_name in iter_asset_refs(project):
        try:
            name = normalize_asset_name(raw_name)
        except ValueError:
            continue  # diagnosed on the owning widget
        if name in names:
            continue
        names.add(name)
        location = f"{scope}.{widget_id}.asset ({name})"
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            is_file = i == len(parts)
            prior_path, prior_file, prior_ref = paths.setdefault(prefix.casefold(), (prefix, is_file, location))
            if prefix != prior_path or is_file != prior_file:
                conflicts.append((scope, widget_id, f"{location}: 交付图片路径与 {prior_ref} 冲突"))
                break
        if project.get("framework") == "lvgl":
            symbol = image_symbol(name)
            # Each descriptor exports both its advertised symbol and its pixel map.
            for exported in (symbol, symbol + "_map"):
                prior_ref = symbols.setdefault(exported.casefold(), location)
                if prior_ref != location:
                    conflicts.append((scope, widget_id, f"{location}: LVGL 图片符号 {exported} 与 {prior_ref} 冲突"))
                    break
    return conflicts


def resolve_dependencies(
    project: dict[str, Any], resources: ProjectAssets, *, allow_missing: bool = False,
) -> dict[str, Path]:
    """Resolve every unique image before touching an output directory."""
    conflicts = image_output_conflicts(project)
    if conflicts:
        raise ValueError(conflicts[0][2])
    images: dict[str, Path] = {}
    seen: set[str] = set()
    for scope, widget_id, raw_name in iter_asset_refs(project):
        try:
            name = normalize_asset_name(raw_name)
            if name in seen:
                continue
            seen.add(name)
            source = resources.resolve(name)
            if source is None and not allow_missing:
                raise FileNotFoundError(missing_image_message(resources, scope, widget_id, name))
        except ValueError as exc:
            raise ValueError(f"{scope}.{widget_id}.asset: {exc}") from exc
        if source is not None:
            images[name] = source
    return images


def materialize_dependencies(
    spec: dict[str, Any], out: Path, *, resources: ProjectAssets | None = None,
    allow_missing: bool = False, lvgl8_gif_playback: bool = False,
) -> list[Path]:
    """Copy untouched originals and place converted C assets in a separate directory."""
    images = resolve_dependencies(spec, resources or ProjectAssets(), allow_missing=allow_missing)
    images_dir = out / "dependencies" / "images"
    lvgl_assets_dir = out / "dependencies" / "lvgl_assets"
    copied: list[Path] = []
    for name, source in images.items():
        copied_image = images_dir / name
        if not copied_image.is_file() or file_digest(copied_image) != file_digest(source):
            copied_image.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copied_image)
        copied.append(copied_image)
        if spec["framework"] == "lvgl":
            from infrastructure.lvgl_assets import convert_image_to_lvgl
            converted = convert_image_to_lvgl(copied_image, lvgl_assets_dir, lvgl_version=str(spec.get("lvgl_version", "8")),
                                              lvgl8_gif_playback=lvgl8_gif_playback,
                                              pixel_format=selected_image_format(spec, name))
            copied.extend((converted.output, converted.output.with_suffix(".meta.json")))
    return copied
