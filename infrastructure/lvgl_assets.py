"""Convert project image files into self-contained LVGL C assets.

LVGL 9 GIF widgets consume encoded GIF streams via LV_COLOR_FORMAT_RAW, even
when the file contains only one frame. LVGL 9 static descriptors use the
project's pixel format. LVGL 8 device exports can opt into native GIF descriptors.
"""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from struct import error as StructError
from uuid import uuid4

from domain.identifiers import image_symbol
from infrastructure.paths import PREVIEW_CACHE_DIR

try:
    from PIL import Image, ImageSequence
except ImportError:  # pragma: no cover - reported to the GUI as a useful error
    Image = None
    ImageSequence = None


LVGL_GIF_MAX_WIDTH = 480
ASSET_CONVERTER_VERSION = 3
_LEGACY_ASSET_CONVERTER_VERSION = 2
# LVGL 9 GIF descriptors say whether the stream can show transparency (RAW_ALPHA) or not (RAW).
_GIF_ALPHA_CONVERTER_VERSION = 4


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


_MAX_EXPORT_IMAGE_CACHE_ENTRIES = 512


def _export_image_cache_dir() -> Path | None:
    raw = os.environ.get("AGENT_GUI_EXPORT_CACHE_DIR")
    if raw == "0":
        return None
    return (Path(raw) if raw else PREVIEW_CACHE_DIR / "export_cache") / "images"


