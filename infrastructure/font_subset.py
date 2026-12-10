"""Glyph collection, font manifests and output conventions shared by C and WASM."""
from __future__ import annotations

import re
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


def _font_range_args(chars: str) -> list[str]:
    """Turn codepoints into compact lv_font_conv --range arguments."""
    codes = sorted({ord(char) for char in chars})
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
