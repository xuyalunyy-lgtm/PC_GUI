"""Read-only device payload accounting shared by the budget and trial reports."""
from __future__ import annotations

import hashlib
import math
import struct
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from unicodedata import east_asian_width

from PIL import Image

from domain.asset_settings import compressed_bitmap_ratio, project_font_compression, subset_characters
from domain.lvgl_targets import project_target
from domain.project import (project_default_font_size, project_font_sizes, project_named_font_pairs,
                            project_named_fonts, resolve_named_font, widget_style_groups)
from domain.translations import string_catalog
from infrastructure.font_subset import (_bound_text, _generated_text, _glyphs, _visible_values, device_glyphs,
                                        font_codepoints, font_text_by_size, project_text)
from infrastructure.gif_compaction import compact_gif
from infrastructure.image_pixels import image_format, pixel_layout
from infrastructure.lvgl_assets import _check_gif_stream, _lvgl8_gif_stream, gif_is_opaque, prepare_gif_for_lvgl
from infrastructure.paths import FONT_DIR
from infrastructure.project_assets import ProjectAssets


# Only retain scalar metadata, never decoded images or project references. A
# path, size and mtime can all stay unchanged when an asset is replaced.
_images: OrderedDict[tuple, dict] = OrderedDict()
_lock = Lock()


def _payload(data: bytes, suffix: str, v8: bool, first_frame: bool, requested: str) -> dict:
    with Image.open(BytesIO(data)) as image:
        if image.format != Image.registered_extensions().get(suffix):
            raise ValueError("图片扩展名与内容不一致")
        if v8 and max(image.size) > 2047:
            raise ValueError("LVGL 8 图片尺寸超过 2047")
        if image.format == "GIF":
            _check_gif_stream(data)
            if not first_frame:
                if v8:
                    stream = _lvgl8_gif_stream(data, image)
                    blocks, frames = compact_gif(stream)
                    return dict(format="GIF 压缩流", bytes=sum(map(len, blocks)), animated=True,
                                width=image.width, height=image.height, frames=frames)
                stream = prepare_gif_for_lvgl(data)
                opaque = gif_is_opaque(stream)
                return dict(format="GIF 压缩流（不透明）" if opaque else "GIF 压缩流（含透明）",
                            bytes=len(stream), width=int.from_bytes(stream[6:8], "little"),
                            height=int.from_bytes(stream[8:10], "little"), opaque=opaque, animated=True)
            image.seek(0)
        image.load()
        if v8:
            with image.convert("RGBA") as rgba:
                return dict(width=image.width, height=image.height, opaque=rgba.getextrema()[3][0] == 255)
        fmt = image_format(image, requested)
        _, size = pixel_layout(image.width, image.height, fmt)
        return dict(width=image.width, height=image.height, format=fmt, bytes=size,
                    saved_bytes=image.width * image.height * 4 - size)


def image_cost(name: str, resources: ProjectAssets, v8: bool, first_frame: bool, requested: str, depth: int) -> dict:
    try:
        file = resources.resolve(name)
        if file is None:
            raise ValueError("找不到图片")
        data = file.read_bytes()
        key = (hashlib.sha256(data).digest(), file.suffix.lower(), v8, first_frame, requested)
        with _lock:
            cached = _images.get(key)
            if cached is not None:
                _images.move_to_end(key)
        if cached is None:
            cached = _payload(data, *key[1:])
            with _lock:
                _images[key] = cached
                if len(_images) > 512:
                    _images.popitem(last=False)
        row = dict(cached, name=name)
        pixels = row["width"] * row["height"]
        if row.get("animated"):
            # gifdec.c on 8.4 keeps an extra index byte for each pixel.
            if v8:
                pixel = 5 if depth == 32 else 4
                # Temporary LZW table. Starts at <= 512 entries, doubles to
                # at most 4096. Each emitted code produces >= 1 pixel. One
                # decode runs at a time, even with multiple GIF instances.
                entries = min(4096, max(512, 1 << (pixels + 257).bit_length()))
                row["scratch_ram"] = 12 + entries * 6
            else:
                pixel = 2 if depth == 16 and row["opaque"] else 4
            row["frame_ram"] = pixels * pixel
        elif v8:
            pixel = 4 if depth == 32 else 2 if row["opaque"] else 3
            row.update(format="ARGB8888" if depth == 32 else "RGB565" if row["opaque"] else "RGB565+A",
                       bytes=pixel * pixels, saved_bytes=(4 - pixel) * pixels)
        return row
    except (EOFError, IndexError, OSError, ValueError, struct.error, Image.DecompressionBombError):
        return {"name": name, "bytes": None, "format": "未知"}


