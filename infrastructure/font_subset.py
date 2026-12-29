"""Glyph collection, font manifests and output conventions shared by C and WASM."""
from __future__ import annotations

import mmap
import re
import struct
from array import array
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from typing import Any

from domain.lvgl_targets import project_target
from domain.lvgl_symbols import LVGL_SYMBOL_CHARS
from domain.project import (named_font_symbol, normalize_project, project_default_font_size, project_font_sizes,
                            project_font_symbol, project_named_font_pairs, resolve_named_font, widget_style_groups)


# Keys whose values are text a widget can show (labels, options, tabs, table cells...).
_VISIBLE_KEYS = frozenset({"text", "title", "placeholder", "hint", "options", "tabs", "rows", "headers", "cells", "items", "label"})
_SPINBOX_CHARS = "0123456789.-+"
# Every printable key of LVGL 8.4's and 9.5's default keyboard maps: lower and
# upper case, special and number modes, and the "1#"/"abc"/"ABC" mode keys.
# The Arabic map exists only with LV_USE_ARABIC_PERSIAN_CHARS.
_KEYBOARD_CHARS = ("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                   " _-.,:#+&/*=%!?<>\\@$(){}[];\"'")
# An arc's centre label printing a bound or externally set value with "%d".
_INTEGER_CHARS = "0123456789-"
# The labels LVGL 9 lv_scale draws with the defaults the generator keeps
# (range 0..100, 11 ticks, every 5th major).  LVGL 8's meter scale has no
# major ticks, so it draws no labels.
_SCALE_LABELS = ("0", "50", "100")
# What LVGL 8.4/9.5 shows in these widgets until the generated code sets a text.
_LVGL_DEFAULT_TEXT = {
    "label": "Text",
    "checkbox": "Check box",
    "dropdown": "Option 1\nOption 2\nOption 3",
    "roller": "Option 1\nOption 2\nOption 3\nOption 4\nOption 5",
}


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
    omitting those labels.  Text LVGL or the generated code draws without the
    project spelling it out (keyboard keys, scale labels, arc values, default
    spans and texts, data-binding output) is added too, so it does not fall
    back to LV_FONT_DEFAULT.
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
    lvgl9 = project_target(project).major == "9"
    for scope in (*(project.get("pages") or ()), *(project.get("components") or ())):
        for widget in scope.get("widgets") or () if isinstance(scope, dict) else ():
            if isinstance(widget, dict):
                glyphs.update(_glyphs(_generated_text(widget, lvgl9=lvgl9)))
    glyphs.update(_glyphs(_bound_text(project)))
    return "".join(sorted(glyphs))


def _generated_text(widget: dict[str, Any], *, lvgl9: bool) -> str:
    """Text a widget shows that the project does not spell out: LVGL's own or the generated code's."""
    from domain.project import selected_external_control_properties
    kind = widget.get("type")
    text = widget.get("text")
    if kind in _LVGL_DEFAULT_TEXT:
        return _LVGL_DEFAULT_TEXT[kind] if text is None else ""
    if kind == "arc":
        # The centre label starts at the text or the value and follows the value
        # when a binding or external control sets it.
        if text is None:
            value = widget.get("value") if widget.get("value") is not None else widget.get("min_value")
            try:
                text = str(int(value or 0))
            except (TypeError, ValueError):
                text = ""  # validation rejects the value
        binding = widget.get("binding")
        if (isinstance(binding, dict) and "value" in binding) or "value" in selected_external_control_properties(widget):
            text = f"{text}{_INTEGER_CHARS}"
        return str(text)
    if kind == "spangroup" and "spans" not in widget:
        # The default spans (domain/widget_content.py): the text, or "0", and " %".
        return ("0" if text is None else "") + " %"
    if kind in ("scale", "meter"):
        return "".join(_SCALE_LABELS) if lvgl9 else ""
    if kind == "spinbox":
        return _SPINBOX_CHARS
    if kind == "keyboard":
        return _KEYBOARD_CHARS
    return ""


# What the format transform's snprintf (codegen/v3/emitters/_data_transforms.py)
# prints for each value type.  "%.*f" prints "inf" or "nan" for a device value
# that is not finite; the decimal point is added when decimals > 0.
_FORMATTED_CHARS = {"number": "0123456789-infa", "boolean": "truefalse", "color": "#0123456789ABCDEF"}


def _read_transform_text(steps: Any, value_type: str) -> str:
    """Characters a read transform can write into a text or options widget.

    Follows the value types the generated C can hold after each step.  Text
    that comes from the device unchanged is unknown, so only map literals and
    formatted values count; a result that is not a string is rejected by the
    route and never shown.
    """
    current: dict[str, str] = {value_type: ""}  # possible value type -> characters it can carry
    for step in steps:
        op = step.get("op")
        if op in ("scale", "clamp", "round"):
            current = {"number": ""} if "number" in current else {}
        elif op == "map":
            mapped = dict(current) if step.get("on_missing") == "keep" else {}
            outputs = [entry.get("to") for entry in step.get("entries") or () if isinstance(entry, dict)]
            if step.get("on_missing") == "default":
                outputs.append(step.get("default"))
            for value in outputs:
                kind = ("boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float))
                        else "string" if isinstance(value, str) else None)
                if kind is not None:
                    mapped[kind] = mapped.get(kind, "") + (value if kind == "string" else "")
            current = mapped
        elif op == "format" and current:
            rendered = "".join(_FORMATTED_CHARS.get(kind, chars) for kind, chars in current.items())
            if "number" in current and int(step.get("decimals") or 0) > 0:
                rendered += "."
            current = {"string": str(step.get("template") or "").replace("{value}", "") + rendered}
    return current.get("string", "")


def _bound_text(project: dict[str, Any]) -> str:
    """Characters the v3/v4 data runtime writes into widgets through read transforms."""
    from domain.data_binding_graph import iter_binding_routes
    from domain.data_contract import canonical_data_points
    try:
        routes = [route for route in iter_binding_routes(project)
                  if route.property in ("text", "options") and route.point and route.transform.get("read")]
        types = {point.point_id: point.value_type for point in canonical_data_points(project)} if routes else {}
    except ValueError:
        return ""  # an invalid transform fails generation with its own message
    return "".join(_read_transform_text(route.transform["read"], types.get(route.point, "string")) for route in routes)


# Parts of a widget that are not its own visible text: they belong to other
# widgets (component instance props, events setting another widget's text),
# to the data layer, or to styling.  Span text is attributed per span.
_NOT_WIDGET_TEXT = frozenset({"spans", "props", "events", "data_bindings", "binding", "external_control", "style", "styles"})
_TEXT_FIELDS = ("text", "placeholder", "title", "hint")
# Widgets that draw text LVGL makes up or the user types: keyboard keys, scale and
# chart ticks, arc value labels, default spans, text input.  project_text adds
# what they can draw (_generated_text); any size they render at keeps the union.
_GENERATED_TEXT_TYPES = frozenset({"arc", "chart", "keyboard", "meter", "scale", "spangroup", "textarea"})


def _names_font(props: dict[str, Any], named_fonts: Any) -> bool:
    """Whether a style group selects a registered named font (font_id) instead of a project font size."""
    return resolve_named_font(props, default_size=0, registered=named_fonts) is not None


def _own_font_sizes(widget: dict[str, Any], named_fonts: Any) -> set[int]:
    """The project font sizes the widget's own style groups select, as the emitters merge them."""
    from domain.project import _normalize_font_size
    return {_normalize_font_size(props["font_size"]) for props in widget_style_groups(widget).values()
            if "font_size" in props and not _names_font(props, named_fonts)}


def _sets_main_font(widget: dict[str, Any], named_fonts: Any) -> bool:
    props = widget_style_groups(widget).get(("main", "default"), {})
    return "font_size" in props or _names_font(props, named_fonts)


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
    component roots and overlays fall back to.  Any other size
    gets the text of the widgets that can render at it (their own style sizes in
    every part and state, and, for a widget without a main font of its own,
    every ancestor's and component instance's sizes, which covers LVGL font
    inheritance under every generator, also where the generated code passes
    that font on itself: dropdown lists, tabviews, tileviews, keyboards), plus
    text no single widget owns.  A
    size that shows text the project does not spell out (data bindings, setters,
    text input, keyboard keys, scale ticks...) or is not a project size keeps
    every character, as do all sizes when the project
    names its characters explicitly.  Each set is a subset of project_text.
    """
    union = project_text(spec)
    project = normalize_project(spec, copy_data=False)
    if project.get("project_font", {}).get("characters"):
        return {size: union for size in sizes}
    from domain.project import _normalize_font_size, project_named_fonts, widget_parent_id, widgets_by_id
    from domain.translations import _fields, string_catalog

    default = project_default_font_size(spec)
    # A group naming a registered font draws with that font, never a project font size.
    named_fonts = project_named_fonts(spec)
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
                instance_sizes.setdefault(str(widget["component"]), set()).update(_own_font_sizes(widget, named_fonts))

    for collection in ("pages", "components"):
        for scope in project.get(collection) or []:
            if not isinstance(scope, dict):
                continue
            widgets = [w for w in scope.get("widgets") or [] if isinstance(w, dict)]
            by_id = widgets_by_id(widgets)
            in_component = collection == "components"
            for widget in widgets:
                renders_at = _own_font_sizes(widget, named_fonts)
                if not _sets_main_font(widget, named_fonts):
                    renders_at.add(default)
                    parent, seen = by_id.get(widget_parent_id(widget)), set()
                    while parent is not None and id(parent) not in seen:
                        seen.add(id(parent))
                        renders_at |= _own_font_sizes(parent, named_fonts)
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
        # A widget drawing only with named fonts owns its text at no project size.
        if key not in owner_sizes and not (translations and key in displayed):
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


# Characters a font lacks are looked up in LV_FONT_DEFAULT, never in the font
# itself: lv_font_get_glyph_dsc follows .fallback without a cycle check, so a
# project font made LV_FONT_DEFAULT would loop forever on any missing glyph.  GCC
# and Clang fold the address comparison in this constant initializer.  A build
# that defines UI_PROJECT_FONT_FALLBACK chooses the fallback itself (see
# ui_project_font.h); comparing it here would warn (-Waddress) when it is NULL.
def _fallback_initializer(symbol: str) -> str:
    return ("\n    /* Characters missing here (LV_SYMBOL_* icons, text set at run time): see ui_project_font.h. */"
            "\n#if defined(UI_PROJECT_FONT_FALLBACK)"
            "\n    .fallback = UI_PROJECT_FONT_FALLBACK,"
            "\n#elif defined(__GNUC__) || defined(__clang__)"
            f"\n    .fallback = LV_FONT_DEFAULT == &{symbol} ? NULL : LV_FONT_DEFAULT,"
            "\n#else"
            "\n    .fallback = LV_FONT_DEFAULT,"
            "\n#endif")


def _patch_converted_font_c(text: str, font: Path, destination: Path) -> str:
    text = text.replace(str(font), font.name).replace(str(destination), destination.name)
    text = text.replace('#include "lvgl/lvgl.h"', '#include "lvgl.h"')
    fallback = _fallback_initializer(destination.stem)
    if ".fallback =" in text:
        return re.sub(r"\n\s*\.fallback\s*=\s*[^,]+,[^\n]*", lambda _match: fallback, text, count=1)
    return text.replace(
        "    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */",
        "    .dsc = &font_dsc,          /*The custom font data. Will be accessed by `get_glyph_bitmap/dsc` */"
        + fallback,
    )


_FALLBACK_DOC = """/*
 * Fallback font
 * The project fonts hold only the characters this UI shows.  Other characters,
 * such as LV_SYMBOL_* icons (never put in the project fonts) or text set at run
 * time, are looked up in LV_FONT_DEFAULT, or in UI_PROJECT_FONT_FALLBACK when
 * lv_conf.h or the build defines it (NULL: no fallback).  LVGL's default
 * LV_FONT_DEFAULT, Montserrat 14, holds the LV_SYMBOL_* icons.
 *
 * To leave Montserrat out of the firmware, make a project font the default
 * font in lv_conf.h:
 *     #define LV_FONT_MONTSERRAT_14 0
 *     #define LV_FONT_CUSTOM_DECLARE LV_FONT_DECLARE({default})
 *     #define LV_FONT_DEFAULT &{default}
 * The other project fonts then fall back to {default}, which has no
 * fallback: a font falling back to itself would make LVGL loop forever on a
 * missing glyph.  That check needs GCC or Clang; with another compiler also
 * define UI_PROJECT_FONT_FALLBACK as NULL.  LV_SYMBOL_* icons then need a font
 * of your own, named as UI_PROJECT_FONT_FALLBACK.
 */
"""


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
            f"#define ui_project_font {default}\n\n"
            + _FALLBACK_DOC.format(default=default)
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

    def append_range(self, first: int, last: int) -> None:
        """Append a sorted non-overlapping cmap group without expanding its codepoints."""
        if first > last:
            return
        if self._ends and self._ends[-1] + 1 == first:
            self._ends[-1] = last
        else:
            self._starts.append(first)
            self._ends.append(last)
        self._count += last - first + 1

    def __contains__(self, code: object) -> bool:
        if not isinstance(code, int):
            return False
        index = bisect_right(self._starts, code) - 1
        return index >= 0 and code <= self._ends[index]

    def __len__(self) -> int:
        return self._count

    def __repr__(self) -> str:
        return f"CodepointSet({self._count} codepoints in {len(self._starts)} ranges)"


def _parse_cmap(data: bytes | mmap.mmap) -> CodepointSet:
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
            cmap_end = table_offset + _length
            if _length < 4 or cmap_end > len(data):
                raise ValueError("truncated cmap")
            break
    if cmap is None:
        raise ValueError("font has no cmap table")
    count = struct.unpack_from(">H", data, cmap + 2)[0]
    if cmap + 4 + count * 8 > cmap_end:
        raise ValueError("truncated cmap directory")
    subtables = []
    for index in range(count):
        platform, encoding, sub_offset = struct.unpack_from(">HHI", data, cmap + 4 + 8 * index)
        if cmap + sub_offset + 2 > cmap_end:
            raise ValueError("invalid cmap subtable offset")
        fmt = struct.unpack_from(">H", data, cmap + sub_offset)[0]
        unicode = platform == 0 or (platform == 3 and encoding in (1, 10))
        if unicode and fmt in (4, 12):
            subtables.append((0 if fmt == 12 else 1, cmap + sub_offset, fmt))
    if not subtables:
        raise ValueError("font has no Unicode cmap subtable")
    _rank, start, fmt = min(subtables)
    if fmt == 12:
        length = struct.unpack_from(">I", data, start + 4)[0]
        groups = struct.unpack_from(">I", data, start + 12)[0]
        if length < 16 + 12 * groups or start + length > cmap_end or groups > 0x110000:
            raise ValueError("invalid format 12 cmap size")
        result = CodepointSet(())
        previous = -1
        for index in range(groups):
            first, last, glyph = struct.unpack_from(">III", data, start + 16 + 12 * index)
            if not previous < first <= last <= 0x10FFFF or glyph + last - first > 0xFFFF:
                raise ValueError("invalid format 12 cmap group")
            previous = last
            result.append_range(first if glyph else first + 1, last)
        return result
    codes: set[int] = set()
    length = struct.unpack_from(">H", data, start + 2)[0]
    doubled = struct.unpack_from(">H", data, start + 6)[0]
    segments = doubled // 2
    if doubled % 2 or length < 16 + 8 * segments or start + length > cmap_end:
        raise ValueError("invalid format 4 cmap size")
    ends = struct.unpack_from(f">{segments}H", data, start + 14)
    starts = struct.unpack_from(f">{segments}H", data, start + 16 + 2 * segments)
    deltas = struct.unpack_from(f">{segments}h", data, start + 16 + 4 * segments)
    range_offsets_at = start + 16 + 6 * segments
    range_offsets = struct.unpack_from(f">{segments}H", data, range_offsets_at)
    for index, (first, last, delta, range_offset) in enumerate(zip(starts, ends, deltas, range_offsets)):
        if first > last or (index and first <= ends[index - 1]):
            raise ValueError("invalid format 4 cmap segments")
        if range_offset and range_offsets_at + 2 * index + range_offset + 2 * (last - first + 1) > start + length:
            raise ValueError("invalid format 4 glyph offset")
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
        with Path(path).open("rb") as font, mmap.mmap(font.fileno(), 0, access=mmap.ACCESS_READ) as view:
            return _parse_cmap(view)
    except (OSError, ValueError, OverflowError, struct.error):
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


def device_glyphs(chars: str, font: Path | None) -> str:
    """Apply the device converter's coverage filter and empty-subset fallback."""
    available = font_codepoints(font)
    if available is None:
        return chars
    return "".join(c for c in chars if ord(c) in available) or (" " if 0x20 in available else chars)


def _font_range_args(chars: str, font: Path | None = None) -> list[str]:
    """Turn codepoints into compact lv_font_conv --range arguments.

    With ``font``, codepoints the font cannot draw (an emoji in a CJK font, say)
    are left out: lv_font_conv refuses a range without any glyph, which would
    fail the whole export. Those characters fall back to the device's other
    fonts at runtime.
    """
    codes = sorted({ord(char) for char in device_glyphs(chars, font)})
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
