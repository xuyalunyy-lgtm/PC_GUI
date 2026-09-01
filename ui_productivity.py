#!/usr/bin/env python3
"""Zero-dependency native Qt/LVGL UI generator and tuner."""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

BEGIN = "/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */"
END = "/* --- GUI GENERATED CODE END --- */"
SLOT_BEGIN = "/* === USER SLOTS BEGIN === */"
SLOT_END = "/* === USER SLOTS END === */"
LIFECYCLE_BEGIN = "/* === USER PAGE LIFECYCLE BEGIN === */"
LIFECYCLE_END = "/* === USER PAGE LIFECYCLE END === */"
CUSTOM_BEGIN = "/* === USER CUSTOM CODE VIA AGENT BEGIN === */"
CUSTOM_END = "/* === USER CUSTOM CODE VIA AGENT END === */"


def load_spec(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_spec(data)
    return data


def is_project_spec(data: dict[str, Any]) -> bool:
    return isinstance(data, dict) and isinstance(data.get("pages"), list)


def normalize_project(data: dict[str, Any]) -> dict[str, Any]:
    """Return the project form while keeping legacy page specs readable."""
    if is_project_spec(data):
        return copy.deepcopy(data)
    return {
        "project": str(data.get("page", "project")),
        "framework": data.get("framework"),
        "qt_version": str(data.get("qt_version", "6")),
        "lvgl_version": str(data.get("lvgl_version", "8")),
        "screen": copy.deepcopy(data.get("screen", {"width": 320, "height": 240})),
        "initial_page": str(data.get("page", "main")),
        "components": copy.deepcopy(data.get("components", [])),
        "pages": [{"name": data.get("page", "main"), "widgets": copy.deepcopy(data.get("widgets", []))}],
        "_legacy": True,
    }


def _validate_event(widget: dict[str, Any], event: Any, page_names: set[str]) -> None:
    if not isinstance(event, dict) or event.get("action") not in {"navigate", "back"}:
        raise ValueError(f"{widget.get('id')}.events.clicked must use navigate or back")
    if event.get("action") == "navigate":
        target = event.get("page")
        if not isinstance(target, str) or target not in page_names:
            raise ValueError(f"{widget.get('id')} navigates to unknown page: {target}")


def validate_project(data: dict[str, Any]) -> None:
    if not isinstance(data, dict) or not is_project_spec(data):
        raise ValueError("project spec must contain a pages array")
    if data.get("framework") not in {"qt", "lvgl"}:
        raise ValueError("framework must be 'qt' or 'lvgl'")
    if str(data.get("qt_version", "6")) not in {"5", "6"}:
        raise ValueError("qt_version must be '5' or '6'")
    if str(data.get("lvgl_version", "8")) not in {"8", "9"}:
        raise ValueError("lvgl_version must be '8' or '9'")
    for key in ("width", "height"):
        if not isinstance(data.get("screen", {}).get(key), (int, float)) or data["screen"][key] <= 0:
            raise ValueError(f"screen.{key} must be a positive number")
    page_names = set()
    for page in data["pages"]:
        name = page.get("name") if isinstance(page, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError("each page name must be a valid identifier")
        if name in page_names:
            raise ValueError(f"duplicate page name: {name}")
        page_names.add(name)
    initial = data.get("initial_page")
    if not isinstance(initial, str) or initial not in page_names:
        raise ValueError(f"initial_page must reference an existing page: {initial}")
    base = {"framework": data["framework"], "screen": data["screen"], "components": data.get("components", [])}
    for page in data["pages"]:
        page_data = {**base, "page": page["name"], "widgets": page.get("widgets", [])}
        validate_spec(page_data)
        for widget in page_data["widgets"]:
            events = widget.get("events", {})
            if events:
                if not isinstance(events, dict):
                    raise ValueError(f"{widget['id']}.events must be an object")
                if "clicked" in events:
                    _validate_event(widget, events["clicked"], page_names)


def validate_spec(data: dict[str, Any]) -> None:
    if not isinstance(data, dict):
        raise ValueError("spec must be an object")
    if is_project_spec(data):
        validate_project(data)
        return
    if data.get("framework") not in {"qt", "lvgl"}:
        raise ValueError("framework must be 'qt' or 'lvgl'")
    if str(data.get("qt_version", "6")) not in {"5", "6"}:
        raise ValueError("qt_version must be '5' or '6'")
    if str(data.get("lvgl_version", "8")) not in {"8", "9"}:
        raise ValueError("lvgl_version must be '8' or '9'")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(data.get("page", ""))):
        raise ValueError("page must be a valid C/C++ identifier")
    if not isinstance(data.get("widgets", []), list):
        raise ValueError("widgets must be an array")
    screen = data.get("screen", {"width": 320, "height": 240})
    if not isinstance(screen, dict):
        raise ValueError("screen must be an object")
    for key in ("width", "height"):
        if not isinstance(screen.get(key), (int, float)) or screen[key] <= 0:
            raise ValueError(f"screen.{key} must be a positive number")
    allowed = {"label", "button", "slider", "image", "container", "custom_container", "component"}
    style_colors = {"bg_color", "text_color", "border_color", "indicator_color", "knob_color"}
    style_numbers = {"border_width": (0, 255), "radius": (0, 32767), "opa": (0, 255), "pad_all": (0, 32767)}
    ids = set()
    image_symbols = set()
    for widget in data["widgets"]:
        wid = widget.get("id")
        if not isinstance(wid, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", wid):
            raise ValueError("each widget id must be a valid identifier")
        if wid in ids:
            raise ValueError(f"duplicate widget id: {wid}")
        ids.add(wid)
        if widget.get("type") not in allowed:
            raise ValueError(f"unsupported widget type: {widget.get('type')}")
        if widget.get("type") == "component" and not widget.get("component"):
            raise ValueError(f"{wid} of type component requires a component name")
        if "component" in widget and not isinstance(widget["component"], str):
            raise ValueError(f"{wid}.component must be a string")
        if widget.get("type") == "image":
            asset = widget.get("asset")
            if not isinstance(asset, str) or not asset or Path(asset).is_absolute() or ".." in Path(asset).parts:
                raise ValueError(f"{wid}.asset must be a relative asset path")
            symbol = "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(asset).stem)
            if symbol in image_symbols:
                raise ValueError(f"duplicate LVGL image symbol: {symbol}")
            image_symbols.add(symbol)
            image_align = widget.get("image_align", "contain")
            if image_align not in {"contain", "stretch", "cover", "center"}:
                raise ValueError(f"{wid}.image_align must be contain, stretch, cover, or center")
        if widget.get("type") == "slider":
            minimum = widget.get("min_value", 0)
            maximum = widget.get("max_value", 100)
            value = widget.get("value", minimum)
            if not all(isinstance(item, (int, float)) for item in (minimum, maximum, value)) or minimum > maximum or not minimum <= value <= maximum:
                raise ValueError(f"{wid} slider range/value is invalid")
        style = widget.get("style", {})
        if not isinstance(style, dict):
            raise ValueError(f"{wid}.style must be an object")
        unsupported_style = set(style) - style_colors - set(style_numbers)
        if unsupported_style:
            raise ValueError(f"{wid}.style has unsupported properties: {', '.join(sorted(unsupported_style))}")
        for key in style_colors:
            if key in style and (not isinstance(style[key], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", style[key])):
                raise ValueError(f"{wid}.style.{key} must be a #RRGGBB color")
        for key, (minimum, maximum) in style_numbers.items():
            if key in style and (not isinstance(style[key], int) or not minimum <= style[key] <= maximum):
                raise ValueError(f"{wid}.style.{key} must be an integer from {minimum} to {maximum}")
        for key in ("x", "y", "width", "height"):
            if not isinstance(widget.get(key, 0), (int, float)):
                raise ValueError(f"{wid}.{key} must be numeric")
        if widget.get("width", 0) < 0 or widget.get("height", 0) < 0:
            raise ValueError(f"{wid} dimensions cannot be negative")
        if "scrollable" in widget:
            if widget.get("type") not in {"container", "custom_container"}:
                raise ValueError(f"{wid}.scrollable is only valid on containers")
            if not isinstance(widget.get("scrollable"), bool):
                raise ValueError(f"{wid}.scrollable must be a boolean")
    _validate_widget_parents(data["widgets"])
    components = data.get("components", [])
    if not isinstance(components, list):
        raise ValueError("components must be an array")
    component_names = set()
    for component in components:
        name = component.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError("each component name must be a valid identifier")
        if name in component_names:
            raise ValueError(f"duplicate component name: {name}")
        component_names.add(name)
        for key in ("width", "height"):
            if not isinstance(component.get(key, 0), (int, float)) or component.get(key, 0) < 0:
                raise ValueError(f"{name}.{key} must be a non-negative number")
    for widget in data["widgets"]:
        if "component" in widget and widget["component"] not in component_names:
            raise ValueError(f"{widget['id']} references unknown component: {widget['component']}")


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


CONTAINER_TYPES = frozenset({"container", "custom_container"})


def widget_parent_id(widget: dict[str, Any] | None) -> str:
    if not widget:
        return ""
    parent = widget.get("parent")
    if not isinstance(parent, str) or not parent.strip():
        return ""
    return parent


def widgets_by_id(widgets: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(widget.get("id")): widget for widget in widgets if widget.get("id")}


def ordered_widgets(widgets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parents before children; sibling order follows the original list."""
    children: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for widget in widgets:
        parent = widget_parent_id(widget)
        if parent:
            children.setdefault(parent, []).append(widget)
        else:
            roots.append(widget)
    result: list[dict[str, Any]] = []

    def walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            result.append(node)
            walk(children.get(str(node.get("id")), []))

    walk(roots)
    if len(result) != len(widgets):
        seen = {id(item) for item in result}
        result.extend(item for item in widgets if id(item) not in seen)
    return result


def widget_abs_xy(widget: dict[str, Any], widgets: list[dict[str, Any]]) -> tuple[int, int]:
    by_id = widgets_by_id(widgets)
    x, y = int(widget.get("x", 0)), int(widget.get("y", 0))
    seen: set[str] = set()
    parent = widget_parent_id(widget)
    while parent and parent not in seen:
        seen.add(parent)
        node = by_id.get(parent)
        if node is None:
            break
        x += int(node.get("x", 0))
        y += int(node.get("y", 0))
        parent = widget_parent_id(node)
    return x, y


def descendant_ids(widget_id: str, widgets: list[dict[str, Any]]) -> set[str]:
    ids = {widget_id}
    changed = True
    while changed:
        changed = False
        for widget in widgets:
            wid = str(widget.get("id", ""))
            if wid and widget_parent_id(widget) in ids and wid not in ids:
                ids.add(wid)
                changed = True
    return ids


def _validate_widget_parents(widgets: list[dict[str, Any]]) -> None:
    by_id = widgets_by_id(widgets)
    for widget in widgets:
        wid = str(widget.get("id", ""))
        parent = widget.get("parent")
        if parent is None or parent == "":
            continue
        if not isinstance(parent, str):
            raise ValueError(f"{wid}.parent must be a widget id")
        if parent == wid:
            raise ValueError(f"{wid} cannot parent itself")
        if parent not in by_id:
            raise ValueError(f"{wid} parent does not exist: {parent}")
        if by_id[parent].get("type") not in CONTAINER_TYPES:
            raise ValueError(f"{wid} parent must be a container")
        seen: set[str] = set()
        current = parent
        while current:
            if current == wid or current in seen:
                raise ValueError(f"{wid} parent cycle")
            seen.add(current)
            current = widget_parent_id(by_id.get(current))


def wname(widget: dict[str, Any]) -> str:
    return str(widget.get("id", "widget"))


def component_class(name: str) -> str:
    return "".join(part.title() for part in name.split("_")) + "Component"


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
        wid = wname(w)
        parent_expr = f"{widget_parent_id(w)}_" if widget_parent_id(w) else "this"
        if w.get("component"):
            args = ", ".join(str(int(w.get(k, 0))) for k in ("width", "height"))
            lines.append(f"    {wid}_ = new {qtype(w)}({parent_expr}, {args});")
        else:
            constructor = f"new {qtype(w)}(Qt::Horizontal, {parent_expr})" if w.get("type") == "slider" else f"new {qtype(w)}({parent_expr})"
            lines.append(f"    {wid}_ = {constructor};")
        lines.append(f"    {wid}_->setObjectName(\"{wid}\");")
        if "text" in w:
            lines.append(f"    {wid}_->setProperty(\"text\", QStringLiteral({json.dumps(str(w['text']))}));")
        if w.get("type") == "image":
            if Path(str(w["asset"])).suffix.lower() == ".gif":
                lines += [f"    {wid}_movie_ = new QMovie(QStringLiteral(\":/images/{w['asset']}\"), QByteArray(), {wid}_);", f"    {wid}_->setMovie({wid}_movie_);", f"    {wid}_movie_->start();"]
            else:
                lines.append(f"    {wid}_->setPixmap(QPixmap(\":/images/{w['asset']}\"));")
        geom = ", ".join(str(int(w.get(k, 0))) for k in ("x", "y", "width", "height"))
        lines.append(f"    {wid}_->setGeometry({geom});")
        if w.get("type") == "custom_container":
            lines += [f"    {CUSTOM_BEGIN}", f"    {CUSTOM_END}"]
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


def c_utf8_string(value: str) -> str:
    """Return a C string literal with explicit UTF-8 bytes for LVGL."""
    encoded = str(value).encode("utf-8")
    parts = []
    for byte in encoded:
        if 0x20 <= byte <= 0x7E and byte not in (0x22, 0x5C):
            parts.append(chr(byte))
        elif byte == 0x22:
            parts.append('\\"')
        elif byte == 0x5C:
            parts.append('\\\\')
        elif byte == 0x0A:
            parts.append('\\n')
        elif byte == 0x0D:
            parts.append('\\r')
        elif byte == 0x09:
            parts.append('\\t')
        else:
            parts.append(f"\\x{byte:02X}")
    return '"' + "".join(parts) + '"'


def _main_style_items(style: dict[str, Any]) -> tuple[tuple[str, Any], ...]:
    """Return hashable MAIN-part style items used for shared lv_style_t pooling."""
    keys = ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all")
    return tuple((key, style[key]) for key in keys if key in style)


def lvgl_code(spec: dict[str, Any], with_router: bool = False, font_header: str | None = None, live_preview: bool = False) -> tuple[str, str]:
    page = spec["page"]
    component_includes = "\n".join(f'#include "comp_{w["component"]}.h"' for w in spec["widgets"] if w.get("component"))
    declarations = "\n".join(f"    lv_obj_t *{wname(w)} = NULL;" for w in spec["widgets"])
    lvgl_version = str(spec.get("lvgl_version", "8"))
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
        if not isinstance(style, dict) or not style:
            return []
        result = []
        items = _main_style_items(style)
        if items:
            result.append(f"    lv_obj_add_style({widget_id}, &{pooled_styles[items]}, LV_PART_MAIN);")
        if widget.get("type") == "slider":
            if "indicator_color" in style:
                result.append(f"    lv_obj_set_style_bg_color({widget_id}, lv_color_hex({color_hex(style['indicator_color'])}), LV_PART_INDICATOR);")
            if "knob_color" in style:
                result.append(f"    lv_obj_set_style_bg_color({widget_id}, lv_color_hex({color_hex(style['knob_color'])}), LV_PART_KNOB);")
        return result
    image_declarations = []
    for w in spec["widgets"]:
        if w.get("type") == "image":
            symbol = "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(w["asset"]).stem)
            image_declarations.extend([
                f"#define UI_ASSET_{symbol} {json.dumps(str(w['asset']))}",
                f"{image_declare}({symbol});",
            ])
    lines = []
    # A container has two LVGL objects: a styled visual frame and an unstyled
    # layout host. Children use the host so their DSL coordinates always start
    # at the outer container origin, regardless of visual padding.
    layout_parents: dict[str, str] = {}
    router_callbacks = []
    for w in ordered_widgets(spec["widgets"]):
        wid = wname(w)
        parent_id = widget_parent_id(w)
        parent_c = layout_parents.get(parent_id, parent_id or "page")
        is_animated_gif = lvgl_version == "9" and w.get("type") == "image" and Path(str(w.get("asset", ""))).suffix.lower() == ".gif"
        if w.get("type") == "container":
            frame = f"{wid}__visual"
            lines += [
                f"    lv_obj_t *{frame} = lv_obj_create({parent_c});",
                f"    lv_obj_set_pos({frame}, {int(w.get('x', 0))}, {int(w.get('y', 0))});",
                f"    lv_obj_set_size({frame}, {int(w.get('width', 0))}, {int(w.get('height', 0))});",
                f"    lv_obj_remove_flag({frame}, LV_OBJ_FLAG_SCROLLABLE);",
                f"    lv_obj_set_scrollbar_mode({frame}, LV_SCROLLBAR_MODE_OFF);",
                f"    {wid} = lv_obj_create({parent_c});",
                f"    lv_obj_remove_style_all({wid});",
                f"    lv_obj_set_pos({wid}, {int(w.get('x', 0))}, {int(w.get('y', 0))});",
                f"    lv_obj_set_size({wid}, {int(w.get('width', 0))}, {int(w.get('height', 0))});",
                f"    lv_obj_set_style_pad_all({wid}, 0, LV_PART_MAIN);",
            ]
            layout_parents[str(w.get("id"))] = wid
            if w.get("scrollable"):
                lines += [f"    lv_obj_add_flag({wid}, LV_OBJ_FLAG_SCROLLABLE);", f"    lv_obj_set_scrollbar_mode({wid}, LV_SCROLLBAR_MODE_AUTO);"]
            else:
                lines += [f"    lv_obj_remove_flag({wid}, LV_OBJ_FLAG_SCROLLABLE);", f"    lv_obj_set_scrollbar_mode({wid}, LV_SCROLLBAR_MODE_OFF);"]
            lines.extend(style_lines(frame, w))
            if live_preview:
                lines += [f'    ui_live_register("{wid}", {wid});', f'    ui_live_register("{wid}__visual", {frame});']
            continue
        if w.get("component"):
            creator = f"comp_{w['component']}_create"
            lines.append(f"    {wid} = {creator}({parent_c}, {int(w.get('width', 0))}, {int(w.get('height', 0))});")
        else:
            button_creator = "lv_btn_create" if lvgl_version == "8" else "lv_button_create"
            creator = "lv_gif_create" if is_animated_gif else {"label": "lv_label_create", "button": button_creator, "slider": "lv_slider_create", "image": image_creator, "container": "lv_obj_create", "custom_container": "lv_obj_create", "component": "lv_obj_create"}.get(w.get("type"), "lv_obj_create")
            lines.append(f"    {wid} = {creator}({parent_c});")
        lines += [f"    lv_obj_set_pos({wid}, {int(w.get('x', 0))}, {int(w.get('y', 0))});", f"    lv_obj_set_size({wid}, {int(w.get('width', 0))}, {int(w.get('height', 0))});"]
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
            lines.append(f"    lv_label_set_text({wid}, {c_utf8_string(str(w['text']))});")
        if w.get("type") == "button" and "text" in w:
            # LVGL buttons are containers.  Unlike the Tk preview, they do not
            # render a widget-level text property, so create a centered label
            # child for the button caption.
            lines += [
                "    {",
                f"        lv_obj_t *{wid}_label = lv_label_create({wid});",
                f"        lv_label_set_text({wid}_label, {c_utf8_string(str(w['text']))});",
                f"        lv_obj_center({wid}_label);",
                "    }",
            ]
        if w.get("type") == "image":
            symbol = "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", Path(w["asset"]).stem)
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
        lines.extend(style_lines(wid, w))
        if live_preview:
            lines.append(f'    ui_live_register("{wid}", {wid});')
        if w.get("type") == "custom_container":
            lines += [f"    {CUSTOM_BEGIN}", f"    {CUSTOM_END}"]
        clicked = w.get("events", {}).get("clicked") if isinstance(w.get("events", {}), dict) else None
        if with_router and clicked:
            callback = f"{wid}_event_cb"
            action = f'ui_router_navigate(router, "{clicked["page"]}");' if clicked.get("action") == "navigate" else "ui_router_back(router);"
            router_callbacks.append(
                f'''static void {callback}(lv_event_t *e) {{
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {{
        ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
        {action}
    }}
}}'''
            )
            lines.append(f"    lv_obj_add_event_cb({wid}, {callback}, LV_EVENT_CLICKED, router);")
    generated = "\n".join(lines)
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

UI_EXPORT lv_obj_t *{page}_create(lv_obj_t *parent{', ui_router_t *router' if with_router else ''});
{lifecycle_declaration}
'''
    font_include = f'#include "{font_header}"\n' if font_header else ""
    if font_header:
        generated += "\n    lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);"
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
    source = f'''#include "{page}.h"
{font_include}
{component_includes}
{('#include "ui_router.h"' if with_router else '')}

{live_prototype}{chr(10).join(image_declarations)}

{chr(10).join(router_callbacks)}

static void {page}_event_cb(lv_event_t *e) {{
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {{
        {SLOT_BEGIN}
        {SLOT_END}
    }}
}}

{lifecycle_source}
{style_declarations}
{style_init}

lv_obj_t *{page}_create(lv_obj_t *parent{', ui_router_t *router' if with_router else ''}) {{
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, {page}_event_cb, LV_EVENT_CLICKED, NULL);
{declarations}
{BEGIN}
{generated}
{END}
    return page;
}}
'''
    return header, source


def component_code(spec: dict[str, Any], component: dict[str, Any]) -> tuple[str, str]:
    """Generate an isolated component whose child layout is relative to w/h."""
    name = component["name"]
    width, height = int(component.get("width", 0)), int(component.get("height", 0))
    if spec["framework"] == "qt":
        cls = "".join(part.title() for part in name.split("_")) + "Component"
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

{cls}::{cls}(QWidget *parent, int w, int h) : QWidget(parent) {{
    setFixedSize(w, h);
{BEGIN}
    // Child geometry must be calculated from w/h, never fixed to the page.
    auto *content = new QWidget(this);
    content->setGeometry(0, 0, w, h);
    {CUSTOM_BEGIN}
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
'''
    source = f'''#include "comp_{name}.h"

lv_obj_t *comp_{name}_create(lv_obj_t *parent, int w, int h) {{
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
    {CUSTOM_BEGIN}
    {CUSTOM_END}
{END}
    return root;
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
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


def materialize_dependencies(spec: dict[str, Any], out: Path, image_roots: tuple[Path, ...] = ()) -> list[Path]:
    """Copy image inputs and LVGL-ready resources into a portable delivery tree."""
    project = normalize_project(spec)
    images_dir = out / "dependencies" / "images"
    lvgl_assets_dir = out / "dependencies" / "lvgl_assets"
    default_images = Path(__file__).resolve().parent / "images"
    roots = tuple(Path(root) for root in image_roots) + (default_images,)
    copied: list[Path] = []
    seen: set[str] = set()
    for page in project["pages"]:
        for widget in page.get("widgets", []):
            if widget.get("type") != "image":
                continue
            asset = str(widget.get("asset", ""))
            if not asset or asset in seen:
                continue
            seen.add(asset)
            source = Path(asset)
            candidates = (source,) + tuple(root / asset for root in roots)
            source = next((candidate for candidate in candidates if candidate.is_file()), None)
            if source is None:
                raise FileNotFoundError(f"找不到图片依赖: {asset}")
            images_dir.mkdir(parents=True, exist_ok=True)
            copied_image = images_dir / Path(asset).name
            if not copied_image.exists() or copied_image.read_bytes() != source.read_bytes():
                shutil.copy2(source, copied_image)
            copied.append(copied_image)
            if project["framework"] == "lvgl":
                from lvgl_assets import convert_image_to_lvgl
                converted = convert_image_to_lvgl(copied_image, lvgl_assets_dir)
                copied.extend((converted.output, converted.output.with_suffix(".meta.json")))
    return copied


def generate_project(spec: dict[str, Any], out: Path, preserve: bool = False, embed_lvgl_font: bool = False, live_preview: bool = False) -> list[Path]:
    project = normalize_project(spec)
    validate_project(project)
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
    return paths + materialize_dependencies(project, out)


def generate(spec: dict[str, Any], out: Path, preserve: bool = False, embed_lvgl_font: bool = False, live_preview: bool = False) -> list[Path]:
    if is_project_spec(spec):
        return generate_project(spec, out, preserve, embed_lvgl_font, live_preview)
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
    return paths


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
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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


def verify_source(source: Path) -> int:
    """Static guardrail for generated markers and forbidden absolute assets."""
    text = source.read_text(encoding="utf-8")
    errors = []
    if text.count(BEGIN) != text.count(END):
        errors.append("GUI GENERATED markers are unbalanced")
    for begin, end, label in ((SLOT_BEGIN, SLOT_END, "USER SLOTS"), (CUSTOM_BEGIN, CUSTOM_END, "USER CUSTOM CODE")):
        if text.count(begin) != text.count(end):
            errors.append(f"{label} markers are unbalanced")
    if re.search(r"(?:[A-Za-z]:[\\/]|/home/|/Users/|/tmp/)", text):
        errors.append("absolute filesystem path found in generated source")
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
        import tkinter  # noqa: F401
        print("tkinter: available")
    except ImportError:
        print("tkinter: missing")
    found = []
    for name in ("cl", "clang-cl", "clang", "gcc", "g++", "c++", "cc"):
        path = shutil.which(name)
        if path:
            found.append(f"{name}={path}")
    print("compilers: " + (", ".join(found) if found else "none"))
    print("static-verify: available")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Native Qt/LVGL UI productivity tool")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate"); gen.add_argument("spec", type=Path); gen.add_argument("-o", "--output", type=Path, required=True)
    tune = sub.add_parser("tune"); tune.add_argument("spec", type=Path); tune.add_argument("--set", dest="changes", action="append", required=True); tune.add_argument("-o", "--output", type=Path, required=True)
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
        spec = load_spec(args.spec)
        if args.command == "tune":
            for change in args.changes:
                set_property(spec, change)
            args.spec.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for path in generate(spec, args.output, args.command == "tune"):
            print(path)
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
