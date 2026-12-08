#!/usr/bin/env python3
"""LVGL generator API v2: page contexts, hooks, typed bindings, no widget globals."""
from __future__ import annotations

from codegen.widget_content import content_parent, emit_content

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from codegen.build_layout import DeviceBuild, device_build, emit_cmake
from codegen.cwriter import CWriter
from codegen.motion import emit_entry, emit_navigation, motion_header, uses_motion
from codegen.device_requirements import compile_checks, device_manifest
from codegen.ir import BindingIR, PageIR, PercentSize, PixelSize, ProjectIR, SizeExpr, WidgetIR
from codegen.lower import lower_project
from codegen.project_files import delivery_files, write_generated as _write, write_user_files
from codegen.runtime_state import (
    emit_route_snapshots,
    emit_runtime_state_declarations,
    emit_runtime_state_functions,
    emit_runtime_state_header,
)
from codegen.c_support import BEGIN, END, c_utf8_string
from domain.project import CONTAINER_TYPES, normalize_project, validate_spec
from infrastructure.assets import materialize_dependencies
from infrastructure.project_assets import ProjectAssets
from domain.identifiers import image_safe_identifiers, image_symbol


def _size_expr(size: SizeExpr) -> str:
    if isinstance(size, PixelSize):
        return str(size.value)
    if isinstance(size, PercentSize):
        return f"LV_PCT({int(size.value)})"
    return "LV_SIZE_CONTENT"


def _enum_token(prefix: str, key: str) -> str:
    token = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_").upper() or "VALUE"
    return f"{prefix}_{token}"


