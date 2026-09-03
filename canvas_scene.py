#!/usr/bin/env python3
"""DSL → visual scene graph for the instant canvas (testable without WebView)."""
from __future__ import annotations

import copy
from typing import Any

from ui_productivity import CONTAINER_TYPES, keyboard_for_textarea, normalize_project, ordered_widgets, widget_abs_xy, widget_parent_id, widgets_by_id


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _dimension(value: Any, parent_size: int, *, content_fallback: int = 40) -> int:
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value or "").strip().lower()
    if text.endswith("%"):
        try:
            return max(0, int(round(parent_size * float(text[:-1]) / 100.0)))
        except ValueError:
            return content_fallback
    if text in {"content", "auto", ""}:
        return content_fallback
    try:
        return max(0, int(float(text)))
    except ValueError:
        return content_fallback


def _style_dict(widget: dict[str, Any]) -> dict[str, Any]:
    style = dict(widget.get("style") or {})
    for entry in widget.get("styles") or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("state", "default")) not in {"default", ""}:
            continue
        props = entry.get("props") or {}
        if not isinstance(props, dict):
            continue
        part = str(entry.get("part", "main"))
        if part in {"main", ""}:
            style.update(props)
        elif part == "indicator":
            if props.get("bg_color"):
                style["indicator_color"] = props["bg_color"]
            style.update({key: value for key, value in props.items() if "indicator" in key})
        elif part == "knob":
            if props.get("bg_color"):
                style["knob_color"] = props["bg_color"]
            style.update({key: value for key, value in props.items() if "knob" in key})
    return style


def _opacity(style: dict[str, Any]) -> float:
    opa = style.get("opa", 255)
    try:
        return max(0.0, min(1.0, float(opa) / 255.0))
    except (TypeError, ValueError):
        return 1.0


def _content_size(widget: dict[str, Any]) -> tuple[int, int]:
    text = str(widget.get("text") or widget.get("id") or "")
    font = _as_int((_style_dict(widget).get("font_size")), 14)
    w = max(24, min(240, 8 + int(len(text) * font * 0.6)))
    h = max(20, font + 12)
    wtype = str(widget.get("type") or "")
    if wtype in {"slider", "bar"}:
        return 120, 20
    if wtype in {"switch", "led", "checkbox"}:
        return 48, 28
    if wtype == "arc":
        return 80, 80
    if wtype == "image":
        return 64, 64
    if wtype in CONTAINER_TYPES:
        return 120, 80
    return w, h


def _page_background(page: dict[str, Any], project: dict[str, Any]) -> str:
    for source in (page, project):
        style = source.get("style") if isinstance(source, dict) else None
        if isinstance(style, dict) and style.get("bg_color"):
            return str(style["bg_color"])
    screen = project.get("screen") if isinstance(project.get("screen"), dict) else {}
    if screen.get("bg_color"):
        return str(screen["bg_color"])
    return "#f3f5f7"


def resolve_geometry(page: dict[str, Any], screen_w: int, screen_h: int) -> dict[str, dict[str, int]]:
    """Resolve absolute x/y/w/h for each widget on a page."""
    widgets = list(page.get("widgets") or [])
    by_id = widgets_by_id(widgets)
    sizes: dict[str, tuple[int, int]] = {}

    def size_of(wid: str) -> tuple[int, int]:
        if wid in sizes:
            return sizes[wid]
        widget = by_id[wid]
        parent_id = widget_parent_id(widget)
        if parent_id and parent_id in by_id:
            pw, ph = size_of(parent_id)
        else:
            pw, ph = screen_w, screen_h
        cw, ch = _content_size(widget)
        width = _dimension(widget.get("width", cw), pw, content_fallback=cw)
        height = _dimension(widget.get("height", ch), ph, content_fallback=ch)
        sizes[wid] = (width, height)
        return sizes[wid]

    geometry: dict[str, dict[str, int]] = {}
    for widget in ordered_widgets(widgets):
        wid = str(widget.get("id") or "")
        if not wid:
            continue
        x, y = widget_abs_xy(widget, widgets)
        w, h = size_of(wid)
        geometry[wid] = {"x": int(x), "y": int(y), "w": int(w), "h": int(h)}
    return geometry


