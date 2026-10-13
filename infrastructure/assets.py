"""Materialize project image dependencies without importing CLI or editor code."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from domain.project import normalize_project
from infrastructure.paths import BUNDLED_IMAGE_DIR, IMAGE_DIR


def materialize_dependencies(spec: dict[str, Any], out: Path, image_roots: tuple[Path, ...] = ()) -> list[Path]:
    """Copy image inputs and LVGL-ready resources into a portable delivery tree."""
    project = normalize_project(spec)
    images_dir = out / "dependencies" / "images"
    lvgl_assets_dir = out / "dependencies" / "lvgl_assets"
    roots = tuple(Path(root) for root in image_roots) + (IMAGE_DIR, BUNDLED_IMAGE_DIR)
    copied: list[Path] = []
    seen: set[str] = set()
    scopes = list(project["pages"]) + list(project.get("components") or [])
    for scope in scopes:
        for widget in scope.get("widgets", []):
            if widget.get("type") != "image":
                continue
            asset = str(widget.get("asset", ""))
            if not asset or asset in seen:
                continue
            seen.add(asset)
            source = Path(asset)
            candidates = (source,) + tuple(root / asset for root in roots)
            source = next((candidate for candidate in candidates if candidate.is_file()), None)
            if source is None:
                raise FileNotFoundError(f"找不到图片依赖: {asset}")
            images_dir.mkdir(parents=True, exist_ok=True)
            copied_image = images_dir / Path(asset).name
            if not copied_image.exists() or copied_image.read_bytes() != source.read_bytes():
                shutil.copy2(source, copied_image)
            copied.append(copied_image)
            if project["framework"] == "lvgl":
                from lvgl_assets import convert_image_to_lvgl
                converted = convert_image_to_lvgl(copied_image, lvgl_assets_dir)
                copied.extend((converted.output, converted.output.with_suffix(".meta.json")))
    return copied
