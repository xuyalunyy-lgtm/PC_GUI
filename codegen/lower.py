#!/usr/bin/env python3
"""Lower validated DSL into ProjectIR."""
from __future__ import annotations
from domain.presentation import overlay_specs, palettes, theme_slots
from domain.component_props import visual_props

from domain.widget_content import widget_content

import re
from typing import Any

from codegen.ir import (
    AssetIR,
    AutoSize,
    BindingIR,
    ComponentIR,
    ContentSize,
    EventIR,
    GridCellIR,
    LayoutIR,
    PageIR,
    PercentSize,
    PixelSize,
    ProjectIR,
    SizeExpr,
    StyleIR,
    StyleRuleIR,
    WidgetIR,
)
from codegen.names import CNameRegistry
from domain.project import normalize_project, ordered_widgets, selected_external_control_properties, widget_parent_id


def parse_size(value: Any) -> SizeExpr:
    if isinstance(value, bool):
        raise ValueError("size must not be a boolean")
    if isinstance(value, (int, float)):
        return PixelSize(int(value))
    text = str(value or "").strip().lower()
    if text in {"content"}:
        return ContentSize()
    if text in {"auto", ""}:
        return AutoSize()
    if text.endswith("%"):
        return PercentSize(float(text[:-1]))
    return PixelSize(int(float(text)))


def _style_ir(widget: dict[str, Any], dsl_path: str) -> StyleIR | None:
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    rules: list[StyleRuleIR] = []
    for index, entry in enumerate(widget.get("styles") or []):
        if not isinstance(entry, dict):
            continue
        props = entry.get("props") if isinstance(entry.get("props"), dict) else {}
        rules.append(StyleRuleIR(
            part=str(entry.get("part", "main")),
            state=str(entry.get("state", "default")),
            props=dict(props),
            dsl_path=f"{dsl_path}/styles/{index}",
        ))
    if not style and not rules:
        return None
    return StyleIR(props=dict(style), rules=tuple(rules), dsl_path=f"{dsl_path}/style")


def _layout_ir(widget: dict[str, Any], dsl_path: str) -> LayoutIR | None:
    layout = widget.get("layout")
    if not isinstance(layout, dict) or layout.get("type") not in {"flex", "grid"}:
        return None
    return LayoutIR(type=str(layout["type"]), props=dict(layout), dsl_path=f"{dsl_path}/layout")


def _grid_ir(widget: dict[str, Any], dsl_path: str) -> GridCellIR | None:
    grid = widget.get("grid")
    if not isinstance(grid, dict):
        return None
    return GridCellIR(
        column=int(grid.get("column", 0)),
        row=int(grid.get("row", 0)),
        column_span=int(grid.get("column_span", 1)),
        row_span=int(grid.get("row_span", 1)),
        x_align=str(grid.get("x_align", "start")),
        y_align=str(grid.get("y_align", "start")),
        dsl_path=f"{dsl_path}/grid",
    )


def _events(widget: dict[str, Any], dsl_path: str) -> tuple[EventIR, ...]:
    events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
    items: list[EventIR] = []
    for name, event in events.items():
        if not isinstance(event, dict):
            continue
        items.append(EventIR(
            name=str(name),
            action=str(event.get("action", "")),
            payload={key: value for key, value in event.items() if key != "action"},
            dsl_path=f"{dsl_path}/events/{name}",
        ))
    return tuple(items)


def _bindings(widget: dict[str, Any], dsl_path: str) -> tuple[BindingIR, ...]:
    binding = widget.get("binding") if isinstance(widget.get("binding"), dict) else {}
    items = [
        BindingIR(prop=str(prop), key=str(key), dsl_path=f"{dsl_path}/binding/{prop}")
        for prop, key in binding.items()
    ]
    properties = selected_external_control_properties(widget)
    if properties:
        existing = {item.prop for item in items}
        items.extend(
            BindingIR(prop=prop, key=str(widget.get("id") or ""), dsl_path=f"{dsl_path}/external_control/{prop}")
            for prop in properties if prop not in existing
        )
    return tuple(items)


def _container_needs_visual_frame(widget: dict[str, Any], has_children: bool) -> bool:
    if str(widget.get("type")) != "container":
        return False
    if not has_children:
        return False
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    if (style.get("border_width") == 0 and style.get("pad_all") == 0
            and not widget.get("styles") and not widget.get("layout")):
        return False
    return True