def _store_export_image_cache(output: Path, metadata_path: Path, cache_c: Path | None, cache_meta: Path | None) -> None:
    if cache_c is None or cache_meta is None:
        return
    try:
        _copy_if_changed(output, cache_c)
        _copy_if_changed(metadata_path, cache_meta)
        metas = sorted(
            cache_c.parent.glob("*.meta.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale_meta in metas[_MAX_EXPORT_IMAGE_CACHE_ENTRIES:]:
            stem = stale_meta.name[:-len(".meta.json")]
            stale_meta.unlink(missing_ok=True)
            (cache_c.parent / f"{stem}.c").unlink(missing_ok=True)
    except OSError:
        pass


def _copy_if_changed(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file() and filecmp.cmp(src, dst, shallow=False):
        return
    staged = dst.with_name(f".cache-{uuid4().hex}.tmp")
    try:
        shutil.copy2(src, staged)
        staged.replace(dst)
    finally:
        staged.unlink(missing_ok=True)


def _write_if_changed(path: Path, content: str) -> None:
    # Device exports and v1 manifests hash the original Windows serialization.
    data = content.replace("\n", "\r\n").encode("utf-8")
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)


def _write_c_array(path: Path, description: str, symbol: str, rows: Iterable[str], footer: str,
                   *, macros: str = "") -> None:
    # A C initializer can be many times larger than its image. Stream the
    # original UTF-8/CRLF representation and keep an identical file's mtime.
    staged = path.with_name(f".lvgl-{uuid4().hex}.tmp")
    out = staged.open("x", encoding="utf-8", newline="\r\n")
    try:
        with out:
            out.write(f'/* Generated from {description}; do not edit manually. */\n#include "lvgl.h"\n\n')
            out.write(macros)
            out.write(f"const uint8_t {symbol}_map[] = {{\n")
            out.writelines(rows)
            out.write("};\n")
            out.write(footer)
        if path.exists():
            if filecmp.cmp(path, staged, shallow=False):
                return
            if os.name == "posix":
                shutil.copymode(path, staged)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def _hex_rows(data: bytes | bytearray | memoryview) -> Iterator[str]:
    for offset in range(0, len(data), 16):
        values = data[offset:offset + 16].hex(" ").upper()
        yield "    0x" + values.replace(" ", ", 0x") + ",\n"


def _gif_rows(blocks: Iterable[bytes | memoryview]) -> Iterator[str]:
    # Carry at most 15 bytes across block boundaries; never join a whole GIF.
    tail = b""
    for block in blocks:
        view = memoryview(block)
        if tail:
            take = min(16 - len(tail), len(view))
            tail += view[:take]
            view = view[take:]
            if len(tail) < 16:
                continue
            yield from _hex_rows(tail)
        whole = len(view) // 16 * 16
        yield from _hex_rows(view[:whole])
        tail = bytes(view[whole:])
    yield from _hex_rows(tail)


def _rgba_rows(rgba: bytes) -> Iterator[str]:
    # The last row can contain fewer than eight pixels.
    pixel = "UI_RGBA(%d, %d, %d, %d)"
    formats = ["    " + " ".join([pixel] * n) + "\n" for n in range(9)]
    for offset in range(0, len(rgba), 32):
        row = rgba[offset:offset + 32]
        yield formats[len(row) // 4] % tuple(row)


def _converter_version(native_gif: bool, frame_count: int, lvgl_version: str) -> int:
    if lvgl_version == "8":
        return 6 if native_gif else 7  # Compact GIF stream or native-color still.
    # Only LVGL 9 GIF descriptors changed. Keep the exact metadata serialization
    # of all other assets, including published v2 descriptors.
    return _GIF_ALPHA_CONVERTER_VERSION if native_gif else _LEGACY_ASSET_CONVERTER_VERSION


def gif_is_opaque(stream: bytes) -> bool:
    """True if LVGL's GIF decoder can never leave a transparent pixel in its frame buffer.

    That holds when no frame sets the transparency flag and the first image
    covers the whole canvas (the buffer starts out transparent black). Such a
    GIF decodes into an RGB565 buffer exactly as into ARGB8888 on a 16-bit
    display, at half the RAM. Anything unexpected in the stream counts as
    not opaque.
    """
    try:
        if stream[:6] not in (b"GIF87a", b"GIF89a"):
            return False
        width, height = int.from_bytes(stream[6:8], "little"), int.from_bytes(stream[8:10], "little")
        pos = 13 + ((3 << ((stream[10] & 7) + 1)) if stream[10] & 0x80 else 0)
        first_image = True

        def skip_sub_blocks(at: int) -> int:
            while stream[at]:
                at += stream[at] + 1
            return at + 1

        while True:
            block = stream[pos]
            if block == 0x3B:                                   # trailer
                return not first_image
            if block == 0x21:                                   # extension
                label = stream[pos + 1]
                if label == 0xF9 and stream[pos + 3] & 0x01:    # graphic control: transparency flag
                    return False
                pos = skip_sub_blocks(pos + 2)
            elif block == 0x2C:                                 # image descriptor
                x, y, w, h = (int.from_bytes(stream[pos + i:pos + i + 2], "little") for i in (1, 3, 5, 7))
                if first_image and (x, y, w, h) != (0, 0, width, height):
                    return False
                first_image = False
                packed = stream[pos + 9]
                pos += 10 + ((3 << ((packed & 7) + 1)) if packed & 0x80 else 0)
                pos = skip_sub_blocks(pos + 1)                  # LZW minimum code size, then data
            else:
                return False
    except IndexError:
        return False


def _check_gif_stream(data: bytes) -> None:
    # Pillow may decode a last frame without the sub-block terminator or trailer.
    if len(data) < 15 or data[:6] not in (b"GIF87a", b"GIF89a") or not data.endswith(b"\x00;"):
        raise ValueError("无效或不完整的 GIF 图片")


def _lvgl8_gif_stream(data: bytes, opened: Image.Image) -> bytes:
    # gifdec requires GIF89a and a global table. Most streams already qualify.
    if data[10] & 0x80:
        return data if data.startswith(b"GIF89a") else b"GIF89a" + memoryview(data)[6:]
    # Only insert the missing global table; keep local palettes, frame data
    # and extensions intact. Pillow may expose an identity grayscale palette as L.
    palette = opened.getpalette() or [v for v in range(256) for _ in range(3)]
    bits = max(1, (len(palette) // 3 - 1).bit_length(), data[11].bit_length())
    packed = (data[10] & 0x70) | 0x80 | (bits - 1)
    table = bytes(palette).ljust(3 << bits, b"\0")
    return b"".join((b"GIF89a", data[6:10], bytes([packed]), data[11:13], table, memoryview(data)[13:]))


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
            if all(frame.getextrema()[3][0] == 255 for frame in frames):
                # Fully opaque: RGB frames keep the stream free of a transparency
                # index (an RGBA frame always gets one), so LVGL can decode it into
                # an RGB565 buffer (see gif_is_opaque). Same pixels, smaller stream.
                opaque = [frame.convert("RGB") for frame in frames]
                for frame in frames:
                    frame.close()
                frames = opaque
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
                          lvgl8_gif_playback: bool = False, pixel_format: str = "ARGB8888") -> LvglAsset:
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
            fmt = "ARGB8888"
            if not native_gif and lvgl_version == "9":
                from infrastructure.image_pixels import encode_pixels, image_format, pixel_layout
                fmt = image_format(opened, pixel_format)
            if (isinstance(cached, dict) and cached.get("source_hash") == source_hash
                    and cached.get("pixel_format", "ARGB8888") == fmt
                    and cached.get("lvgl_version", "9") == lvgl_version
                    and cached.get("gif_max_width") == gif_max_width and output.is_file()):
                try:
                    cached_frames = int(cached["frame_count"])
                    if cached.get("version") == _converter_version(native_gif, cached_frames, lvgl_version):
                        return LvglAsset(source, output, symbol, int(cached["width"]), int(cached["height"]),
                                         cached_frames, bool(cached["animated_gif"]), bool(cached["gif_scaled"]))
                except (TypeError, ValueError, KeyError):
                    pass
            cache_dir = _export_image_cache_dir()
            cache_key = hashlib.sha256(
                f"v={ASSET_CONVERTER_VERSION}|lvgl={lvgl_version}|gif={native_gif}|maxw={gif_max_width}|"
                f"fmt={fmt}|sym={symbol}|name={source.name}|src={source_hash}".encode("utf-8")
            ).hexdigest()
            cache_c = (cache_dir / f"{cache_key}.c") if cache_dir is not None else None
            cache_meta = (cache_dir / f"{cache_key}.meta.json") if cache_dir is not None else None
            if cache_c is not None and cache_meta is not None and cache_c.is_file() and cache_meta.is_file():
                try:
                    global_cached = json.loads(cache_meta.read_text(encoding="utf-8"))
                    cached_frames = int(global_cached["frame_count"])
                    if (global_cached.get("source_hash") == source_hash
                            and global_cached.get("pixel_format", "ARGB8888") == fmt
                            and global_cached.get("lvgl_version", "9") == lvgl_version
                            and global_cached.get("gif_max_width") == gif_max_width
                            and global_cached.get("version") == _converter_version(native_gif, cached_frames, lvgl_version)):
                        _copy_if_changed(cache_c, output)
                        _copy_if_changed(cache_meta, metadata_path)
                        try:
                            os.utime(cache_meta, None)
                        except OSError:
                            pass
                        return LvglAsset(source, output, symbol, int(global_cached["width"]), int(global_cached["height"]),
                                         cached_frames, bool(global_cached["animated_gif"]), bool(global_cached["gif_scaled"]))
                except (OSError, TypeError, ValueError, KeyError):
                    pass

            width, height = opened.size
            if native_gif and lvgl_version == "8":
                if max(width, height) > 2047:
                    raise ValueError(f"LVGL 8 图片尺寸超过 2047: {source.name}")
                from infrastructure.gif_compaction import compact_gif
                raw_gif = _lvgl8_gif_stream(data, opened)
                blocks, frame_count = compact_gif(raw_gif)
            else:
                frame_count = int(getattr(opened, "n_frames", 1))
                if not native_gif:
                    opened.seek(0)
                    if lvgl_version == "8":
                        with opened.convert("RGBA") as rgba:
                            opaque = rgba.getextrema()[3][0] == 255
                            raw_rgba = rgba.tobytes()
                    else:
                        pixels = encode_pixels(opened, fmt)
        if native_gif and lvgl_version == "9":
            raw_gif = prepare_gif_for_lvgl(data, gif_max_width)
    except (EOFError, IndexError, StructError, OSError, ValueError) as exc:
        raise ValueError(f"无法解码图片: {source}: {exc}") from exc

    destination_dir.mkdir(parents=True, exist_ok=True)
    converter_version = _converter_version(native_gif, frame_count, lvgl_version)

    if lvgl_version == "8" and not native_gif:
        _write_lvgl8(output, source.name, symbol, width, height, raw_rgba, opaque=opaque)
        _write_if_changed(metadata_path, json.dumps({"version": converter_version, "source_hash": source_hash,
            "lvgl_version": lvgl_version, "gif_max_width": gif_max_width, "width": width, "height": height,
            "frame_count": frame_count, "animated_gif": False, "gif_scaled": False}, sort_keys=True) + "\n")
        _store_export_image_cache(output, metadata_path, cache_c, cache_meta)
        return LvglAsset(source, output, symbol, width, height, frame_count, False, False)

    if native_gif:
        gif_size = (int.from_bytes(raw_gif[6:8], "little"), int.from_bytes(raw_gif[8:10], "little"))
        gif_scaled = gif_size != (width, height)
        width, height = gif_size
        animated_gif = frame_count > 1
        description = f"animated {source.name}" if animated_gif else source.name
        descriptor, color_format = ("lv_img_dsc_t", "LV_IMG_CF_RAW") if lvgl_version == "8" else (
            "lv_image_dsc_t", "LV_COLOR_FORMAT_RAW" if gif_is_opaque(raw_gif) else "LV_COLOR_FORMAT_RAW_ALPHA")
        footer = f'''
const {descriptor} {symbol} = {{
    .header = {{
        .cf = {color_format},
        .w = 0,
        .h = 0,
    }},
    .data_size = sizeof({symbol}_map),
    .data = {symbol}_map,
}};
'''
        rows = _gif_rows(blocks) if lvgl_version == "8" else _hex_rows(raw_gif)
        _write_c_array(output, description, symbol, rows, footer)
        result = LvglAsset(source, output, symbol, width, height, frame_count, animated_gif, gif_scaled)
        _write_if_changed(metadata_path, json.dumps({"version": converter_version, "source_hash": source_hash,
            **({"lvgl_version": "8"} if lvgl_version == "8" else {}),
            "gif_max_width": gif_max_width, "width": width, "height": height, "frame_count": frame_count,
            "animated_gif": animated_gif, "gif_scaled": gif_scaled}, sort_keys=True) + "\n")
        _store_export_image_cache(output, metadata_path, cache_c, cache_meta)
        return result

    stride, size = pixel_layout(width, height, fmt)
    assert size == len(pixels)
    footer = f'''
const lv_image_dsc_t {symbol} = {{
    .header = {{
        .magic = LV_IMAGE_HEADER_MAGIC,
        .cf = LV_COLOR_FORMAT_{fmt},
        .flags = 0,
        .w = {width},
        .h = {height},
        .stride = {stride},
    }},
    .data_size = {size},
    .data = {symbol}_map,
}};
'''
    _write_c_array(output, source.name, symbol, _hex_rows(pixels), footer)
    result = LvglAsset(source, output, symbol, width, height, frame_count, False, False)
    _write_if_changed(metadata_path, json.dumps({"version": converter_version, "source_hash": source_hash,
        "gif_max_width": gif_max_width, "width": width, "height": height, "frame_count": frame_count,
        **({"pixel_format": fmt} if fmt != "ARGB8888" else {}),
        "animated_gif": False, "gif_scaled": False}, sort_keys=True) + "\n")
    _store_export_image_cache(output, metadata_path, cache_c, cache_meta)
    return result


def _write_lvgl8(output: Path, name: str, symbol: str, width: int, height: int, rgba: bytes, *, opaque: bool) -> None:
    if width > 2047 or height > 2047:
        raise ValueError(f"LVGL 8 图片尺寸超过 2047: {name}")
    # Native color still occupies four bytes at depth 32. Other depths save
    # one byte/pixel and the renderer can blit opaque images directly.
    alpha = "" if opaque else " a,"
    color_format = "LV_IMG_CF_TRUE_COLOR" if opaque else "LV_IMG_CF_TRUE_COLOR_ALPHA"
    macros = f'''#if LV_COLOR_DEPTH == 1
#define UI_RGBA(r, g, b, a) (((r) | (g) | (b)) >> 7),{alpha}
#elif LV_COLOR_DEPTH == 8
#define UI_RGBA(r, g, b, a) (((r) & 224) | (((g) >> 3) & 28) | ((b) >> 6)),{alpha}
#elif LV_COLOR_DEPTH == 16
#define UI_RGB565_LOW(g, b) ((((g) & 28) << 3) | ((b) >> 3))
#define UI_RGB565_HIGH(r, g) (((r) & 248) | ((g) >> 5))
#if LV_COLOR_16_SWAP
#define UI_RGBA(r, g, b, a) UI_RGB565_HIGH(r, g), UI_RGB565_LOW(g, b),{alpha}
#else
#define UI_RGBA(r, g, b, a) UI_RGB565_LOW(g, b), UI_RGB565_HIGH(r, g),{alpha}
#endif
#elif LV_COLOR_DEPTH == 32
#define UI_RGBA(r, g, b, a) b, g, r, a,
#endif

'''
    if opaque:
        # The true-color fast path can read native words from the byte map.
        macros += '''#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Alignas(4)
#elif defined(__GNUC__)
__attribute__((aligned(4)))
#elif defined(_MSC_VER)
__declspec(align(4))
#endif
LV_ATTRIBUTE_MEM_ALIGN
'''
    footer = f'''#undef UI_RGBA

const lv_img_dsc_t {symbol} = {{
    .header = {{ .cf = {color_format}, .w = {width}, .h = {height} }},
    .data_size = sizeof({symbol}_map),
    .data = {symbol}_map,
}};
'''
    _write_c_array(output, name, symbol, _rgba_rows(rgba), footer, macros=macros)
