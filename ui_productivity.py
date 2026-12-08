#!/usr/bin/env python3
"""Zero-dependency native Qt/LVGL UI generator and tuner."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from domain.generation import resolve_generation_target
from infrastructure.project_assets import ProjectAssets, iter_asset_refs, normalize_asset_name

# Compatibility exports: shared rules live below the CLI/generator entry point.
from domain.project import (
    CONTAINER_TYPES,
    DEFAULT_FONT_SIZE,
    EVENT_CODES,
    FLEX_ALIGNS,
    FLEX_FLOWS,
    GRID_ALIGNS,
    MAX_FONT_SIZE,
    MIN_FONT_SIZE,
    STYLE_PARTS,
    STYLE_PROPERTIES,
    STYLE_STATES,
    WIDGET_TYPES,
    _collect_widget_font_sizes,
    _normalize_font_size,
    _validate_event,
    _validate_widget_parents,
    descendant_ids,
    ensure_page_keyboard_links,
    external_control_properties,
    is_project_spec,
    keyboard_for_textarea,
    link_keyboard_and_textarea,
    normalize_project,
    ordered_widgets,
    project_default_font_size,
    project_font_sizes,
    project_font_symbol,
    requires_data_port,
    requires_data_port_v4,
    selected_external_control_properties,
    textarea_for_keyboard,
    validate_project,
    validate_spec,
    widget_abs_xy,
    widget_parent_id,
    widgets_by_id,
)
from domain.identifiers import (
    C_RESERVED_IDENTIFIERS,
    c_ident,
    image_safe_identifiers,
    image_symbol,
)
from codegen.c_support import (
    BEGIN,
    END,
    c_utf8_string,
)
from infrastructure.assets import (
    materialize_dependencies,
)

SLOT_BEGIN = "/* === USER SLOTS BEGIN === */"
SLOT_END = "/* === USER SLOTS END === */"
LIFECYCLE_BEGIN = "/* === USER PAGE LIFECYCLE BEGIN === */"
LIFECYCLE_END = "/* === USER PAGE LIFECYCLE END === */"
CUSTOM_BEGIN = "/* === USER CUSTOM CODE VIA AGENT BEGIN === */"
CUSTOM_END = "/* === USER CUSTOM CODE VIA AGENT END === */"


def parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def set_property(spec: dict[str, Any], expression: str) -> None:
    try:
        path, raw = expression.split("=", 1)
        parts = path.split(".")
        if is_project_spec(spec):
            if len(parts) != 3:
                raise ValueError("project --set expects PAGE.WIDGET.PROPERTY=VALUE")
            page_name, widget_id, prop = parts
            widgets = next((page.get("widgets", []) for page in spec["pages"] if page.get("name") == page_name), None)
            if widgets is None:
                raise ValueError(f"unknown page: {page_name}")
        else:
            widget_id, prop = path.split(".", 1)
            widgets = spec["widgets"]
    except ValueError as exc:
        raise ValueError("--set expects WIDGET.PROPERTY=VALUE") from exc
    for widget in widgets:
        if widget.get("id") == widget_id:
            widget[prop] = parse_value(raw)
            return
    raise ValueError(f"unknown widget: {widget_id}")


def wname(widget: dict[str, Any]) -> str:
    return c_ident(str(widget.get("id", "widget")))


def component_class(name: str) -> str:
    return "".join(part.title() for part in name.split("_")) + "Component"


def component_props_type(name: str) -> str:
    return f"comp_{name}_props_t"


def page_class(name: str) -> str:
    return "".join(part.title() for part in f"page_{name}".split("_"))


def qtype(widget: dict[str, Any]) -> str:
    if widget.get("component"):
        return component_class(str(widget["component"]))
    return {"label": "QLabel", "button": "QPushButton", "slider": "QSlider", "image": "QLabel", "container": "QWidget", "custom_container": "QWidget", "component": "QWidget"}.get(widget.get("type"), "QWidget")


def qt_code(spec: dict[str, Any], with_router: bool = False) -> tuple[str, str]:
    page = spec["page"]
    cls = "".join(part.title() for part in page.split("_"))
    component_includes = "\n".join(f'#include "comp_{w["component"]}.h"' for w in spec["widgets"] if w.get("component"))
    member_lines = []
    for widget in spec["widgets"]:
        member_lines.append(f"    {qtype(widget)} *{wname(widget)}_;")
        if widget.get("type") == "image" and Path(str(widget.get("asset", ""))).suffix.lower() == ".gif":
            member_lines.append(f"    QMovie *{wname(widget)}_movie_; ")
    members = "\n".join(member_lines)
    lines = []
    for w in ordered_widgets(spec["widgets"]):
        lines.extend(_qt_widget_body(w, root="this"))
        wid = wname(w)
        clicked = w.get("events", {}).get("clicked") if isinstance(w.get("events", {}), dict) else None
        if with_router and clicked:
            if clicked.get("action") == "navigate":
                lines.append(f'    connect({wid}_, &QPushButton::clicked, this, [this]() {{ emit navigateRequested(QStringLiteral("{clicked["page"]}")); }});')
            elif clicked.get("action") == "back":
                lines.append(f"    connect({wid}_, &QPushButton::clicked, this, [this]() {{ emit backRequested(); }});")
    generated = "\n".join(lines)
    qt_version = str(spec.get("qt_version", "6"))
    header = f'''#pragma once
// Target Qt version: {qt_version}
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include <QWidget>
#include <QLabel>
#include <QPushButton>
#include <QSlider>
#include <QPixmap>
#include <QMovie>
{component_includes}

class UI_EXPORT {cls} final : public QWidget {{
    Q_OBJECT
public:
    explicit {cls}(QWidget *parent = nullptr);
signals:
    void actionTriggered();
    void navigateRequested(const QString &page);
    void backRequested();
private:
{members}
}};
'''
    source = f'''#include "{page}.h"

{cls}::{cls}(QWidget *parent) : QWidget(parent) {{
{BEGIN}
{generated}
{END}
}}
'''
    return header, source


def _qt_widget_body(widget: dict[str, Any], *, root: str, local: bool = False) -> list[str]:
    wid = wname(widget)
    parent_id = widget_parent_id(widget)
    parent = f"{c_ident(parent_id)}_" if parent_id else root
    widget_type = qtype(widget)
    if widget.get("component"):
        size = ", ".join(str(int(widget.get(key, 0))) for key in ("width", "height"))
        constructor = f"{widget_type}({parent}, {size})"
    else:
        orientation = "Qt::Horizontal, " if widget.get("type") == "slider" else ""
        constructor = f"{widget_type}({orientation}{parent})"
    lines = [f"    {'auto *' if local else ''}{wid}_ = new {constructor};", f'    {wid}_->setObjectName("{wid}");']
    if "text" in widget:
        lines.append(f"    {wid}_->setProperty(\"text\", QStringLiteral({json.dumps(str(widget['text']))}));")
    if widget.get("type") == "image":
        asset = normalize_asset_name(widget["asset"])
        if asset.lower().endswith(".gif"):
            declaration = "auto *" if local else ""
            lines += [f'    {declaration}{wid}_movie_ = new QMovie(QStringLiteral(":/images/{asset}"), QByteArray(), {wid}_);',
                      f"    {wid}_->setMovie({wid}_movie_);", f"    {wid}_movie_->start();"]
        else:
            lines.append(f'    {wid}_->setPixmap(QPixmap(":/images/{asset}"));')
    geom = ", ".join(str(int(widget.get(key, 0))) for key in ("x", "y", "width", "height"))
    lines.append(f"    {wid}_->setGeometry({geom});")
    if widget.get("type") == "custom_container":
        lines += [f"    {CUSTOM_BEGIN}", f"    {CUSTOM_END}"]
    return lines


def _main_style_items(style: dict[str, Any]) -> tuple[tuple[str, Any], ...]:
    """Return hashable MAIN-part style items used for shared lv_style_t pooling."""
    keys = ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all")
    return tuple((key, style[key]) for key in keys if key in style)


def _lvgl_dimension(value: Any) -> str:
    """Translate portable DSL dimensions into LVGL expressions."""
    if isinstance(value, str):
        if value in {"content", "auto"}:
            return "LV_SIZE_CONTENT"
        if value.endswith("%"):
            return f"LV_PCT({int(float(value[:-1]))})"
    return str(int(value or 0))


def _lvgl_state(state: str) -> str:
    return {"default": "LV_STATE_DEFAULT", "pressed": "LV_STATE_PRESSED", "focused": "LV_STATE_FOCUSED", "checked": "LV_STATE_CHECKED", "disabled": "LV_STATE_DISABLED", "edited": "LV_STATE_EDITED"}[state]


def _lvgl_part(part: str) -> str:
    return {"main": "LV_PART_MAIN", "indicator": "LV_PART_INDICATOR", "knob": "LV_PART_KNOB", "items": "LV_PART_ITEMS", "selected": "LV_PART_SELECTED", "cursor": "LV_PART_CURSOR", "scrollbar": "LV_PART_SCROLLBAR"}[part]


def _lvgl_widget_names(widgets: list[dict[str, Any]]) -> dict[str, str]:
    images = {image_symbol(w["asset"]) for w in widgets if w.get("type") == "image"}
    if not images:
        return {}
    names = set()
    for widget in widgets:
        name = wname(widget)
        names.add(name)
        if widget.get("type") == "container":
            names.add(f"{name}__visual")
        if widget.get("component") and isinstance(widget.get("props"), dict) and widget["props"]:
            names.add(f"{name}_props")
        layout = widget.get("layout", {})
        if layout and layout.get("type") != "flex":
            names.update((f"{name}_grid_columns", f"{name}_grid_rows"))
        events = widget.get("events")
        if isinstance(events, dict):
            names.update(f"{name}_{event}_event_cb" for event in events)
    return image_safe_identifiers(names, images)


def lvgl_code(spec: dict[str, Any], with_router: bool = False, font_header: str | None = None, live_preview: bool = False) -> tuple[str, str]:
    return _lvgl_code(spec, _lvgl_widget_names(spec["widgets"]), with_router, font_header, live_preview)


def _lvgl_code(
    spec: dict[str, Any], object_names: dict[str, str], with_router: bool = False,
    font_header: str | None = None, live_preview: bool = False, *, widget_root: str = "page",
    component_props: dict[str, str] | None = None,
) -> tuple[str, str]:
    page = spec["page"]
    component_includes = "\n".join(f'#include "comp_{w["component"]}.h"' for w in spec["widgets"] if w.get("component"))

    def source_name(name: str) -> str:
        return object_names.get(name, name)

    def object_name(widget: dict[str, Any]) -> str:
        return source_name(wname(widget))

    def widget_text(value: Any) -> str:
        text = str(value)
        if component_props and text.startswith("{{") and text.endswith("}}"):
            key = text[2:-2]
            if key in component_props:
                return f"(props && props->{key} ? props->{key} : {c_utf8_string(component_props[key])})"
        return c_utf8_string(text)

    widget_statics = "\n".join(f"static lv_obj_t *{object_name(w)};" for w in spec["widgets"])
    view_type = f"{page}_view_t"
    def view_member(widget: dict[str, Any]) -> str:
        return wname(widget)
    view_fields = "\n".join(f"    lv_obj_t *{view_member(w)};" for w in spec["widgets"])
    view_assignments = "\n".join(f"    if (view) view->{view_member(w)} = {object_name(w)};" for w in spec["widgets"])
    focus_widgets = sorted((w for w in spec["widgets"] if w.get("focusable", w.get("type") in {"button", "switch", "checkbox", "slider", "dropdown", "roller", "textarea", "keyboard", "list", "table", "tabview", "tileview"})), key=lambda w: int(w.get("focus_order", 100000)))
    group_assignments = "\n".join(f"    if (view->{view_member(w)}) lv_group_add_obj(group, view->{view_member(w)});" for w in focus_widgets)
    bindings: list[tuple[str, str, str, str]] = []
    for widget in spec["widgets"]:
        for prop, key in widget.get("binding", {}).items() if isinstance(widget.get("binding"), dict) else ():
            bindings.append((view_member(widget), str(prop), str(key), str(widget.get("type", ""))))
    lvgl_version = str(spec.get("lvgl_version", "8"))
    remove_state = "lv_obj_remove_state" if lvgl_version == "9" else "lv_obj_clear_state"
    image_declare = "LV_IMG_DECLARE" if lvgl_version == "8" else "LV_IMAGE_DECLARE"
    image_creator = "lv_img_create" if lvgl_version == "8" else "lv_image_create"
    image_set_source = "lv_img_set_src" if lvgl_version == "8" else "lv_image_set_src"

    def color_hex(value: str) -> str:
        return "0x" + value[1:].upper()

    pooled_styles: dict[tuple[tuple[str, Any], ...], str] = {}
    style_init_lines: list[str] = []
    for widget in spec["widgets"]:
        items = _main_style_items(widget.get("style", {}) if isinstance(widget.get("style"), dict) else {})
        if items and items not in pooled_styles:
            name = f"ui_style_{len(pooled_styles)}"
            pooled_styles[items] = name
            style_init_lines.append(f"    lv_style_init(&{name});")
            for key, value in items:
                if key in {"bg_color", "text_color", "border_color"}:
                    style_init_lines.append(f"    lv_style_set_{key}(&{name}, lv_color_hex({color_hex(value)}));")
                else:
                    style_init_lines.append(f"    lv_style_set_{key}(&{name}, {int(value)});")

    def style_lines(widget_id: str, widget: dict[str, Any]) -> list[str]:
        style = widget.get("style", {})
        if not isinstance(style, dict):
            return []
        if not style and not widget.get("styles", []):
            return []
        result = []
        items = _main_style_items(style)
        if items:
            result.append(f"    lv_obj_add_style({widget_id}, &{pooled_styles[items]}, LV_PART_MAIN);")
        if widget.get("type") in {"slider", "bar", "arc"}:
            if "indicator_color" in style:
                part = "LV_PART_INDICATOR"
                prop = "bg_color" if widget.get("type") != "arc" else "arc_color"
                result.append(f"    lv_obj_set_style_{prop}({widget_id}, lv_color_hex({color_hex(style['indicator_color'])}), {part});")
            if widget.get("type") == "slider" and "knob_color" in style:
                result.append(f"    lv_obj_set_style_bg_color({widget_id}, lv_color_hex({color_hex(style['knob_color'])}), LV_PART_KNOB);")
        if "font_size" in style:
            size = _normalize_font_size(style["font_size"], f"{widget_id}.style.font_size")
            result.append(f"    lv_obj_set_style_text_font({widget_id}, &{project_font_symbol(size)}, LV_PART_MAIN);")
        if style.get("font_family") in {"latin", "montserrat"}:
            result.append(f"    lv_obj_set_style_text_font({widget_id}, &lv_font_montserrat_14, LV_PART_MAIN);")
        # Modern DSL styles are explicit about LVGL part and state.  Direct
        # setters keep generated C compact while legacy `style` stays pooled.
        for entry in widget.get("styles", []):
            part_state = f"{_lvgl_part(entry.get('part', 'main'))} | {_lvgl_state(entry.get('state', 'default'))}"
            for key, value in entry.get("props", {}).items():
                if key.endswith("_color"):
                    result.append(f"    lv_obj_set_style_{key}({widget_id}, lv_color_hex({color_hex(value)}), {part_state});")
                elif key == "text_align":
                    result.append(f"    lv_obj_set_style_text_align({widget_id}, LV_TEXT_ALIGN_{str(value).upper()}, {part_state});")
                elif key == "font_size":
                    size = _normalize_font_size(value, f"{widget_id}.styles.font_size")
                    result.append(f"    lv_obj_set_style_text_font({widget_id}, &{project_font_symbol(size)}, {part_state});")
                elif key == "font_family":
                    if value in {"latin", "montserrat"}:
                        result.append(f"    lv_obj_set_style_text_font({widget_id}, &lv_font_montserrat_14, {part_state});")
                else:
                    result.append(f"    lv_obj_set_style_{key}({widget_id}, {int(value)}, {part_state});")
        return result

    def layout_lines(widget_id: str, widget: dict[str, Any]) -> list[str]:
        layout = widget.get("layout", {})
        if not layout:
            return []
        if layout.get("type") == "flex":
            flow = str(layout.get("flow", "row_wrap")).upper()
            main = str(layout.get("main_place", "start")).upper()
            cross = str(layout.get("cross_place", "start")).upper()
            track = str(layout.get("track_place", "start")).upper()
            result = [f"    lv_obj_set_layout({widget_id}, LV_LAYOUT_FLEX);", f"    lv_obj_set_flex_flow({widget_id}, LV_FLEX_FLOW_{flow});", f"    lv_obj_set_flex_align({widget_id}, LV_FLEX_ALIGN_{main}, LV_FLEX_ALIGN_{cross}, LV_FLEX_ALIGN_{track});"]
            if "row_gap" in layout: result.append(f"    lv_obj_set_style_pad_row({widget_id}, {int(layout['row_gap'])}, LV_PART_MAIN);")
            if "column_gap" in layout: result.append(f"    lv_obj_set_style_pad_column({widget_id}, {int(layout['column_gap'])}, LV_PART_MAIN);")
            return result
        def track(value: Any) -> str:
            if isinstance(value, int): return str(value)
            raw = str(value).lower()
            if raw == "content": return "LV_GRID_CONTENT"
            if raw.endswith("fr"): return f"LV_GRID_FR({int(raw[:-2] or '1')})"
            return str(int(raw))
        columns = ", ".join(track(value) for value in layout.get("columns", ["1fr"]))
        rows = ", ".join(track(value) for value in layout.get("rows", ["1fr"]))
        base = wname(widget)
        column_ident = source_name(f"{base}_grid_columns")
        row_ident = source_name(f"{base}_grid_rows")
        return [f"    static int32_t {column_ident}[] = {{ {columns}, LV_GRID_TEMPLATE_LAST }};", f"    static int32_t {row_ident}[] = {{ {rows}, LV_GRID_TEMPLATE_LAST }};", f"    lv_obj_set_grid_dsc_array({widget_id}, {column_ident}, {row_ident});", f"    lv_obj_set_layout({widget_id}, LV_LAYOUT_GRID);"]

    def grid_cell_lines(widget_id: str, widget: dict[str, Any]) -> list[str]:
        grid = widget.get("grid", {})
        if not grid:
            return []
        column, row = int(grid.get("column", 0)), int(grid.get("row", 0))
        col_span, row_span = int(grid.get("column_span", 1)), int(grid.get("row_span", 1))
        x_align = "LV_GRID_ALIGN_" + str(grid.get("x_align", "stretch")).upper()
        y_align = "LV_GRID_ALIGN_" + str(grid.get("y_align", "stretch")).upper()
        return [f"    lv_obj_set_grid_cell({widget_id}, {x_align}, {column}, {col_span}, {y_align}, {row}, {row_span});"]
    image_declarations = []
    declared_images: set[str] = set()
    for w in spec["widgets"]:
        if w.get("type") == "image":
            asset = normalize_asset_name(w["asset"])
            symbol = image_symbol(asset)
            if symbol in declared_images:
                continue
            declared_images.add(symbol)
            image_declarations.extend([
                f"#define UI_ASSET_{symbol} {json.dumps(asset)}",
                f"{image_declare}({symbol});",
            ])
    lines = []
    # A container has two LVGL objects: a styled visual frame and an unstyled
    # layout host. Children use the host so their DSL coordinates always start
    # at the outer container origin, regardless of visual padding.
    layout_parents: dict[str, str] = {}
    router_callbacks = []
    if any(widget.get("type") == "keyboard" for widget in spec["widgets"]):
        router_callbacks.append("""static void ui_keyboard_bind_event(lv_event_t *e) {
    lv_obj_t *kb = lv_event_get_user_data(e);
    lv_event_code_t code = lv_event_get_code(e);
    lv_obj_t *ta = lv_event_get_current_target(e);
    if (!kb || !ta) return;
    if (code == LV_EVENT_FOCUSED) {
        lv_keyboard_set_textarea(kb, ta);
        lv_obj_remove_flag(kb, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(kb);
    } else if (code == LV_EVENT_DEFOCUSED || code == LV_EVENT_READY || code == LV_EVENT_CANCEL) {
        if (lv_keyboard_get_textarea(kb) == ta)
            lv_obj_add_flag(kb, LV_OBJ_FLAG_HIDDEN);
    }
}
""")
    callback_names = sorted({str(event.get("name")) for widget in spec["widgets"] for event in (widget.get("events", {}) or {}).values() if isinstance(event, dict) and event.get("action") == "callback"})
    for w in ordered_widgets(spec["widgets"]):
        wid = object_name(w)
        parent_id = widget_parent_id(w)
        parent_c = layout_parents.get(parent_id, source_name(c_ident(parent_id))) if parent_id else widget_root
        is_animated_gif = lvgl_version == "9" and w.get("type") == "image" and Path(str(w.get("asset", ""))).suffix.lower() == ".gif"
        if w.get("type") == "container":
            frame = source_name(f"{wname(w)}__visual")
            lines += [
                f"    lv_obj_t *{frame} = lv_obj_create({parent_c});",
                f"    lv_obj_set_pos({frame}, {_lvgl_dimension(w.get('x', 0))}, {_lvgl_dimension(w.get('y', 0))});",
                f"    lv_obj_set_size({frame}, {_lvgl_dimension(w.get('width', 0))}, {_lvgl_dimension(w.get('height', 0))});",
                f"    lv_obj_remove_flag({frame}, LV_OBJ_FLAG_SCROLLABLE);",
                f"    lv_obj_set_scrollbar_mode({frame}, LV_SCROLLBAR_MODE_OFF);",
                f"    {wid} = lv_obj_create({parent_c});",
                f"    lv_obj_remove_style_all({wid});",
                f"    lv_obj_set_pos({wid}, {_lvgl_dimension(w.get('x', 0))}, {_lvgl_dimension(w.get('y', 0))});",
                f"    lv_obj_set_size({wid}, {_lvgl_dimension(w.get('width', 0))}, {_lvgl_dimension(w.get('height', 0))});",
                f"    lv_obj_set_style_pad_all({wid}, 0, LV_PART_MAIN);",
            ]
            layout_parents[str(w.get("id"))] = wid
            if w.get("scrollable"):
                lines += [f"    lv_obj_add_flag({wid}, LV_OBJ_FLAG_SCROLLABLE);", f"    lv_obj_set_scrollbar_mode({wid}, LV_SCROLLBAR_MODE_AUTO);"]
            else:
                lines += [f"    lv_obj_remove_flag({wid}, LV_OBJ_FLAG_SCROLLABLE);", f"    lv_obj_set_scrollbar_mode({wid}, LV_SCROLLBAR_MODE_OFF);"]
            lines.extend(style_lines(frame, w))
            lines.extend(layout_lines(wid, w))
            if live_preview:
                orig = str(w.get("id"))
                lines += [f'    ui_live_register("{orig}", {wid});', f'    ui_live_register("{orig}__visual", {frame});']
            continue
        if w.get("component"):
            creator = f"comp_{w['component']}_create"
            instance_props = w.get("props", {}) if isinstance(w.get("props"), dict) else {}
            if instance_props:
                props_type = component_props_type(str(w["component"]))
                props_name = source_name(f"{wname(w)}_props")
                fields = ", ".join(f".{key} = {widget_text(value)}" for key, value in instance_props.items())
                lines.append(f"    {props_type} {props_name} = {{ {fields} }};")
                lines.append(f"    {wid} = comp_{w['component']}_create_with_props({parent_c}, {_lvgl_dimension(w.get('width', 0))}, {_lvgl_dimension(w.get('height', 0))}, &{props_name});")
            else:
                lines.append(f"    {wid} = {creator}({parent_c}, {_lvgl_dimension(w.get('width', 0))}, {_lvgl_dimension(w.get('height', 0))});")
        else:
            button_creator = "lv_btn_create" if lvgl_version == "8" else "lv_button_create"
            # LVGL 9 replaced the old meter widget with scale. Keep `meter`
            # as a DSL compatibility alias while emitting a valid LVGL 9 API.
            creators = {"label": "lv_label_create", "button": button_creator, "slider": "lv_slider_create", "bar": "lv_bar_create", "arc": "lv_arc_create", "switch": "lv_switch_create", "checkbox": "lv_checkbox_create", "dropdown": "lv_dropdown_create", "roller": "lv_roller_create", "textarea": "lv_textarea_create", "keyboard": "lv_keyboard_create", "list": "lv_list_create", "table": "lv_table_create", "tabview": "lv_tabview_create", "tileview": "lv_tileview_create", "chart": "lv_chart_create", "scale": "lv_scale_create", "meter": "lv_scale_create", "spinner": "lv_spinner_create", "led": "lv_led_create", "image": image_creator, "container": "lv_obj_create", "custom_container": "lv_obj_create", "component": "lv_obj_create"}
            creator = "lv_gif_create" if is_animated_gif else creators.get(w.get("type"), "lv_obj_create")
            lines.append(f"    {wid} = {creator}({parent_c});")
        lines += [f"    lv_obj_set_pos({wid}, {_lvgl_dimension(w.get('x', 0))}, {_lvgl_dimension(w.get('y', 0))});", f"    lv_obj_set_size({wid}, {_lvgl_dimension(w.get('width', 0))}, {_lvgl_dimension(w.get('height', 0))});"]
        if w.get("type") in CONTAINER_TYPES:
            # custom_container keeps its established single-object semantics;
            # normal containers take the visual/layout split above.
            if "pad_all" not in (w.get("style", {}) if isinstance(w.get("style"), dict) else {}):
                lines.append(f"    lv_obj_set_style_pad_all({wid}, 0, LV_PART_MAIN);")
            # Default off: layout frames should not show an inner scrollbar.
            if w.get("scrollable"):
                lines += [
                    f"    lv_obj_add_flag({wid}, LV_OBJ_FLAG_SCROLLABLE);",
                    f"    lv_obj_set_scrollbar_mode({wid}, LV_SCROLLBAR_MODE_AUTO);",
                ]
            else:
                lines += [
                    f"    lv_obj_remove_flag({wid}, LV_OBJ_FLAG_SCROLLABLE);",
                    f"    lv_obj_set_scrollbar_mode({wid}, LV_SCROLLBAR_MODE_OFF);",
                ]
        if w.get("type") == "label" and "text" in w:
            lines.append(f"    lv_label_set_text({wid}, {widget_text(w['text'])});")
        if w.get("type") == "button" and "text" in w:
            # LVGL buttons are containers.  Unlike the Tk preview, they do not
            # render a widget-level text property, so create a centered label
            # child for the button caption.
            lines += [
                "    {",
                f"        lv_obj_t *{wid}_label = lv_label_create({wid});",
                f"        lv_label_set_text({wid}_label, {widget_text(w['text'])});",
                *( [f"        lv_obj_set_style_text_font({wid}_label, &ui_project_font, LV_PART_MAIN);"] if font_header else [] ),
                f"        lv_obj_center({wid}_label);",
                "    }",
            ]
        if w.get("type") == "image":
            symbol = image_symbol(w["asset"])
            if is_animated_gif:
                lines.append(f"    lv_gif_set_color_format({wid}, LV_COLOR_FORMAT_ARGB8888);")
                lines.append(f"    lv_gif_set_src({wid}, &{symbol});")
            else:
                lines.append(f"    {image_set_source}({wid}, &{symbol});")
                if lvgl_version == "9":
                    align = {"contain": "LV_IMAGE_ALIGN_CONTAIN", "stretch": "LV_IMAGE_ALIGN_STRETCH", "cover": "LV_IMAGE_ALIGN_COVER", "center": "LV_IMAGE_ALIGN_CENTER"}.get(w.get("image_align", "contain"), "LV_IMAGE_ALIGN_CONTAIN")
                    lines.append(f"    lv_image_set_inner_align({wid}, {align});")
        if w.get("type") == "slider":
            lines.append(f"    lv_slider_set_range({wid}, {int(w.get('min_value', 0))}, {int(w.get('max_value', 100))});")
            lines.append(f"    lv_slider_set_value({wid}, {int(w.get('value', w.get('min_value', 0)))}, LV_ANIM_OFF);")
            # Match the instant canvas: thin mid-band track + compact light knob.
            lines += [
                f"    lv_obj_set_style_pad_ver({wid}, {max(2, int(w.get('height', 24)) // 3)}, LV_PART_MAIN);",
                f"    lv_obj_set_style_bg_color({wid}, lv_color_hex(0xD7DEE9), LV_PART_MAIN);",
                f"    lv_obj_set_style_bg_color({wid}, lv_color_hex(0x3478C9), LV_PART_INDICATOR);",
                f"    lv_obj_set_style_bg_color({wid}, lv_color_hex(0xFFFFFF), LV_PART_KNOB);",
                f"    lv_obj_set_style_border_color({wid}, lv_color_hex(0x8B96A3), LV_PART_KNOB);",
                f"    lv_obj_set_style_border_width({wid}, 1, LV_PART_KNOB);",
                f"    lv_obj_set_style_pad_all({wid}, 4, LV_PART_KNOB);",
                f"    lv_obj_set_style_radius({wid}, LV_RADIUS_CIRCLE, LV_PART_KNOB);",
            ]
        if w.get("type") in {"bar", "arc"}:
            lines.append(f"    lv_{w['type']}_set_range({wid}, {int(w.get('min_value', 0))}, {int(w.get('max_value', 100))});")
            if w.get("type") == "arc":
                lines.append(f"    lv_arc_set_value({wid}, {int(w.get('value', w.get('min_value', 0)))});")
                lines += [
                    f"    lv_obj_set_style_arc_width({wid}, 6, LV_PART_MAIN);",
                    f"    lv_obj_set_style_arc_width({wid}, 6, LV_PART_INDICATOR);",
                    f"    lv_obj_set_style_arc_color({wid}, lv_color_hex(0xD7DEE9), LV_PART_MAIN);",
                    f"    lv_obj_set_style_arc_color({wid}, lv_color_hex(0x3478C9), LV_PART_INDICATOR);",
                    f"    lv_obj_remove_style({wid}, NULL, LV_PART_KNOB);",
                ]
                # Instant canvas shows the numeric value in the arc center.
                label_text = str(w["text"]) if "text" in w else str(int(w.get("value", w.get("min_value", 0))))
                lines += [
                    "    {",
                    f"        lv_obj_t *{wid}_label = lv_label_create({wid});",
                    f"        lv_label_set_text({wid}_label, {widget_text(label_text)});",
                    f"        lv_obj_center({wid}_label);",
                    "    }",
                ]
            else:
                lines.append(f"    lv_bar_set_value({wid}, {int(w.get('value', w.get('min_value', 0)))}, LV_ANIM_OFF);")
                lines += [
                    f"    lv_obj_remove_flag({wid}, LV_OBJ_FLAG_CLICKABLE);",
                    f"    lv_obj_remove_flag({wid}, LV_OBJ_FLAG_SCROLL_CHAIN);",
                    f"    lv_obj_set_style_pad_ver({wid}, {max(1, int(w.get('height', 18)) // 3)}, LV_PART_MAIN);",
                    f"    lv_obj_set_style_bg_color({wid}, lv_color_hex(0xD7DEE9), LV_PART_MAIN);",
                    f"    lv_obj_set_style_bg_color({wid}, lv_color_hex(0x3478C9), LV_PART_INDICATOR);",
                ]
        if w.get("type") in {"checkbox", "dropdown", "roller", "textarea"} and "text" in w:
            setter = {"checkbox": "lv_checkbox_set_text", "dropdown": "lv_dropdown_set_options", "roller": "lv_roller_set_options", "textarea": "lv_textarea_set_text"}[w["type"]]
            extra = ", LV_ROLLER_MODE_NORMAL" if w.get("type") == "roller" else ""
            lines.append(f"    {setter}({wid}, {widget_text(w['text'])}{extra});")
        if w.get("type") == "textarea":
            if int(w.get("height") or 0) <= 56:
                lines.append(f"    lv_textarea_set_one_line({wid}, true);")
            if w.get("placeholder"):
                lines.append(f"    lv_textarea_set_placeholder_text({wid}, {widget_text(w['placeholder'])});")
        if w.get("type") == "keyboard":
            kb_h = max(int(w.get("height") or 0), 120)
            lines += [
                f"    lv_obj_set_size({wid}, LV_PCT(100), {kb_h});",
                f"    lv_obj_align({wid}, LV_ALIGN_BOTTOM_MID, 0, 0);",
                f"    lv_obj_add_flag({wid}, LV_OBJ_FLAG_FLOATING);",
                f"    lv_obj_add_flag({wid}, LV_OBJ_FLAG_HIDDEN);",
                f"    lv_obj_set_style_pad_all({wid}, 6, LV_PART_MAIN);",
                f"    lv_obj_set_style_pad_row({wid}, 4, LV_PART_MAIN);",
                f"    lv_obj_set_style_pad_column({wid}, 4, LV_PART_MAIN);",
                "#if LV_FONT_MONTSERRAT_14",
                f"    lv_obj_set_style_text_font({wid}, &lv_font_montserrat_14, LV_PART_MAIN);",
                f"    lv_obj_set_style_text_font({wid}, &lv_font_montserrat_14, LV_PART_ITEMS);",
                "#endif",
            ]
        if w.get("checked") is True and w.get("type") in {"switch", "checkbox"}:
            lines.append(f"    lv_obj_add_state({wid}, LV_STATE_CHECKED);")
        lines.extend(layout_lines(wid, w))
        lines.extend(grid_cell_lines(wid, w))
        lines.extend(style_lines(wid, w))
        if font_header and w.get("type") != "keyboard":
            style = w.get("style") if isinstance(w.get("style"), dict) else {}
            explicit_font = "font_size" in style or style.get("font_family") in {"latin", "montserrat"}
            if not explicit_font:
                for entry in w.get("styles", []) if isinstance(w.get("styles"), list) else []:
                    props = entry.get("props", {}) if isinstance(entry, dict) else {}
                    if isinstance(props, dict) and ("font_size" in props or props.get("font_family") in {"latin", "montserrat"}):
                        explicit_font = True
                        break
            if not explicit_font:
                # Tabview/tileview and some LVGL themes pin LV_FONT_DEFAULT on
                # children; that built-in CJK subset is missing many UI glyphs.
                lines.append(f"    lv_obj_set_style_text_font({wid}, &ui_project_font, LV_PART_MAIN);")
        if live_preview:
            lines.append(f'    ui_live_register("{str(w.get("id"))}", {wid});')
        if w.get("type") == "custom_container":
            lines += [f"    {CUSTOM_BEGIN}", f"    {CUSTOM_END}"]
        events = w.get("events", {}) if isinstance(w.get("events", {}), dict) else {}
        for event_name, event in events.items():
            callback = source_name(f"{wname(w)}_{event_name}_event_cb")
            action = event.get("action")
            target_c = source_name(c_ident(str(event["target"]))) if event.get("target") else ""
            if action == "navigate":
                body = f'ui_router_navigate(router, "{event["page"]}");' if with_router else ""
            elif action == "back":
                body = "ui_router_back(router);" if with_router else ""
            elif action == "show":
                body = f"lv_obj_remove_flag({target_c}, LV_OBJ_FLAG_HIDDEN);"
            elif action == "hide":
                body = f"lv_obj_add_flag({target_c}, LV_OBJ_FLAG_HIDDEN);"
            elif action == "toggle":
                body = f"if (lv_obj_has_state({target_c}, LV_STATE_CHECKED)) {remove_state}({target_c}, LV_STATE_CHECKED); else lv_obj_add_state({target_c}, LV_STATE_CHECKED);"
            elif action == "set":
                prop, value = str(event.get("property", "opa")), event["value"]
                if prop == "visible":
                    body = f"{'lv_obj_remove_flag' if bool(value) else 'lv_obj_add_flag'}({target_c}, LV_OBJ_FLAG_HIDDEN);"
                elif prop == "checked":
                    body = f"{'lv_obj_add_state' if bool(value) else remove_state}({target_c}, LV_STATE_CHECKED);"
                elif prop == "value":
                    target_type = next(item.get("type") for item in spec["widgets"] if item.get("id") == event["target"])
                    setter = {"slider": "lv_slider_set_value", "bar": "lv_bar_set_value", "arc": "lv_arc_set_value"}[target_type]
                    args = f"{target_c}, {int(value)}" if target_type == "arc" else f"{target_c}, {int(value)}, LV_ANIM_OFF"
                    body = f"{setter}({args});"
                elif prop == "text":
                    target_type = next(item.get("type") for item in spec["widgets"] if item.get("id") == event["target"])
                    setter = {"label": "lv_label_set_text", "checkbox": "lv_checkbox_set_text", "dropdown": "lv_dropdown_set_options", "roller": "lv_roller_set_options", "textarea": "lv_textarea_set_text"}[target_type]
                    extra = ", LV_ROLLER_MODE_NORMAL" if target_type == "roller" else ""
                    body = f"{setter}({target_c}, {c_utf8_string(str(value))}{extra});"
                else:
                    body = f"lv_obj_set_style_opa({target_c}, {int(value)}, LV_PART_MAIN);"
            elif action == "callback":
                body = f"{event['name']}(e);"
            else:
                body = f'{page}_user_event("{wname(w)}", "{event_name}", e);'
            router_callbacks.append(
                f'''static void {callback}(lv_event_t *e) {{
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    {body}
}}'''
            )
            lines.append(f"    lv_obj_add_event_cb({wid}, {callback}, {EVENT_CODES[event_name]}, {'router' if with_router else 'NULL'});")
    keyboards = [item for item in spec["widgets"] if item.get("type") == "keyboard"]
    textareas = [item for item in spec["widgets"] if item.get("type") == "textarea"]
    if keyboards and textareas:
        for ta in textareas:
            kb = keyboard_for_textarea(spec["widgets"], str(ta.get("id")))
            if kb is None:
                continue
            lines.append(f"    lv_obj_add_event_cb({object_name(ta)}, ui_keyboard_bind_event, LV_EVENT_ALL, {object_name(kb)});")
        for kb in keyboards:
            default_ta = textarea_for_keyboard(spec["widgets"], kb)
            if default_ta is not None:
                lines.append(f"    lv_keyboard_set_textarea({object_name(kb)}, {object_name(default_ta)});")
    generated = "\n".join(lines)
    preview_video_getter = ""
    if live_preview and with_router and lvgl_version == "9":
        video = next((w for w in spec["widgets"] if "native_mp4" in w), None)
        if video is not None:
            box = object_name(video)
            generated += f"\n    lv_obj_null_on_delete(&{box});"
            preview_video_getter = f"\nlv_obj_t *{page}_preview_video(void) {{ return {box}; }}\n"
    lifecycle_declaration = f"UI_EXPORT void {page}_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase);" if with_router else ""
    lifecycle_source = f'''UI_EXPORT void {page}_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {{
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    {LIFECYCLE_BEGIN}
    {LIFECYCLE_END}
}}
''' if with_router else ""
    header = f'''#pragma once
// Target LVGL version: {lvgl_version}
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"
{('typedef struct ui_router_t ui_router_t;' if with_router else '')}

typedef struct {view_type} {{
    lv_obj_t *root;
{view_fields}
}} {view_type};

UI_EXPORT lv_obj_t *{page}_create(lv_obj_t *parent{', ui_router_t *router' if with_router else ''});
UI_EXPORT lv_obj_t *{page}_create_view(lv_obj_t *parent{', ui_router_t *router' if with_router else ''}, {view_type} *view);
UI_EXPORT void {page}_apply_text({view_type} *view, const char *key, const char *value);
UI_EXPORT void {page}_apply_value({view_type} *view, const char *key, int32_t value);
UI_EXPORT void {page}_register_group({view_type} *view, lv_group_t *group);
UI_EXPORT void {page}_user_event(const char *widget_id, const char *event_name, lv_event_t *event);
{lifecycle_declaration}
{chr(10).join(f'void {name}(lv_event_t *event);' for name in callback_names)}
'''
    font_include = f'#include "{font_header}"\n' if font_header else ""
    if font_header:
        generated = (
            "    lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);\n"
            "    lv_obj_set_style_text_opa(page, LV_OPA_COVER, LV_PART_MAIN);\n"
            + generated
        )
    style_declarations = "\n".join(f"static lv_style_t {name};" for name in pooled_styles.values())
    style_init = ""
    if pooled_styles:
        style_init = f'''
static uint8_t ui_styles_ready = 0;
static void ui_init_shared_styles(void) {{
    if (ui_styles_ready) return;
{chr(10).join(style_init_lines)}
    ui_styles_ready = 1;
}}
'''
        generated = "    ui_init_shared_styles();\n" + generated
    live_prototype = "void ui_live_register(const char *id, lv_obj_t *obj);\n" if live_preview else ""
    text_bindings = []
    value_bindings = []
    for widget_id, prop, key, widget_type in bindings:
        if prop in {"text", "label", "options"}:
            setters = {
                "label": "lv_label_set_text", "checkbox": "lv_checkbox_set_text", "textarea": "lv_textarea_set_text",
                "dropdown": "lv_dropdown_set_options", "roller": "lv_roller_set_options",
            }
            setter = setters.get(widget_type, "lv_label_set_text" if prop in {"text", "label"} else "lv_dropdown_set_options")
            extra = ", LV_ROLLER_MODE_NORMAL" if widget_type == "roller" else ""
            text_bindings.append(f'    if (strcmp(key, "{key}") == 0 && view->{widget_id}) {{ {setter}(view->{widget_id}, value{extra}); return; }}')
        if prop in {"value", "checked", "visible"}:
            if prop == "value":
                setter = {"slider": "lv_slider_set_value", "bar": "lv_bar_set_value", "arc": "lv_arc_set_value"}.get(widget_type)
                if setter:
                    args = f"view->{widget_id}, value" if widget_type == "arc" else f"view->{widget_id}, value, LV_ANIM_OFF"
                    value_bindings.append(f'    if (strcmp(key, "{key}") == 0 && view->{widget_id}) {{ {setter}({args}); return; }}')
            elif prop == "checked":
                value_bindings.append(f'    if (strcmp(key, "{key}") == 0 && view->{widget_id}) {{ if (value) lv_obj_add_state(view->{widget_id}, LV_STATE_CHECKED); else {remove_state}(view->{widget_id}, LV_STATE_CHECKED); return; }}')
            else:
                value_bindings.append(f'    if (strcmp(key, "{key}") == 0 && view->{widget_id}) {{ if (value) lv_obj_remove_flag(view->{widget_id}, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(view->{widget_id}, LV_OBJ_FLAG_HIDDEN); return; }}')
    source = f'''#include "{page}.h"
 #include <string.h>
{font_include}
{component_includes}
{('#include "ui_router.h"' if with_router else '')}

{live_prototype}{chr(10).join(image_declarations)}

{widget_statics}{preview_video_getter}

{chr(10).join(router_callbacks)}

UI_EXPORT void {page}_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {{
    (void)widget_id; (void)event_name; (void)event;
    {SLOT_BEGIN}
    {SLOT_END}
}}

static void {page}_event_cb(lv_event_t *e) {{
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {{
        {SLOT_BEGIN}
        {SLOT_END}
    }}
}}

{lifecycle_source}
{style_declarations}
{style_init}

lv_obj_t *{page}_create_view(lv_obj_t *parent{', ui_router_t *router' if with_router else ''}, {view_type} *view) {{
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, {page}_event_cb, LV_EVENT_CLICKED, NULL);
{BEGIN}
{generated}
{END}
    if (view) {{
        view->root = page;
{view_assignments}
    }}
    return page;
}}

lv_obj_t *{page}_create(lv_obj_t *parent{', ui_router_t *router' if with_router else ''}) {{
    return {page}_create_view(parent{', router' if with_router else ''}, NULL);
}}

void {page}_apply_text({view_type} *view, const char *key, const char *value) {{
    if (!view || !key || !value) return;
{chr(10).join(text_bindings)}
}}

void {page}_apply_value({view_type} *view, const char *key, int32_t value) {{
    if (!view || !key) return;
{chr(10).join(value_bindings)}
}}

void {page}_register_group({view_type} *view, lv_group_t *group) {{
    if (!view || !group) return;
{group_assignments}
}}
'''
    return header, source


def component_code(spec: dict[str, Any], component: dict[str, Any]) -> tuple[str, str]:
    """Generate an isolated component whose child layout is relative to w/h."""
    name = component["name"]
    width, height = int(component.get("width", 0)), int(component.get("height", 0))
    props = component.get("props", {})
    props_type = component_props_type(name)
    prop_fields = "\n".join(f"    const char *{key};" for key in props) or "    uint8_t _unused;"
    prop_defaults = "\n".join(f"    .{key} = {c_utf8_string(default)}," for key, default in props.items())
    component_widgets = component.get("widgets", [])
    if component_widgets and not isinstance(component_widgets, list):
        raise ValueError(f"{name}.widgets must be an array")
    if spec["framework"] == "qt":
        cls = "".join(part.title() for part in name.split("_")) + "Component"
        # Emit each image and the ancestors that provide its local coordinates.
        by_id = widgets_by_id(component_widgets)
        image_children = set()
        for widget in component_widgets:
            if widget.get("type") == "image":
                child = widget
                while child["id"] not in image_children:
                    image_children.add(child["id"])
                    parent_id = widget_parent_id(child)
                    if not parent_id:
                        break
                    child = by_id[parent_id]
        child_source = ""
        include_lines = ""
        if image_children:
            children = [widget for widget in ordered_widgets(component_widgets) if widget["id"] in image_children]
            includes = ["<QLabel>", "<QPushButton>", "<QSlider>", "<QPixmap>", "<QMovie>"]
            includes.extend(f'"comp_{name}.h"' for name in sorted({w["component"] for w in children if w.get("component")}))
            include_lines = "\n".join(f"#include {header}" for header in includes) + "\n"
            child_source = "\n".join(line for w in children for line in _qt_widget_body(w, root="content", local=True)) + "\n"
        header = f'''#pragma once
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include <QWidget>

class UI_EXPORT {cls} final : public QWidget {{
    Q_OBJECT
public:
    explicit {cls}(QWidget *parent = nullptr, int w = {width}, int h = {height});
}};
'''
        source = f'''#include "comp_{name}.h"
{include_lines}
{cls}::{cls}(QWidget *parent, int w, int h) : QWidget(parent) {{
    setFixedSize(w, h);
{BEGIN}
    // Child geometry must be calculated from w/h, never fixed to the page.
    auto *content = new QWidget(this);
    content->setGeometry(0, 0, w, h);
{child_source}    {CUSTOM_BEGIN}
    {CUSTOM_END}
{END}
}}
'''
        return header, source
    header = f'''#pragma once
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"

UI_EXPORT lv_obj_t *comp_{name}_create(lv_obj_t *parent, int w, int h);
typedef struct {props_type} {{
{prop_fields}
}} {props_type};
UI_EXPORT lv_obj_t *comp_{name}_create_with_props(lv_obj_t *parent, int w, int h, const {props_type} *props);
'''
    # Reuse the page body generator for visual component contents.  It keeps
    # component child coordinates local to `content` and avoids a second,
    # drifting implementation of every LVGL widget.
    names = _lvgl_widget_names(component_widgets)
    child_declarations = "\n".join(f"    lv_obj_t *{names.get(wname(widget), wname(widget))} = NULL;" for widget in component_widgets)
    child_body = ""
    if component_widgets:
        child_spec = {"page": f"comp_{name}_body", "framework": "lvgl", "lvgl_version": spec.get("lvgl_version", "8"), "screen": {"width": width or 1, "height": height or 1}, "components": spec.get("components", []), "widgets": component_widgets}
        _, child_source = _lvgl_code(child_spec, names, widget_root="content", component_props=props)
        match = re.search(re.escape(BEGIN) + r"\s*(.*?)\s*" + re.escape(END), child_source, re.S)
        if match:
            child_body = match.group(1)
            image_declare = "LV_IMG_DECLARE" if str(child_spec["lvgl_version"]) == "8" else "LV_IMAGE_DECLARE"
            symbols = sorted({image_symbol(w["asset"]) for w in component_widgets if w.get("type") == "image"})
            if symbols:
                child_body = "".join(f"    {image_declare}({symbol});\n" for symbol in symbols) + child_body
    source = f'''#include "comp_{name}.h"

static const {props_type} comp_{name}_defaults = {{
{prop_defaults}
}};

lv_obj_t *comp_{name}_create_with_props(lv_obj_t *parent, int w, int h, const {props_type} *props) {{
    lv_obj_t *root = lv_obj_create(parent);
    lv_obj_set_size(root, w, h);
    lv_obj_remove_flag(root, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(root, LV_SCROLLBAR_MODE_OFF);
{BEGIN}
    // Child geometry is relative to the host dimensions.
    lv_obj_t *content = lv_obj_create(root);
    lv_obj_remove_style_all(content);
    lv_obj_set_size(content, LV_PCT(100), LV_PCT(100));
    lv_obj_remove_flag(content, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(content, LV_SCROLLBAR_MODE_OFF);
{child_declarations}
{child_body}
    {CUSTOM_BEGIN}
    {CUSTOM_END}
{END}
    return root;
}}

lv_obj_t *comp_{name}_create(lv_obj_t *parent, int w, int h) {{
    return comp_{name}_create_with_props(parent, w, h, &comp_{name}_defaults);
}}
'''
    return header, source


def preserve_slots(old: str, new: str) -> str:
    match = re.search(re.escape(SLOT_BEGIN) + r"(.*?)" + re.escape(SLOT_END), old, re.S)
    if not match:
        return new
    return re.sub(re.escape(SLOT_BEGIN) + r".*?" + re.escape(SLOT_END), SLOT_BEGIN + match.group(1) + SLOT_END, new, count=1, flags=re.S)


def preserve_regions(old: str, new: str) -> str:
    """Replace only generated regions, keeping hand-written code byte-for-byte."""
    generated = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), new, re.S)
    if not generated:
        return new
    old_generated = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), old, re.S)
    if not old_generated:
        return preserve_slots(old, new)
    result = old[:old_generated.start()] + generated.group(0) + old[old_generated.end():]
    # The generated region may contain a custom-container or slot fence. Restore
    # all user-owned fenced blocks from the previous source after replacement.
    for begin, end in ((SLOT_BEGIN, SLOT_END), (LIFECYCLE_BEGIN, LIFECYCLE_END), (CUSTOM_BEGIN, CUSTOM_END)):
        old_blocks = [match.group(1) for match in re.finditer(re.escape(begin) + r"(.*?)" + re.escape(end), old, re.S)]
        if old_blocks:
            index = 0
            def restore(match: re.Match[str]) -> str:
                nonlocal index
                if index >= len(old_blocks):
                    return match.group(0)
                content = old_blocks[index]
                index += 1
                return begin + content + end
            result = re.sub(re.escape(begin) + r".*?" + re.escape(end), restore, result, flags=re.S)
    return result


def _project_page_spec(project: dict[str, Any], page: dict[str, Any]) -> dict[str, Any]:
    return {
        "page": f"page_{page['name']}",
        "framework": project["framework"],
        "qt_version": str(project.get("qt_version", "6")),
        "lvgl_version": str(project.get("lvgl_version", "8")),
        "screen": copy.deepcopy(project["screen"]),
        "components": copy.deepcopy(project.get("components", [])),
        "widgets": copy.deepcopy(page.get("widgets", [])),
    }


def _qt_router_code(project: dict[str, Any]) -> tuple[str, str]:
    pages = project["pages"]
    includes = "\n".join(f'#include "page_{page["name"]}.h"' for page in pages)
    members = "\n".join(f'    {page_class(page["name"])} *{page["name"]}_;' for page in pages)
    registrations = []
    connections = []
    for page in pages:
        name = page["name"]
        cls = page_class(name)
        registrations += [f'    {name}_ = new {cls}(stack_);', f'    stack_->addWidget({name}_);', f'    pages_.insert(QStringLiteral("{name}"), {name}_);']
        connections += [f'    connect({name}_, &{cls}::navigateRequested, this, &UiRouter::navigate);', f'    connect({name}_, &{cls}::backRequested, this, &UiRouter::back);']
    initial = project["initial_page"]
    qt_version = str(project.get("qt_version", "6"))
    header = '''#pragma once
// Target Qt version: __QT_VERSION__
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include <QHash>
#include <QStackedWidget>
#include <QString>
#include <QVector>
#include <QWidget>

class UI_EXPORT UiRouter final : public QWidget {
    Q_OBJECT
public:
    explicit UiRouter(QWidget *parent = nullptr);
public slots:
    void navigate(const QString &page);
    void back();
    void replace(const QString &page);
private:
    QStackedWidget *stack_;
    QHash<QString, QWidget *> pages_;
    QVector<QString> history_;
'''+members+'''\n};
'''.replace("__QT_VERSION__", qt_version)
    source = f'''#include "ui_router.h"
{includes}

UiRouter::UiRouter(QWidget *parent) : QWidget(parent), stack_(new QStackedWidget(this)) {{
{BEGIN}
    stack_->setGeometry(0, 0, {int(project["screen"]["width"])}, {int(project["screen"]["height"])});
{chr(10).join(registrations)}
{chr(10).join(connections)}
    stack_->setCurrentWidget(pages_.value(QStringLiteral("{initial}")));
{END}
}}

void UiRouter::navigate(const QString &page) {{
    if (!pages_.contains(page) || stack_->currentWidget() == pages_.value(page)) return;
    const QString current = pages_.key(stack_->currentWidget());
    if (!current.isEmpty()) history_.append(current);
    stack_->setCurrentWidget(pages_.value(page));
}}

void UiRouter::back() {{
    if (history_.isEmpty()) return;
    const QString page = history_.takeLast();
    if (pages_.contains(page)) stack_->setCurrentWidget(pages_.value(page));
}}

void UiRouter::replace(const QString &page) {{
    if (pages_.contains(page)) stack_->setCurrentWidget(pages_.value(page));
}}
'''
    return header, source


def _lvgl_router_code(project: dict[str, Any]) -> tuple[str, str]:
    pages = project["pages"]
    includes = "\n".join(f'#include "page_{page["name"]}.h"' for page in pages)
    routes = "\n".join(f'    if (strcmp(page, "{page["name"]}") == 0) created = page_{page["name"]}_create(router->parent, router);' for page in pages)
    lifecycle_routes = "\n".join(f'    if (strcmp(name, "{page["name"]}") == 0) {{ page_{page["name"]}_lifecycle(page, router, phase); return; }}' for page in pages)
    initial = project["initial_page"]
    lvgl_version = str(project.get("lvgl_version", "8"))
    allocator = "lv_mem_alloc" if lvgl_version == "8" else "lv_malloc"
    deallocator = "lv_mem_free" if lvgl_version == "8" else "lv_free"
    object_delete = "lv_obj_del" if lvgl_version == "8" else "lv_obj_delete"
    header = f'''#pragma once
// Target LVGL version: {lvgl_version}
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"

typedef struct ui_router_t ui_router_t;
typedef enum {{
    UI_PAGE_LIFECYCLE_CREATE = 0,
    UI_PAGE_LIFECYCLE_SHOW,
    UI_PAGE_LIFECYCLE_HIDE,
    UI_PAGE_LIFECYCLE_DESTROY,
}} ui_page_lifecycle_t;
UI_EXPORT ui_router_t *ui_router_create(lv_obj_t *parent);
UI_EXPORT void ui_router_navigate(ui_router_t *router, const char *page);
UI_EXPORT void ui_router_back(ui_router_t *router);
UI_EXPORT void ui_router_replace(ui_router_t *router, const char *page);
UI_EXPORT lv_obj_t *ui_router_current(ui_router_t *router);
UI_EXPORT void ui_router_destroy(ui_router_t *router);
'''
    source = f'''#include "ui_router.h"
#include <string.h>
{includes}

struct ui_router_t {{
    lv_obj_t *parent;
    lv_obj_t *current;
    const char *current_name;
    const char *history[16];
    uint8_t history_count;
}};

{BEGIN}

static void ui_router_notify_page(ui_router_t *router, lv_obj_t *page, const char *name, uint8_t phase) {{
    if (!router || !page || !name) return;
{lifecycle_routes}
}}

static lv_obj_t *ui_router_create_page(ui_router_t *router, const char *page) {{
    lv_obj_t *created = NULL;
{routes}
    if (created) ui_router_notify_page(router, created, page, UI_PAGE_LIFECYCLE_CREATE);
    return created;
}}

UI_EXPORT ui_router_t *ui_router_create(lv_obj_t *parent) {{
    ui_router_t *router = (ui_router_t *){allocator}(sizeof(ui_router_t));
    if (!router) return NULL;
    router->parent = parent;
    router->history_count = 0;
    router->current = ui_router_create_page(router, "{initial}");
    if (!router->current) {{
        {deallocator}(router);
        return NULL;
    }}
    router->current_name = "{initial}";
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
    return router;
}}

UI_EXPORT void ui_router_navigate(ui_router_t *router, const char *page) {{
    if (!router || !page || router->current == NULL) return;
    if (router->current_name && strcmp(router->current_name, page) == 0) return;
    lv_obj_t *next = ui_router_create_page(router, page);
    if (!next) return;
    if (router->history_count == 16) {{
        memmove(router->history, router->history + 1, sizeof(router->history[0]) * 15);
        router->history_count--;
    }}
    router->history[router->history_count++] = router->current_name;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
    {object_delete}(router->current);
    router->current = next;
    router->current_name = page;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
}}

UI_EXPORT void ui_router_back(ui_router_t *router) {{
    if (!router || router->history_count == 0) return;
    const char *page = router->history[router->history_count - 1];
    lv_obj_t *previous = ui_router_create_page(router, page);
    if (!previous) return;
    router->history_count--;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
    {object_delete}(router->current);
    router->current = previous;
    router->current_name = page;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
}}

UI_EXPORT void ui_router_replace(ui_router_t *router, const char *page) {{
    if (!router || !page) return;
    if (router->current_name && strcmp(router->current_name, page) == 0) return;
    lv_obj_t *next = ui_router_create_page(router, page);
    if (!next) return;
    if (router->current) {{
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
        {object_delete}(router->current);
    }}
    router->current = next;
    router->current_name = page;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
}}

UI_EXPORT lv_obj_t *ui_router_current(ui_router_t *router) {{
    return router ? router->current : NULL;
}}

UI_EXPORT void ui_router_destroy(ui_router_t *router) {{
    if (!router) return;
    if (router->current) {{
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
        {object_delete}(router->current);
    }}
    {deallocator}(router);
}}
{END}
'''
    return header, source


def _write_if_changed(path: Path, content: str) -> bool:
    """Avoid touching generated files when their semantic content is unchanged."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == content:
                return False
        except (OSError, UnicodeError):
            # A partially-written or manually replaced generated file should
            # be repaired atomically below, rather than making generation
            # fail before it has a chance to replace the invalid contents.
            pass
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return True


def _remove_stale_generated(folder: Path, wanted_stems: set[str], suffixes: tuple[str, ...]) -> None:
    if not folder.is_dir():
        return
    allowed = {f".{item.lstrip('.')}" for item in suffixes}
    for path in list(folder.iterdir()):
        if path.is_file() and path.suffix in allowed and path.stem not in wanted_stems:
            path.unlink()


def delivery_manifest(spec: dict[str, Any]) -> str:
    """A hardware-neutral contract for build systems and CI resource checks."""
    project = normalize_project(spec)
    widgets = [widget for page in project["pages"] for widget in page.get("widgets", [])]
    assets = sorted({normalize_asset_name(name) for _, _, name in iter_asset_refs(project)})
    widget_types: dict[str, int] = {}
    for widget in widgets:
        kind = str(widget.get("type", "unknown"))
        widget_types[kind] = widget_types.get(kind, 0) + 1
    return json.dumps({
        "schema_version": int(project.get("schema_version", 2)),
        "generator": "ui_productivity",
        "framework": "lvgl",
        "lvgl_version": str(project.get("lvgl_version", "9")),
        "project": project.get("project", "project"),
        "pages": [page["name"] for page in project["pages"]],
        "widget_count": len(widgets),
        "widget_types": widget_types,
        "resource_budget": {"object_count_estimate": len(widgets) + len(project["pages"]), "asset_count": len(assets), "flash_bytes_known": False, "ram_bytes_known": False},
        "assets": assets,
        "languages": sorted(project.get("translations", {}).keys()),
        "input": {"requires_driver": False, "optional_group_argument": True},
    }, ensure_ascii=False, indent=2) + "\n"


def resource_estimate(spec: dict[str, Any], image_root: Path | None = None, *, resources: ProjectAssets | None = None) -> dict[str, int]:
    """Conservative, platform-neutral delivery budget (no board assumptions)."""
    project = normalize_project(spec)
    widgets = [widget for page in project["pages"] for widget in page.get("widgets", [])]
    assets = {normalize_asset_name(name) for _, _, name in iter_asset_refs(project)}
    if resources is not None and image_root is not None:
        raise TypeError("pass either resources or image_root, not both")
    resources = resources or ProjectAssets(image_root.absolute() if image_root is not None else None)
    asset_bytes = sum(path.stat().st_size for name in assets if (path := resources.resolve(name)) is not None)
    # Object struct sizes are LVGL-config dependent; count is the reliable
    # portable input to a target-side RAM budget rather than a false byte value.
    return {"object_count": len(widgets) + len(project["pages"]), "asset_count": len(assets), "asset_bytes": asset_bytes, "font_character_count": len({char for page in project["pages"] for widget in page.get("widgets", []) for char in str(widget.get("text", ""))})}


def delivery_cmake(project: dict[str, Any]) -> str:
    """Portable LVGL library; consumers provide LVGL and any board port."""
    pages = "\n    ".join(f"pages/page_{page['name']}.c" for page in project["pages"])
    components = "\n    ".join(f"components/comp_{component['name']}.c" for component in project.get("components", []))
    if project["framework"] == "lvgl":
        entries = [components] if components else []
        entries.extend(f"dependencies/lvgl_assets/{symbol}.c" for symbol in sorted({image_symbol(name) for _, _, name in iter_asset_refs(project)}))
        components = "\n    ".join(entries)
    return f'''cmake_minimum_required(VERSION 3.20)
project({project.get("project", "ui_project")} C)

# This package deliberately has no display, input or board dependency.
add_library(ui_generated STATIC
    {pages}
    router/ui_router.c
    {components}
)
target_include_directories(ui_generated PUBLIC
    ${{CMAKE_CURRENT_SOURCE_DIR}}/pages
    ${{CMAKE_CURRENT_SOURCE_DIR}}/components
    ${{CMAKE_CURRENT_SOURCE_DIR}}/router
)
target_link_libraries(ui_generated PUBLIC lvgl::lvgl)
'''


def _append_board_scaffold(project: dict[str, Any], out: Path, paths: list[Path], *, board_target: str | None, api: int) -> list[Path]:
    from codegen.board_scaffolds import emit_board_scaffold, normalize_board_target
    target = normalize_board_target(board_target or project.get("board_target"))
    if target == "generic_cmake":
        return paths
    extra = emit_board_scaffold(project, out, paths, board_target=target, api_version=api)
    if not extra:
        return paths
    merged = list(paths) + extra
    manifest_path = out / "ui_manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["board_target"] = target
        files = list(manifest.get("generated_files") or [])
        for item in extra:
            rel = item.relative_to(out).as_posix()
            if rel not in files:
                files.append(rel)
        manifest["generated_files"] = files
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return merged


def generate_project(spec: dict[str, Any], out: Path, preserve: bool = False, embed_lvgl_font: bool = False, live_preview: bool = False, *, generator_api_version: int | str | None = None, resources: ProjectAssets | None = None, board_target: str | None = None) -> list[Path]:
    from domain.display_profile import project_for_display
    project = normalize_project(spec)
    validate_project(project)
    api = resolve_generation_target(project, generator_api_version)
    if project.get("framework") == "lvgl" and api == 3:
        from codegen.v3.generate_v3 import generate_v3
        paths = generate_v3(project, out, preserve_user=True, live_preview=live_preview, embed_lvgl_font=embed_lvgl_font, resources=resources)
        return _append_board_scaffold(project, out, paths, board_target=board_target, api=api)
    if project.get("framework") == "lvgl" and api >= 4:
        from codegen.v4.generate_v4 import generate_v4
        paths = generate_v4(project, out, preserve_user=True, live_preview=live_preview, embed_lvgl_font=embed_lvgl_font, resources=resources)
        return _append_board_scaffold(project, out, paths, board_target=board_target, api=api)
    if project.get("framework") == "lvgl" and api >= 2:
        from codegen.generate_v2 import generate_v2
        paths = generate_v2(project, out, preserve_user=True, live_preview=live_preview, embed_lvgl_font=embed_lvgl_font, resources=resources)
        return _append_board_scaffold(project, out, paths, board_target=board_target, api=api)
    return _generate_project_v1(project_for_display(project), out, preserve=preserve, embed_lvgl_font=embed_lvgl_font, live_preview=live_preview, resources=resources)


def _generate_project_v1(project: dict[str, Any], out: Path, preserve: bool = False, embed_lvgl_font: bool = False, live_preview: bool = False, *, resources: ProjectAssets | None = None) -> list[Path]:
    dependencies = materialize_dependencies(project, out, resources=resources)
    out.mkdir(parents=True, exist_ok=True)
    suffixes = ("h", "cpp") if project["framework"] == "qt" else ("h", "c")
    page_dir = out / "pages"
    component_dir = out / "components"
    router_dir = out / "router"
    paths = []
    for page in project["pages"]:
        page_spec = _project_page_spec(project, page)
        font_header = "../dependencies/fonts/ui_project_font.h" if embed_lvgl_font and project["framework"] == "lvgl" else None
        header, source = (qt_code(page_spec, True) if project["framework"] == "qt" else lvgl_code(page_spec, True, font_header, live_preview))
        for content, suffix in ((header, suffixes[0]), (source, suffixes[1])):
            path = page_dir / f"page_{page['name']}.{suffix}"
            if preserve and path.exists():
                content = preserve_regions(path.read_text(encoding="utf-8"), content)
            _write_if_changed(path, content)
            paths.append(path)
    _remove_stale_generated(page_dir, {f"page_{page['name']}" for page in project["pages"]}, suffixes)
    router_header, router_source = _qt_router_code(project) if project["framework"] == "qt" else _lvgl_router_code(project)
    for content, suffix in ((router_header, suffixes[0]), (router_source, suffixes[1])):
        path = router_dir / f"ui_router.{suffix}"
        if preserve and path.exists():
            content = preserve_regions(path.read_text(encoding="utf-8"), content)
        _write_if_changed(path, content)
        paths.append(path)
    for component in project.get("components", []):
        comp_header, comp_source = component_code(project, component)
        for content, suffix in ((comp_header, suffixes[0]), (comp_source, suffixes[1])):
            path = component_dir / f"comp_{component['name']}.{suffix}"
            if preserve and path.exists():
                content = preserve_regions(path.read_text(encoding="utf-8"), content)
            _write_if_changed(path, content)
            paths.append(path)
    _remove_stale_generated(component_dir, {f"comp_{component['name']}" for component in project.get("components", [])}, suffixes)
    manifest = out / "ui_manifest.json"
    cmake = out / "CMakeLists.txt"
    _write_if_changed(manifest, delivery_manifest(project))
    _write_if_changed(cmake, delivery_cmake(project))
    if project.get("translations"):
        _write_if_changed(out / "ui_strings.json", json.dumps(project["translations"], ensure_ascii=False, indent=2) + "\n")
    return paths + dependencies


def generate(spec: dict[str, Any], out: Path, preserve: bool = False, embed_lvgl_font: bool = False, live_preview: bool = False, *, generator_api_version: int | str | None = None, resources: ProjectAssets | None = None, board_target: str | None = None) -> list[Path]:
    if is_project_spec(spec) or "display_target" in spec or "image_variants" in spec:
        return generate_project(spec, out, preserve, embed_lvgl_font, live_preview, generator_api_version=generator_api_version, resources=resources, board_target=board_target)
    project = normalize_project(spec)
    api = resolve_generation_target(project, generator_api_version)
    if project.get("framework") == "lvgl" and api == 3:
        from codegen.v3.generate_v3 import generate_v3
        paths = generate_v3(project, out, preserve_user=True, live_preview=live_preview, embed_lvgl_font=embed_lvgl_font, resources=resources)
        return _append_board_scaffold(project, out, paths, board_target=board_target, api=api)
    if project.get("framework") == "lvgl" and api >= 4:
        from codegen.v4.generate_v4 import generate_v4
        paths = generate_v4(project, out, preserve_user=True, live_preview=live_preview, embed_lvgl_font=embed_lvgl_font, resources=resources)
        return _append_board_scaffold(project, out, paths, board_target=board_target, api=api)
    if project.get("framework") == "lvgl" and api >= 2:
        from codegen.generate_v2 import generate_v2
        paths = generate_v2(project, out, preserve_user=True, live_preview=live_preview, embed_lvgl_font=embed_lvgl_font, resources=resources)
        return _append_board_scaffold(project, out, paths, board_target=board_target, api=api)
    # Legacy single-page flat layout (Qt / LVGL 8).
    validate_spec(spec)
    # Flat v1 still permits source-only delivery after CLI's non-strict warning.
    dependencies = materialize_dependencies(project, out, resources=resources, allow_missing=True)
    out.mkdir(parents=True, exist_ok=True)
    font_header = "dependencies/fonts/ui_project_font.h" if embed_lvgl_font and spec["framework"] == "lvgl" else None
    header, source = qt_code(spec) if spec["framework"] == "qt" else lvgl_code(spec, font_header=font_header, live_preview=live_preview)
    suffixes = ("h", "cpp") if spec["framework"] == "qt" else ("h", "c")
    paths = []
    for content, suffix in ((header, suffixes[0]), (source, suffixes[1])):
        path = out / f"{spec['page']}.{suffix}"
        if preserve and path.exists():
            content = preserve_regions(path.read_text(encoding="utf-8"), content)
        _write_if_changed(path, content)
        paths.append(path)
    component_suffixes = ("h", "cpp") if spec["framework"] == "qt" else ("h", "c")
    for component in spec.get("components", []):
        comp_header, comp_source = component_code(spec, component)
        for content, suffix in ((comp_header, component_suffixes[0]), (comp_source, component_suffixes[1])):
            path = out / f"comp_{component['name']}.{suffix}"
            if preserve and path.exists():
                content = preserve_regions(path.read_text(encoding="utf-8"), content)
            _write_if_changed(path, content)
            paths.append(path)
    return paths + dependencies


def sync(source: Path, output: Path) -> None:
    text = source.read_text(encoding="utf-8")
    header_text = ""
    header_path = source.with_suffix(".h")
    if header_path.exists():
        header_text = header_path.read_text(encoding="utf-8")
    widgets_by_id: dict[str, dict[str, Any]] = {}
    if source.suffix == ".cpp":
        type_map = {"QLabel": "label", "QPushButton": "button", "QSlider": "slider", "QWidget": "container"}
        for match in re.finditer(r"(\w+)_\s*=\s*new\s+(Q\w+)\(this\)", text):
            widgets_by_id[match.group(1)] = {"id": match.group(1), "type": type_map.get(match.group(2), "container")}
        for match in re.finditer(r"(\w+)_\s*=\s*new\s+(\w+Component)\(this,\s*\d+,\s*\d+\)", text):
            class_name = match.group(2)
            names = re.findall(r'#include\s+"comp_([A-Za-z_][A-Za-z0-9_]*)\.h"', text)
            fallback = re.sub(r"Component$", "", class_name)
            fallback = re.sub(r"(?<!^)(?=[A-Z])", "_", fallback).lower()
            component = next((name for name in names if component_class(name) == class_name), fallback)
            widgets_by_id[match.group(1)] = {"id": match.group(1), "type": "component", "component": component}
        for match in re.finditer(r"(\w+)_?->setPixmap\(QPixmap\(\":/images/(.*?)\"\)\)", text):
            wid = match.group(1).rstrip("_")
            widget = widgets_by_id.setdefault(wid, {"id": wid, "type": "image"})
            widget.update(type="image", asset=match.group(2))
        for match in re.finditer(r"(\w+)_->setProperty\(\"text\",\s*QStringLiteral\(\"(.*?)\"\)\)", text):
            if match.group(1) in widgets_by_id:
                widgets_by_id[match.group(1)]["text"] = match.group(2)
        for match in re.finditer(r"(\w+)_?->setGeometry\((-?\d+),\s*(-?\d+),\s*(\d+),\s*(\d+)\)", text):
            wid, x, y, width, height = match.groups()
            widgets_by_id.setdefault(wid.rstrip("_"), {"id": wid.rstrip("_"), "type": "container"}).update(x=int(x), y=int(y), width=int(width), height=int(height))
    else:
        type_map = {
            "lv_label_create": "label", "lv_btn_create": "button", "lv_button_create": "button",
            "lv_slider_create": "slider", "lv_img_create": "image", "lv_image_create": "image",
            "lv_obj_create": "container",
        }
        creators = {match.group(1): type_map.get(match.group(2), "container") for match in re.finditer(r"(\w+)\s*=\s*(lv_\w+_create)\(page\)", text)}
        for wid, typ in creators.items():
            widgets_by_id[wid] = {"id": wid, "type": typ}
        for match in re.finditer(r"(\w+)\s*=\s*comp_(\w+)_create\(page,\s*\d+,\s*\d+\)", text):
            widgets_by_id[match.group(1)] = {"id": match.group(1), "type": "component", "component": match.group(2)}
        for match in re.finditer(r"lv_label_set_text\((\w+),\s*\"(.*?)\"\)", text):
            if match.group(1) in widgets_by_id:
                widgets_by_id[match.group(1)]["text"] = match.group(2)
        asset_metadata = {}
        for match in re.finditer(r'#define\s+UI_ASSET_(ui_img_[A-Za-z0-9_]+)\s+("(?:\\.|[^"\\])*")', text):
            try:
                asset_metadata[match.group(1)] = json.loads(match.group(2))
            except json.JSONDecodeError:
                continue
        for match in re.finditer(r"lv_(?:img|image)_set_src\((\w+),\s*&(ui_img_[A-Za-z0-9_]+)\)", text):
            if match.group(1) in widgets_by_id:
                asset = asset_metadata.get(match.group(2))
                widgets_by_id[match.group(1)].update(type="image")
                if asset:
                    widgets_by_id[match.group(1)]["asset"] = asset
        for match in re.finditer(r"lv_obj_set_pos\((\w+),\s*(-?\d+),\s*(-?\d+)\)\s*;\s*lv_obj_set_size\(\1,\s*(\d+),\s*(\d+)\)", text):
            wid, x, y, width, height = match.groups()
            widgets_by_id.setdefault(wid, {"id": wid, "type": "container"}).update(x=int(x), y=int(y), width=int(width), height=int(height))
        # The v1 view keeps the public widget member even when its backing
        # static needs a different name to avoid shadowing an image symbol.
        for member, variable in re.findall(r"\bview->(\w+) = (\w+);", text):
            if variable != member and variable in widgets_by_id and member not in widgets_by_id:
                widgets_by_id[variable]["id"] = member
    widgets = list(widgets_by_id.values())
    output.parent.mkdir(parents=True, exist_ok=True)
    framework = "qt" if source.suffix == ".cpp" else "lvgl"
    version_match = re.search(r"// Target (Qt|LVGL) version:\s*([0-9]+)", text + "\n" + header_text)
    version_key = "qt_version" if version_match and version_match.group(1) == "Qt" else "lvgl_version"
    version_data = {version_key: version_match.group(2)} if version_match else {}
    if source.stem.startswith("page_"):
        page_name = source.stem[len("page_"):]
        result = {"project": output.stem, "framework": framework, **version_data, "screen": {"width": 320, "height": 240}, "initial_page": page_name, "pages": [{"name": page_name, "widgets": widgets}]}
    else:
        result = {"page": source.stem, "framework": framework, **version_data, "widgets": widgets}
    _write_if_changed(output, json.dumps(result, ensure_ascii=False, indent=2) + "\n")


def compile_verify(source: Path, compiler: str | None, include_dirs: list[str] | None = None, defines: list[str] | None = None) -> int:
    """Run an explicitly selected compiler in syntax-only mode and report stderr."""
    import shutil
    import subprocess

    command = compiler or ("c++" if source.suffix in {".cc", ".cpp", ".cxx"} else "cc")
    executable = shutil.which(command) or (command if Path(command).exists() else None)
    if not executable:
        print(f"compiler not found: {command}")
        return 127
    include_dirs = include_dirs or []
    defines = defines or []
    is_msvc = Path(executable).stem.lower() in {"cl", "cl.exe"}
    if is_msvc:
        args = [executable, "/nologo", "/c", "/Zs"] + [f"/I{item}" for item in include_dirs] + [f"/D{item}" for item in defines] + [str(source)]
    else:
        args = [executable, "-fsyntax-only"] + [f"-I{item}" for item in include_dirs] + [f"-D{item}" for item in defines] + [str(source)]
    result = subprocess.run(args, capture_output=True, text=True)
    if result.stderr:
        print(result.stderr, end="")
        for diagnostic in parse_compile_diagnostics(result.stderr):
            location = diagnostic["file"] + ":" + str(diagnostic["line"])
            if diagnostic["column"] is not None:
                location += ":" + str(diagnostic["column"])
            print(f"diagnostic: {location}: {diagnostic['level']}: {diagnostic['message']}")
    print(f"compile-verify: {'PASS' if result.returncode == 0 else 'FAIL'}")
    return result.returncode


def parse_compile_diagnostics(log: str) -> list[dict[str, Any]]:
    """Extract common GCC/Clang and MSVC diagnostics for precise follow-up patches."""
    result = []
    pattern = re.compile(r"^(?P<file>.+?)(?:\((?P<msvc_line>\d+),(?P<msvc_col>\d+)\)|:(?P<line>\d+)(?::(?P<col>\d+))?):\s*(?:(?P<level>fatal error|error|warning)[: ]\s*)?(?P<message>.*)$", re.M | re.I)
    for match in pattern.finditer(log):
        line = match.group("line") or match.group("msvc_line")
        if not line:
            continue
        result.append({"file": match.group("file"), "line": int(line), "column": int(match.group("col") or match.group("msvc_col")) if (match.group("col") or match.group("msvc_col")) else None, "level": (match.group("level") or "error").lower(), "message": match.group("message").strip()})
    return result


_SOURCE_TOKENS = re.compile(
    r'//[^\n]*|/\*.*?\*/'                           # comments
    r"|'(?:\\.|[^'\\\n])*'"                         # character literals
    r'|R"(?P<delimiter>[^\s()\\]{0,16})\((?P<raw>.*?)\)(?P=delimiter)"'
    r'|"(?P<string>(?:\\.|[^"\\\n])*)"'
    r'|^[ \t]*#[ \t]*include[ \t]*<(?P<header>[^>\n]*)>',
    re.S | re.M,
)
_ABSOLUTE_PATH_PREFIX = re.compile(r"[A-Za-z]:[\\/]|/(?=\S)|\\\\")


def _source_verification_errors(source: Path) -> list[str]:
    text = source.read_text(encoding="utf-8")
    errors = []
    if text.count(BEGIN) != text.count(END):
        errors.append("GUI GENERATED markers are unbalanced")
    for begin, end, label in ((SLOT_BEGIN, SLOT_END, "USER SLOTS"), (CUSTOM_BEGIN, CUSTOM_END, "USER CUSTOM CODE")):
        if text.count(begin) != text.count(end):
            errors.append(f"{label} markers are unbalanced")
    # Inspect the start of path literals, not substrings in comments, Qt URLs,
    # or relative names such as "icons/home/logo.png".
    if any(_ABSOLUTE_PATH_PREFIX.match(token.group("string") or token.group("raw") or token.group("header") or "")
           for token in _SOURCE_TOKENS.finditer(text.replace("\\\n", ""))):
        errors.append("absolute filesystem path found in generated source")
    return errors


def verify_source(source: Path) -> int:
    """Static guardrail for generated markers and forbidden absolute assets."""
    errors = _source_verification_errors(source)
    if errors:
        for error in errors:
            print(f"verify: FAIL: {error}")
        return 1
    print("verify: PASS")
    return 0


def doctor() -> int:
    """Report local runtime/toolchain capabilities without changing the machine."""
    print(f"python: {sys.version.split()[0]}")
    try:
        from desktop.webview2_embed import detect_evergreen_webview2, host_executable_path
        host = host_executable_path()
        evergreen = detect_evergreen_webview2()
        if host.is_file() or evergreen:
            print(f"webview2: available ({evergreen or host})")
        else:
            print("webview2: missing")
    except Exception as exc:  # noqa: BLE001
        print(f"webview2: missing ({exc})")
    found = []
    for name in ("cl", "clang-cl", "clang", "gcc", "g++", "c++", "cc"):
        path = shutil.which(name)
        if path:
            found.append(f"{name}={path}")
    print("compilers: " + (", ".join(found) if found else "none"))
    print("static-verify: available")
    return 0


def _verify_staged_source(source: Path) -> int:
    errors = _source_verification_errors(source)
    for error in errors:
        print(f"verify: FAIL: {source.name}: {error}", file=sys.stderr)
    return 1 if errors else 0


def _publish_cli_project(args: argparse.Namespace) -> int:
    from application.project_changes import ChangeRejected, apply_change, plan_change
    from application.project_export import prepare_export
    from application.document_lifecycle import canonical_dsl_text
    from application.editor_core import ProjectDocument
    from infrastructure.publication import file_digest, publish_files, recover_publication
    from application.project_diagnostics import has_errors

    # Retain lexical path components: publication rejects reparse points
    # rather than silently following them into a different output tree.
    document_path, output = args.spec.absolute(), args.output.absolute()
    recover_publication(document=document_path, output=output)
    raw = document_path.read_bytes()
    base_digest = hashlib.sha256(raw).hexdigest()
    original = json.loads(raw.decode("utf-8"))
    validate_spec(original)
    document = ProjectDocument(original)
    tuning = args.command == "tune"
    candidate = copy.deepcopy(original) if tuning else original
    if tuning:
        for change in args.changes:
            set_property(candidate, change)

    resources = ProjectAssets(document_path.parent / "images")
    plan = plan_change(document, candidate, resources=resources,
                       missing_asset_level="error" if args.strict else "warning")
    for issue in plan.issues:
        stream = sys.stderr if issue.level == "error" else sys.stdout
        print(f"{issue.level}: {issue.message}", file=stream)
    if has_errors(plan.issues):
        return 1
    transaction = apply_change(document, plan)
    spec = document.spec

    def guard() -> None:
        if file_digest(document_path) != base_digest:
            raise ChangeRejected(f"input project changed during export: {args.spec}")

    with prepare_export(output, spec, emit=lambda staging: generate(spec, staging, preserve=True, resources=resources),
                        verify=_verify_staged_source) as prepared:
        if document_path in prepared.files or document_path in prepared.paths:
            raise ChangeRejected(f"generated output overlaps the input project: {args.spec}")
        files = dict(prepared.files)
        if tuning and transaction is not None:
            files[document_path] = (base_digest, canonical_dsl_text(spec).encode("utf-8"))
        publish_files(files, document=document_path, output=output, guard=guard)
        for path in prepared.paths:
            print(args.output / path.relative_to(output))
    return 0


def _migrate_cli_assets(args: argparse.Namespace) -> int:
    from application.project_assets import legacy_candidates, migrate_legacy_assets
    from infrastructure.publication import recover_publication

    document_path = args.spec.absolute()
    if args.apply:
        recover_publication(document=document_path)
    spec = json.loads(document_path.read_text(encoding="utf-8"))
    validate_spec(spec)
    resources = ProjectAssets(document_path.parent / "images")
    candidates = legacy_candidates(spec, resources)
    for row in candidates:
        print(f"{row['source']} -> images/{row['asset']}")
    if args.apply and candidates:
        migrate_legacy_assets(spec, resources, candidates)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Native Qt/LVGL UI productivity tool")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate"); gen.add_argument("spec", type=Path); gen.add_argument("-o", "--output", type=Path, required=True)
    gen.add_argument("--strict", action="store_true", help="将缺失图片等资源问题升级为错误并阻断生成")
    tune = sub.add_parser("tune"); tune.add_argument("spec", type=Path); tune.add_argument("--set", dest="changes", action="append", required=True); tune.add_argument("-o", "--output", type=Path, required=True)
    tune.add_argument("--strict", action="store_true", help="将缺失图片等资源问题升级为错误并阻断生成")
    migrate = sub.add_parser("migrate-assets", help="列出可从旧共享目录显式迁入的图片")
    migrate.add_argument("spec", type=Path)
    migrate.add_argument("--apply", action="store_true", help="确认将列出的图片复制到工程 images 目录")
    syn = sub.add_parser("sync"); syn.add_argument("source", type=Path); syn.add_argument("-o", "--output", type=Path, required=True)
    comp = sub.add_parser("compile-verify"); comp.add_argument("source", type=Path); comp.add_argument("--compiler"); comp.add_argument("-I", "--include-dir", action="append", default=[]); comp.add_argument("-D", "--define", action="append", default=[])
    ver = sub.add_parser("verify"); ver.add_argument("source", type=Path)
    sub.add_parser("doctor")
    args = parser.parse_args()
    try:
        if args.command == "sync":
            sync(args.source, args.output)
            print(args.output)
            return 0
        if args.command == "compile-verify":
            return compile_verify(args.source, args.compiler, args.include_dir, args.define)
        if args.command == "verify":
            return verify_source(args.source)
        if args.command == "doctor":
            return doctor()
        if args.command == "migrate-assets":
            return _migrate_cli_assets(args)
        return _publish_cli_project(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