def _style_fingerprint(props: dict[str, Any]) -> str:
    payload = json.dumps(props, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


_POOLED_STYLE_KEYS = ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all")


def _emit_const_styles(source: CWriter, pools: dict[str, dict[str, Any]], lvgl_version: str) -> None:
    if not pools:
        return
    source.line("#if LVGL_VERSION_MAJOR == 8 || LV_VERSION_CHECK(9, 2, 0)")
    source.line("#define UI_STYLE_PROPERTY(id) (id)")
    source.line("#else")
    source.comment("LVGL 9.0/9.1 store pointers to property IDs in const styles.")
    source.line("#define UI_STYLE_PROPERTY(id) (&(const lv_style_prop_t){ (id) })")
    source.line("#endif")
    for name, props in pools.items():
        var = f"ui_style_{name}"
        source.begin_block(f"static const lv_style_const_prop_t {var}_props[] =")
        for key, value in props.items():
            if key.endswith("_color"):
                rgb = int(str(value)[1:], 16)
                channels = ", ".join(f"0x{(rgb >> shift) & 255:02X}" for shift in (16, 8, 0))
                field = f".color = LV_COLOR_MAKE({channels})"
            else:
                field = f".num = {int(value)}"
            keys = ("pad_left", "pad_right", "pad_top", "pad_bottom") if key == "pad_all" else (key,)
            for prop in keys:
                source.line(f"{{ UI_STYLE_PROPERTY(LV_STYLE_{prop.upper()}), {{ {field} }} }},")
        if lvgl_version != "8":
            source.line("LV_STYLE_CONST_PROPS_END")
        source.end_block(";")
        array = f"{var}_props" if lvgl_version == "8" else f"(void *){var}_props"
        source.line(f"static LV_STYLE_CONST_INIT({var}, {array});")
    source.line("#undef UI_STYLE_PROPERTY")
    source.blank()


def _widget_by_id(page: PageIR) -> dict[str, WidgetIR]:
    return {widget.user_id: widget for widget in page.widgets}


def _page_identity(page: PageIR) -> int:
    value = int.from_bytes(hashlib.sha256(page.name.encode("utf-8")).digest()[:4], "little")
    return value or 1


def _collect_bindings(page: PageIR) -> dict[str, list[tuple[WidgetIR, BindingIR]]]:
    groups: dict[str, list[tuple[WidgetIR, BindingIR]]] = {
        "text": [], "value": [], "checked": [], "visible": [], "enabled": [],
        "asset": [], "bg_color": [], "text_color": [],
    }
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.prop in {"text", "label", "options"}:
                groups["text"].append((widget, binding))
            elif binding.prop == "value":
                groups["value"].append((widget, binding))
            elif binding.prop in groups:
                groups[binding.prop].append((widget, binding))
    return groups


def _external_control_bindings(page: PageIR) -> list[tuple[WidgetIR, BindingIR]]:
    return [
        (widget, binding)
        for widget in page.widgets for binding in widget.bindings
        if "/external_control/" in binding.dsl_path
    ]


def _project_external_controls(project: ProjectIR) -> list[tuple[PageIR, WidgetIR, BindingIR]]:
    return [
        (page, widget, binding)
        for page in project.pages
        for widget, binding in _external_control_bindings(page)
    ]


def _control_value_type(prop: str) -> str | None:
    return {
        "text": "const char *",
        "options": "const char *",
        "value": "int32_t",
        "checked": "bool",
        "visible": "bool",
        "enabled": "bool",
        "asset": "const void *",
        "bg_color": "uint32_t",
        "text_color": "uint32_t",
    }.get(prop)


def emit_controls_header(project: ProjectIR) -> str:
    """Emit the small, page-lifecycle-independent API used by application adapters."""
    header = CWriter()
    header.comment("Generated UI control facade; contains no device or data-point identifiers")
    header.line("#pragma once")
    header.include_sys("stdbool.h")
    header.include_sys("stdint.h")
    header.line("typedef struct ui_router_t ui_router_t;")
    header.blank()
    header.line("#ifdef __cplusplus")
    header.line('extern "C" {')
    header.line("#endif")
    header.blank()
    header.line("#ifndef UI_CONTROL_TEXT_CAPACITY")
    header.line("#define UI_CONTROL_TEXT_CAPACITY 256")
    header.line("#endif")
    header.blank()
    header.begin_block("typedef enum")
    header.line("UI_CONTROL_OK = 0,")
    header.line("UI_CONTROL_QUEUED,")
    header.line("UI_CONTROL_DEFERRED,")
    header.line("UI_CONTROL_INVALID_ARGUMENT,")
    header.line("UI_CONTROL_APPLY_FAILED")
    header.end_block(" ui_control_result_t;")
    header.line("const char *ui_control_result_name(ui_control_result_t result);")
    header.line("ui_control_result_t ui_controls_begin_update(ui_router_t *router);")
    header.line("ui_control_result_t ui_controls_end_update(ui_router_t *router);")
    for page, widget, binding in _project_external_controls(project):
        value_type = _control_value_type(binding.prop)
        if value_type:
            header.line(
                f"ui_control_result_t ui_control_{page.name}_{widget.c_ident}_set_{binding.prop}"
                f"(ui_router_t *router, {value_type} value);"
            )
    header.blank()
    header.line("#ifdef __cplusplus")
    header.line("}")
    header.line("#endif")
    return header.text()


def _creator(widget: WidgetIR, lvgl_version: str) -> str:
    button = "lv_btn_create" if lvgl_version == "8" else "lv_button_create"
    image = "lv_img_create" if lvgl_version == "8" else "lv_image_create"
    mapping = {
        "label": "lv_label_create", "button": button, "slider": "lv_slider_create",
        "bar": "lv_bar_create", "arc": "lv_arc_create", "switch": "lv_switch_create",
        "checkbox": "lv_checkbox_create", "dropdown": "lv_dropdown_create",
        "roller": "lv_roller_create", "textarea": "lv_textarea_create",
        "keyboard": "lv_keyboard_create", "list": "lv_list_create", "table": "lv_table_create",
        "tabview": "lv_tabview_create", "tileview": "lv_tileview_create",
        "chart": "lv_chart_create", "scale": "lv_scale_create", "meter": "lv_scale_create",
        "spinner": "lv_spinner_create", "led": "lv_led_create", "image": image,
        "container": "lv_obj_create", "custom_container": "lv_obj_create", "component": "lv_obj_create",
    }
    if lvgl_version == "8":
        mapping.update(image="ui_image_box_create", meter="ui_meter_create")
    elif widget.type == "image" and str(widget.props.get("asset", "")).lower().endswith(".gif"):
        return "lv_gif_create"
    if widget.props.get("component"):
        return f"comp_{widget.props['component']}_create"
    if widget.type not in mapping:
        raise ValueError(f"unsupported widget type '{widget.type}' at {widget.dsl_path}")
    return mapping[widget.type]


def _widget_creation(widget: WidgetIR, parent: str, version: str) -> str:
    args = parent
    if version == "8":
        if widget.type == "tabview":
            args += ", LV_DIR_TOP, 40"
        elif widget.type == "spinner":
            args += ", 1000, 60"
    return f"{_creator(widget, version)}({args})"


_EVENT_CODES = {
    "clicked": "LV_EVENT_CLICKED", "value_changed": "LV_EVENT_VALUE_CHANGED",
    "pressed": "LV_EVENT_PRESSED", "released": "LV_EVENT_RELEASED",
    "ready": "LV_EVENT_READY", "cancel": "LV_EVENT_CANCEL",
    "focused": "LV_EVENT_FOCUSED", "defocused": "LV_EVENT_DEFOCUSED",
    "scroll": "LV_EVENT_SCROLL",
}


def _event_code(name: str, dsl_path: str = "") -> str:
    if name not in _EVENT_CODES:
        raise ValueError(f"unsupported event '{name}' at {dsl_path or name}")
    return _EVENT_CODES[name]


def emit_page_files(
    project: ProjectIR,
    page: PageIR,
    *,
    live_preview: bool = False,
    embed_font: bool = False,
) -> tuple[str, str]:
    type_name = f"ui_page_{page.name}_t"
    hooks_name = f"ui_page_{page.name}_hooks_t"
    prefix = f"UI_PAGE_{page.name.upper()}"
    bindings = _collect_bindings(page)
    by_id = _widget_by_id(page)
    flex_parents = {
        widget.user_id
        for widget in page.widgets
        if widget.layout and widget.layout.type == "flex"
    }

    header = CWriter()
    header.comment(f"Generated page API v{project.generator_api_version}: {page.name}")
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_local("ui_common.h")
    header.include_sys("stdbool.h")
    header.include_sys("stdint.h")
    header.line("typedef struct ui_router_t ui_router_t;")
    header.line(f"typedef struct {type_name} {type_name};")
    header.line(f"typedef struct {hooks_name} {hooks_name};")
    header.line(f"#define {prefix}_IDENTITY 0x{_page_identity(page):08X}u")
    for kind in ("text", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color"):
        entries = bindings.get(kind, [])
        if not entries:
            continue
        keys = []
        seen = set()
        for _widget, binding in entries:
            token = _enum_token(f"{prefix}_{kind.upper()}", binding.key)
            if token not in seen:
                seen.add(token)
                keys.append(token)
        header.blank()
        header.begin_block("typedef enum")
        header.line(f"{prefix}_{kind.upper()}_NONE = 0,")
        for token in keys:
            header.line(f"{token},")
        header.end_block(f" {prefix.lower()}_{kind}_key_t;")
    header.blank()
    header.begin_block(f"struct {hooks_name}")
    for callback in page.callback_names:
        header.line(f"void (*{callback})({type_name} *page, lv_event_t *event, void *user_data);")
    header.line(f"void (*on_lifecycle)({type_name} *page, ui_page_lifecycle_t phase, void *user_data);")
    header.end_block(";")
    header.blank()
    header.begin_block(f"struct {type_name}")
    header.line("lv_obj_t *root;")
    for widget in page.widgets:
        header.line(f"lv_obj_t *{widget.c_ident};")
        if widget.visual_ident:
            header.line(f"lv_obj_t *{widget.visual_ident};")
        if widget.button_label_ident:
            header.line(f"lv_obj_t *{widget.button_label_ident};")
        if widget.arc_label_ident:
            header.line(f"lv_obj_t *{widget.arc_label_ident};")
    header.line("ui_router_t *router;")
    header.line(f"const {hooks_name} *hooks;")
    header.line("void *user_data;")
    header.line("uint32_t identity;")
    header.line("bool initialized;")
    header.line("bool restoring_runtime_state;")
    header.end_block(";")
    emit_runtime_state_header(header, page)
    header.blank()
    header.line(f"bool ui_page_{page.name}_init({type_name} *page, lv_obj_t *parent, ui_router_t *router, const {hooks_name} *hooks, void *user_data);")
    header.line(f"void ui_page_{page.name}_deinit({type_name} *page);")
    header.line(f"lv_obj_t *ui_page_{page.name}_root({type_name} *page);")
    setter_types = {
        "text": "const char *value", "value": "int32_t value", "checked": "bool checked",
        "visible": "bool visible", "enabled": "bool enabled", "asset": "const void *asset",
        "bg_color": "uint32_t color", "text_color": "uint32_t color",
    }
    for kind, value_decl in setter_types.items():
        if bindings.get(kind):
            header.line(f"bool ui_page_{page.name}_set_{kind}({type_name} *page, {prefix.lower()}_{kind}_key_t key, {value_decl});")
    header.line(f"void ui_page_{page.name}_register_group({type_name} *page, lv_group_t *group);")
    emit_runtime_state_declarations(header, page, type_name)

    source = CWriter()
    source.comment(f"Generated page source v{project.generator_api_version}: {page.name}")
    if project.lvgl_version == "8":
        source.include_local("ui_lvgl8.h")
    source.include_local(f"ui_page_{page.name}.h")
    if any(w.props.get("animation") or any(e.payload.get("transition") for e in w.events) for w in page.widgets):
        source.include_local("ui_motion.h")
    source.include_local("ui_router.h")
    source.include_sys("string.h")
    source.include_sys("stdbool.h")
    asset_initializers = {}
    if project.lvgl_version == "8":
        for widget, binding in _external_control_bindings(page):
            if binding.prop == "asset":
                helper = f"ui_router_init_{page.name}_{widget.c_ident}_asset"
                asset_initializers[binding.key] = helper
                source.line(f"bool {helper}({type_name} *page, lv_obj_t *box, const void *design_src);")
    if embed_font:
        source.include_local("ui_project_font.h")
    for widget in page.widgets:
        if widget.props.get("component"):
            source.include_local(f"ui_component_{widget.props['component']}.h")
    image_assets = sorted({
        image_symbol(str(widget.props["asset"]))
        for widget in page.widgets
        if widget.type == "image" and widget.props.get("asset")
    })
    for symbol in image_assets:
        source.line(f"LV_IMAGE_DECLARE({symbol});")
    if live_preview:
        source.line("void ui_live_register(const char *id, lv_obj_t *obj);")
    source.blank()
    source.line(BEGIN)
    has_keyboard = any(widget.type == "keyboard" for widget in page.widgets)
    has_textarea = any(widget.type == "textarea" for widget in page.widgets)
    if has_keyboard and has_textarea:
        source.begin_block("static void ui_keyboard_bind_event(lv_event_t *e)")
        source.line("lv_obj_t *kb = lv_event_get_user_data(e);")
        source.line("lv_event_code_t code = lv_event_get_code(e);")
        source.line("lv_obj_t *ta = lv_event_get_current_target(e);")
        source.line("if (!kb || !ta) return;")
        source.begin_block("if (code == LV_EVENT_FOCUSED)")
        source.line("lv_keyboard_set_textarea(kb, ta);")
        source.line("lv_obj_remove_flag(kb, LV_OBJ_FLAG_HIDDEN);")
        source.line("lv_obj_move_foreground(kb);")
        source.end_block()
        source.begin_block("else if (code == LV_EVENT_DEFOCUSED || code == LV_EVENT_READY || code == LV_EVENT_CANCEL)")
        source.line("if (lv_keyboard_get_textarea(kb) == ta) lv_obj_add_flag(kb, LV_OBJ_FLAG_HIDDEN);")
        source.end_block()
        source.end_block()
        source.blank()
    # style pool by fingerprint
    pooled: dict[str, dict[str, Any]] = {}
    for widget in page.widgets:
        if not widget.style or not widget.style.props:
            continue
        props = {key: widget.style.props[key] for key in _POOLED_STYLE_KEYS if key in widget.style.props}
        if props:
            pooled[_style_fingerprint(props)] = props
    _emit_const_styles(source, pooled, project.lvgl_version)
    # event callbacks
    for widget in page.widgets:
        for event in widget.events:
            cb = f"{widget.c_ident}_{event.name}_event_cb"
            source.blank()
            source.begin_block(f"static void {cb}(lv_event_t *e)")
            source.line(f"{type_name} *page = ({type_name} *)lv_event_get_user_data(e);")
            source.line("if (!page || page->restoring_runtime_state) return;")
            action = event.action
            if action == "navigate":
                target = str(event.payload.get("page") or "")
                emit_navigation(source, "page", target, event.payload.get("transition"), event.payload.get("duration_ms", 250))
            elif action == "back":
                source.line("ui_router_back(page->router);")
            elif action == "show":
                target = by_id.get(str(event.payload.get("target")))
                if target:
                    source.line(f"if (page->{target.c_ident}) lv_obj_remove_flag(page->{target.c_ident}, LV_OBJ_FLAG_HIDDEN);")
            elif action == "hide":
                target = by_id.get(str(event.payload.get("target")))
                if target:
                    source.line(f"if (page->{target.c_ident}) lv_obj_add_flag(page->{target.c_ident}, LV_OBJ_FLAG_HIDDEN);")
            elif action == "toggle":
                target = by_id.get(str(event.payload.get("target")))
                if target:
                    source.line(f"if (page->{target.c_ident}) {{")
                    source._indent += 1
                    source.line(f"if (lv_obj_has_state(page->{target.c_ident}, LV_STATE_CHECKED)) lv_obj_remove_state(page->{target.c_ident}, LV_STATE_CHECKED);")
                    source.line(f"else lv_obj_add_state(page->{target.c_ident}, LV_STATE_CHECKED);")
                    source._indent -= 1
                    source.line("}")
            elif action == "callback":
                name = str(event.payload.get("name") or "")
                source.line(f"if (page->hooks && page->hooks->{name}) page->hooks->{name}(page, e, page->user_data);")
            elif action == "set":
                target = by_id.get(str(event.payload.get("target")))
                prop = str(event.payload.get("property", "opa"))
                value = event.payload.get("value")
                if target:
                    obj = f"page->{target.c_ident}"
                    if prop == "visible":
                        source.line(f"lv_obj_{'remove' if bool(value) else 'add'}_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
                    elif prop == "checked":
                        source.line(f"lv_obj_{'add' if bool(value) else 'remove'}_state({obj}, LV_STATE_CHECKED);")
                    elif prop == "value" and target.type in {"slider", "bar", "arc"}:
                        setter = {"slider": "lv_slider_set_value", "bar": "lv_bar_set_value", "arc": "lv_arc_set_value"}[target.type]
                        if target.type == "arc":
                            source.line(f"{setter}({obj}, {int(value)});")
                        else:
                            ease = "LV_ANIM_ON" if (target.props.get("animation") or {}).get("value_ms") else "LV_ANIM_OFF"
                            source.line(f"{setter}({obj}, {int(value)}, {ease});")
                    elif prop == "text":
                        text = c_utf8_string(str(value))
                        if target.type == "label":
                            source.line(f"lv_label_set_text({obj}, {text});")
                        elif target.type == "checkbox":
                            source.line(f"lv_checkbox_set_text({obj}, {text});")
                        elif target.type == "dropdown":
                            source.line(f"lv_dropdown_set_options({obj}, {text});")
                        elif target.type == "roller":
                            source.line(f"lv_roller_set_options({obj}, {text}, LV_ROLLER_MODE_NORMAL);")
                        elif target.type == "textarea":
                            source.line(f"lv_textarea_set_text({obj}, {text});")
                        elif target.type == "button" and target.button_label_ident:
                            source.line(f"if (page->{target.button_label_ident}) lv_label_set_text(page->{target.button_label_ident}, {text});")
                    elif prop == "opa":
                        source.line(f"lv_obj_set_style_opa({obj}, {int(value)}, LV_PART_MAIN);")
            source.end_block()

    source.blank()
    source.begin_block(f"bool ui_page_{page.name}_init({type_name} *page, lv_obj_t *parent, ui_router_t *router, const {hooks_name} *hooks, void *user_data)")
    source.line("if (!page || !parent) return false;")
    source.line(f"memset(page, 0, sizeof(*page));")
    source.line(f"page->identity = {prefix}_IDENTITY;")
    source.line("page->router = router;")
    source.line("page->hooks = hooks;")
    source.line("page->user_data = user_data;")
    source.line("page->root = lv_obj_create(parent);")
    source.line("if (!page->root) return false;")
    source.line("lv_obj_remove_style_all(page->root);")
    source.line("lv_obj_set_size(page->root, LV_PCT(100), LV_PCT(100));")
    source.line("lv_obj_set_pos(page->root, 0, 0);")
    source.line("lv_obj_remove_flag(page->root, LV_OBJ_FLAG_SCROLLABLE);")
    if page.bg_color:
        hex_code = str(page.bg_color).strip().lstrip("#").upper()
        source.line(f"lv_obj_set_style_bg_color(page->root, lv_color_hex(0x{hex_code}), LV_PART_MAIN);")
        source.line("lv_obj_set_style_bg_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);")
    if embed_font:
        source.line("lv_obj_set_style_text_font(page->root, &ui_project_font, LV_PART_MAIN);")
        source.line("lv_obj_set_style_text_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);")
    parents = {None: "page->root"}
    for widget in page.widgets:
        parent_c = parents.get(widget.parent_id, "page->root")
        parent_is_flex = widget.parent_id in flex_parents
        skip_pos = parent_is_flex or widget.grid is not None or widget.type == "keyboard"
        if widget.needs_visual_frame and widget.visual_ident:
            source.line(f"page->{widget.visual_ident} = lv_obj_create({parent_c});")
            source.line(f"if (!page->{widget.visual_ident}) {{ ui_page_{page.name}_deinit(page); return false; }}")
            if not skip_pos:
                source.line(f"lv_obj_set_pos(page->{widget.visual_ident}, {_size_expr(widget.x)}, {_size_expr(widget.y)});")
            source.line(f"lv_obj_set_size(page->{widget.visual_ident}, {_size_expr(widget.width)}, {_size_expr(widget.height)});")
            source.line(f"lv_obj_remove_flag(page->{widget.visual_ident}, LV_OBJ_FLAG_SCROLLABLE);")
            source.line(f"page->{widget.c_ident} = lv_obj_create({parent_c});")
        elif widget.props.get("component"):
            instance_props = widget.props.get("props") if isinstance(widget.props.get("props"), dict) else {}
            if instance_props:
                fields = ", ".join(f".{key} = {c_utf8_string(value)}" for key, value in instance_props.items())
                source.line(f"ui_component_{widget.props['component']}_props_t {widget.c_ident}_props = {{ {fields} }};")
                source.line(
                    f"page->{widget.c_ident} = ui_component_{widget.props['component']}_create_with_props("
                    f"{parent_c}, {_size_expr(widget.width)}, {_size_expr(widget.height)}, &{widget.c_ident}_props);"
                )
            else:
                source.line(
                    f"page->{widget.c_ident} = {_creator(widget, project.lvgl_version)}"
                    f"({parent_c}, {_size_expr(widget.width)}, {_size_expr(widget.height)});"
                )
        else:
            source.line(f"page->{widget.c_ident} = {_widget_creation(widget, parent_c, project.lvgl_version)};")
        source.line(f"if (!page->{widget.c_ident}) {{ ui_page_{page.name}_deinit(page); return false; }}")
        if widget.needs_visual_frame and widget.visual_ident:
            source.line(f"lv_obj_remove_style_all(page->{widget.c_ident});")
            source.line(f"lv_obj_set_style_pad_all(page->{widget.c_ident}, 0, LV_PART_MAIN);")
        if widget.type != "keyboard":
            if not skip_pos:
                source.line(f"lv_obj_set_pos(page->{widget.c_ident}, {_size_expr(widget.x)}, {_size_expr(widget.y)});")
            source.line(f"lv_obj_set_size(page->{widget.c_ident}, {_size_expr(widget.width)}, {_size_expr(widget.height)});")
        parents[widget.user_id] = content_parent(f"page->{widget.c_ident}", widget.content)
        if widget.type in CONTAINER_TYPES and not widget.needs_visual_frame:
            if widget.props.get("scrollable"):
                source.line(f"lv_obj_add_flag(page->{widget.c_ident}, LV_OBJ_FLAG_SCROLLABLE);")
            else:
                source.line(f"lv_obj_remove_flag(page->{widget.c_ident}, LV_OBJ_FLAG_SCROLLABLE);")
        if widget.type == "label" and "text" in widget.props:
            source.line(f"lv_label_set_text(page->{widget.c_ident}, {c_utf8_string(str(widget.props['text']))});")
        if widget.needs_button_label and widget.button_label_ident:
            source.line("{")
            source._indent += 1
            source.line(f"page->{widget.button_label_ident} = lv_label_create(page->{widget.c_ident});")
            source.line(f"if (!page->{widget.button_label_ident}) {{ ui_page_{page.name}_deinit(page); return false; }}")
            source.line(f"lv_label_set_text(page->{widget.button_label_ident}, {c_utf8_string(str(widget.props.get('text', '')))});")
            source.line(f"lv_obj_center(page->{widget.button_label_ident});")
            source._indent -= 1
            source.line("}")
        if widget.type == "image" and widget.props.get("asset"):
            bound_init = next((asset_initializers[b.key] for b in widget.bindings
                               if b.prop == "asset" and b.key in asset_initializers), None)
            _emit_image_source(source, widget, f"page->{widget.c_ident}", project.lvgl_version,
                               on_failure=f"ui_page_{page.name}_deinit(page); return false;", bound_init=bound_init)
        if widget.type in {"slider", "bar", "arc"}:
            mn = int(widget.props.get("min_value", 0))
            mx = int(widget.props.get("max_value", 100))
            val = int(widget.props.get("value", mn))
            source.line(f"lv_{widget.type}_set_range(page->{widget.c_ident}, {mn}, {mx});")
            if widget.type == "arc":
                source.line(f"lv_arc_set_value(page->{widget.c_ident}, {val});")
                label_text = str(widget.props["text"]) if "text" in widget.props else str(val)
                if widget.arc_label_ident:
                    source.line("{")
                    source._indent += 1
                    source.line(f"page->{widget.arc_label_ident} = lv_label_create(page->{widget.c_ident});")
                    source.line(f"if (!page->{widget.arc_label_ident}) {{ ui_page_{page.name}_deinit(page); return false; }}")
                    source.line(f"lv_label_set_text(page->{widget.arc_label_ident}, {c_utf8_string(label_text)});")
                    source.line(f"lv_obj_center(page->{widget.arc_label_ident});")
                    source._indent -= 1
                    source.line("}")
            else:
                source.line(f"lv_{widget.type}_set_value(page->{widget.c_ident}, {val}, LV_ANIM_OFF);")
            if widget.type == "bar":
                source.line(f"lv_obj_remove_flag(page->{widget.c_ident}, LV_OBJ_FLAG_CLICKABLE);")
        if widget.type in {"checkbox", "dropdown", "roller", "textarea"} and "text" in widget.props:
            setters = {
                "checkbox": "lv_checkbox_set_text", "dropdown": "lv_dropdown_set_options",
                "roller": "lv_roller_set_options", "textarea": "lv_textarea_set_text",
            }
            extra = ", LV_ROLLER_MODE_NORMAL" if widget.type == "roller" else ""
            source.line(f"{setters[widget.type]}(page->{widget.c_ident}, {c_utf8_string(str(widget.props['text']))}{extra});")
        if widget.type == "dropdown" and widget.props.get("value") is not None:
            source.line(f"lv_dropdown_set_selected(page->{widget.c_ident}, {max(0, int(widget.props['value']))});")
        if widget.type == "roller" and widget.props.get("value") is not None:
            source.line(f"lv_roller_set_selected(page->{widget.c_ident}, {max(0, int(widget.props['value']))}, LV_ANIM_OFF);")
        emit_content(source, f"page->{widget.c_ident}", widget.content, version=project.lvgl_version,
                     value=widget.props.get("value"), failure=f"ui_page_{page.name}_deinit(page); return false;")
        if widget.type == "textarea":
            height_px = int(getattr(widget.height, "value", 0) or 0) if isinstance(widget.height, PixelSize) else 0
            if height_px and height_px <= 56:
                source.line(f"lv_textarea_set_one_line(page->{widget.c_ident}, true);")
            if widget.props.get("placeholder"):
                source.line(f"lv_textarea_set_placeholder_text(page->{widget.c_ident}, {c_utf8_string(str(widget.props['placeholder']))});")
        if widget.type == "keyboard":
            kb_h = max(int(getattr(widget.height, "value", 120) or 120), 120)
            source.line(f"lv_obj_set_size(page->{widget.c_ident}, LV_PCT(100), {kb_h});")
            source.line(f"lv_obj_align(page->{widget.c_ident}, LV_ALIGN_BOTTOM_MID, 0, 0);")
            source.line(f"lv_obj_add_flag(page->{widget.c_ident}, LV_OBJ_FLAG_FLOATING);")
            source.line(f"lv_obj_add_flag(page->{widget.c_ident}, LV_OBJ_FLAG_HIDDEN);")
        if widget.props.get("checked") is True and widget.type in {"switch", "checkbox"}:
            source.line(f"lv_obj_add_state(page->{widget.c_ident}, LV_STATE_CHECKED);")
        _emit_layout(source, widget, f"page->{widget.c_ident}", project.lvgl_version)
        if widget.style and widget.style.props:
            props = {key: widget.style.props[key] for key in _POOLED_STYLE_KEYS if key in widget.style.props}
            if props:
                style = f"&ui_style_{_style_fingerprint(props)}"
                if project.lvgl_version == "8":
                    # v8 supports const styles but its attachment API lacks const.
                    style = f"(lv_style_t *){style}"
                source.line(f"lv_obj_add_style(page->{widget.visual_ident or widget.c_ident}, {style}, LV_PART_MAIN);")
        if embed_font and widget.type != "keyboard" and not (widget.style and "font_size" in widget.style.props):
            source.line(f"lv_obj_set_style_text_font(page->{widget.c_ident}, &ui_project_font, LV_PART_MAIN);")
        _emit_widget_style_rules(source, widget, f"page->{widget.c_ident}", embed_font, pooled=True, version=project.lvgl_version)
        _emit_motion(source, widget, f"page->{widget.c_ident}", project.lvgl_version,
                     f"page->{widget.visual_ident}" if widget.visual_ident else None)
        if live_preview:
            source.line(f'ui_live_register("{widget.user_id}", page->{widget.c_ident});')
            if widget.visual_ident:
                source.line(f'ui_live_register("{widget.user_id}__visual", page->{widget.visual_ident});')
        for event in widget.events:
            code = _event_code(event.name, event.dsl_path)
            source.line(f"lv_obj_add_event_cb(page->{widget.c_ident}, {widget.c_ident}_{event.name}_event_cb, {code}, page);")
    # Bind every textarea to a page keyboard when present.
    keyboards = [widget for widget in page.widgets if widget.type == "keyboard"]
    textareas = [widget for widget in page.widgets if widget.type == "textarea"]
    if keyboards and textareas:
        kb = keyboards[0]
        for ta in textareas:
            source.line(f"lv_obj_add_event_cb(page->{ta.c_ident}, ui_keyboard_bind_event, LV_EVENT_ALL, page->{kb.c_ident});")
        target = kb.props.get("target")
        if isinstance(target, str) and target in by_id:
            source.line(f"lv_keyboard_set_textarea(page->{kb.c_ident}, page->{by_id[target].c_ident});")
        else:
            source.line(f"lv_keyboard_set_textarea(page->{kb.c_ident}, page->{textareas[0].c_ident});")
    source.line("page->initialized = true;")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);")
    source.line("return true;")
    source.end_block()

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_deinit({type_name} *page)")
    source.line(f"if (!page || page->identity != {prefix}_IDENTITY) return;")
    source.begin_block("if (page->initialized)")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);")
    source.end_block()
    source.line("if (page->root) lv_obj_delete(page->root);")
    source.line("memset(page, 0, sizeof(*page));")
    source.end_block()

    source.blank()
    source.begin_block(f"lv_obj_t *ui_page_{page.name}_root({type_name} *page)")
    source.line(f"return (page && page->initialized && page->identity == {prefix}_IDENTITY) ? page->root : NULL;")
    source.end_block()

    emit_runtime_state_functions(
        source,
        page,
        type_name,
        widget_access=lambda widget: f"page->{widget.c_ident}",
        button_label_access=lambda widget: (
            f"page->{widget.button_label_ident}" if widget.button_label_ident else None
        ),
        arc_label_access=lambda widget: (
            f"page->{widget.arc_label_ident}" if widget.arc_label_ident else None
        ),
        page_validity=f"page->initialized && page->identity == {prefix}_IDENTITY",
    )

    def emit_setter(kind: str, key_type: str, value_type: str, body_builder) -> None:
        if not bindings.get(kind):
            return
        source.blank()
        source.begin_block(f"bool ui_page_{page.name}_set_{kind}({type_name} *page, {key_type} key, {value_type} value)")
        invalid = f"!page || !page->initialized || page->identity != {prefix}_IDENTITY"
        if kind == "text":
            invalid += " || !value"
        source.line(f"if ({invalid}) return false;")
        source.begin_block("switch (key)")
        seen = set()
        for widget, binding in bindings.get(kind, []):
            token = _enum_token(f"{prefix}_{kind.upper()}", binding.key)
            if token in seen:
                continue
            seen.add(token)
            source.line(f"case {token}:")
            source._indent += 1
            targets = [w for w, b in bindings[kind] if b.key == binding.key]
            if kind == "asset" and project.lvgl_version == "8":
                images = [w for w in targets if w.type == "image"]
                if len(images) > 1:
                    source.begin_block("")
                    items = ", ".join(f"{{page->{w.c_ident}, NULL}}" for w in images)
                    source.line(f"ui_image_update_t updates[] = {{{items}}};")
                    source.line(f"return ui_images_set_src(updates, {len(images)}, value);")
                    source.end_block()
                elif images:
                    source.line(f"return ui_image_set_src(page->{images[0].c_ident}, value);")
                else:
                    source.line("return true;")
            else:
                for target in targets:
                    body_builder(source, target, binding)
                source.line("return true;")
            source._indent -= 1
        source.line("default: return false;")
        source.end_block()
        source.end_block()

    def text_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        setters = {
            "label": "lv_label_set_text", "checkbox": "lv_checkbox_set_text", "textarea": "lv_textarea_set_text",
            "dropdown": "lv_dropdown_set_options", "roller": "lv_roller_set_options", "button": None,
        }
        setter = setters.get(widget.type)
        if setter:
            extra = ", LV_ROLLER_MODE_NORMAL" if widget.type == "roller" else ""
            w.line(f"if (page->{widget.c_ident}) {setter}(page->{widget.c_ident}, value{extra});")
        elif widget.type == "button" and widget.button_label_ident:
            w.line(f"if (page->{widget.button_label_ident}) lv_label_set_text(page->{widget.button_label_ident}, value);")

    def value_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        if widget.type in {"slider", "bar"}:
            ease = "LV_ANIM_ON" if (widget.props.get("animation") or {}).get("value_ms") else "LV_ANIM_OFF"
            w.line(f"if (page->{widget.c_ident}) lv_{widget.type}_set_value(page->{widget.c_ident}, value, {ease});")
        elif widget.type == "arc":
            w.line(f"if (page->{widget.c_ident}) lv_arc_set_value(page->{widget.c_ident}, value);")
            if widget.arc_label_ident:
                w.line("{")
                w._indent += 1
                w.line("char buf[16];")
                w.line("lv_snprintf(buf, sizeof(buf), \"%d\", (int)value);")
                w.line(f"if (page->{widget.arc_label_ident}) lv_label_set_text(page->{widget.arc_label_ident}, buf);")
                w._indent -= 1
                w.line("}")

    def checked_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        w.line(f"if (page->{widget.c_ident}) {{ if (value) lv_obj_add_state(page->{widget.c_ident}, LV_STATE_CHECKED); else lv_obj_remove_state(page->{widget.c_ident}, LV_STATE_CHECKED); }}")

    def visible_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        w.line(f"if (page->{widget.c_ident}) {{ if (value) lv_obj_remove_flag(page->{widget.c_ident}, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(page->{widget.c_ident}, LV_OBJ_FLAG_HIDDEN); }}")

    def enabled_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        w.line(f"if (page->{widget.c_ident}) {{ if (value) lv_obj_remove_state(page->{widget.c_ident}, LV_STATE_DISABLED); else lv_obj_add_state(page->{widget.c_ident}, LV_STATE_DISABLED); }}")

    def asset_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        if widget.type == "image":
            w.line(f"if (page->{widget.c_ident}) lv_image_set_src(page->{widget.c_ident}, value);")

    def bg_color_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        w.line(f"if (page->{widget.c_ident}) lv_obj_set_style_bg_color(page->{widget.c_ident}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

    def text_color_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        target = widget.arc_label_ident if widget.type == "arc" and widget.arc_label_ident else widget.c_ident
        w.line(f"if (page->{target}) lv_obj_set_style_text_color(page->{target}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

    emit_setter("text", f"{prefix.lower()}_text_key_t", "const char *", text_body)
    emit_setter("value", f"{prefix.lower()}_value_key_t", "int32_t", value_body)
    emit_setter("checked", f"{prefix.lower()}_checked_key_t", "bool", checked_body)
    emit_setter("visible", f"{prefix.lower()}_visible_key_t", "bool", visible_body)
    emit_setter("enabled", f"{prefix.lower()}_enabled_key_t", "bool", enabled_body)
    emit_setter("asset", f"{prefix.lower()}_asset_key_t", "const void *", asset_body)
    emit_setter("bg_color", f"{prefix.lower()}_bg_color_key_t", "uint32_t", bg_color_body)
    emit_setter("text_color", f"{prefix.lower()}_text_color_key_t", "uint32_t", text_color_body)

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_register_group({type_name} *page, lv_group_t *group)")
    source.line(f"if (!page || !page->initialized || page->identity != {prefix}_IDENTITY || !group) return;")
    default_focusable = {"button", "switch", "checkbox", "slider", "dropdown", "roller", "textarea", "keyboard", "list", "table", "tabview", "tileview"}
    ordered = []
    for index, widget in enumerate(page.widgets):
        explicit = widget.props.get("focusable")
        is_focusable = bool(explicit) if explicit is not None else (widget.type in default_focusable)
        if not is_focusable:
            continue
        raw_order = widget.props.get("focus_order")
        order_val = int(raw_order) if isinstance(raw_order, int) and not isinstance(raw_order, bool) else None
        ordered.append((order_val is None, order_val if order_val is not None else 0, index, widget))
    ordered.sort(key=lambda item: (item[0], item[1], item[2]))
    for _none, _ord, _idx, widget in ordered:
        source.line(f"if (page->{widget.c_ident}) lv_group_add_obj(group, page->{widget.c_ident});")
    source.end_block()
    source.line(END)
    return header.text(), source.text()


def emit_router_files(project: ProjectIR) -> tuple[str, str]:
    controls = _project_external_controls(project)
    checked_assets = project.lvgl_version == "8" and any(b.prop == "asset" for _, _, b in controls)
    has_snapshots = any(page.widgets for page in project.pages)
    controls_by_page: dict[str, list[tuple[WidgetIR, BindingIR]]] = {}
    for page, widget, binding in controls:
        controls_by_page.setdefault(page.name, []).append((widget, binding))

    def control_field(page: PageIR, widget: WidgetIR, binding: BindingIR) -> str:
        return f"{page.name}_{widget.c_ident}_{binding.prop}"

    def control_apply_call(page: PageIR, binding: BindingIR, value: str) -> str:
        setter = "text" if binding.prop in {"text", "options"} else binding.prop
        token = _enum_token(f"UI_PAGE_{page.name.upper()}_{setter.upper()}", binding.key)
        return f"ui_page_{page.name}_set_{setter}(&router->active.{page.name}, {token}, {value})"

    header = CWriter()
    header.comment(f"Generated router API v{project.generator_api_version}")
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_sys("stdbool.h")
    header.include_sys("stddef.h")
    header.include_sys("stdint.h")
    header.line("typedef struct ui_router_t ui_router_t;")
    header.line("typedef struct ui_project_hooks_t ui_project_hooks_t;")
    for page in project.pages:
        header.line(f"typedef struct ui_page_{page.name}_t ui_page_{page.name}_t;")
    header.blank()
    header.begin_block("typedef enum")
    for page in project.pages:
        header.line(f"UI_PAGE_ID_{page.name.upper()},")
    header.end_block(" ui_page_id_t;")
    header.blank()
    header.line("ui_router_t *ui_router_create(lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data);")
    header.line("size_t ui_router_storage_size(void);")
    header.line("size_t ui_router_storage_alignment(void);")
    header.line("ui_router_t *ui_router_init_in_place(void *storage, size_t storage_size, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data);")
    header.line("void ui_router_deinit(ui_router_t *router);")
    header.line("bool ui_router_navigate(ui_router_t *router, ui_page_id_t page);")
    header.line("bool ui_router_back(ui_router_t *router);")
    header.line("bool ui_router_replace(ui_router_t *router, ui_page_id_t page);")
    header.line("lv_obj_t *ui_router_current_root(ui_router_t *router);")
    header.line("ui_page_id_t ui_router_current_page(const ui_router_t *router);")
    for page in project.pages:
        header.line(f"ui_page_{page.name}_t *ui_router_page_{page.name}(ui_router_t *router);")
    header.line("void ui_router_destroy(ui_router_t *router);")

    source = CWriter()
    source.include_local("ui_router.h")
    if project.lvgl_version == "8":
        source.include_local("ui_lvgl8.h")
    source.include_local("ui_controls.h")
    source.include_local("ui_hooks.h")
    source.include_sys("stdlib.h")
    source.include_sys("string.h")
    for page in project.pages:
        source.include_local(f"ui_page_{page.name}.h")
    source.blank()
    if has_snapshots:
        emit_route_snapshots(source, project)
    if controls:
        source.line("enum { UI_CONTROL_CACHED_BIT = 1u, UI_CONTROL_PENDING_BIT = 2u };")
    source.line("#define UI_ROUTER_HISTORY 16")
    source.line("typedef enum { UI_ROUTE_REPLACE, UI_ROUTE_PUSH, UI_ROUTE_BACK } ui_route_action_t;")
    source.begin_block("struct ui_router_t")
    source.line("lv_obj_t *parent;")
    source.line("const ui_project_hooks_t *hooks;")
    source.line("void *user_data;")
    source.line("ui_page_id_t current;")
    source.line("ui_page_id_t history[UI_ROUTER_HISTORY];")
    source.line("int history_len;")
    source.begin_block("union")
    for page in project.pages:
        source.line(f"ui_page_{page.name}_t {page.name};")
    source.end_block(" active;")
    if has_snapshots:
        source.line(f"ui_route_snapshot_t *snapshots[{len(project.pages)}];")
    if controls:
        source.begin_block("struct")
        for page, widget, binding in controls:
            field = control_field(page, widget, binding)
            source.line(f"uint8_t state_{field};")
            if binding.prop in {"text", "options"}:
                source.line(f"char {field}[UI_CONTROL_TEXT_CAPACITY];")
            elif binding.prop in {"checked", "visible", "enabled"}:
                source.line(f"bool {field};")
            elif binding.prop == "value":
                source.line(f"int32_t {field};")
            elif binding.prop == "asset":
                source.line(f"const void *{field};")
                if checked_assets:
                    source.line(f"const void *pending_{field};")
            else:
                source.line(f"uint32_t {field};")
        source.end_block(" controls;")
    source.line("uint32_t control_update_depth;")
    source.line("bool control_batch_dirty;")
    source.line("bool control_batch_deferred;")
    if checked_assets:
        source.line("bool restore_cached_assets_only;")
    source.line("bool has_page;")
    source.line("bool owns_storage;")
    source.end_block(";")
    source.blank()
    if checked_assets:
        # A newly constructed page has no previous images to preserve. Load
        # the selected source directly, including when rolling back navigation.
        for page, widget, binding in controls:
            if binding.prop != "asset":
                continue
            field = control_field(page, widget, binding)
            source.begin_block(f"bool ui_router_init_{field}(ui_page_{page.name}_t *page, lv_obj_t *box, const void *design_src)")
            source.line("ui_router_t *router = page->router;")
            source.line(f"if (!router || page != &router->active.{page.name}) return ui_image_set_src(box, design_src);")
            source.line(f"uint8_t *state = &router->controls.state_{field};")
            source.begin_block("if (!router->restore_cached_assets_only && (*state & UI_CONTROL_PENDING_BIT))")
            source.line(f"if (ui_image_set_src(box, router->controls.pending_{field})) return true;")
            source.line("*state &= ~UI_CONTROL_PENDING_BIT;")
            source.line("return false;")
            source.end_block()
            source.line(f"return ui_image_set_src(box, (*state & UI_CONTROL_CACHED_BIT) ? router->controls.{field} : design_src);")
            source.end_block()
            source.blank()
    source.begin_block("static bool ui_router_apply_controls(ui_router_t *router, ui_page_id_t page, bool pending_only)")
    source.line("if (!router || !router->has_page || router->current != page) return false;")
    if controls:
        if not checked_assets or any(b.prop != "asset" for _, _, b in controls):
            source.line("uint8_t mask = pending_only ? UI_CONTROL_PENDING_BIT : UI_CONTROL_CACHED_BIT;")
        for current_page in project.pages:
            page_controls = controls_by_page.get(current_page.name)
            if not page_controls:
                continue
            source.begin_block(f"if (page == UI_PAGE_ID_{current_page.name.upper()})")
            source.line("bool ok = true;")
            for widget, binding in page_controls:
                field = control_field(current_page, widget, binding)
                if checked_assets and binding.prop == "asset":
                    source.begin_block(f"if (!router->restore_cached_assets_only && (router->controls.state_{field} & UI_CONTROL_PENDING_BIT))")
                    source.line(f"router->controls.state_{field} &= ~UI_CONTROL_PENDING_BIT;")
                    pending = f"router->controls.pending_{field}"
                    source.begin_block(f"if ({control_apply_call(current_page, binding, pending)})")
                    source.line(f"router->controls.{field} = {pending};")
                    source.line(f"router->controls.state_{field} = UI_CONTROL_CACHED_BIT;")
                    source.end_block(" else { ok = false; }")
                    source.end_block()
                    source.begin_block(f"else if (!pending_only && (router->controls.state_{field} & UI_CONTROL_CACHED_BIT))")
                    source.line(f"ok = {control_apply_call(current_page, binding, f'router->controls.{field}')} && ok;")
                    source.end_block()
                    continue
                source.begin_block(f"if (router->controls.state_{field} & mask)")
                source.line(f"router->controls.state_{field} = UI_CONTROL_CACHED_BIT;")
                source.line(f"ok = {control_apply_call(current_page, binding, f'router->controls.{field}')} && ok;")
                source.end_block()
            source.line("return ok;")
            source.end_block()
    else:
        source.line("(void)pending_only;")
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("const char *ui_control_result_name(ui_control_result_t result)")
    source.begin_block("switch (result)")
    source.line('case UI_CONTROL_OK: return "ok";')
    source.line('case UI_CONTROL_QUEUED: return "queued";')
    source.line('case UI_CONTROL_DEFERRED: return "deferred";')
    source.line('case UI_CONTROL_INVALID_ARGUMENT: return "invalid_argument";')
    source.line('case UI_CONTROL_APPLY_FAILED: return "apply_failed";')
    source.line('default: return "unknown";')
    source.end_block()
    source.end_block()
    source.blank()
    source.begin_block("ui_control_result_t ui_controls_begin_update(ui_router_t *router)")
    source.line("if (!router || router->control_update_depth == UINT32_MAX) return UI_CONTROL_INVALID_ARGUMENT;")
    source.line("router->control_update_depth++;")
    source.line("return UI_CONTROL_QUEUED;")
    source.end_block()
    source.blank()
    source.begin_block("ui_control_result_t ui_controls_end_update(ui_router_t *router)")
    source.line("if (!router || router->control_update_depth == 0u) return UI_CONTROL_INVALID_ARGUMENT;")
    source.line("router->control_update_depth--;")
    source.line("if (router->control_update_depth > 0u) return UI_CONTROL_QUEUED;")
    source.line("bool dirty = router->control_batch_dirty;")
    source.line("bool deferred = router->control_batch_deferred;")
    source.line("router->control_batch_dirty = false;")
    source.line("router->control_batch_deferred = false;")
    source.line("if (!dirty) return UI_CONTROL_OK;")
    source.line("if (!router->has_page) return UI_CONTROL_DEFERRED;")
    source.line("if (!ui_router_apply_controls(router, router->current, true)) return UI_CONTROL_APPLY_FAILED;")
    source.line("return deferred ? UI_CONTROL_DEFERRED : UI_CONTROL_OK;")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_router_deinit_active(ui_router_t *router)")
    source.line("if (!router->has_page) return;")
    source.begin_block("switch (router->current)")
    for page in project.pages:
        source.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        source.line(f"    ui_page_{page.name}_deinit(&router->active.{page.name});")
        source.line("    break;")
    source.line("default: break;")
    source.end_block()
    source.line("router->has_page = false;")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_router_init_page(ui_router_t *router, ui_page_id_t page)")
    source.line("if (!router) return false;")
    source.begin_block("switch (page)")
    for page in project.pages:
        source.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        source._indent += 1
        init = f"ui_page_{page.name}_init(&router->active.{page.name}, router->parent, router, router->hooks ? &router->hooks->{page.name} : NULL, router->user_data)"
        if checked_assets:
            source.line(f"if (!{init}) return false;")
            source.line("break;")
        else:
            source.line(f"return {init};")
        source._indent -= 1
    source.line("default: return false;")
    source.end_block()
    if checked_assets:
        source.line("router->current = page;")
        source.line("router->has_page = true;")
        if has_snapshots:
            source.line("ui_route_restore(&router->active, &ui_route_layouts[page], router->snapshots[page]);")
        source.line("if (ui_router_apply_controls(router, page, false)) return true;")
        source.line("ui_router_deinit_active(router);")
        source.line("return false;")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_router_load(ui_router_t *router, ui_page_id_t page, ui_route_action_t action)")
    source.line(f"if (!router || (unsigned)page >= {len(project.pages)}u) return false;")
    source.line("ui_page_id_t previous = router->current;")
    source.line("bool had_page = router->has_page;")
    if has_snapshots:
        source.line("if (had_page && !ui_route_capture(&router->active, &ui_route_layouts[previous], &router->snapshots[previous])) return false;")
    source.line("ui_router_deinit_active(router);")
    source.begin_block("if (!ui_router_init_page(router, page))")
    if checked_assets:
        source.begin_block("if (had_page)")
        source.line("router->restore_cached_assets_only = true;")
        source.line("(void)ui_router_init_page(router, previous);")
        source.line("router->restore_cached_assets_only = false;")
        source.end_block()
    else:
        source.begin_block("if (had_page && ui_router_init_page(router, previous))")
        if has_snapshots:
            source.line("ui_route_restore(&router->active, &ui_route_layouts[previous], router->snapshots[previous]);")
        source.line("router->current = previous;")
        source.line("router->has_page = true;")
        source.line("ui_router_apply_controls(router, previous, false);")
        source.end_block()
    source.line("return false;")
    source.end_block()
    if has_snapshots and not checked_assets:
        source.line("ui_route_restore(&router->active, &ui_route_layouts[page], router->snapshots[page]);")
    source.line("if (action == UI_ROUTE_BACK) router->history_len--;")
    source.begin_block("else if (action == UI_ROUTE_PUSH && had_page)")
    source.line("if (router->history_len == UI_ROUTER_HISTORY) { memmove(router->history, router->history + 1, (UI_ROUTER_HISTORY - 1) * sizeof(router->history[0])); router->history_len--; }")
    source.line("router->history[router->history_len++] = previous;")
    source.end_block()
    if not checked_assets:
        source.line("router->current = page;")
        source.line("router->has_page = true;")
        source.line("ui_router_apply_controls(router, page, false);")
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("size_t ui_router_storage_size(void)")
    source.line("return sizeof(ui_router_t);")
    source.end_block()
    source.blank()
    source.begin_block("size_t ui_router_storage_alignment(void)")
    source.line("return sizeof(void *);")
    source.end_block()
    source.blank()
    source.begin_block("ui_router_t *ui_router_init_in_place(void *storage, size_t storage_size, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data)")
    source.line("if (!storage || storage_size < sizeof(ui_router_t) || !parent) return NULL;")
    source.line("if (((uintptr_t)storage % ui_router_storage_alignment()) != 0u) return NULL;")
    source.line("ui_router_t *router = (ui_router_t *)storage;")
    source.line("memset(router, 0, sizeof(*router));")
    source.line("router->parent = parent;")
    source.line("router->hooks = hooks;")
    source.line("router->user_data = user_data;")
    source.line(f"if (!ui_router_load(router, UI_PAGE_ID_{project.initial_page.upper()}, UI_ROUTE_REPLACE)) return NULL;")
    source.line("return router;")
    source.end_block()
    source.blank()
    source.begin_block("ui_router_t *ui_router_create(lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data)")
    source.line("ui_router_t *router = malloc(sizeof(*router));")
    source.line("if (!router) return NULL;")
    source.line("if (!ui_router_init_in_place(router, sizeof(*router), parent, hooks, user_data)) { free(router); return NULL; }")
    source.line("router->owns_storage = true;")
    source.line("return router;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_router_navigate(ui_router_t *router, ui_page_id_t page)")
    source.line("return ui_router_load(router, page, UI_ROUTE_PUSH);")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_router_replace(ui_router_t *router, ui_page_id_t page)")
    source.line("return ui_router_load(router, page, UI_ROUTE_REPLACE);")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_router_back(ui_router_t *router)")
    source.line("if (!router || router->history_len <= 0) return false;")
    source.line("ui_page_id_t page = router->history[router->history_len - 1];")
    source.line("return ui_router_load(router, page, UI_ROUTE_BACK);")
    source.end_block()
    source.blank()
    source.begin_block("lv_obj_t *ui_router_current_root(ui_router_t *router)")
    source.line("if (!router || !router->has_page) return NULL;")
    for page in project.pages:
        source.line(f"if (router->current == UI_PAGE_ID_{page.name.upper()}) return ui_page_{page.name}_root(&router->active.{page.name});")
    source.line("return NULL;")
    source.end_block()
    source.blank()
    source.begin_block("ui_page_id_t ui_router_current_page(const ui_router_t *router)")
    source.line(f"return router ? router->current : UI_PAGE_ID_{project.initial_page.upper()};")
    source.end_block()
    for page in project.pages:
        source.blank()
        source.begin_block(f"ui_page_{page.name}_t *ui_router_page_{page.name}(ui_router_t *router)")
        source.line(f"if (!router || !router->has_page || router->current != UI_PAGE_ID_{page.name.upper()}) return NULL;")
        source.line(f"return &router->active.{page.name};")
        source.end_block()
    for page, widget, binding in controls:
        value_type = _control_value_type(binding.prop)
        if not value_type:
            continue
        field = control_field(page, widget, binding)
        source.blank()
        source.begin_block(
            f"ui_control_result_t ui_control_{page.name}_{widget.c_ident}_set_{binding.prop}"
            f"(ui_router_t *router, {value_type} value)"
        )
        if checked_assets and binding.prop == "asset":
            source.line("if (!router) return UI_CONTROL_INVALID_ARGUMENT;")
            source.line(f"bool active = router->has_page && router->current == UI_PAGE_ID_{page.name.upper()};")
            source.begin_block("if (active && !router->control_update_depth)")
            source.line(f"if (!{control_apply_call(page, binding, 'value')}) return UI_CONTROL_APPLY_FAILED;")
            source.line(f"router->controls.{field} = value;")
            source.line(f"router->controls.state_{field} = UI_CONTROL_CACHED_BIT;")
            source.line("return UI_CONTROL_OK;")
            source.end_block()
            source.line(f"router->controls.pending_{field} = value;")
            source.line(f"router->controls.state_{field} |= UI_CONTROL_PENDING_BIT;")
            source.line("if (!router->control_update_depth) return UI_CONTROL_DEFERRED;")
            source.line("router->control_batch_dirty = true;")
            source.line("if (!active) router->control_batch_deferred = true;")
            source.line("return UI_CONTROL_QUEUED;")
            source.end_block()
            continue
        if binding.prop in {"text", "options"}:
            source.line("if (!router || !value) return UI_CONTROL_INVALID_ARGUMENT;")
            source.line("size_t length = strlen(value);")
            source.line(
                f"if (length >= sizeof(router->controls.{field})) return UI_CONTROL_INVALID_ARGUMENT;"
            )
            source.line(f"memcpy(router->controls.{field}, value, length + 1u);")
        else:
            source.line("if (!router) return UI_CONTROL_INVALID_ARGUMENT;")
            source.line(f"router->controls.{field} = value;")
        source.line(f"router->controls.state_{field} = UI_CONTROL_CACHED_BIT;")
        source.line(f"bool active = router->has_page && router->current == UI_PAGE_ID_{page.name.upper()};")
        source.begin_block("if (router->control_update_depth > 0u)")
        source.line("router->control_batch_dirty = true;")
        source.line(f"if (active) router->controls.state_{field} |= UI_CONTROL_PENDING_BIT;")
        source.line("else router->control_batch_deferred = true;")
        source.line("return UI_CONTROL_QUEUED;")
        source.end_block()
        source.line("if (!active) return UI_CONTROL_DEFERRED;")
        source.line(f"return {control_apply_call(page, binding, f'router->controls.{field}')} ? UI_CONTROL_OK : UI_CONTROL_APPLY_FAILED;")
        source.end_block()
    source.blank()
    source.begin_block("void ui_router_deinit(ui_router_t *router)")
    source.line("if (!router) return;")
    source.line("ui_router_deinit_active(router);")
    if has_snapshots:
        source.begin_block(f"for (size_t i = 0; i < {len(project.pages)}u; ++i)")
        source.line("if (router->snapshots[i]) lv_free(router->snapshots[i]);")
        source.line("router->snapshots[i] = NULL;")
        source.end_block()
    source.end_block()
    source.blank()
    source.begin_block("void ui_router_destroy(ui_router_t *router)")
    source.line("if (!router) return;")
    source.line("bool owns_storage = router->owns_storage;")
    source.line("ui_router_deinit(router);")
    source.line("if (owns_storage) free(router);")
    source.end_block()
    return header.text(), source.text()


def emit_common_header() -> str:
    w = CWriter()
    w.comment("Shared generated UI types")
    w.line("#pragma once")
    w.blank()
    w.begin_block("typedef enum")
    w.line("UI_PAGE_LIFECYCLE_CREATE = 0,")
    w.line("UI_PAGE_LIFECYCLE_SHOW,")
    w.line("UI_PAGE_LIFECYCLE_HIDE,")
    w.line("UI_PAGE_LIFECYCLE_DESTROY")
    w.end_block(" ui_page_lifecycle_t;")
    return w.text()


def emit_hooks_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated project hooks aggregation")
    w.line("#pragma once")
    for page in project.pages:
        w.include_local(f"ui_page_{page.name}.h")
    w.blank()
    w.begin_block("typedef struct ui_project_hooks_t")
    for page in project.pages:
        w.line(f"ui_page_{page.name}_hooks_t {page.name};")
    w.end_block(" ui_project_hooks_t;")
    w.blank()
    w.line("void ui_user_hooks_configure(ui_project_hooks_t *hooks);")
    return w.text()


def emit_user_hooks_stub() -> tuple[str, str]:
    header = """#pragma once
#include "ui_hooks.h"

#ifdef __cplusplus
extern "C" {
#endif

void ui_user_hooks_configure(ui_project_hooks_t *hooks);

#ifdef __cplusplus
}
#endif
"""
    source = """#include "ui_user_hooks.h"

void ui_user_hooks_configure(ui_project_hooks_t *hooks)
{
    if (!hooks) return;
    /* Bind page callbacks here. Regenerating the project will not overwrite this file. */
}
"""
    return header, source


def _emit_image_source(source: CWriter, widget: WidgetIR, obj: str, version: str, *, on_failure: str,
                       bound_init: str | None = None) -> None:
    asset = str(widget.props["asset"])
    symbol = image_symbol(asset)
    if version == "8":
        align = widget.props.get("image_align", "contain")
        if align == "center":
            scale = min(65535, int(widget.props.get("image_scale", 256)))
            source.line(f"lv_img_set_zoom(lv_obj_get_child({obj}, 0), {scale});")
        else:
            cover = "(void *)(uintptr_t)1" if align == "cover" else "NULL"
            source.line(f"lv_obj_add_event_cb({obj}, ui_image_fit, LV_EVENT_SIZE_CHANGED, {cover});")
            source.line(f"lv_obj_add_event_cb({obj}, ui_image_fit, LV_EVENT_REFRESH, {cover});")
        load = f"{bound_init}(page, {obj}, &{symbol})" if bound_init else f"ui_image_set_src({obj}, &{symbol})"
        source.begin_block(f"if (!{load})")
        if bound_init:
            source.line(f'LV_LOG_ERROR("Cannot initialize image %s (design asset: %s)", {c_utf8_string(widget.user_id)}, {c_utf8_string(asset)});')
        else:
            source.line(f'LV_LOG_ERROR("Cannot load image: %s", {c_utf8_string(asset)});')
        source.line(on_failure)
        source.end_block()
        return
    if asset.lower().endswith(".gif"):
        source.line(f"lv_gif_set_color_format({obj}, LV_COLOR_FORMAT_ARGB8888);")
        source.line(f"lv_gif_set_src({obj}, &{symbol});")
    else:
        source.line(f"lv_image_set_src({obj}, &{symbol});")
    align = {
        "contain": "LV_IMAGE_ALIGN_CONTAIN",
        "stretch": "LV_IMAGE_ALIGN_STRETCH",
        "cover": "LV_IMAGE_ALIGN_COVER",
        "center": "LV_IMAGE_ALIGN_CENTER",
    }.get(str(widget.props.get("image_align", "contain")), "LV_IMAGE_ALIGN_CONTAIN")
    source.line(f"lv_image_set_inner_align({obj}, {align});")
    scale = int(widget.props.get("image_scale", 256))
    if scale != 256:
        source.line(f"lv_image_set_scale({obj}, {scale});")


def _emit_motion(source, widget, obj, version, visual=None):
    animation = widget.props.get("animation") or {}
    if animation.get("value_ms"):
        prop = "anim_time" if version == "8" else "anim_duration"
        source.line(f"lv_obj_set_style_{prop}({obj}, {animation['value_ms']}, LV_PART_MAIN);")
    emit_entry(source, obj, animation.get("entry"), animation.get("duration_ms", 250), visual)


def _emit_widget_style_rules(source, widget, obj, embed_font, *, pooled=False, version="9"):
    if not widget.style:
        return
    groups = [("main", "default", widget.style.props)]
    groups.extend((rule.part, rule.state, rule.props) for rule in widget.style.rules)
    for index, (part, state, props) in enumerate(groups):
        selector = f"LV_PART_{part.upper()}"
        if state != "default":
            selector += f" | LV_STATE_{state.upper()}"
        for key, value in props.items():
            if key == "font_family" or (pooled and index == 0 and key in _POOLED_STYLE_KEYS):
                continue
            if key == "font_size":
                size = int(value)
                if embed_font:
                    source.line(f"lv_obj_set_style_text_font({obj}, &ui_project_font_{size}, {selector});")
                else:
                    source.line(f"#if defined(LV_FONT_MONTSERRAT_{size}) && LV_FONT_MONTSERRAT_{size}")
                    source.line(f"lv_obj_set_style_text_font({obj}, &lv_font_montserrat_{size}, {selector});")
                    source.line("#endif")
            elif key in {"indicator_color", "knob_color"}:
                target = "LV_PART_INDICATOR" if key == "indicator_color" else "LV_PART_KNOB"
                source.line(f"lv_obj_set_style_bg_color({obj}, lv_color_hex(0x{value[1:]}), {target});")
            else:
                if key.endswith("_color"):
                    expr = f"lv_color_hex(0x{value[1:]})"
                elif key == "text_align":
                    expr = f"LV_TEXT_ALIGN_{value.upper()}"
                else:
                    expr = str(int(value))
                if version == "8":
                    if key in {"transform_scale_x", "transform_scale_y"}:
                        if props.get("transform_scale_x", 256) != props.get("transform_scale_y", 256):
                            raise ValueError("LVGL 8 仅支持等比缩放，请使用 transform_scale")
                        if key == "transform_scale_y":
                            continue
                        key = "transform_scale"
                    key = {"transform_scale": "transform_zoom", "transform_rotation": "transform_angle"}.get(key, key)
                source.line(f"lv_obj_set_style_{key}({obj}, {expr}, {selector});")


def _grid_track(value: Any) -> str:
    text = str(value).strip().lower()
    if text in {"content", "auto"}:
        return "LV_GRID_CONTENT"
    if text.endswith("fr"):
        return f"LV_GRID_FR({max(1, int(float(text[:-2] or 1)))})"
    return str(int(float(text)))


def _emit_layout(source: CWriter, widget: WidgetIR, obj: str, version: str) -> None:
    if widget.layout:
        props = widget.layout.props
        if widget.layout.type == "flex":
            flow = str(props.get("flow", "row_wrap")).upper()
            source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_FLEX);")
            source.line(f"lv_obj_set_flex_flow({obj}, LV_FLEX_FLOW_{flow});")
            aligns = [f"LV_FLEX_ALIGN_{props.get(key, 'start').upper()}" for key in ("main_place", "cross_place", "track_place")]
            source.line(f"lv_obj_set_flex_align({obj}, {', '.join(aligns)});")
        elif widget.layout.type == "grid":
            source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_GRID);")
            names = []
            for axis, alias in (("columns", "col_dsc"), ("rows", "row_dsc")):
                tracks = props.get(axis) or props.get(alias)
                name = "NULL"
                if tracks:
                    name = f"{widget.c_ident}_{alias}"
                    values = ", ".join(_grid_track(track) for track in tracks)
                    coord = "lv_coord_t" if version == "8" else "int32_t"
                    source.line(f"static const {coord} {name}[] = {{ {values}, LV_GRID_TEMPLATE_LAST }};")
                names.append(name)
            if names != ["NULL", "NULL"]:
                source.line(f"lv_obj_set_grid_dsc_array({obj}, {', '.join(names)});")
        for axis in ("row", "column"):
            if f"{axis}_gap" in props:
                source.line(f"lv_obj_set_style_pad_{axis}({obj}, {int(props[f'{axis}_gap'])}, LV_PART_MAIN);")
    if widget.grid:
        cell = widget.grid
        source.line(f"lv_obj_set_grid_cell({obj}, LV_GRID_ALIGN_{cell.x_align.upper()}, {cell.column}, {cell.column_span}, "
                    f"LV_GRID_ALIGN_{cell.y_align.upper()}, {cell.row}, {cell.row_span});")


def emit_component_files(component, *, embed_font: bool = False, version: str = "9") -> tuple[str, str]:
    name = component.name
    external_bindings = [
        (widget, binding)
        for widget in component.widgets
        for binding in widget.bindings
        if "/external_control/" in binding.dsl_path
    ]

    def component_widget_expr(widget: WidgetIR) -> str:
        """Resolve a generated child without storing business/data identifiers."""
        by_id = {item.user_id: item for item in component.widgets}
        path: list[WidgetIR] = []
        current: WidgetIR | None = widget
        while current is not None:
            path.append(current)
            current = by_id.get(current.parent_id) if current.parent_id else None
        expr = "component"
        for child in reversed(path):
            if child.parent_id:
                expr = content_parent(expr, by_id[child.parent_id].content)
            expr = f"lv_obj_get_child({expr}, {child.sibling_index})"
        return expr

    header = CWriter()
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_sys("stdbool.h")
    header.include_sys("stdint.h")
    props_type = f"ui_component_{name}_props_t"
    header.begin_block(f"typedef struct")
    if component.props:
        for key in component.props:
            header.line(f"const char *{key};")
    else:
        header.line("uint8_t _unused;")
    header.end_block(f" {props_type};")
    header.line(f"lv_obj_t *ui_component_{name}_create(lv_obj_t *parent, int w, int h);")
    header.line(f"lv_obj_t *ui_component_{name}_create_with_props(lv_obj_t *parent, int w, int h, const {props_type} *props);")
    value_types = {
        "text": "const char *", "options": "const char *", "value": "int32_t",
        "checked": "bool", "visible": "bool", "enabled": "bool", "asset": "const void *",
        "bg_color": "uint32_t", "text_color": "uint32_t",
    }
    for widget, binding in external_bindings:
        value_type = value_types.get(binding.prop)
        if value_type:
            header.line(f"bool ui_component_{name}_{widget.c_ident}_set_{binding.prop}(lv_obj_t *component, {value_type} value);")
    # alias for emitter creator names used above
    header.line(f"#define comp_{name}_create ui_component_{name}_create")
    header.line(f"#define comp_{name}_create_with_props ui_component_{name}_create_with_props")

    source = CWriter()
    source.include_local(f"ui_component_{name}.h")
    if any(w.props.get("animation") for w in component.widgets):
        source.include_local("ui_motion.h")
    if version == "8":
        source.include_local("ui_lvgl8.h")
    if embed_font:
        source.include_local("ui_project_font.h")
    image_assets = sorted({image_symbol(str(widget.props["asset"])) for widget in component.widgets
                           if widget.type == "image" and widget.props.get("asset")})
    label_names = {
        widget.c_ident: widget.button_label_ident or f"{widget.c_ident}_label"
        for widget in component.widgets if widget.type == "button" and "text" in widget.props
    }
    local_names = image_safe_identifiers(
        [*(widget.c_ident for widget in component.widgets), *label_names.values()], image_assets,
        reserved=("w", "h", "props", "chart_series", "chart_samples", "sample_index"),
    )
    for symbol in image_assets:
        source.line(f"LV_IMAGE_DECLARE({symbol});")
    source.blank()
    source.begin_block(f"lv_obj_t *ui_component_{name}_create_with_props(lv_obj_t *parent, int w, int h, const {props_type} *props)")
    source.line("(void)props;")
    source.line("if (!parent) return NULL;")
    source.line("lv_obj_t *root = lv_obj_create(parent);")
    source.line("if (!root) return NULL;")
    if component.plain_root:
        source.line("lv_obj_remove_style_all(root);")
    source.line("lv_obj_set_size(root, w, h);")
    source.line("lv_obj_remove_flag(root, LV_OBJ_FLAG_SCROLLABLE);")
    parents: dict[str | None, str] = {None: "root"}
    for widget in component.widgets:
        obj = local_names.get(widget.c_ident, widget.c_ident)
        parent_c = parents.get(widget.parent_id, "root")
        source.line(f"lv_obj_t *{obj} = {_widget_creation(widget, parent_c, version)};")
        source.line(f"if (!{obj}) {{ lv_obj_delete(root); return NULL; }}")
        source.line(f"lv_obj_set_pos({obj}, {_size_expr(widget.x)}, {_size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({obj}, {_size_expr(widget.width)}, {_size_expr(widget.height)});")
        parents[widget.user_id] = content_parent(obj, widget.content)
        emit_content(source, obj, widget.content, version=version, value=widget.props.get("value"),
                     failure="lv_obj_delete(root); return NULL;")
        _emit_layout(source, widget, obj, version)
        if widget.type in {"slider", "bar", "arc"}:
            low, high = int(widget.props.get("min_value", 0)), int(widget.props.get("max_value", 100))
            value = int(widget.props.get("value", low))
            source.line(f"lv_{widget.type}_set_range({obj}, {low}, {high});")
            anim = "" if widget.type == "arc" else ", LV_ANIM_OFF"
            source.line(f"lv_{widget.type}_set_value({obj}, {value}{anim});")
        if widget.type in {"switch", "checkbox"} and widget.props.get("checked"):
            source.line(f"lv_obj_add_state({obj}, LV_STATE_CHECKED);")
        _emit_widget_style_rules(source, widget, obj, embed_font, version=version)
        _emit_motion(source, widget, obj, version)
        if widget.type == "image" and widget.props.get("asset"):
            _emit_image_source(source, widget, obj, version, on_failure="lv_obj_delete(root); return NULL;")
        if widget.type == "label" and "text" in widget.props:
            text = str(widget.props["text"])
            if text.startswith("{{") and text.endswith("}}") and text[2:-2] in component.props:
                key = text[2:-2]
                source.line(f"lv_label_set_text({obj}, (props && props->{key}) ? props->{key} : {c_utf8_string(component.props.get(key, ''))});")
            else:
                source.line(f"lv_label_set_text({obj}, {c_utf8_string(text)});")
        if widget.type == "button" and "text" in widget.props:
            label_ident = label_names[widget.c_ident]
            label_ident = local_names.get(label_ident, label_ident)
            source.line(f"lv_obj_t *{label_ident} = lv_label_create({obj});")
            source.line(f"if (!{label_ident}) {{ lv_obj_delete(root); return NULL; }}")
            source.line(f"lv_label_set_text({label_ident}, {c_utf8_string(str(widget.props['text']))});")
            source.line(f"lv_obj_center({label_ident});")
        if widget.type in {"checkbox", "dropdown", "roller", "textarea"} and "text" in widget.props:
            setters = {
                "checkbox": "lv_checkbox_set_text", "dropdown": "lv_dropdown_set_options",
                "roller": "lv_roller_set_options", "textarea": "lv_textarea_set_text",
            }
            extra = ", LV_ROLLER_MODE_NORMAL" if widget.type == "roller" else ""
            source.line(f"{setters[widget.type]}({obj}, {c_utf8_string(str(widget.props['text']))}{extra});")
    source.line("return root;")
    source.end_block()
    source.blank()
    source.begin_block(f"lv_obj_t *ui_component_{name}_create(lv_obj_t *parent, int w, int h)")
    source.line(f"return ui_component_{name}_create_with_props(parent, w, h, NULL);")
    source.end_block()
    for widget, binding in external_bindings:
        prop = binding.prop
        value_type = value_types.get(prop)
        if not value_type:
            continue
        source.blank()
        source.begin_block(f"bool ui_component_{name}_{widget.c_ident}_set_{prop}(lv_obj_t *component, {value_type} value)")
        source.line("if (!component) return false;")
        source.line(f"lv_obj_t *widget = {component_widget_expr(widget)};")
        source.line("if (!widget) return false;")
        if prop in {"text", "options"}:
            if widget.type == "button":
                source.line("lv_obj_t *label = lv_obj_get_child(widget, 0);")
                source.line("if (!label) return false;")
                source.line("lv_label_set_text(label, value);")
            elif widget.type == "roller":
                source.line("lv_roller_set_options(widget, value, LV_ROLLER_MODE_NORMAL);")
            else:
                setter = {
                    "label": "lv_label_set_text", "checkbox": "lv_checkbox_set_text",
                    "dropdown": "lv_dropdown_set_options", "textarea": "lv_textarea_set_text",
                }.get(widget.type)
                if setter:
                    source.line(f"{setter}(widget, value);")
                else:
                    source.line("return false;")
        elif prop == "value":
            if widget.type == "arc":
                source.line("lv_arc_set_value(widget, value);")
            else:
                ease = "LV_ANIM_ON" if (widget.props.get("animation") or {}).get("value_ms") else "LV_ANIM_OFF"
                source.line(f"lv_{widget.type}_set_value(widget, value, {ease});")
        elif prop == "checked":
            source.line("if (value) lv_obj_add_state(widget, LV_STATE_CHECKED); else lv_obj_remove_state(widget, LV_STATE_CHECKED);")
        elif prop == "visible":
            source.line("if (value) lv_obj_remove_flag(widget, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(widget, LV_OBJ_FLAG_HIDDEN);")
        elif prop == "enabled":
            source.line("if (value) lv_obj_remove_state(widget, LV_STATE_DISABLED); else lv_obj_add_state(widget, LV_STATE_DISABLED);")
        elif prop == "asset":
            if version == "8":
                source.line("if (!ui_image_set_src(widget, value)) return false;")
            else:
                source.line("lv_image_set_src(widget, value);")
        elif prop == "bg_color":
            source.line("lv_obj_set_style_bg_color(widget, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")
        elif prop == "text_color":
            source.line("lv_obj_set_style_text_color(widget, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")
        source.line("return true;")
        source.end_block()
    return header.text(), source.text()


def emit_manifest(project: ProjectIR, *, build: DeviceBuild | None = None) -> str:
    bindings: dict[str, Any] = {}
    for page in project.pages:
        page_map: dict[str, dict[str, str]] = {
            "text": {}, "value": {}, "checked": {}, "visible": {}, "enabled": {},
            "asset": {}, "bg_color": {}, "text_color": {},
        }
        prefix = f"UI_PAGE_{page.name.upper()}"
        for widget in page.widgets:
            for binding in widget.bindings:
                kind = "text" if binding.prop in {"text", "label", "options"} else binding.prop
                if kind not in page_map:
                    continue
                page_map[kind][binding.key] = _enum_token(f"{prefix}_{kind.upper()}", binding.key)
        bindings[page.name] = page_map
    payload = {
        "generator_api_version": project.generator_api_version,
        "project": project.project,
        "framework": project.framework,
        "lvgl_version": project.lvgl_version,
        "screen": {"width": project.screen_width, "height": project.screen_height},
        "initial_page": project.initial_page,
        "pages": [page.name for page in project.pages],
        "components": [component.name for component in project.components],
        "generated_files": [],
        "build": (build or device_build(project)).manifest(),
        "bindings": bindings,
        "input": {"requires_driver": False},
        "languages": sorted(project.translations.keys()),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def emit_ui_generated_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Unified generated UI entry")
    w.line("#pragma once")
    w.include_local("ui_common.h")
    w.include_local("ui_hooks.h")
    w.include_local("ui_router.h")
    w.include_local("ui_controls.h")
    for page in project.pages:
        w.include_local(f"ui_page_{page.name}.h")
    for component in project.components:
        w.include_local(f"ui_component_{component.name}.h")
    return w.text()


def _extract_legacy_slots(text: str) -> list[dict[str, Any]]:
    markers = [
        ("USER_SLOTS", "/* === USER SLOTS BEGIN === */", "/* === USER SLOTS END === */"),
        ("LIFECYCLE", "/* === USER PAGE LIFECYCLE BEGIN === */", "/* === USER PAGE LIFECYCLE END === */"),
        ("CUSTOM", "/* === USER CUSTOM CODE VIA AGENT BEGIN === */", "/* === USER CUSTOM CODE VIA AGENT END === */"),
    ]
    found = []
    for kind, begin, end in markers:
        start = 0
        while True:
            a = text.find(begin, start)
            if a < 0:
                break
            b = text.find(end, a)
            if b < 0:
                break
            body = text[a + len(begin):b].strip("\n")
            if body.strip():
                found.append({"type": kind, "body": body, "lines": body.count("\n") + 1})
            start = b + len(end)
    return found


def export_legacy_slots(output: Path) -> list[dict[str, Any]]:
    legacy_root = output / "user" / "legacy_slots"
    report: list[dict[str, Any]] = []
    for path in list(output.rglob("*.c")) + list(output.rglob("*.cpp")):
        if "user" in path.parts:
            continue
        with path.open(encoding="utf-8") as source:
            # Large generated image and font arrays rarely contain user slots.
            if not any("/* === USER " in line for line in source):
                continue
            source.seek(0)
            slots = _extract_legacy_slots(source.read())
        if not slots:
            continue
        legacy_root.mkdir(parents=True, exist_ok=True)
        export_name = path.name + ".txt"
        export_path = legacy_root / export_name
        chunks = []
        for slot in slots:
            chunks.append(f"/* exported {slot['type']} from {path.name} */\n{slot['body']}\n")
            report.append({
                "source": path.as_posix(),
                "type": slot["type"],
                "export": export_path.as_posix(),
                "lines": slot["lines"],
                "needs_manual_migration": True,
                "suggested_hook": "ui_user_hooks_configure / page hooks",
            })
        export_path.write_text("\n".join(chunks), encoding="utf-8", newline="\n")
    if report:
        legacy_root.mkdir(parents=True, exist_ok=True)
        (legacy_root / "migration_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    return report


def generate_v2(
    spec: dict[str, Any],
    out: Path,
    *,
    preserve_user: bool = True,
    live_preview: bool = False,
    embed_lvgl_font: bool = False,
    resources: ProjectAssets | None = None,
) -> list[Path]:
    from domain.display_profile import project_for_display
    from domain.lvgl_targets import unsupported_widget_setting
    validate_spec(spec)
    project_spec = normalize_project(spec, copy_data=False)
    if str(project_spec.get("lvgl_version")) == "8":
        for scope in [*project_spec["pages"], *project_spec.get("components", [])]:
            for widget in scope.get("widgets", []):
                unsupported = unsupported_widget_setting("8", widget)
                if unsupported:
                    raise ValueError(f"{scope['name']}.{widget['id']}: {unsupported[1]}")
    package_fonts = bool(spec.get("display_target") or spec.get("lvgl_release"))
    embed_lvgl_font = embed_lvgl_font or package_fonts
    design = project_spec
    spec = project_for_display(spec)
    project = lower_project(spec, generator_api_version=2)
    project_spec = normalize_project(spec, copy_data=False)
    project_spec["lvgl_version"] = project.lvgl_version
    device = device_manifest(design, project_spec)
    dependency_paths = materialize_dependencies(project_spec, out, resources=resources,
                                               lvgl8_gif_playback="LV_USE_GIF" in device["required_lvgl_config"])
    font_sources = []
    if package_fonts:
        from infrastructure.lvgl_simulator import materialize_display_fonts
        fonts = materialize_display_fonts(spec, out)
        dependency_paths.extend(fonts)
        font_sources = [p.relative_to(out).as_posix() for p in fonts if p.suffix == ".c"]
    out.mkdir(parents=True, exist_ok=True)
    export_legacy_slots(out)
    paths: list[Path] = list(dependency_paths)
    if uses_motion(project_spec):
        paths.append(_write(out / "ui_motion.h", motion_header()))
    if project.lvgl_version == "8":
        from codegen.lvgl8 import HEADER
        paths.append(_write(out / "ui_lvgl8.h", HEADER))

    for page in project.pages:
        header, source = emit_page_files(project, page, live_preview=live_preview, embed_font=embed_lvgl_font)
        paths.append(_write(out / "pages" / f"ui_page_{page.name}.h", header))
        paths.append(_write(out / "pages" / f"ui_page_{page.name}.c", source))

    for component in project.components:
        header, source = emit_component_files(component, embed_font=embed_lvgl_font, version=project.lvgl_version)
        paths.append(_write(out / "components" / f"ui_component_{component.name}.h", header))
        paths.append(_write(out / "components" / f"ui_component_{component.name}.c", source))

    paths.append(_write(out / "ui_controls.h", emit_controls_header(project)))

    router_h, router_c = emit_router_files(project)
    paths.append(_write(out / "router" / "ui_router.h", router_h))
    paths.append(_write(out / "router" / "ui_router.c", compile_checks(device) + router_c))

    paths.append(_write(out / "ui_common.h", emit_common_header()))
    paths.append(_write(out / "ui_hooks.h", emit_hooks_header(project)))
    paths.append(_write(out / "ui_generated.h", emit_ui_generated_header(project)))

    stub_h, stub_c = emit_user_hooks_stub()
    user_files = {out / "user/ui_user_hooks.h": stub_h, out / "user/ui_user_hooks.c": stub_c}
    paths.extend(write_user_files(user_files, preserve=preserve_user))

    build = device_build(project, font_sources)
    paths.append(_write(out / "CMakeLists.txt", build.cmake(project.project)))
    if project.translations:
        paths.append(_write(out / "ui_strings.json", json.dumps(project.translations, ensure_ascii=False, indent=2) + "\n"))
    manifest = json.loads(emit_manifest(project, build=build))
    manifest.update(device)
    manifest["generated_files"] = delivery_files(out, paths, user_files)
    # delete stale generated files recorded previously + leftover v1 names
    old_manifest_path = out / "ui_manifest.json"
    if old_manifest_path.is_file():
        try:
            old = json.loads(old_manifest_path.read_text(encoding="utf-8"))
            for rel in old.get("generated_files") or []:
                # Direct generation has no ownership receipt for user-edited translations.
                if rel.startswith("user/") or rel == "ui_strings.json":
                    continue
                if rel not in manifest["generated_files"]:
                    stale = out / rel
                    if stale.is_file():
                        stale.unlink()
        except json.JSONDecodeError:
            pass
    keep_pages = {f"ui_page_{page.name}" for page in project.pages}
    keep_comps = {f"ui_component_{component.name}" for component in project.components}
    pages_dir = out / "pages"
    if pages_dir.is_dir():
        for path in pages_dir.glob("*.*"):
            stem = path.stem
            if stem.startswith("page_") or (stem.startswith("ui_page_") and stem not in keep_pages):
                path.unlink(missing_ok=True)
    comps_dir = out / "components"
    if comps_dir.is_dir():
        for path in comps_dir.glob("*.*"):
            stem = path.stem
            if stem.startswith("comp_") or (stem.startswith("ui_component_") and stem not in keep_comps):
                path.unlink(missing_ok=True)
    paths.append(_write(out / "ui_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"))
    return paths
