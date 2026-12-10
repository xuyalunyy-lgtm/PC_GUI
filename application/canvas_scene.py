#!/usr/bin/env python3
"""DSL → visual scene graph for the instant canvas (testable without WebView)."""
from __future__ import annotations

import copy
from typing import Any

from domain.project import CONTAINER_TYPES, keyboard_for_textarea, normalize_project, ordered_widgets, widget_abs_xy, widget_parent_id, widgets_by_id
from domain.presentation import palettes
from domain.widget_content import led_is_on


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


def page_background(page: dict[str, Any], project: dict[str, Any]) -> str:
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
    from domain.layout_engine import resolve_page_layout

    project = {
        "framework": "lvgl",
        "screen": {"width": screen_w, "height": screen_h},
        "pages": [page if isinstance(page, dict) else {"name": "main", "widgets": []}],
        "initial_page": (page.get("name") if isinstance(page, dict) else "main") or "main",
    }
    return resolve_page_layout(project, page, copy_data=False).as_dict()


def build_widget_node(
    widget: dict[str, Any],
    geometry: dict[str, int],
    *,
    selected: bool = False,
    asset_url: str | None = None,
    palette: dict | None = None,
) -> dict[str, Any]:
    style = _style_dict(widget)
    if palette:
        style = {k: palette.get(v[1:], v) if isinstance(v, str) and v.startswith("$") else v for k, v in style.items()}
    wtype = str(widget.get("type") or "label")
    node: dict[str, Any] = {
        "id": str(widget.get("id") or ""),
        "type": wtype,
        "x": geometry["x"],
        "y": geometry["y"],
        "w": geometry["w"],
        "h": geometry["h"],
        "text": str(widget.get("text") or ""),
        **({"samples": widget.get("samples", [])} if wtype == "chart" else {}),
        **{k: widget[k] for k in ("points", "spans", "digits", "separator") if k in widget},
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
            "font_id": style.get("font_id") or "",
            "pad_all": _as_int(style.get("pad_all"), 0),
            "indicator_color": style.get("indicator_color"),
            "knob_color": style.get("knob_color"),
            **{k: style[k] for k in ("bg_grad_color", "bg_grad_dir", "line_color", "line_width") if k in style},
        },
        "value": widget.get("value"),
        "min_value": widget.get("min_value", 0),
        "max_value": widget.get("max_value", 100),
        "checked": led_is_on(widget.get("checked"), widget.get("value")) if wtype == "led" else bool(widget.get("checked")),
        "scrollable": str(widget.get("scrollable") or "off"),
        "asset": widget.get("asset"),
        "asset_url": asset_url,
        **({"native_mp4": widget["native_mp4"]} if "native_mp4" in widget else {}),
        "image_align": str(widget.get("image_align") or "contain"),
        **({"image_scale": widget["image_scale"]} if "image_scale" in widget else {}),
        "layout": copy.deepcopy(widget.get("layout")) if isinstance(widget.get("layout"), dict) else None,
        "parent": widget_parent_id(widget),
        "target": widget.get("target"),
        "hidden": widget.get("visible") is False,
        "locked": bool(widget.get("locked", False)),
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
    edit_scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # ProjectDocument publishes immutable roots; scene construction only reads
    # them, so avoid a 2,000-widget deepcopy on every hot patch.
    project = normalize_project(spec, copy_data=False)
    palette = next(iter(palettes(project).values()), {}) if project.get("design_tokens") else {}
    scope = edit_scope if isinstance(edit_scope, dict) else None
    if scope and scope.get("kind") == "component":
        component_name = str(scope.get("name") or "")
        component = next(
            (
                item for item in (project.get("components") or [])
                if isinstance(item, dict) and str(item.get("name") or "") == component_name
            ),
            None,
        )
        if component is None:
            component = {"name": component_name, "widgets": [], "width": 160, "height": 80}
        screen_w = _as_int(component.get("width"), 160)
        screen_h = _as_int(component.get("height"), 80)
        current = {"name": f"component:{component_name}", "widgets": list(component.get("widgets") or [])}
        page_label = str(scope.get("label") or f"组件 {component_name}")
    else:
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
        page_label = str(current.get("name") or "main")
    selected = set(selected_ids or [])
    geometry = resolve_geometry(current, screen_w, screen_h)
    nodes = []
    components_by_name = {
        str(item.get("name") or ""): item
        for item in project.get("components") or []
        if isinstance(item, dict) and item.get("name")
    }
    runtime_component_overrides = project.get("_runtime_component_overrides")
    if not isinstance(runtime_component_overrides, dict):
        runtime_component_overrides = {}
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
                palette=palette,
            )
        )
        # Runtime pages render component internals with an instance-qualified
        # target ID. Design mode keeps the compact component node so editing
        # and selection semantics remain unchanged.
        if run_mode and str(widget.get("type") or "") == "component":
            component = components_by_name.get(str(widget.get("component") or ""))
            if component:
                child_page = {
                    "name": f"component:{component.get('name')}",
                    "widgets": list(component.get("widgets") or []),
                }
                child_geometry = resolve_geometry(
                    child_page,
                    geometry[wid]["w"], geometry[wid]["h"],
                )
                prop_values = {**(component.get("props") or {}), **(widget.get("props") or {})}
                instance_id = wid
                for child in ordered_widgets(list(child_page["widgets"])):
                    child_id = str(child.get("id") or "")
                    if not child_id or child_id not in child_geometry:
                        continue
                    effective = copy.deepcopy(child)
                    # Instance props and device values are local LVGL styles:
                    # they override the definition's default selector rules.
                    for key, binding in component.get("prop_bindings", {}).items():
                        if binding["widget"] == child_id:
                            if binding["type"] == "asset":
                                effective["asset"] = prop_values[key]
                            else:
                                effective.setdefault("styles", []).append({"props": {binding["property"]: prop_values[key]}})
                    text = effective.get("text")
                    if effective.get("type") == "label" and isinstance(text, str) and text.startswith("{{") and text.endswith("}}"):
                        effective["text"] = prop_values.get(text[2:-2], text)
                    target_prefix = f"{page_label}/{instance_id}/{child_id}/"
                    for prop in ("text", "options", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color"):
                        target = target_prefix + prop
                        if target in runtime_component_overrides:
                            if prop in {"bg_color", "text_color"}:
                                effective.setdefault("styles", []).append({"props": {prop: runtime_component_overrides[target]}})
                            else:
                                effective[prop] = runtime_component_overrides[target]
                    raw_child_geometry = child_geometry[child_id]
                    child_geom = {
                        "x": geometry[wid]["x"] + raw_child_geometry["x"],
                        "y": geometry[wid]["y"] + raw_child_geometry["y"],
                        "w": raw_child_geometry["w"],
                        "h": raw_child_geometry["h"],
                    }
                    child_node = build_widget_node(
                        effective,
                        child_geom,
                        palette=palette,
                        selected=(f"{instance_id}/{child_id}" in selected),
                        asset_url=asset_url_for(str(effective.get("asset"))) if asset_url_for is not None and effective.get("asset") else None,
                    )
                    child_node["id"] = f"{instance_id}/{child_id}"
                    child_node["component_instance"] = instance_id
                    child_node["component_widget_id"] = child_id
                    parent_id = widget_parent_id(child)
                    child_node["parent"] = f"{instance_id}/{parent_id}" if parent_id else instance_id
                    nodes.append(child_node)
        if run_mode and nodes[-1]["type"] == "keyboard":
            bound = keyboard_for_textarea(list(current.get("widgets") or []), focus_id)
            nodes[-1]["hidden"] = bound is None or str(bound.get("id")) != wid
    widget_map = widgets_by_id(list(current.get("widgets") or []))
    for node in nodes:
        parent = widget_map.get(str(node.get("parent") or "")) or {}
        parent_layout = parent.get("layout") if isinstance(parent.get("layout"), dict) else {}
        node["parent_layout"] = str(parent_layout.get("type") or "absolute")
        raw_widget = widget_map.get(str(node.get("id") or "")) or {}
        node["grid_cell"] = copy.deepcopy(raw_widget.get("grid")) if isinstance(raw_widget.get("grid"), dict) else None
    layout_guides: list[dict[str, Any]] = []
    for node in nodes:
        layout = node.get("layout") if isinstance(node.get("layout"), dict) else None
        if not layout:
            continue
        layout_type = str(layout.get("type") or "")
        if layout_type not in {"flex", "grid"}:
            continue
        guide = {
            "id": node["id"],
            "type": layout_type,
            "x": node["x"],
            "y": node["y"],
            "w": node["w"],
            "h": node["h"],
            "flow": str(layout.get("flow") or "row"),
            "row_gap": int(layout.get("row_gap") or 0),
            "column_gap": int(layout.get("column_gap") or 0),
            "main_place": str(layout.get("main_place") or "start"),
            "cross_place": str(layout.get("cross_place") or "start"),
            "columns": list(layout.get("columns") or []),
            "rows": list(layout.get("rows") or []),
        }
        layout_guides.append(guide)
    bg = "#e8f5e9" if scope and scope.get("kind") == "component" else page_background(current, project)
    if bg.startswith("$"):
        bg = palette.get(bg[1:], bg)
    return {
        "screen": {"width": screen_w, "height": screen_h, "bg_color": bg},
        "page": page_label,
        "nodes": nodes,
        "selected_ids": list(selected),
        "layout_assist": bool(layout_assist),
        "layout_guides": layout_guides,
        "grid": {"enabled": bool(grid_enabled), "size": max(1, int(grid_size))},
        "edit_scope": copy.deepcopy(scope) if scope else None,
    }
