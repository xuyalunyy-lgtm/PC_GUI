"""Convert project image files into self-contained LVGL C assets.

LVGL 9 GIF widgets consume encoded GIF streams via LV_COLOR_FORMAT_RAW, even
when the file contains only one frame. Other images become ARGB8888 descriptors
in LVGL 9. LVGL 8 device exports can opt into native GIF descriptors.
"""
from __future__ import annotations

import re
import json
import hashlib
from io import BytesIO
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from struct import error as StructError

from domain.identifiers import image_symbol

try:
    from PIL import Image, ImageSequence
except ImportError:  # pragma: no cover - reported to the GUI as a useful error
    Image = None
    ImageSequence = None


LVGL_GIF_MAX_WIDTH = 480
ASSET_CONVERTER_VERSION = 3
_LEGACY_ASSET_CONVERTER_VERSION = 2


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


def _write_if_changed(path: Path, content: str) -> None:
    # Device exports and v1 manifests hash the original Windows serialization.
    data = content.replace("\n", "\r\n").encode("utf-8")
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)


def _converter_version(native_gif: bool, frame_count: int, lvgl_version: str) -> int:
    if native_gif and lvgl_version == "8":
        return 5  # Earlier V8 streams could change loop counts and frame delays.
    # Only single-frame LVGL 9 GIF descriptors changed. Keep the exact metadata
    # serialization of all other assets, including published v2 descriptors.
    return ASSET_CONVERTER_VERSION if native_gif and frame_count == 1 else _LEGACY_ASSET_CONVERTER_VERSION


def _check_gif_stream(data: bytes) -> None:
    # Pillow may decode a last frame without the sub-block terminator or trailer.
    if len(data) < 15 or data[:6] not in (b"GIF87a", b"GIF89a") or not data.endswith(b"\x00;"):
        raise ValueError("无效或不完整的 GIF 图片")


@lru_cache(maxsize=8)
def prepare_gif_for_lvgl(data: bytes, gif_max_width: int = LVGL_GIF_MAX_WIDTH) -> bytes:
    """Prepare complete GIFs within LVGL's GIF decoder width limit.

    Both the HTTP preview and generated C resources must use these bytes.
    Cache by content so repeated loads are cheap and edited files cannot go stale.
    """
    if gif_max_width < 1:
        raise ValueError("GIF 最大宽度必须为正数")
    _check_gif_stream(data)
    if Image is None:
        raise RuntimeError("缺少 Pillow，无法转换 GIF 图片资源")
    try:
        return _prepare_gif(data, gif_max_width)
    except (EOFError, IndexError, StructError, OSError) as exc:
        raise ValueError("无法解码 GIF 图片") from exc


def _prepare_gif(data: bytes, gif_max_width: int) -> bytes:
    with Image.open(BytesIO(data)) as opened:
        scale = min(1.0, gif_max_width / opened.width)
        if scale == 1.0 and not opened.is_animated:
            # Decode before passing through the original stream to the native widget.
            opened.load()
            return data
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
            duration = durations if len(frames) > 1 else durations[0]
            frames[0].save(encoded, format="GIF", save_all=True, append_images=frames[1:],
                           duration=duration, loop=int(opened.info.get("loop", 0)),
                           disposal=2, optimize=False)
            return encoded.getvalue()
        finally:
            for frame in frames:
                frame.close()


