"""Glyph collection, font manifests and output conventions shared by C and WASM."""
from __future__ import annotations

import re
import struct
from array import array
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from typing import Any

from domain.lvgl_targets import project_target
from domain.lvgl_symbols import LVGL_SYMBOL_CHARS
from domain.project import named_font_symbol, normalize_project, project_default_font_size, project_font_sizes, project_font_symbol, project_named_font_pairs


def project_text(spec: dict[str, Any]) -> str:
    """Collect visible text from widget properties and declared components.

    The GUI edits widget properties, while imported/component-based projects
    may keep them under a nested ``properties``/``attrs`` object.  Walking the
    normalized project prevents the generated subset font from silently
    omitting those labels.
    """
    project = normalize_project(spec, copy_data=False)
    if (explicit := project.get("project_font", {}).get("characters")):
        from domain.asset_settings import subset_characters
        return subset_characters(explicit)
    values: list[str] = []
    visible_keys = {"text", "title", "placeholder", "hint", "options", "tabs", "rows", "headers", "cells", "items", "label"}

    def collect(value: Any, key: str | None = None) -> None:
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                collect(child_value, str(child_key))
        elif isinstance(value, list):
            for child in value:
                collect(child, key)
        elif key in visible_keys and value is not None:
            values.append(str(value))

    collect(project)
    from domain.translations import string_catalog
    values.extend(string_catalog(project).values())
    for strings in (project.get("translations") or {}).values():
        values.extend(strings.values())
    # Roller/dropdown options use "\\n" as a separator.  Control characters are
    # not in Source Han Sans, and lv_font_conv fails on an empty range like 0xa.
    import unicodedata
    glyphs = {char for char in "".join(values) if (char.isprintable() or unicodedata.category(char) == "Co") and char not in LVGL_SYMBOL_CHARS}
    glyphs.add(" ")
    if any(w.get("type") == "spinbox" for scope in (*project.get("pages", ()), *project.get("components", ()))
           for w in scope.get("widgets", ())):
        glyphs.update("0123456789.-+")
    if any(
        widget.get("type") == "keyboard"
        for page in project.get("pages") or []
        for widget in page.get("widgets") or []
    ):
        glyphs.update("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
        glyphs.update(".,;:?!@#*-_+/=")
    return "".join(sorted(glyphs))


def project_font_manifest(spec: dict[str, Any], sizes: list[int] | None = None) -> str:
    """Return an auditable one-codepoint-per-line manifest for visible DSL text."""
    chars = project_text(spec)
    sizes = list(sizes) if sizes is not None else project_font_sizes(spec)
    lines = [
        "# UI font manifest; generated from visible DSL text",
        f"# glyphs: {len(chars)}",
        f"# sizes: {','.join(str(size) for size in sizes)}",
    ]
    lines.extend(f"U+{ord(char):04X}\t{char if char != ' ' else '<space>'}" for char in chars)
    return "\n".join(lines) + "\n"


def _patch_converted_font_c(text: str, font: Path, destination: Path) -> str:
    text = text.replace(str(font), font.name).replace(str(destination), destination.name)
    text = text.replace('#include "lvgl/lvgl.h"', '#include "lvgl.h"')
    if ".fallback =" in text:
        return re.sub(
            r"\s*\.fallback\s*=\s*[^,]+,",
            "\n    .fallback = LV_FONT_DEFAULT, /* Use the built-in CJK font for text outside this UI subset. */",
            text,
            count=1,
        )
    return text.replace(
        "    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */",
        "    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */\n"
        "    .fallback = LV_FONT_DEFAULT, /* Use the built-in CJK font for text outside this UI subset. */",
    )


def _project_font_header_text(spec: dict[str, Any], converted: bool, sizes: list[int] | None = None) -> str:
    sizes = list(sizes) if sizes is not None else project_font_sizes(spec)
    default = project_font_symbol(project_default_font_size(spec))
    named_pairs = project_named_font_pairs(spec)
    named_symbols = [named_font_symbol(fid, sz) for fid, szs in named_pairs.items() for sz in szs]
    if converted:
        all_externs = [f"extern const lv_font_t {project_font_symbol(size)};" for size in sizes]
        all_externs.extend(f"extern const lv_font_t {sym};" for sym in named_symbols)
        externs = "\n".join(all_externs)
        return (
            "#pragma once\n#include \"lvgl.h\"\n\n"
            "#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
            f"{externs}\n\n"
            "#ifdef __cplusplus\n}\n#endif\n\n"
            f"#define ui_project_font {default}\n"
        )
    fallback = "(*LV_FONT_DEFAULT)" if project_target(spec).major == "8" else "lv_font_source_han_sans_sc_14_cjk"
    all_aliases = [f"#define {project_font_symbol(size)} {fallback}" for size in sizes]
    all_aliases.extend(f"#define {sym} {fallback}" for sym in named_symbols)
    aliases = "\n".join(all_aliases)
    return f"#pragma once\n#include \"lvgl.h\"\n{aliases}\n#define ui_project_font {default}\n"


def referenced_project_font_sizes(generated_dir: Path, *, sources: list[Path] | None = None) -> list[int]:
    sizes: set[int] = set()
    if not generated_dir.is_dir():
        return []
    candidates = sources if sources is not None else generated_dir.rglob("*.c")
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in re.finditer(r"\bui_project_font_(\d+)\b", text):
            sizes.add(int(match.group(1)))
    return sorted(sizes)


def _generation_font_sizes(spec: dict[str, Any], generated_dir: Path, *, sources: list[Path] | None = None) -> list[int]:
    sizes = set(project_font_sizes(spec))
    sizes.update(referenced_project_font_sizes(generated_dir, sources=sources))
    return sorted(sizes)


class CodepointSet:
    """Codepoints a font maps, stored as sorted inclusive ranges.

    A CJK font maps about 65,000 codepoints; as a frozenset of ints that is
    about 3.4 MB per cached font, as ranges a few kilobytes.
    """

    __slots__ = ("_starts", "_ends", "_count")

    def __init__(self, codes) -> None:  # noqa: ANN001
        starts, ends = array("I"), array("I")
        for code in sorted(codes):
            if ends and code == ends[-1] + 1:
                ends[-1] = code
            else:
                starts.append(code)
                ends.append(code)
        self._starts, self._ends = starts, ends
        self._count = sum(end - start + 1 for start, end in zip(starts, ends))

    def __contains__(self, code: object) -> bool:
        if not isinstance(code, int):
            return False
        index = bisect_right(self._starts, code) - 1
        return index >= 0 and code <= self._ends[index]

    def __len__(self) -> int:
        return self._count

    def __repr__(self) -> str:
        return f"CodepointSet({self._count} codepoints in {len(self._starts)} ranges)"


def _parse_cmap(data: bytes) -> CodepointSet:
    """Codepoints mapped by a TrueType/OpenType font's Unicode cmap (formats 4 and 12)."""
    offset = 0
    if data[:4] == b"ttcf":  # font collection: the first font
        offset = struct.unpack_from(">I", data, 12)[0]
    num_tables = struct.unpack_from(">H", data, offset + 4)[0]
    cmap = None
    for index in range(num_tables):
        tag, _checksum, table_offset, _length = struct.unpack_from(">4sIII", data, offset + 12 + 16 * index)
        if tag == b"cmap":
            cmap = table_offset
            break
    if cmap is None:
        raise ValueError("font has no cmap table")
    count = struct.unpack_from(">H", data, cmap + 2)[0]
    subtables = []
    for index in range(count):
        platform, encoding, sub_offset = struct.unpack_from(">HHI", data, cmap + 4 + 8 * index)
        fmt = struct.unpack_from(">H", data, cmap + sub_offset)[0]
        unicode = platform == 0 or (platform == 3 and encoding in (1, 10))
        if unicode and fmt in (4, 12):
            subtables.append((0 if fmt == 12 else 1, cmap + sub_offset, fmt))
    if not subtables:
        raise ValueError("font has no Unicode cmap subtable")
    _rank, start, fmt = min(subtables)
    codes: set[int] = set()
    if fmt == 12:
        groups = struct.unpack_from(">I", data, start + 12)[0]
        for index in range(groups):
            first, last, glyph = struct.unpack_from(">III", data, start + 16 + 12 * index)
            if glyph:
                codes.update(range(first, last + 1))
            else:
                codes.update(code for code in range(first, last + 1) if code - first + glyph)
        return CodepointSet(codes)
    segments = struct.unpack_from(">H", data, start + 6)[0] // 2
    ends = struct.unpack_from(f">{segments}H", data, start + 14)
    starts = struct.unpack_from(f">{segments}H", data, start + 16 + 2 * segments)
    deltas = struct.unpack_from(f">{segments}h", data, start + 16 + 4 * segments)
    range_offsets_at = start + 16 + 6 * segments
    range_offsets = struct.unpack_from(f">{segments}H", data, range_offsets_at)
    for index, (first, last, delta, range_offset) in enumerate(zip(starts, ends, deltas, range_offsets)):
        for code in range(first, last + 1):
            if code == 0xFFFF:
                continue
            if range_offset == 0:
                glyph = (code + delta) & 0xFFFF
            else:
                at = range_offsets_at + 2 * index + range_offset + 2 * (code - first)
                glyph = struct.unpack_from(">H", data, at)[0]
                glyph = (glyph + delta) & 0xFFFF if glyph else 0
            if glyph:
                codes.add(code)
    return CodepointSet(codes)


@lru_cache(maxsize=16)
def _cached_codepoints(path: str, size: int, mtime_ns: int) -> CodepointSet | None:
    try:
        return _parse_cmap(Path(path).read_bytes())
    except (OSError, ValueError, struct.error):
        return None


def font_codepoints(font: Path | None) -> CodepointSet | None:
    """Codepoints a font file can draw, or None when it cannot be read."""
    if font is None:
        return None
    try:
        stat = Path(font).stat()
    except OSError:
        return None
    return _cached_codepoints(str(font), stat.st_size, stat.st_mtime_ns)


def _font_range_args(chars: str, font: Path | None = None) -> list[str]:
    """Turn codepoints into compact lv_font_conv --range arguments.

    With ``font``, codepoints the font cannot draw (an emoji in a CJK font, say)
    are left out: lv_font_conv refuses a range without any glyph, which would
    fail the whole export. Those characters fall back to the device's other
    fonts at runtime.
    """
    codes = sorted({ord(char) for char in chars})
    available = font_codepoints(font)
    if available is not None:
        codes = [code for code in codes if code in available] or ([0x20] if 0x20 in available else codes)
    args: list[str] = []
    start = prev = None
    for code in codes:
        if start is None:
            start = prev = code
        elif code == prev + 1:
            prev = code
        else:
            args.extend(["--range", f"0x{start:X}-0x{prev:X}"])
            start = prev = code
    if start is not None:
        args.extend(["--range", f"0x{start:X}-0x{prev:X}"])
    return args
