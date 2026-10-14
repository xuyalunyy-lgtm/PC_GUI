"""Convert project image files into self-contained LVGL 9 C assets.

Static images become ARGB8888 descriptors. Animated GIFs retain their original
GIF byte stream as an LV_COLOR_FORMAT_RAW descriptor so LVGL's ``lv_gif`` widget
can decode and play every frame without a filesystem dependency.
"""
from __future__ import annotations

import re
import json
import hashlib
from io import BytesIO
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

try:
    from PIL import Image, ImageSequence
except ImportError:  # pragma: no cover - reported to the GUI as a useful error
    Image = None
    ImageSequence = None


LVGL_GIF_MAX_WIDTH = 480
ASSET_CONVERTER_VERSION = 2


@dataclass(frozen=True)
class LvglAsset:
    source: Path
    output: Path
    symbol: str
    width: int
    height: int
    frame_count: int
    animated_gif: bool
    gif_scaled: bool


def image_symbol(asset: str | Path) -> str:
    """Return the symbol convention used by the LVGL generator."""
    return "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(asset).stem)


def _write_if_changed(path: Path, content: str) -> None:
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        path.write_text(content, encoding="utf-8")


@lru_cache(maxsize=8)
def prepare_gif_for_lvgl(data: bytes, gif_max_width: int = LVGL_GIF_MAX_WIDTH) -> bytes:
    """Encode complete animations within LVGL's GIF decoder width limit.

    Both the HTTP preview and generated C resources must use these bytes.
    Cache by content so repeated loads are cheap and edited files cannot go stale.
    """
    if gif_max_width < 1:
        raise ValueError("GIF 最大宽度必须为正数")
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("无效的 GIF 图片")
    if Image is None:
        raise RuntimeError("缺少 Pillow，无法转换 GIF 图片资源")
    with Image.open(BytesIO(data)) as opened:
        scale = min(1.0, gif_max_width / opened.width)
        size = (max(1, round(opened.width * scale)), max(1, round(opened.height * scale)))
        frames, durations = [], []
        try:
            for frame in ImageSequence.Iterator(opened):
                rgba = frame.convert("RGBA")
                if scale < 1.0:
                    with rgba:
                        rgba = rgba.resize(size, Image.Resampling.LANCZOS)
                frames.append(rgba)
                durations.append(max(20, int(frame.info.get("duration", opened.info.get("duration", 100)) or 100)))
            encoded = BytesIO()
            frames[0].save(encoded, format="GIF", save_all=True, append_images=frames[1:],
                           duration=durations, loop=int(opened.info.get("loop", 0)),
                           disposal=2, optimize=False)
            return encoded.getvalue()
        finally:
            for frame in frames:
                frame.close()


def convert_image_to_lvgl(source: Path, destination_dir: Path, symbol: str | None = None,
                          gif_max_width: int = LVGL_GIF_MAX_WIDTH) -> LvglAsset:
    """Write a LVGL 9 ARGB8888 image C file and return its metadata.

    Windows is little-endian, so ARGB8888 pixels are stored as B, G, R, A bytes.
    This is the format expected by LVGL's software renderer for
    ``LV_COLOR_FORMAT_ARGB8888``.
    """
    if Image is None:
        raise RuntimeError("缺少 Pillow，无法转换图片资源")
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(f"图片不存在: {source}")
    symbol = symbol or image_symbol(source.name)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", symbol):
        raise ValueError(f"非法 LVGL 图片符号: {symbol}")
    if gif_max_width < 1:
        raise ValueError("GIF 最大宽度必须为正数")
    destination_dir = Path(destination_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    output = destination_dir / f"{symbol}.c"
    metadata_path = destination_dir / f"{symbol}.meta.json"
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    try:
        cached = json.loads(metadata_path.read_text(encoding="utf-8"))
        if (cached.get("version") == ASSET_CONVERTER_VERSION and cached.get("source_hash") == source_hash
                and cached.get("gif_max_width") == gif_max_width and output.is_file()):
            return LvglAsset(source, output, symbol, int(cached["width"]), int(cached["height"]),
                             int(cached["frame_count"]), bool(cached["animated_gif"]), bool(cached["gif_scaled"]))
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        pass

    with Image.open(source) as opened:
        frame_count = int(getattr(opened, "n_frames", 1))
        width, height = opened.size
        animated_gif = source.suffix.lower() == ".gif" and frame_count > 1
        if animated_gif:
            source_width, source_height = width, height
            raw_gif = prepare_gif_for_lvgl(source.read_bytes(), gif_max_width)
            width = int.from_bytes(raw_gif[6:8], "little")
            height = int.from_bytes(raw_gif[8:10], "little")
            gif_scaled = (width, height) != (source_width, source_height)
        else:
            raw_gif = b""
            gif_scaled = False
        if not animated_gif:
            opened.seek(0)
            rgba = opened.convert("RGBA")
            raw_rgba = rgba.tobytes()

    if animated_gif:
        rows = []
        for offset in range(0, len(raw_gif), 16):
            rows.append("    " + ", ".join(f"0x{value:02X}" for value in raw_gif[offset : offset + 16]) + ",")
        byte_lines = "\n".join(rows)
        _write_if_changed(output,
            f'''/* Generated from animated {source.name}; do not edit manually. */
#include "lvgl.h"

const uint8_t {symbol}_map[] = {{
{byte_lines}
}};

const lv_image_dsc_t {symbol} = {{
    .header = {{
        .cf = LV_COLOR_FORMAT_RAW,
        .w = 0,
        .h = 0,
    }},
    .data_size = sizeof({symbol}_map),
    .data = {symbol}_map,
}};
''')
        result = LvglAsset(source, output, symbol, width, height, frame_count, True, gif_scaled)
        _write_if_changed(metadata_path, json.dumps({"version": ASSET_CONVERTER_VERSION, "source_hash": source_hash,
            "gif_max_width": gif_max_width, "width": width, "height": height, "frame_count": frame_count,
            "animated_gif": True, "gif_scaled": gif_scaled}, sort_keys=True) + "\n")
        return result

    # LV_COLOR_FORMAT_ARGB8888 is represented in native little-endian memory as
    # B,G,R,A.  Generate rows directly to keep the resource independent of PIL.
    data = bytearray(len(raw_rgba))
    for offset in range(0, len(raw_rgba), 4):
        red, green, blue, alpha = raw_rgba[offset : offset + 4]
        data[offset : offset + 4] = bytes((blue, green, red, alpha))

    rows = []
    for offset in range(0, len(data), 16):
        rows.append("    " + ", ".join(f"0x{value:02X}" for value in data[offset : offset + 16]) + ",")
    byte_lines = "\n".join(rows)
    _write_if_changed(output,
        f'''/* Generated from {source.name}; do not edit manually. */
#include "lvgl.h"

const uint8_t {symbol}_map[] = {{
{byte_lines}
}};

const lv_image_dsc_t {symbol} = {{
    .header = {{
        .magic = LV_IMAGE_HEADER_MAGIC,
        .cf = LV_COLOR_FORMAT_ARGB8888,
        .flags = 0,
        .w = {width},
        .h = {height},
        .stride = {width * 4},
    }},
    .data_size = {len(data)},
    .data = {symbol}_map,
}};
''')
    result = LvglAsset(source, output, symbol, width, height, frame_count, False, False)
    _write_if_changed(metadata_path, json.dumps({"version": ASSET_CONVERTER_VERSION, "source_hash": source_hash,
        "gif_max_width": gif_max_width, "width": width, "height": height, "frame_count": frame_count,
        "animated_gif": False, "gif_scaled": False}, sort_keys=True) + "\n")
    return result