def convert_image_to_lvgl(source: Path, destination_dir: Path, symbol: str | None = None,
                          gif_max_width: int = LVGL_GIF_MAX_WIDTH, *, lvgl_version: str = "9",
                          lvgl8_gif_playback: bool = False) -> LvglAsset:
    """Write an LVGL image C file and return its metadata.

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
    if lvgl_version not in {"8", "9"}:
        raise ValueError(f"不支持的 LVGL 图片版本: {lvgl_version}")
    destination_dir = Path(destination_dir)
    output = destination_dir / f"{symbol}.c"
    metadata_path = destination_dir / f"{symbol}.meta.json"
    data = source.read_bytes()
    source_hash = hashlib.sha256(data).hexdigest()
    suffix = source.suffix.lower()
    native_gif = suffix == ".gif" and (lvgl_version == "9" or lvgl8_gif_playback)
    try:
        cached = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = None

    try:
        with Image.open(BytesIO(data)) as opened:
            expected_format = Image.registered_extensions().get(suffix)
            if opened.format != expected_format:
                raise ValueError(f"图片格式与文件扩展名不匹配: {source} ({opened.format})")
            if opened.format == "GIF":
                _check_gif_stream(data)
            if (isinstance(cached, dict) and cached.get("source_hash") == source_hash
                    and cached.get("lvgl_version", "9") == lvgl_version
                    and cached.get("gif_max_width") == gif_max_width and output.is_file()):
                try:
                    cached_frames = int(cached["frame_count"])
                    if cached.get("version") == _converter_version(native_gif, cached_frames, lvgl_version):
                        return LvglAsset(source, output, symbol, int(cached["width"]), int(cached["height"]),
                                         cached_frames, bool(cached["animated_gif"]), bool(cached["gif_scaled"]))
                except (TypeError, ValueError, KeyError):
                    pass

            frame_count = int(getattr(opened, "n_frames", 1))
            width, height = opened.size
            if native_gif and lvgl_version == "8":
                if max(width, height) > 2047:
                    raise ValueError(f"LVGL 8 图片尺寸超过 2047: {source.name}")
                # gifdec requires GIF89a plus a global color table. Keep original
                # frame delays, disposal and palettes whenever the table exists.
                raw_gif = b"GIF89a" + data[6:]
                if not data[10] & 0x80:
                    # Add only the missing table. Local palettes, extension
                    # blocks (including absent loop counts) and frame data
                    # must reach gifdec unchanged. Pillow may expose an
                    # identity grayscale palette as L instead of P.
                    opened.seek(0)
                    palette = opened.getpalette() or [v for v in range(256) for _ in range(3)]
                    bits = max(1, (len(palette) // 3 - 1).bit_length(), data[11].bit_length())
                    packed = (data[10] & 0x70) | 0x80 | (bits - 1)
                    table = bytes(palette).ljust(3 << bits, b"\0")
                    raw_gif = raw_gif[:10] + bytes([packed]) + data[11:13] + table + data[13:]
                for frame in ImageSequence.Iterator(opened):
                    frame.load()
            elif not native_gif:
                opened.seek(0)
                with opened.convert("RGBA") as rgba:
                    raw_rgba = rgba.tobytes()
        if native_gif and lvgl_version == "9":
            raw_gif = prepare_gif_for_lvgl(data, gif_max_width)
    except (EOFError, IndexError, StructError, OSError, ValueError) as exc:
        raise ValueError(f"无法解码图片: {source}: {exc}") from exc

    destination_dir.mkdir(parents=True, exist_ok=True)
    converter_version = _converter_version(native_gif, frame_count, lvgl_version)

    if lvgl_version == "8" and not native_gif:
        _write_lvgl8(output, source.name, symbol, width, height, raw_rgba)
        _write_if_changed(metadata_path, json.dumps({"version": converter_version, "source_hash": source_hash,
            "lvgl_version": lvgl_version, "gif_max_width": gif_max_width, "width": width, "height": height,
            "frame_count": frame_count, "animated_gif": False, "gif_scaled": False}, sort_keys=True) + "\n")
        return LvglAsset(source, output, symbol, width, height, frame_count, False, False)

    if native_gif:
        gif_size = (int.from_bytes(raw_gif[6:8], "little"), int.from_bytes(raw_gif[8:10], "little"))
        gif_scaled = gif_size != (width, height)
        width, height = gif_size
        animated_gif = frame_count > 1
        description = f"animated {source.name}" if animated_gif else source.name
        rows = []
        for offset in range(0, len(raw_gif), 16):
            rows.append("    " + ", ".join(f"0x{value:02X}" for value in raw_gif[offset : offset + 16]) + ",")
        byte_lines = "\n".join(rows)
        descriptor, color_format = ("lv_img_dsc_t", "LV_IMG_CF_RAW") if lvgl_version == "8" else (
            "lv_image_dsc_t", "LV_COLOR_FORMAT_RAW")
        _write_if_changed(output,
            f'''/* Generated from {description}; do not edit manually. */
#include "lvgl.h"

const uint8_t {symbol}_map[] = {{
{byte_lines}
}};

const {descriptor} {symbol} = {{
    .header = {{
        .cf = {color_format},
        .w = 0,
        .h = 0,
    }},
    .data_size = sizeof({symbol}_map),
    .data = {symbol}_map,
}};
''')
        result = LvglAsset(source, output, symbol, width, height, frame_count, animated_gif, gif_scaled)
        _write_if_changed(metadata_path, json.dumps({"version": converter_version, "source_hash": source_hash,
            **({"lvgl_version": "8"} if lvgl_version == "8" else {}),
            "gif_max_width": gif_max_width, "width": width, "height": height, "frame_count": frame_count,
            "animated_gif": animated_gif, "gif_scaled": gif_scaled}, sort_keys=True) + "\n")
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
    _write_if_changed(metadata_path, json.dumps({"version": converter_version, "source_hash": source_hash,
        "gif_max_width": gif_max_width, "width": width, "height": height, "frame_count": frame_count,
        "animated_gif": False, "gif_scaled": False}, sort_keys=True) + "\n")
    return result


def _write_lvgl8(output: Path, name: str, symbol: str, width: int, height: int, rgba: bytes) -> None:
    # LV_IMG_CF_TRUE_COLOR_ALPHA follows the user's LV_COLOR_DEPTH and 565 swap.
    if width > 2047 or height > 2047:
        raise ValueError(f"LVGL 8 图片尺寸超过 2047: {name}")
    rows = "\n".join(
        "    " + " ".join(f"UI_RGBA({r}, {g}, {b}, {a})" for r, g, b, a in
                            zip(row[0::4], row[1::4], row[2::4], row[3::4]))
        for row in (rgba[i:i + 32] for i in range(0, len(rgba), 32))
    )
    _write_if_changed(output, f'''/* Generated from {name}; do not edit manually. */
#include "lvgl.h"

#if LV_COLOR_DEPTH == 1
#define UI_RGBA(r, g, b, a) (((r) | (g) | (b)) >> 7), a,
#elif LV_COLOR_DEPTH == 8
#define UI_RGBA(r, g, b, a) (((r) & 224) | (((g) >> 3) & 28) | ((b) >> 6)), a,
#elif LV_COLOR_DEPTH == 16
#define UI_RGB565_LOW(g, b) ((((g) & 28) << 3) | ((b) >> 3))
#define UI_RGB565_HIGH(r, g) (((r) & 248) | ((g) >> 5))
#if LV_COLOR_16_SWAP
#define UI_RGBA(r, g, b, a) UI_RGB565_HIGH(r, g), UI_RGB565_LOW(g, b), a,
#else
#define UI_RGBA(r, g, b, a) UI_RGB565_LOW(g, b), UI_RGB565_HIGH(r, g), a,
#endif
#elif LV_COLOR_DEPTH == 32
#define UI_RGBA(r, g, b, a) b, g, r, a,
#endif

const uint8_t {symbol}_map[] = {{
{rows}
}};
#undef UI_RGBA

const lv_img_dsc_t {symbol} = {{
    .header = {{ .cf = LV_IMG_CF_TRUE_COLOR_ALPHA, .w = {width}, .h = {height} }},
    .data_size = sizeof({symbol}_map),
    .data = {symbol}_map,
}};
''')
