"""Convert project image files into small, self-contained LVGL 9 C assets.

The simulator deliberately does not depend on filesystem image decoders.  Keeping
the conversion here makes generated projects portable and lets the simulator use
exactly the same ``LV_IMAGE_DECLARE(ui_img_...)`` references as generated code.
GIF files are converted using their first frame; animated GIF playback needs an
additional LVGL GIF decoder and is therefore intentionally not implied here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover - reported to the GUI as a useful error
    Image = None


@dataclass(frozen=True)
class LvglAsset:
    source: Path
    output: Path
    symbol: str
    width: int
    height: int
    frame_count: int
    gif_first_frame: bool


def image_symbol(asset: str | Path) -> str:
    """Return the symbol convention used by the LVGL generator."""
    return "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(asset).stem)


def convert_image_to_lvgl(source: Path, destination_dir: Path, symbol: str | None = None) -> LvglAsset:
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

    with Image.open(source) as opened:
        frame_count = int(getattr(opened, "n_frames", 1))
        # seek(0) is explicit for GIF and harmless for ordinary images.
        opened.seek(0)
        rgba = opened.convert("RGBA")
        width, height = rgba.size
        raw_rgba = rgba.tobytes()

    # LV_COLOR_FORMAT_ARGB8888 is represented in native little-endian memory as
    # B,G,R,A.  Generate rows directly to keep the resource independent of PIL.
    data = bytearray(len(raw_rgba))
    for offset in range(0, len(raw_rgba), 4):
        red, green, blue, alpha = raw_rgba[offset : offset + 4]
        data[offset : offset + 4] = bytes((blue, green, red, alpha))

    destination_dir = Path(destination_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    output = destination_dir / f"{symbol}.c"
    rows = []
    for offset in range(0, len(data), 16):
        rows.append("    " + ", ".join(f"0x{value:02X}" for value in data[offset : offset + 16]) + ",")
    byte_lines = "\n".join(rows)
    output.write_text(
        f'''/* Generated from {source.name}; do not edit manually. */
#include "lvgl.h"

+const uint8_t {symbol}_map[] = {{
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
'''.replace("\n+const", "\nconst"),
        encoding="utf-8",
    )
    return LvglAsset(source, output, symbol, width, height, frame_count, frame_count > 1 and source.suffix.lower() == ".gif")
