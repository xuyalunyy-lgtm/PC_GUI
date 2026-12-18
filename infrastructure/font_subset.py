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


# Keys whose values are text a widget can show (labels, options, tabs, table cells...).
_VISIBLE_KEYS = frozenset({"text", "title", "placeholder", "hint", "options", "tabs", "rows", "headers", "cells", "items", "label"})
_SPINBOX_CHARS = "0123456789.-+"
_KEYBOARD_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" ".,;:?!@#*-_+/="


def _visible_values(value: Any, key: str | None = None, *, skip: frozenset[str] = frozenset(),
                    out: list[str] | None = None) -> list[str]:
    """Values under visible-text keys anywhere in ``value``, not descending into ``skip`` keys."""
    out = [] if out is None else out
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            if child_key not in skip:
                _visible_values(child_value, str(child_key), skip=skip, out=out)
    elif isinstance(value, list):
        for child in value:
            _visible_values(child, key, skip=skip, out=out)
    elif key in _VISIBLE_KEYS and value is not None:
        out.append(str(value))
    return out


def _glyphs(values: Any) -> set[str]:
    # Roller/dropdown options use "\\n" as a separator.  Control characters are
    # not in Source Han Sans, and lv_font_conv fails on an empty range like 0xa.
    import unicodedata
    return {char for char in "".join(values) if (char.isprintable() or unicodedata.category(char) == "Co") and char not in LVGL_SYMBOL_CHARS}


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
    values = _visible_values(project)
    from domain.translations import string_catalog
    values.extend(string_catalog(project).values())
    for strings in (project.get("translations") or {}).values():
        values.extend(strings.values())
    glyphs = _glyphs(values)
    glyphs.add(" ")
    if any(w.get("type") == "spinbox" for scope in (*project.get("pages", ()), *project.get("components", ()))
           for w in scope.get("widgets", ())):
        glyphs.update(_SPINBOX_CHARS)
    if any(
        widget.get("type") == "keyboard"
        for page in project.get("pages") or []
        for widget in page.get("widgets") or []
    ):
        glyphs.update(_KEYBOARD_CHARS)
    return "".join(sorted(glyphs))


# Parts of a widget that are not its own visible text: they belong to other
# widgets (component instance props, events setting another widget's text),
# to the data layer, or to styling.  Span text is attributed per span.
_NOT_WIDGET_TEXT = frozenset({"spans", "props", "events", "data_bindings", "binding", "external_control", "style", "styles"})
_TEXT_FIELDS = ("text", "placeholder", "title", "hint")
# Widgets that draw text LVGL makes up or the user types: keyboard keys, scale and
# chart ticks, arc value labels, default spans, text input.  Today that text
# renders from the project font whenever the union happens to contain it.
_GENERATED_TEXT_TYPES = frozenset({"arc", "chart", "keyboard", "meter", "scale", "spangroup", "textarea"})
# What LVGL 8.4/9.5 shows in these widgets until the generated code sets a text.
_LVGL_DEFAULT_TEXT = {
    "label": "Text",
    "checkbox": "Check box",
    "dropdown": "Option 1\nOption 2\nOption 3",
    "roller": "Option 1\nOption 2\nOption 3\nOption 4\nOption 5",
}


def _style_groups(widget: dict[str, Any]):
    """Every (part, state, props) style group of a widget, in both DSL shapes."""
    style = widget.get("style")
    if isinstance(style, dict):
        yield "main", "default", style
    styles = widget.get("styles")
    if isinstance(styles, list):
        for entry in styles:
            if isinstance(entry, dict) and isinstance(entry.get("props"), dict):
                yield str(entry.get("part") or "main"), str(entry.get("state") or "default"), entry["props"]
    elif isinstance(styles, dict):
        for part, part_map in styles.items():
            if isinstance(part_map, dict):
                for state, props in part_map.items():
                    if isinstance(props, dict):
                        yield str(part), str(state), props


