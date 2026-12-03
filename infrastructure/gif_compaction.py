"""Compact LVGL 8 GIF image blocks without changing their playback controls."""
from __future__ import annotations

from struct import pack, unpack_from

from PIL import Image, ImageChops


def _subblocks_end(data: memoryview, pos: int) -> int:
    while pos < len(data):
        size = data[pos]
        pos += 1 + size
        if not size:
            return pos
    raise ValueError("GIF 数据块不完整")


def _table_code(highest_index: int) -> int:
    # GIF table sizes are 2, 4, ..., 256; the packed field stores log2(size) - 1.
    return max(0, highest_index.bit_length() - 1)


def _image_data(indices, previous, encoded, highest_index):
    """Keep the original LZW unless a smaller encoding or region wins."""
    full = (0, 0, *indices.size)
    box = full
    if previous is not None:
        with ImageChops.difference(indices, previous) as difference:
            # Identical frames still get a timed image block.
            box = difference.getbbox() or (0, 0, 1, 1)
    bits = max(2, highest_index.bit_length())
    if box == full and bits >= encoded[0]:
        return full, encoded
    if box == full:
        compressed = indices.tobytes("gif", "L", bits, False)
    else:
        with indices.crop(box) as region:
            bits = max(2, region.getextrema()[1].bit_length())
            compressed = region.tobytes("gif", "L", bits, False)
    # Pillow emits sized sub-blocks, without the initial code size or terminator.
    if len(compressed) + 2 < len(encoded) or (box != full and len(compressed) + 2 == len(encoded)):
        return box, bytes([bits]) + compressed + b"\0"
    return full, encoded


def compact_gif(stream: bytes) -> tuple[list[bytes | memoryview], int]:
    """Return spans of a validated GIF89a with a global table, and its frame count.

    Decode *indices*, not composited RGB: local palettes, transparency and
    disposal belong to the original frame. Unchanged payloads share the input.
    """
    data = memoryview(stream)
    screen = unpack_from("<HH", data, 6)
    background = data[11]
    pos = 13 + (6 << (data[10] & 7))
    global_table = data[13:pos]
    global_high = background
    blocks = [data[:13], global_table]
    frames = 0
    previous = previous_table = None
    keep_opaque = False
    transparent_index = 0

    while pos < len(data):
        tag = data[pos]
        if tag == 0x3B:  # Trailer
            break
        if tag == 0x21:  # Extension; keep its bytes, including unknown applications.
            end = _subblocks_end(data, pos + 2)
            blocks.append(data[pos:end])
            label = data[pos + 1]
            if label == 0xF9:
                if end - pos != 8 or data[pos + 2] != 4:
                    raise ValueError("无效的 GIF 图形控制块")
                flags = data[pos + 3]
                keep_opaque = (flags >> 2) & 7 == 1 and not (flags & 1)
                transparent_index = data[pos + 6] if flags & 1 else 0
            elif label not in (0xFE, 0xFF) or (
                label == 0xFF and data[pos + 3:pos + 14] != b"NETSCAPE2.0"
            ):
                # Text/other extensions can refer to the global palette.
                global_high = len(global_table) // 3 - 1
                previous = None
                keep_opaque = False
            pos = end
            continue
        if tag != 0x2C:
            raise ValueError("无效的 GIF 图像块")
        x, y, w, h, flags = unpack_from("<HHHHB", data, pos + 1)
        if not w or not h or x + w > screen[0] or y + h > screen[1]:
            raise ValueError("GIF 帧超出画布")
        start = pos + 10
        has_local = bool(flags & 0x80)
        table = data[start:start + (6 << (flags & 7))] if has_local else global_table
        if has_local:
            start += len(table)
        end = _subblocks_end(data, start + 1)
        encoded = data[start:end]
        if not 2 <= encoded[0] <= 8:
            raise ValueError("无效的 GIF LZW 码长")
        interlaced = bool(flags & 0x40)
        indices = Image.frombytes("L", (w, h), encoded[1:], "gif", encoded[0], interlaced)
        highest = indices.getextrema()[1]
        if highest >= len(table) // 3:
            raise ValueError("GIF 像素索引超出调色板")
        # gifdec uses the active table for disposal-to-background. A nonzero
        # background can exceed a short local table and depend on earlier LCT
        # storage, so in that case leave the original local tables in place.
        if has_local and background == 0 and table == global_table:
            has_local = False
            flags &= 0x78
        required = max(background, transparent_index, highest)
        if not has_local:
            global_high = max(global_high, required)
        elif background == 0:
            code = min(flags & 7, _table_code(required))
            flags = (flags & 0xF8) | code
            table = table[:6 << code]

        # A cropped disposal-2/3 or transparent frame could change a later
        # canvas. Only compare successive full opaque frames explicitly kept by
        # their GCE, in the same palette. Never crop the first frame of a loop.
        comparable = keep_opaque and (w, h) == screen and not interlaced
        if not interlaced:
            reference = previous if comparable and table == previous_table else None
            (left, top, right, bottom), encoded = _image_data(indices, reference, encoded, highest)
            x, y, w, h = x + left, y + top, right - left, bottom - top
        previous = indices if comparable else None
        previous_table = table if comparable else None
        keep_opaque = False
        blocks.append(pack("<BHHHHB", tag, x, y, w, h, flags))
        if has_local:
            blocks.append(table)
        blocks.append(encoded)
        frames += 1
        pos = end

    if not frames or pos != len(data) - 1 or data[pos] != 0x3B:
        raise ValueError("GIF 图片不完整")
    code = min(data[10] & 7, _table_code(global_high))
    blocks[0] = stream[:10] + bytes([(data[10] & 0xF8) | code]) + stream[11:13]
    blocks[1] = global_table[:6 << code]
    blocks.append(data[pos:])
    return blocks, frames