def _lower_widgets(widgets: list[dict[str, Any]], path_prefix: str, registry: CNameRegistry) -> tuple[WidgetIR, ...]:
    ordered = ordered_widgets(list(widgets))
    parent_ids = {widget_parent_id(w) for w in ordered if widget_parent_id(w)}
    sibling_counters: dict[str | None, int] = {}
    result: list[WidgetIR] = []
    for widget in ordered:
        wid = str(widget.get("id"))
        dsl_path = f"{path_prefix}/widgets/{wid}"
        parent = widget_parent_id(widget)
        sibling_index = sibling_counters.get(parent, 0)
        sibling_counters[parent] = sibling_index + 1
        c_ident = registry.must_register(wid, owner_id=wid, dsl_path=dsl_path)
        wtype = str(widget.get("type"))
        needs_visual = _container_needs_visual_frame(widget, wid in parent_ids)
        needs_button = wtype == "button" and "text" in widget
        needs_arc = wtype == "arc"
        visual = registry.register(f"{wid}__visual", owner_id=f"{wid}__visual", dsl_path=f"{dsl_path}/visual") if needs_visual else None
        button_label = registry.register(f"{wid}_label", owner_id=f"{wid}_label", dsl_path=f"{dsl_path}/button_label") if needs_button else None
        arc_label = registry.register(f"{wid}_label", owner_id=f"{wid}_arc_label", dsl_path=f"{dsl_path}/arc_label") if needs_arc else None
        result.append(WidgetIR(
            dsl_path=dsl_path,
            user_id=wid,
            c_ident=c_ident,
            type=wtype,
            parent_id=parent,
            sibling_index=sibling_index,
            x=parse_size(widget.get("x", 0)),
            y=parse_size(widget.get("y", 0)),
            width=parse_size(widget.get("width", 0)),
            height=parse_size(widget.get("height", 0)),
            style=_style_ir(widget, dsl_path),
            layout=_layout_ir(widget, dsl_path),
            grid=_grid_ir(widget, dsl_path),
            events=_events(widget, dsl_path),
            bindings=_bindings(widget, dsl_path),
            props={key: value for key, value in widget.items() if key not in {
                "id", "type", "parent", "x", "y", "width", "height", "style", "styles",
                "layout", "grid", "events", "binding", "external_control",
            }},
            needs_visual_frame=needs_visual,
            needs_button_label=needs_button,
            needs_arc_label=needs_arc,
            visual_ident=visual,
            button_label_ident=button_label,
            arc_label_ident=arc_label,
            content=widget_content(widget),
        ))
    return tuple(result)


def lower_project(spec: dict[str, Any], *, generator_api_version: int = 2) -> ProjectIR:
    project = normalize_project(spec)
    registry = CNameRegistry()
    pages: list[PageIR] = []
    for page_index, page in enumerate(project.get("pages") or []):
        name = str(page.get("name"))
        dsl_path = f"/pages/{page_index}"
        page_ident = registry.must_register(f"page_{name}", owner_id=f"page:{name}", dsl_path=dsl_path)
        widgets = _lower_widgets(list(page.get("widgets") or []), dsl_path, CNameRegistry())
        callbacks = sorted({
            str(event.payload.get("name"))
            for widget in widgets
            for event in widget.events
            if event.action == "callback" and event.payload.get("name")
        })
        page_style = page.get("style") if isinstance(page.get("style"), dict) else {}
        project_style = project.get("style") if isinstance(project.get("style"), dict) else {}
        screen_dict = project.get("screen") if isinstance(project.get("screen"), dict) else {}
        raw_bg = page_style.get("bg_color") or project_style.get("bg_color") or screen_dict.get("bg_color")
        pages.append(PageIR(
            dsl_path=dsl_path,
            name=name,
            c_ident=page_ident,
            widgets=widgets,
            callback_names=tuple(callbacks),
            bg_color=str(raw_bg) if raw_bg else None,
            timelines=tuple(page.get("timelines", ())),
        ))
    components: list[ComponentIR] = []
    for comp_index, component in enumerate(project.get("components") or []):
        name = str(component.get("name"))
        dsl_path = f"/components/{comp_index}"
        c_ident = registry.must_register(f"comp_{name}", owner_id=f"comp:{name}", dsl_path=dsl_path)
        props = component.get("props") if isinstance(component.get("props"), dict) else {}
        components.append(ComponentIR(
            dsl_path=dsl_path,
            name=name,
            c_ident=c_ident,
            width=int(component.get("width") or 0),
            height=int(component.get("height") or 0),
            props={str(key): str(value) for key, value in props.items()},
            widgets=_lower_widgets(list(component.get("widgets") or []), dsl_path, CNameRegistry()),
            plain_root=bool(component.get("plain_root")),
            visual_props=visual_props(component),
        ))
    screen = project.get("screen") if isinstance(project.get("screen"), dict) else {}
    raw_cap = project.get("control_text_capacity")
    if raw_cap is None and isinstance(project.get("data_contract"), dict):
        raw_cap = (project["data_contract"].get("runtime") or {}).get("string_capacity")
    try:
        text_cap = max(16, min(4096, int(raw_cap))) if raw_cap is not None else 256
    except (TypeError, ValueError):
        text_cap = 256
    return ProjectIR(
        control_text_capacity=text_cap,
        palettes=palettes(project), theme_slots=tuple(theme_slots(project)) if project.get("design_tokens") else (),
        overlays=overlay_specs(project) if project.get("overlays") else (),
        project=str(project.get("project") or project.get("initial_page") or "ui_project"),
        framework=str(project.get("framework") or "lvgl"),
        lvgl_version=str(project.get("lvgl_version") or "9"),
        screen_width=int(screen.get("width") or 320),
        screen_height=int(screen.get("height") or 240),
        initial_page=str(project.get("initial_page") or pages[0].name),
        pages=tuple(pages),
        components=tuple(components),
        model=dict(project.get("model") or {}),
        translations={str(k): dict(v) for k, v in (project.get("translations") or {}).items()},
        generator_api_version=generator_api_version,
    )
