#!/usr/bin/env python3
"""Unified layout resolution shared by instant canvas, editor, and codegen checks."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from domain.project import CONTAINER_TYPES, normalize_project, ordered_widgets, widget_parent_id, widgets_by_id


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int


@dataclass
class WidgetGeometry:
    id: str
    x: int
    y: int
    w: int
    h: int
    mode: Literal["absolute", "flex", "grid", "content"] = "absolute"
    warnings: list[str] = field(default_factory=list)


@dataclass
class LayoutSnapshot:
    page: str
    screen_w: int
    screen_h: int
    widgets: dict[str, WidgetGeometry]

    def as_dict(self) -> dict[str, dict[str, int]]:
        return {wid: {"x": g.x, "y": g.y, "w": g.w, "h": g.h} for wid, g in self.widgets.items()}


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _content_size(widget: dict[str, Any]) -> tuple[int, int]:
    text = str(widget.get("text") or widget.get("id") or "")
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    font = _as_int(style.get("font_size"), 14)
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


def resolve_dimension(value: Any, parent_size: int, *, content_fallback: int = 40) -> tuple[int, str]:
    if isinstance(value, (int, float)):
        return max(0, int(value)), "absolute"
    text = str(value or "").strip().lower()
    if text.endswith("%"):
        try:
            return max(0, int(round(parent_size * float(text[:-1]) / 100.0))), "percent"
        except ValueError:
            return content_fallback, "content"
    if text in {"content"}:
        return content_fallback, "content"
    if text in {"auto", ""}:
        return content_fallback, "content"
    try:
        return max(0, int(float(text))), "absolute"
    except ValueError:
        return content_fallback, "content"


def _flex_place(children: list[dict[str, Any]], box: Rect, layout: dict, sizes: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    positions: dict[str, tuple[int, int]] = {}
    x = box.x
    y = box.y
    row_h = 0
    col_w = 0
    flow = str(layout.get("flow") or "row_wrap").lower()
    row_gap = int(layout.get("row_gap") or 0)
    column_gap = int(layout.get("column_gap") or 0)
    for child in children:
        wid = str(child.get("id"))
        w, h = sizes[wid]
        if flow.startswith("column"):
            if "wrap" in flow and y + h > box.y + box.h and y > box.y:
                y = box.y
                x += col_w + column_gap
                col_w = 0
            positions[wid] = (x, y)
            y += h + row_gap
            col_w = max(col_w, w)
        else:
            if "wrap" in flow and x + w > box.x + box.w and x > box.x:
                x = box.x
                y += row_h + row_gap
                row_h = 0
            positions[wid] = (x, y)
            x += w + column_gap
            row_h = max(row_h, h)
    return positions


def _grid_place(children: list[dict[str, Any]], box: Rect, layout: dict[str, Any], sizes: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    cols = layout.get("columns") or layout.get("col_dsc") or [1, 1]
    rows = layout.get("rows") or layout.get("row_dsc") or [1, 1]
    if not isinstance(cols, list) or not cols:
        cols = [1, 1]
    if not isinstance(rows, list) or not rows:
        rows = [1, 1]
    def track_sizes(tracks, extent, axis, gap):
        # Incomplete older guides used proportional numeric rows/columns.
        if not (layout.get("rows") or layout.get("row_dsc")) and all(str(t).isdigit() for t in tracks):
            weights = [max(1, int(t)) for t in tracks]
            return [round(extent * weight / sum(weights)) for weight in weights]
        fixed = []
        fractions = []
        for index, track in enumerate(tracks):
            text = str(track).lower()
            fraction = max(1, int(float(text[:-2] or 1))) if text.endswith("fr") else 0
            if text in {"auto", "content"}:
                cell = "column" if axis == 0 else "row"
                size = max((sizes[c["id"]][axis] for c in children if c.get("grid", {}).get(cell, 0) == index), default=0)
            else:
                size = 0 if fraction else int(float(text))
            fractions.append(fraction)
            fixed.append(size)
        remaining = max(0, extent - sum(fixed) - gap * (len(tracks) - 1))
        total = sum(fractions) or 1
        return [n + round(remaining * f / total) for n, f in zip(fixed, fractions)]

    column_gap = int(layout.get("column_gap") or 0)
    row_gap = int(layout.get("row_gap") or 0)
    col_sizes = track_sizes(cols, box.w, 0, column_gap)
    row_sizes = track_sizes(rows, box.h, 1, row_gap)
    col_x = [box.x]
    for size in col_sizes[:-1]:
        col_x.append(col_x[-1] + size + column_gap)
    row_y = [box.y]
    for size in row_sizes[:-1]:
        row_y.append(row_y[-1] + size + row_gap)
    positions: dict[str, tuple[int, int]] = {}
    for index, child in enumerate(children):
        wid = str(child.get("id"))
        grid = child.get("grid") if isinstance(child.get("grid"), dict) else {}
        col = int(grid.get("column", index % len(cols)))
        row = int(grid.get("row", index // len(cols)))
        col = max(0, min(col, len(cols) - 1))
        row = max(0, min(row, len(rows) - 1))
        positions[wid] = (col_x[col], row_y[row])
        _ = sizes  # sizes already resolved; grid cells do not shrink children here
    return positions


def _fixed_root_geometry(widgets: list[dict[str, Any]]) -> dict[str, WidgetGeometry] | None:
    """Resolve independent pixel rectangles in source order without building a layout tree."""
    result: dict[str, WidgetGeometry] = {}
    for widget in widgets:
        wid = str(widget.get("id") or "")
        if not wid or wid in result or widget_parent_id(widget) or widget.get("layout"):
            return None
        w, h = widget.get("width"), widget.get("height")
        x, y = widget.get("x", 0), widget.get("y", 0)
        if type(w) is not int or type(h) is not int or type(x) is not int or type(y) is not int:
            return None
        result[wid] = WidgetGeometry(wid, x, y, max(0, w), max(0, h))
    return result


def resolve_page_layout(
    project: dict[str, Any],
    page: dict[str, Any] | str | None = None,
    *,
    copy_data: bool = True,
) -> LayoutSnapshot:
    """Resolve absolute geometry for one page; Flex/Grid parents place children."""
    project = normalize_project(project, copy_data=copy_data)
    pages = project.get("pages") or []
    if isinstance(page, dict):
        current = page
    else:
        wanted = page or project.get("initial_page") or (pages[0].get("name") if pages else "main")
        current = next((item for item in pages if item.get("name") == wanted), pages[0] if pages else {"name": "main", "widgets": []})
    screen = project.get("screen") if isinstance(project.get("screen"), dict) else {}
    screen_w = _as_int(screen.get("width"), 320)
    screen_h = _as_int(screen.get("height"), 240)
    widgets = list(current.get("widgets") or [])
    fixed = _fixed_root_geometry(widgets)
    if fixed is not None:
        return LayoutSnapshot(str(current.get("name") or "main"), screen_w, screen_h, fixed)
    by_id = widgets_by_id(widgets)
    ordered = ordered_widgets(widgets)
    sizes: dict[str, tuple[int, int]] = {}
    modes: dict[str, str] = {}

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
        width, wmode = resolve_dimension(widget.get("width", cw), pw, content_fallback=cw)
        height, hmode = resolve_dimension(widget.get("height", ch), ph, content_fallback=ch)
        sizes[wid] = (width, height)
        modes[wid] = "content" if "content" in {wmode, hmode} else "absolute"
        return sizes[wid]

    for widget in ordered:
        wid = str(widget.get("id") or "")
        if wid:
            size_of(wid)

    baseline: dict[int, tuple[int, int]] = {}

    def absolute_of(widget: dict[str, Any]) -> tuple[int, int]:
        key = id(widget)
        if key in baseline:
            return baseline[key]
        parent = by_id.get(widget_parent_id(widget))
        pw, ph = sizes[parent["id"]] if parent else (screen_w, screen_h)
        def offset(value, extent):
            if isinstance(value, str) and value.endswith("%"):
                return round(extent * float(value[:-1]) / 100)
            return int(value)
        x = offset(widget.get("x", 0), pw)
        y = offset(widget.get("y", 0), ph)
        if parent is not None:
            px, py = absolute_of(parent)
            x += px
            y += py
        pos = (x, y)
        baseline[key] = pos
        return pos

    placed: dict[str, tuple[int, int]] = {}
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    # Absolute descendants use authored offsets, even when a layout moves an ancestor.
    for widget in ordered:
        wid = str(widget.get("id") or "")
        if wid:
            placed[wid] = absolute_of(widget)
        parent_id = widget_parent_id(widget)
        if parent_id:
            children_by_parent.setdefault(parent_id, []).append(widget)

    # Override children of Flex/Grid containers.
    for widget in ordered:
        layout = widget.get("layout") if isinstance(widget.get("layout"), dict) else None
        if not layout or layout.get("type") not in {"flex", "grid"}:
            continue
        parent_id = str(widget.get("id"))
        pw, ph = sizes[parent_id]
        px, py = placed[parent_id]
        children = children_by_parent.get(parent_id, [])
        box = Rect(px, py, pw, ph)
        if layout.get("type") == "flex":
            override = _flex_place(children, box, layout, sizes)
            for wid, pos in override.items():
                placed[wid] = pos
                modes[wid] = "flex"
        else:
            override = _grid_place(children, box, layout, sizes)
            for wid, pos in override.items():
                placed[wid] = pos
                modes[wid] = "grid"

    snapshot_widgets: dict[str, WidgetGeometry] = {}
    for widget in ordered:
        wid = str(widget.get("id") or "")
        if not wid:
            continue
        x, y = placed[wid]
        w, h = sizes[wid]
        warnings: list[str] = []
        if modes.get(wid) == "content":
            warnings.append("content-sized geometry is approximate")
        snapshot_widgets[wid] = WidgetGeometry(
            id=wid, x=x, y=y, w=w, h=h, mode=modes.get(wid, "absolute"), warnings=warnings  # type: ignore[arg-type]
        )
    return LayoutSnapshot(
        page=str(current.get("name") or "main"),
        screen_w=screen_w,
        screen_h=screen_h,
        widgets=snapshot_widgets,
    )


def compare_geometry(expected: LayoutSnapshot, actual: dict[str, dict[str, int]], *, tolerance_px: int = 1) -> list[dict[str, Any]]:
    """Compare LayoutSnapshot against LVGL snapshot_geometry IPC payload."""
    findings: list[dict[str, Any]] = []
    for wid, geom in expected.widgets.items():
        got = actual.get(wid)
        if not got:
            findings.append({"id": wid, "level": "error", "message": "missing in LVGL snapshot"})
            continue
        deltas = {
            "x": abs(int(got.get("x", 0)) - geom.x),
            "y": abs(int(got.get("y", 0)) - geom.y),
            "w": abs(int(got.get("w", 0)) - geom.w),
            "h": abs(int(got.get("h", 0)) - geom.h),
        }
        level = "warning" if geom.mode == "content" else "error"
        if max(deltas.values()) > tolerance_px:
            findings.append({"id": wid, "level": level, "message": f"geometry delta {deltas}", "mode": geom.mode})
    return findings