def _own_font_sizes(widget: dict[str, Any]) -> set[int]:
    from domain.project import _normalize_font_size
    return {_normalize_font_size(props["font_size"]) for _part, _state, props in _style_groups(widget) if "font_size" in props}


def _sets_main_font(widget: dict[str, Any]) -> bool:
    return any(part == "main" and state == "default" and "font_size" in props
               for part, state, props in _style_groups(widget))


def _keeps_all_characters(widget: dict[str, Any], in_component: bool) -> bool:
    """True if the widget can show text the project does not spell out (data, setters, input, LVGL's own)."""
    from domain.project import selected_external_control_properties
    if widget.get("type") in _GENERATED_TEXT_TYPES:
        return True
    binding = widget.get("binding")
    if isinstance(binding, dict) and {"text", "options"} & set(binding):
        return True
    if {"text", "options"} & set(selected_external_control_properties(widget)):
        return True
    # Component text props ("{{name}}") are filled by whoever creates the component.
    return in_component and any("{{" in value for value in _visible_values(widget, skip=_NOT_WIDGET_TEXT))


def font_text_by_size(spec: dict[str, Any], sizes: list[int]) -> dict[int, str]:
    """The characters each project font size must contain, for device fonts.

    The default size keeps every project character: it is what page and
    component roots, overlays and dropdown lists fall back to.  Any other size
    gets the text of the widgets that can render at it (their own style sizes in
    every part and state, and, for a widget without a main font of its own,
    every ancestor's and component instance's sizes, which covers LVGL font
    inheritance under every generator), plus text no single widget owns.  A
    size that shows text the project does not spell out (data bindings, setters,
    text input, keyboard keys, scale ticks...) or is not a project size keeps
    every character, as do all sizes when the project
    names its characters explicitly.  Each set is a subset of project_text.
    """
    union = project_text(spec)
    project = normalize_project(spec, copy_data=False)
    if project.get("project_font", {}).get("characters"):
        return {size: union for size in sizes}
    from domain.project import _normalize_font_size, widget_parent_id, widgets_by_id
    from domain.translations import _fields, string_catalog

    default = project_default_font_size(spec)
    full = {default}
    attributed: dict[int, set[str]] = {}
    shared: set[str] = set()
    widget_sizes: dict[int, set[int]] = {}
    # i18n key -> sizes of the widgets whose text shows it (see codegen/i18n.py LocaleCatalog).
    displayed: dict[str, set[int]] = {}

    instance_sizes: dict[str, set[int]] = {}
    for scope in (*(project.get("pages") or []), *(project.get("components") or [])):
        for widget in scope.get("widgets") or []:
            if isinstance(widget, dict) and widget.get("type") == "component" and widget.get("component"):
                instance_sizes.setdefault(str(widget["component"]), set()).update(_own_font_sizes(widget))

    for collection in ("pages", "components"):
        for scope in project.get(collection) or []:
            if not isinstance(scope, dict):
                continue
            widgets = [w for w in scope.get("widgets") or [] if isinstance(w, dict)]
            by_id = widgets_by_id(widgets)
            in_component = collection == "components"
            for widget in widgets:
                renders_at = _own_font_sizes(widget)
                if not _sets_main_font(widget):
                    renders_at.add(default)
                    parent, seen = by_id.get(widget_parent_id(widget)), set()
                    while parent is not None and id(parent) not in seen:
                        seen.add(id(parent))
                        renders_at |= _own_font_sizes(parent)
                        parent = by_id.get(widget_parent_id(parent))
                    if in_component:
                        renders_at |= instance_sizes.get(str(scope.get("name") or ""), set())
                widget_sizes[id(widget)] = renders_at
                if _keeps_all_characters(widget, in_component):
                    full |= renders_at
                own_text = _visible_values(widget, skip=_NOT_WIDGET_TEXT)
                text = _glyphs(own_text)
                if not "".join(own_text):
                    text |= _glyphs(_LVGL_DEFAULT_TEXT.get(str(widget.get("type")), ""))
                if widget.get("type") == "spinbox":
                    text.update(_SPINBOX_CHARS)
                for size in renders_at:
                    attributed.setdefault(size, set()).update(text)
                if widget.get("type") == "spangroup" and isinstance(widget.get("spans"), list):
                    for span in widget["spans"]:
                        if isinstance(span, dict):
                            span_sizes = {_normalize_font_size(span["font_size"])} if "font_size" in span else renders_at
                            for size in span_sizes:
                                attributed.setdefault(size, set()).update(_glyphs(_visible_values(span)))
                key = widget.get("text_key") or f"{collection}.{scope.get('name')}.{widget.get('id')}.text"
                displayed.setdefault(str(key), set()).update(renders_at)
                # Everything else in the widget (instance props, event values, legacy point names)
                # may render anywhere.
                shared |= _glyphs(_visible_values({key: widget[key] for key in _NOT_WIDGET_TEXT - {"spans"} if key in widget}))
            shared |= _glyphs(_visible_values({key: value for key, value in scope.items() if key != "widgets"}))
    shared |= _glyphs(_visible_values({key: value for key, value in project.items()
                                       if key not in ("pages", "components", "translations")}))

    # With translations, every widget showing a key draws that key's source text
    # (its first owner's) or a locale's string, even when several widgets of
    # different sizes share the key.  Strings no widget owns or shows (component
    # props, event values, unused keys) may render anywhere.
    translations = project.get("translations") or {}
    owner_sizes: dict[str, set[int]] = {}
    for key, owner, field in _fields(project):
        if id(owner) in widget_sizes and field in _TEXT_FIELDS:
            owner_sizes.setdefault(key, set()).update(widget_sizes[id(owner)])
    for key, source in string_catalog(project).items():
        values = _glyphs([source, *(str(strings.get(key, source)) for strings in translations.values())])
        key_sizes = owner_sizes.get(key, set()) | (displayed.get(key, set()) if translations else set())
        if not key_sizes:
            shared |= values
        for size in key_sizes:
            attributed.setdefault(size, set()).update(values)

    known = set(project_font_sizes(spec))
    allowed = set(union)
    result: dict[int, str] = {}
    for size in sizes:
        if size in full or size not in known:
            result[size] = union
        else:
            result[size] = "".join(sorted((attributed.get(size, set()) | shared | {" "}) & allowed))
    return result


