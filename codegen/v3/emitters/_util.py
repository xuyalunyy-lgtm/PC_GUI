#!/usr/bin/env python3
"""Shared helpers for Generator API v3 C emitters."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from codegen.v3.enums import BindingKind, EventKind, LayoutKind
from codegen.v3.ir import PageIR, WidgetIR
from codegen.v3.types import (
    AutoSize,
    Color,
    ContentSize,
    PercentSize,
    PixelSize,
    SizeExpr,
    StyleProp,
)


def size_expr(size: SizeExpr) -> str:
    if isinstance(size, PixelSize):
        return str(size.value)
    if isinstance(size, PercentSize):
        return f"LV_PCT({int(size.value)})"
    if isinstance(size, (ContentSize, AutoSize)):
        return "LV_SIZE_CONTENT"
    raise TypeError(f"unsupported size expression: {size!r}")


def enum_token(prefix: str, key: str) -> str:
    token = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_").upper() or "VALUE"
    return f"{prefix}_{token}"


def fingerprint(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def widgets_by_id(page: PageIR) -> dict[str, WidgetIR]:
    return {widget.object_id: widget for widget in page.widgets}


def widget_access(widget: WidgetIR) -> str:
    return f"page->widgets.{widget.c_ident}"


def visual_access(widget: WidgetIR) -> str:
    if widget.visual_ident:
        return f"page->internal.{widget.visual_ident}"
    return widget_access(widget)


def internal_access(ident: str) -> str:
    return f"page->internal.{ident}"


def style_obj_target(widget: WidgetIR) -> str:
    return visual_access(widget) if widget.visual_ident else widget_access(widget)


EVENT_CODES: dict[EventKind, str] = {
    EventKind.CLICKED: "LV_EVENT_CLICKED",
    EventKind.VALUE_CHANGED: "LV_EVENT_VALUE_CHANGED",
    EventKind.PRESSED: "LV_EVENT_PRESSED",
    EventKind.RELEASED: "LV_EVENT_RELEASED",
    EventKind.READY: "LV_EVENT_READY",
    EventKind.CANCEL: "LV_EVENT_CANCEL",
    EventKind.FOCUSED: "LV_EVENT_FOCUSED",
    EventKind.DEFOCUSED: "LV_EVENT_DEFOCUSED",
    EventKind.SCROLL: "LV_EVENT_SCROLL",
}


def event_code(kind: EventKind, *, dsl_path: str = "") -> str:
    if kind not in EVENT_CODES:
        raise ValueError(f"unsupported event kind '{kind.value}' at {dsl_path or kind.value}")
    return EVENT_CODES[kind]


def image_symbol(asset: str) -> str:
    return "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(str(asset)).stem)


def style_prop_payload(prop: StyleProp) -> dict[str, Any]:
    value: Any
    if isinstance(prop.value, Color):
        value = prop.value.as_hex_c()
    else:
        value = prop.value
    return {"name": prop.name, "value": value, "part": prop.part.value, "state": prop.state.value}


def collect_bindings(page: PageIR) -> dict[str, list[tuple[WidgetIR, Any]]]:
    groups: dict[str, list[tuple[WidgetIR, Any]]] = {
        "text": [], "value": [], "checked": [], "visible": [], "options": [],
        "enabled": [], "asset": [], "bg_color": [], "text_color": [],
    }
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.kind == BindingKind.TEXT:
                groups["text"].append((widget, binding))
            elif binding.kind == BindingKind.OPTIONS:
                groups["options"].append((widget, binding))
                groups["text"].append((widget, binding))
            elif binding.kind == BindingKind.VALUE:
                groups["value"].append((widget, binding))
            elif binding.kind == BindingKind.CHECKED:
                groups["checked"].append((widget, binding))
            elif binding.kind == BindingKind.VISIBLE:
                groups["visible"].append((widget, binding))
            elif binding.kind == BindingKind.ENABLED:
                groups["enabled"].append((widget, binding))
            elif binding.kind == BindingKind.ASSET:
                groups["asset"].append((widget, binding))
            elif binding.kind == BindingKind.BG_COLOR:
                groups["bg_color"].append((widget, binding))
            elif binding.kind == BindingKind.TEXT_COLOR:
                groups["text_color"].append((widget, binding))
    return groups


def page_type_name(page: PageIR) -> str:
    return f"ui_page_{page.name}_t"


def page_hooks_name(page: PageIR) -> str:
    return f"ui_page_{page.name}_hooks_t"


def page_prefix(page: PageIR) -> str:
    return f"UI_PAGE_{page.name.upper()}"


def flex_parent_ids(page: PageIR) -> set[str]:
    return {w.object_id for w in page.widgets if w.layout_kind == LayoutKind.FLEX}