@lru_cache(maxsize=256)
def _font_bytes(size: int, bpp: int, wide: int, narrow: int, compress: bool) -> int:
    bitmap = wide * math.ceil(size * size * bpp / 8) + narrow * math.ceil(math.ceil(size * .6) * size * bpp / 8)
    if compress:
        bitmap = math.ceil(bitmap * compressed_bitmap_ratio(size, bpp))
    return bitmap + (wide + narrow) * 16 + 64


def _font_origins(project: dict):
    """Distinct source categories and known render uses of each explicit named face."""
    catalog = string_catalog(project)
    locales = list((project.get("translations") or {}).values())
    source = _glyphs(_visible_values(project, skip=frozenset({"translations"})) + list(catalog.values()))
    translated = _glyphs([s for lang in locales for s in lang.values()]) - source
    runtime = _glyphs(_bound_text(project)) | {" "}
    default, registry = project_default_font_size(project), project_named_fonts(project)
    named = {}
    lvgl9 = project_target(project).major == "9"
    for collection in ("pages", "components"):
        for scope in project.get(collection, []):
            for w in scope.get("widgets", []):
                generated = _glyphs(_generated_text(w, lvgl9=lvgl9))
                runtime.update(generated)
                for props in widget_style_groups(w).values():
                    pair = resolve_named_font(props, default_size=default, registered=registry)
                    if not pair:
                        continue
                    needed = named.setdefault(pair, set())
                    needed.update(_glyphs(_visible_values(w, skip=frozenset({"events", "binding", "props"}))))
                    needed.update(generated)
                    for field in ("text", "placeholder", "title", "hint"):
                        key = w.get("text_key") if field == "text" else None
                        key = key or f"{collection}.{scope['name']}.{w['id']}.{field}"
                        needed.update(_glyphs([catalog.get(key, ""), *(lang.get(key, "") for lang in locales)]))
    return source, translated, runtime - source - translated, named


def font_costs(project: dict, resources: ProjectAssets, *, detailed: bool, embedded: bool) -> list[dict]:
    rows = []
    compress = project_font_compression(project)
    sizes = project_font_sizes(project)
    defaults = font_text_by_size(project, sizes)
    if detailed:
        source, translated, runtime, needed = _font_origins(project)
        design = defaults
        if project.get("project_font", {}).get("characters"):
            design = font_text_by_size({**project, "project_font": {}}, sizes)

    def add(fid: str, entry: dict, subsets: dict[int, str]) -> None:
        path: Path | None = None
        if detailed and embedded:
            try:
                path = resources.font_path(entry["source"]) if entry.get("source") else FONT_DIR / "SourceHanSansSC-Regular.otf"
                if not path.is_file():
                    path = None
            except (OSError, ValueError):
                pass
        bpp = int(entry.get("bpp", 4))
        counts = {}
        for size, requested in subsets.items():
            if requested not in counts:
                glyphs = device_glyphs(requested, path) if detailed else requested
                counts[requested] = (set(glyphs) if detailed else glyphs), sum(east_asian_width(c) in "FW" for c in glyphs)
            chars, wide = counts[requested]
            count = len(chars)
            row = dict(font_id=fid, size=size, bpp=bpp, glyphs=count,
                       bytes=_font_bytes(size, bpp, wide, count - wide, compress))
            if detailed:
                row.update(estimated_bytes=row["bytes"], embedded=embedded)
                required = set(design[size]) if fid == "default" else needed.get((fid, size), set())
                missing = sorted(required - chars) if embedded else []
                origins = dict(static=len(chars & source), translation=len(chars & translated),
                               runtime=len(chars & runtime))
                row["origins"] = dict(**origins, extra=len(chars) - sum(origins.values()),
                                      missing=len(missing), missing_sample="".join(missing[:12]))
                if not embedded:
                    row.update(bytes=0)
                elif path is None or font_codepoints(path) is None:
                    row.update(bytes=None, missing=entry.get("source") or "SourceHanSansSC-Regular.otf")
            if fid != "default":
                row["label"] = entry.get("label") or fid
            rows.append(row)

    add("default", project.get("project_font", {}), defaults)
    named = project_named_fonts(project)
    union = None
    for fid, sizes in project_named_font_pairs(project).items():
        entry = named[fid]
        if entry.get("characters"):
            glyphs = subset_characters(entry["characters"])
        else:
            if union is None:
                union = project_text(project)
            glyphs = union
        add(fid, entry, dict.fromkeys(sizes, glyphs))
    return rows