def _codepoint_ranges(chars: str) -> str:
    """Compact, sorted codepoint ranges: U+0020,U+0030-U+0039,..."""
    codes = sorted({ord(char) for char in chars})
    ranges: list[str] = []
    start = prev = None
    for code in [*codes, None]:
        if start is not None and (code is None or code != prev + 1):
            ranges.append(f"U+{start:04X}" if start == prev else f"U+{start:04X}-U+{prev:04X}")
            start = None
        if code is not None:
            if start is None:
                start = code
            prev = code
    return ",".join(ranges)


def project_font_manifest(spec: dict[str, Any], sizes: list[int] | None = None,
                          by_size: dict[int, str] | None = None) -> str:
    """Return an auditable one-codepoint-per-line manifest for visible DSL text.

    With ``by_size`` (font_text_by_size), sizes holding fewer characters than
    the union are listed with their count and digest, so outputs and caches
    follow text moving between sizes.  Without it the text is unchanged.
    """
    chars = project_text(spec)
    sizes = list(sizes) if sizes is not None else project_font_sizes(spec)
    lines = [
        "# UI font manifest; generated from visible DSL text",
        f"# glyphs: {len(chars)}",
        f"# sizes: {','.join(str(size) for size in sizes)}",
    ]
    if by_size and any(by_size.get(size, chars) != chars for size in sizes):
        lines.append("# charset: per_size (U+ lines below list every size's union)")
        for size in sizes:
            text = by_size.get(size, chars)
            listed = "all" if text == chars else _codepoint_ranges(text)
            lines.append(f"# size {size}: {len(text)} {listed}")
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