def build_widget_node(
    widget: dict[str, Any],
    geometry: dict[str, int],
    *,
    selected: bool = False,
    asset_url: str | None = None,
) -> dict[str, Any]:
    style = _style_dict(widget)
    wtype = str(widget.get("type") or "label")
    node: dict[str, Any] = {
        "id": str(widget.get("id") or ""),
        "type": wtype,
        "x": geometry["x"],
        "y": geometry["y"],
        "w": geometry["w"],
        "h": geometry["h"],
        "text": str(widget.get("text") or ""),
        "selected": bool(selected),
        "style": {
            "bg_color": style.get("bg_color"),
            "text_color": style.get("text_color", "#20252B"),
            "border_color": style.get("border_color"),
            "border_width": _as_int(style.get("border_width"), 0),
            "radius": _as_int(style.get("radius"), 0),
            "opa": _opacity(style),
            "font_size": _as_int(style.get("font_size"), 14),
            "font_family": style.get("font_family") or "cjk",
            "pad_all": _as_int(style.get("pad_all"), 0),
            "indicator_color": style.get("indicator_color"),
            "knob_color": style.get("knob_color"),
        },
        "value": widget.get("value"),
        "min_value": widget.get("min_value", 0),
        "max_value": widget.get("max_value", 100),
        "checked": bool(widget.get("checked", False)),
        "scrollable": str(widget.get("scrollable") or "off"),
        "asset": widget.get("asset"),
        "asset_url": asset_url,
        "image_align": str(widget.get("image_align") or "contain"),
        "layout": copy.deepcopy(widget.get("layout")) if isinstance(widget.get("layout"), dict) else None,
        "parent": widget_parent_id(widget),
        "target": widget.get("target"),
        "hidden": False,
    }
    return node


def build_scene(
    spec: dict[str, Any],
    *,
    page_name: str | None = None,
    selected_ids: list[str] | None = None,
    layout_assist: bool = False,
    grid_enabled: bool = False,
    grid_size: int = 8,
    asset_url_for: Any | None = None,
    run_mode: bool = False,
    focus_id: str | None = None,
) -> dict[str, Any]:
    project = normalize_project(copy.deepcopy(spec))
    pages = project.get("pages") or []
    if not pages:
        pages = [{"name": "main", "widgets": []}]
    current = None
    wanted = page_name or project.get("initial_page") or pages[0].get("name")
    for page in pages:
        if page.get("name") == wanted:
            current = page
            break
    if current is None:
        current = pages[0]
    screen = project.get("screen") if isinstance(project.get("screen"), dict) else {}
    screen_w = _as_int(screen.get("width"), 320)
    screen_h = _as_int(screen.get("height"), 240)
    selected = set(selected_ids or [])
    geometry = resolve_geometry(current, screen_w, screen_h)
    nodes = []
    for widget in ordered_widgets(list(current.get("widgets") or [])):
        wid = str(widget.get("id") or "")
        if not wid or wid not in geometry:
            continue
        asset_url = None
        if asset_url_for is not None and widget.get("asset"):
            asset_url = asset_url_for(str(widget.get("asset")))
        nodes.append(
            build_widget_node(
                widget,
                geometry[wid],
                selected=wid in selected,
                asset_url=asset_url,
            )
        )
        if run_mode and nodes[-1]["type"] == "keyboard":
            bound = keyboard_for_textarea(list(current.get("widgets") or []), focus_id)
            nodes[-1]["hidden"] = bound is None or str(bound.get("id")) != wid
    return {
        "screen": {"width": screen_w, "height": screen_h, "bg_color": _page_background(current, project)},
        "page": str(current.get("name") or "main"),
        "nodes": nodes,
        "selected_ids": list(selected),
        "layout_assist": bool(layout_assist),
        "grid": {"enabled": bool(grid_enabled), "size": max(1, int(grid_size))},
    }
