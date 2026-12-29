#!/usr/bin/env python3
"""LVGL generator API v2: page contexts, hooks, typed bindings, no widget globals."""
from __future__ import annotations
from codegen.binding_emit import binding_keys, emit_binding_enums, emit_options_update, group_targets
from codegen.preview_hooks import LivePreview, emit_demo_call
from codegen.component_props import instance_assets, instance_fields
from codegen.framed import emit_follow_state_callback, follow_state_registration, frame_objects
from codegen.v2_widgets import (
    _POOLED_STYLE_KEYS, _creator, _emit_font_fixups, _emit_image_source, _emit_layout, _emit_motion,
    _emit_widget_style_rules, _size_expr, _style_fingerprint, _widget_creation,
    emit_component_files, frame_follows_state, pooled_style_sets, register_pooled_style,
)
from codegen.widget_content import content_parent, emit_content, emit_initial_state
from codegen.widget_emit_shared import (
    detach_keyboard,
    emit_keyboard_config,
    emit_range_widget,
    emit_text_options_widget,
    emit_textarea_config,
    include_font_helpers,
)
from codegen.theme_tokens import is_token, mark_style
from codegen import presentation

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from codegen.build_layout import DeviceBuild, device_build, emit_cmake
from codegen.cwriter import CWriter
from codegen.i18n import LocaleCatalog, emit_locale_binding_flags, emit_router_locale, has_locale_binding
from codegen.motion import emit_navigation, motion_header, uses_motion
from codegen.device_requirements import compile_checks
from codegen.ir import BindingIR, PageIR, PixelSize, ProjectIR, WidgetIR
from codegen.lower import lower_project
from codegen.pipeline import (
    DeliveryCollector,
    CENTER_STYLE,
    CENTER_STYLE_POOL,
    center_in_parent,
    emit_const_style_tables,
    include_styles_header,
    materialize_generation_assets,
    prepare_generation_target,
)
from codegen.project_files import ordinary_child, write_generated as _write
from codegen.runtime_state import (
    emit_route_snapshots,
    has_mutable_route_widgets,
)
from codegen.c_support import BEGIN, END, c_utf8_string
from domain.project import normalize_project, validate_spec
from domain.focus import is_focusable
from infrastructure.assets import materialize_dependencies
from infrastructure.project_assets import ProjectAssets
from domain.identifiers import c_ident, image_symbol


from codegen.names import enum_token as _enum_token


def _collect_project_style_pool(project: ProjectIR) -> dict[str, dict[str, Any]]:
    pooled: dict[str, dict[str, Any]] = {}
    for scope in (*project.pages, *project.components):
        for widget in scope.widgets:
            for *_selector, props in pooled_style_sets(widget):
                register_pooled_style(pooled, props)
    return pooled


def emit_project_styles_files(project: ProjectIR, pooled: dict[str, dict[str, Any]]) -> tuple[str, str]:
    header = CWriter()
    header.comment(f"Generated project-wide const style pool v{project.generator_api_version}")
    header.line("#pragma once")
    header.include_local("lvgl.h")
    with header.cpp_guard():
        for key in pooled:
            header.line(f"extern const lv_style_t ui_style_{key};")
        header.line(f"extern const lv_style_t {CENTER_STYLE};")

    source = CWriter()
    source.comment(f"Generated project-wide const style pool v{project.generator_api_version}")
    source.include_local("ui_styles.h")
    source.blank()
    source.line(BEGIN)
    if pooled:
        emit_const_style_tables(source, pooled, lvgl_version=project.lvgl_version, external=True)
    else:
        source.line("/* No pooled static styles in this project. */")
    emit_const_style_tables(source, CENTER_STYLE_POOL, lvgl_version=project.lvgl_version, external=True)
    source.line(END)
    return header.text(), source.text()


def _emit_const_styles(source: CWriter, pools: dict[str, dict[str, Any]], lvgl_version: str) -> None:
    emit_const_style_tables(source, pools, lvgl_version=lvgl_version)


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


def _control_prefix(page: PageIR, widget: WidgetIR) -> str:
    # A page's private metadata may force a member alias. The external API and
    # its cross-page collision diagnostics still use the original widget ID.
    return f"{page.name}_{c_ident(widget.user_id)}"


def history_entry_bytes(page_count: int) -> int:
    """The private history only stores validated, zero-based page IDs."""
    if page_count <= 256:
        return 1
    if page_count <= 65536:
        return 2
    return 4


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
    header.include_local("ui_common.h")
    header.blank()
    header.line("#ifdef __cplusplus")
    header.line('extern "C" {')
    header.line("#endif")
    header.blank()
    header.line("#ifndef UI_CONTROL_TEXT_CAPACITY")
    header.line(f"#define UI_CONTROL_TEXT_CAPACITY {int(project.control_text_capacity)}")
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
                f"ui_control_result_t ui_control_{_control_prefix(page, widget)}_set_{binding.prop}"
                f"(ui_router_t *router, {value_type} value);"
            )
    header.blank()
    header.line("#ifdef __cplusplus")
    header.line("}")
    header.line("#endif")
    return header.text()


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
    live_preview: LivePreview = False,
    embed_font: bool = False,
    catalog: LocaleCatalog | None = None,
    style_pool: dict[str, dict[str, Any]] | None = None,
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
    header.begin_cpp_guard()
    header.line(f"typedef struct {type_name} {type_name};")
    header.line(f"typedef struct {hooks_name} {hooks_name};")
    header.line(f"#define {prefix}_IDENTITY 0x{_page_identity(page):08X}u")
    emit_binding_enums(header, prefix, bindings, f"页面 {page.name}", skip_empty=True)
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
    if project.translations:
        emit_locale_binding_flags(header, page)
    header.line("bool initialized;")
    header.line("bool restoring_runtime_state;")
    header.end_block(";")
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
    if catalog:
        header.line(f"void ui_page_{page.name}_apply_locale({type_name} *page);")
    header.end_cpp_guard()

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
                helper = f"ui_router_init_{_control_prefix(page, widget)}_asset"
                asset_initializers[binding.key] = helper
                source.line(f"bool {helper}({type_name} *page, lv_obj_t *box, const void *design_src);")
    if embed_font:
        source.include_local("ui_project_font.h")
    for name in dict.fromkeys(w.props["component"] for w in page.widgets if w.props.get("component")):
        source.include_local(f"ui_component_{name}.h")
    image_assets = sorted({
        image_symbol(str(widget.props["asset"]))
        for widget in page.widgets
        if widget.type == "image" and widget.props.get("asset")
    } | {image_symbol(asset) for _, asset in instance_assets(project, page.widgets)})
    for symbol in image_assets:
        source.line(f"LV_IMAGE_DECLARE({symbol});")
    if live_preview and project.lvgl_version != "8":
        source.line("void ui_sim_widget_created(lv_obj_t *obj);")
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
    # style pool: reuse project-wide deduplicated ui_styles.h/.c when provided, else fall back to page-local
    local_pooled: dict[str, dict[str, Any]] = {}
    page_uses_pooled = False
    for widget in page.widgets:
        for *_selector, props in pooled_style_sets(widget):
            page_uses_pooled = True
            if style_pool is None:
                register_pooled_style(local_pooled, props)
    pooled = style_pool if style_pool is not None else local_pooled
    # ui_styles.h goes here once the body shows it is needed (pooled or centering styles).
    styles_include = source.mark()
    if style_pool is None and local_pooled:
        _emit_const_styles(source, local_pooled, project.lvgl_version)
    if any(widget.visual_ident and frame_follows_state(widget) for widget in page.widgets):
        emit_follow_state_callback(source, project.lvgl_version)

    def framed(target: WidgetIR) -> tuple[str, ...]:
        """A framed container's content object and frame: visibility, opacity and state reach both."""
        return frame_objects(f"page->{target.c_ident}", f"page->{target.visual_ident}" if target.visual_ident else None)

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
                    for obj in framed(target):
                        source.line(f"if ({obj}) lv_obj_remove_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
            elif action == "hide":
                target = by_id.get(str(event.payload.get("target")))
                if target:
                    for obj in framed(target):
                        source.line(f"if ({obj}) lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
            elif action == "toggle":
                target = by_id.get(str(event.payload.get("target")))
                if target:
                    source.line(f"if (page->{target.c_ident}) {{")
                    source._indent += 1
                    source.line(f"if (lv_obj_has_state(page->{target.c_ident}, LV_STATE_CHECKED)) lv_obj_remove_state(page->{target.c_ident}, LV_STATE_CHECKED);")
                    source.line(f"else lv_obj_add_state(page->{target.c_ident}, LV_STATE_CHECKED);")
                    for frame in framed(target)[1:]:
                        source.line(f"if ({frame}) {{ if (lv_obj_has_state(page->{target.c_ident}, LV_STATE_CHECKED)) lv_obj_add_state({frame}, LV_STATE_CHECKED); "
                                    f"else lv_obj_remove_state({frame}, LV_STATE_CHECKED); }}")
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
                        for item in framed(target):
                            source.line(f"lv_obj_{'remove' if bool(value) else 'add'}_flag({item}, LV_OBJ_FLAG_HIDDEN);")
                    elif prop == "checked":
                        for item in framed(target):
                            source.line(f"lv_obj_{'add' if bool(value) else 'remove'}_state({item}, LV_STATE_CHECKED);")
                    elif prop == "value" and target.type in {"slider", "bar", "arc", "spinbox"}:
                        setter = f"lv_{target.type}_set_value"
                        if target.type in {"arc", "spinbox"}:
                            source.line(f"{setter}({obj}, {int(value)});")
                        else:
                            ease = "LV_ANIM_ON" if (target.props.get("animation") or {}).get("value_ms") else "LV_ANIM_OFF"
                            source.line(f"{setter}({obj}, {int(value)}, {ease});")
                    elif prop == "text":
                        text = c_utf8_string(str(value))
                        if target.type == "label":
                            source.line(f"lv_label_set_text_static({obj}, {text});")
                        elif target.type == "checkbox":
                            source.line(f"lv_checkbox_set_text({obj}, {text});")
                        elif target.type == "dropdown":
                            source.line(f"lv_dropdown_set_options({obj}, {text});")
                        elif target.type == "roller":
                            source.line(f"lv_roller_set_options({obj}, {text}, LV_ROLLER_MODE_NORMAL);")
                        elif target.type == "textarea":
                            source.line(f"lv_textarea_set_text({obj}, {text});")
                        elif target.type == "button" and target.button_label_ident:
                            source.line(f"if (page->{target.button_label_ident}) lv_label_set_text_static(page->{target.button_label_ident}, {text});")
                    elif prop == "opa":
                        for item in framed(target):
                            source.line(f"lv_obj_set_style_opa({item}, {int(value)}, LV_PART_MAIN);")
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
        if is_token(page.bg_color):
            mark_style(source, "page->root", "bg_color", page.bg_color, "LV_PART_MAIN")
        else:
            hex_code = str(page.bg_color).strip().lstrip("#").upper()
            source.line(f"lv_obj_set_style_bg_color(page->root, lv_color_hex(0x{hex_code}), LV_PART_MAIN);")
        source.line("lv_obj_set_style_bg_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);")
    if embed_font:
        source.line("lv_obj_set_style_text_font(page->root, &ui_project_font, LV_PART_MAIN);")
        source.line("lv_obj_set_style_text_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);")
    parents = {None: "page->root"}
    has_fail = bool(page.widgets)
    for widget in page.widgets:
        source.source_marker(widget.dsl_path, entity="widget", object_id=widget.user_id)
        parent_c = parents.get(widget.parent_id, "page->root")
        parent_is_flex = widget.parent_id in flex_parents
        skip_pos = parent_is_flex or widget.grid is not None or widget.type == "keyboard"
        if widget.needs_visual_frame and widget.visual_ident:
            source.line(f"page->{widget.visual_ident} = lv_obj_create({parent_c});")
            source.line(f"if (!page->{widget.visual_ident}) goto fail;")
            if not skip_pos:
                source.line(f"lv_obj_set_pos(page->{widget.visual_ident}, {_size_expr(widget.x)}, {_size_expr(widget.y)});")
            source.line(f"lv_obj_set_size(page->{widget.visual_ident}, {_size_expr(widget.width)}, {_size_expr(widget.height)});")
            source.line(f"lv_obj_remove_flag(page->{widget.visual_ident}, LV_OBJ_FLAG_SCROLLABLE);")
            source.line(f"page->{widget.c_ident} = lv_obj_create({parent_c});")
        elif widget.props.get("component"):
            instance_props = widget.props.get("props") if isinstance(widget.props.get("props"), dict) else {}
            if instance_props:
                component = next(c for c in project.components if c.name == widget.props["component"])
                fields = instance_fields(component, instance_props.items())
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
        source.line(f"if (!page->{widget.c_ident}) goto fail;")
        if widget.needs_visual_frame and widget.visual_ident:
            # Style-less content object of a framed container (codegen.framed).
            source.line(f"lv_obj_remove_style_all(page->{widget.c_ident});")
        if widget.type != "keyboard":
            if not skip_pos:
                source.line(f"lv_obj_set_pos(page->{widget.c_ident}, {_size_expr(widget.x)}, {_size_expr(widget.y)});")
            source.line(f"lv_obj_set_size(page->{widget.c_ident}, {_size_expr(widget.width)}, {_size_expr(widget.height)});")
        parents[widget.user_id] = content_parent(f"page->{widget.c_ident}", widget.content)
        # Only plain containers opt out of scrolling (as in v3/v4 and the preview);
        # list, table, tabview and tileview keep LVGL's own scrolling.
        if widget.type in {"container", "custom_container"}:
            if widget.props.get("scrollable"):
                source.line(f"lv_obj_add_flag(page->{widget.c_ident}, LV_OBJ_FLAG_SCROLLABLE);")
            else:
                source.line(f"lv_obj_remove_flag(page->{widget.c_ident}, LV_OBJ_FLAG_SCROLLABLE);")
        if widget.type == "label" and "text" in widget.props:
            source.line(f"lv_label_set_text_static(page->{widget.c_ident}, {c_utf8_string(str(widget.props['text']))});")
        if widget.needs_button_label and widget.button_label_ident:
            source.line("{")
            source._indent += 1
            source.line(f"page->{widget.button_label_ident} = lv_label_create(page->{widget.c_ident});")
            source.line(f"if (!page->{widget.button_label_ident}) goto fail;")
            source.line(f"lv_label_set_text_static(page->{widget.button_label_ident}, {c_utf8_string(str(widget.props.get('text', '')))});")
            center_in_parent(source, f"page->{widget.button_label_ident}")
            source._indent -= 1
            source.line("}")
        if widget.type == "image" and widget.props.get("asset"):
            bound_init = next((asset_initializers[b.key] for b in widget.bindings
                               if b.prop == "asset" and b.key in asset_initializers), None)
            _emit_image_source(source, widget, f"page->{widget.c_ident}", project.lvgl_version,
                               on_failure="goto fail;", bound_init=bound_init)
        if widget.type in {"slider", "bar", "arc"}:
            mn = int(widget.props.get("min_value", 0))
            mx = int(widget.props.get("max_value", 100))
            val = int(widget.props.get("value", mn))
            emit_range_widget(
                source, widget.type, f"page->{widget.c_ident}",
                min_value=mn, max_value=mx, value=val, lvgl_version=project.lvgl_version,
                arc_label_expr=f"page->{widget.arc_label_ident}" if widget.arc_label_ident else None,
                arc_label_text=str(widget.props["text"]) if "text" in widget.props else None,
                arc_label_fail="goto fail;",
            )
        emit_text_options_widget(
            source, widget.type, f"page->{widget.c_ident}",
            text=str(widget.props["text"]) if "text" in widget.props else None,
            selected=widget.props.get("value"),
        )
        emit_content(source, f"page->{widget.c_ident}", widget.content, version=project.lvgl_version, embed_font=embed_font,
                     value=widget.props.get("value"), failure="goto fail;")
        if widget.type == "textarea":
            height_px = int(getattr(widget.height, "value", 0) or 0) if isinstance(widget.height, PixelSize) else 0
            emit_textarea_config(
                source, f"page->{widget.c_ident}", height_px=height_px,
                placeholder=str(widget.props["placeholder"]) if widget.props.get("placeholder") else None,
            )
        if widget.type == "keyboard":
            emit_keyboard_config(
                source, f"page->{widget.c_ident}",
                height_px=int(getattr(widget.height, "value", 120) or 120),
            )
        emit_initial_state(source, f"page->{widget.c_ident}", widget.type, widget.props.get("checked"), widget.props.get("value"))
        _emit_layout(source, widget, f"page->{widget.c_ident}", project.lvgl_version)
        frame = f"page->{widget.visual_ident}" if widget.visual_ident else None
        _emit_widget_style_rules(source, widget, f"page->{widget.c_ident}", embed_font, pooled=True, style_pool=pooled, version=project.lvgl_version,
                                 default_font_size=project.default_font_size, named_fonts=frozenset(project.named_font_ids),
                                 frame=frame)
        if frame and frame_follows_state(widget):
            source.line(follow_state_registration(f"page->{widget.c_ident}", frame, project.lvgl_version))
        _emit_font_fixups(source, widget, f"page->{widget.c_ident}", embed_font, project.lvgl_version,
                          default_font_size=project.default_font_size, named_fonts=frozenset(project.named_font_ids))
        _emit_motion(source, widget, f"page->{widget.c_ident}", project.lvgl_version,
                     f"page->{widget.visual_ident}" if widget.visual_ident else None)
        if live_preview and project.lvgl_version != "8":
            source.line(f"ui_sim_widget_created(page->{widget.c_ident});")
            if widget.visual_ident:
                source.line(f"ui_sim_widget_created(page->{widget.visual_ident});")
        emit_demo_call(source, live_preview, "pages", page.name, widget.user_id, f"page->{widget.c_ident}")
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
    presentation.page_timeline_init(source, page)
    source.line("page->initialized = true;")
    if catalog:
        source.line(f"ui_page_{page.name}_apply_locale(page);")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);")
    source.line("return true;")
    if has_fail:
        source._indent -= 1
        source.line("fail:")
        source._indent += 1
        source.line(f"ui_page_{page.name}_deinit(page);")
        source.line("return false;")
    source.end_block()

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_deinit({type_name} *page)")
    source.line(f"if (!page || page->identity != {prefix}_IDENTITY) return;")
    source.begin_block("if (page->initialized)")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);")
    source.end_block()
    if keyboards and textareas:
        detach_keyboard(source, f"page->{keyboards[0].c_ident}", (f"page->{ta.c_ident}" for ta in textareas))
    for widget in page.widgets:
        if widget.visual_ident and frame_follows_state(widget):
            # LVGL 8 removes input-group membership in the content destructor.
            # Its earlier sibling (the visual frame) may already be freed then.
            obj = f"page->{widget.c_ident}"
            source.line(f"if ({obj}) lv_obj_remove_event_cb({obj}, ui_frame_follow_state);")
    source.line("if (page->root) lv_obj_delete(page->root);")
    source.line("memset(page, 0, sizeof(*page));")
    source.end_block()

    source.blank()
    source.begin_block(f"lv_obj_t *ui_page_{page.name}_root({type_name} *page)")
    source.line(f"return (page && page->initialized && page->identity == {prefix}_IDENTITY) ? page->root : NULL;")
    source.end_block()

    if catalog:
        catalog.page_function(source, project, page)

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
        for key, entries in group_targets(bindings[kind]).items():
            token = _enum_token(f"{prefix}_{kind.upper()}", key)
            source.line(f"case {token}:")
            source._indent += 1
            if kind == "value" and project.lvgl_version == "8" and any(w.type == "arc" for w, _ in entries):
                source.line("if (value < INT16_MIN || value > INT16_MAX) return false;")
            if kind == "asset" and project.lvgl_version == "8":
                images = [w for w, _ in entries if w.type == "image"]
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
                for target, binding in entries:
                    presentation.bound_update(source, page, target, kind, f"page->{target.c_ident}",
                                              lambda: body_builder(source, target, binding))
                source.line("return true;")
            source._indent -= 1
        source.line("default: return false;")
        source.end_block()
        source.end_block()

    def text_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        if catalog and has_locale_binding(widget):
            w.line(f"page->locale_overrides.{widget.c_ident} = true;")
        if widget.type in {"dropdown", "roller"}:
            obj = f"page->{widget.c_ident}"
            with w.block(f"if ({obj})"):
                emit_options_update(w, widget.type, obj, version=project.lvgl_version)
            return
        setters = {
            "label": "lv_label_set_text", "checkbox": "lv_checkbox_set_text", "textarea": "lv_textarea_set_text",
        }
        setter = setters.get(widget.type)
        if setter:
            w.line(f"if (page->{widget.c_ident}) {setter}(page->{widget.c_ident}, value);")
        elif widget.type == "button" and widget.button_label_ident:
            w.line(f"if (page->{widget.button_label_ident}) lv_label_set_text(page->{widget.button_label_ident}, value);")

    def value_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        if widget.type in {"slider", "bar"}:
            ease = "LV_ANIM_ON" if (widget.props.get("animation") or {}).get("value_ms") else "LV_ANIM_OFF"
            w.line(f"if (page->{widget.c_ident}) lv_{widget.type}_set_value(page->{widget.c_ident}, value, {ease});")
        elif widget.type in {"arc", "spinbox"}:
            w.line(f"if (page->{widget.c_ident}) lv_{widget.type}_set_value(page->{widget.c_ident}, value);")
            if widget.arc_label_ident:
                w.line("{")
                w._indent += 1
                w.line("char buf[16];")
                w.line("lv_snprintf(buf, sizeof(buf), \"%d\", (int)value);")
                w.line(f"if (page->{widget.arc_label_ident}) lv_label_set_text(page->{widget.arc_label_ident}, buf);")
                w._indent -= 1
                w.line("}")

    def checked_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        for obj in framed(widget):
            w.line(f"if ({obj}) {{ if (value) lv_obj_add_state({obj}, LV_STATE_CHECKED); else lv_obj_remove_state({obj}, LV_STATE_CHECKED); }}")

    def visible_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        for obj in framed(widget):
            w.line(f"if ({obj}) {{ if (value) lv_obj_remove_flag({obj}, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN); }}")

    def enabled_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        for obj in framed(widget):
            w.line(f"if ({obj}) {{ if (value) lv_obj_remove_state({obj}, LV_STATE_DISABLED); else lv_obj_add_state({obj}, LV_STATE_DISABLED); }}")

    def asset_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        if widget.type == "image":
            w.line(f"if (page->{widget.c_ident}) lv_image_set_src(page->{widget.c_ident}, value);")

    def bg_color_body(w: CWriter, widget: WidgetIR, binding: BindingIR) -> None:
        obj = framed(widget)[-1]  # a framed container draws its background on the frame
        w.line(f"if ({obj}) lv_obj_set_style_bg_color({obj}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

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
    ordered = []
    for index, widget in enumerate(page.widgets):
        if not is_focusable({**widget.props, "type": widget.type}):
            continue
        raw_order = widget.props.get("focus_order")
        order_val = int(raw_order) if isinstance(raw_order, int) and not isinstance(raw_order, bool) else None
        ordered.append((order_val is None, order_val if order_val is not None else 0, index, widget))
    ordered.sort(key=lambda item: (item[0], item[1], item[2]))
    for _none, _ord, _idx, widget in ordered:
        source.line(f"if (page->{widget.c_ident}) lv_group_add_obj(group, page->{widget.c_ident});")
    source.end_block()
    source.line(END)
    include_font_helpers(source, styles_include)
    include_styles_header(source, styles_include, pooled=page_uses_pooled and style_pool is not None)
    return header.text(), source.text()


def emit_router_files(project: ProjectIR, *, embed_font=False) -> tuple[str, str]:
    controls = _project_external_controls(project)
    checked_assets = project.lvgl_version == "8" and any(b.prop == "asset" for _, _, b in controls)
    # LVGL 8 image assignments commit only after the decoder accepts the source.
    has_standard_controls = any(not checked_assets or b.prop != "asset" for _, _, b in controls)
    has_snapshots = has_mutable_route_widgets(project)
    controls_by_page: dict[str, list[tuple[WidgetIR, BindingIR]]] = {}
    for page, widget, binding in controls:
        controls_by_page.setdefault(page.name, []).append((widget, binding))

    seen_page_ids: dict[str, str] = {}
    for page in project.pages:
        page_token = f"UI_PAGE_ID_{page.name.upper()}"
        prev_page = seen_page_ids.get(page_token)
        if prev_page is not None and prev_page != page.name:
            raise ValueError(
                f"页面名折叠后冲突：{prev_page!r} 与 {page.name!r} 均生成枚举 {page_token}"
            )
        seen_page_ids[page_token] = page.name

    def control_field(page: PageIR, widget: WidgetIR, binding: BindingIR) -> str:
        return f"{_control_prefix(page, widget)}_{binding.prop}"

    seen_control_fields: dict[str, str] = {}
    for page, widget, binding in controls:
        field_name = control_field(page, widget, binding)
        owner = f"{page.name}.{widget.user_id}.{binding.prop}"
        prev_owner = seen_control_fields.get(field_name)
        if prev_owner is not None and prev_owner != owner:
            raise ValueError(
                f"外部控制字段名冲突：{prev_owner} 与 {owner} 均生成字段 {field_name}"
            )
        seen_control_fields[field_name] = owner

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
    header.include_local("ui_hooks.h")
    if project.overlays:
        header.include_local("ui_overlay.h")
    if any(p.timelines for p in project.pages):
        header.include_local("ui_timeline.h")
    header.begin_cpp_guard()
    presentation.router_interface(header, project)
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
    presentation.router_state(source, project)
    source.line("lv_obj_t *parent;")
    source.line("const ui_project_hooks_t *hooks;")
    source.line("void *user_data;")
    source.line("ui_page_id_t current;")
    history_type = f"uint{8 * history_entry_bytes(len(project.pages))}_t"
    source.line(f"{history_type} history[UI_ROUTER_HISTORY];")
    source.begin_block("union")
    for page in project.pages:
        source.line(f"ui_page_{page.name}_t {page.name};")
    source.end_block(" active;")
    if has_snapshots:
        source.line(f"ui_route_snapshot_t *snapshots[{len(project.pages)}];")
        if project.translations:
            source.line(f"ui_locale_t snapshot_locales[{len(project.pages)}];")
    if controls:
        source.begin_block("struct")
        # Keep naturally aligned fields together. The order in which controls
        # are applied is independent of their storage order.
        byte_fields = []
        for page, widget, binding in controls:
            field = control_field(page, widget, binding)
            byte_fields.append(f"uint8_t state_{field};")
            if binding.prop in {"text", "options"}:
                byte_fields.append(f"char {field}[UI_CONTROL_TEXT_CAPACITY];")
            elif binding.prop in {"checked", "visible", "enabled"}:
                byte_fields.append(f"bool {field};")
            elif binding.prop == "value":
                source.line(f"int32_t {field};")
            elif binding.prop == "asset":
                source.line(f"const void *{field};")
                if checked_assets:
                    source.line(f"const void *pending_{field};")
            else:
                source.line(f"uint32_t {field};")
        for line in byte_fields:
            source.line(line)
        source.end_block(" controls;")
    source.line("uint32_t control_update_depth;")
    source.line("uint8_t history_len;")
    if controls:
        source.line("bool control_batch_dirty;")
        source.line("bool control_batch_deferred;")
    if checked_assets:
        source.line("bool restore_cached_assets_only;")
    source.line("bool has_page;")
    source.line("bool owns_storage;")
    source.end_block(";")
    presentation.router_functions(source, project, embed_font)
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
    if controls:
        source.begin_block("static bool ui_router_apply_controls(ui_router_t *router, ui_page_id_t page, bool pending_only)")
        source.line("if (!router || !router->has_page || router->current != page) return false;")
        if has_standard_controls:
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
    if controls:
        source.line("bool dirty = router->control_batch_dirty;")
        source.line("bool deferred = router->control_batch_deferred;")
        source.line("router->control_batch_dirty = false;")
        source.line("router->control_batch_deferred = false;")
        source.line("if (!dirty) return UI_CONTROL_OK;")
        source.line("if (!router->has_page) return UI_CONTROL_DEFERRED;")
        source.line("if (!ui_router_apply_controls(router, router->current, true)) return UI_CONTROL_APPLY_FAILED;")
        source.line("return deferred ? UI_CONTROL_DEFERRED : UI_CONTROL_OK;")
    else:
        source.line("return UI_CONTROL_OK;")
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
    def restore(target):
        source.line(f"ui_route_restore(&router->active, &ui_route_layouts[{target}], router->snapshots[{target}]);")
        if project.translations:
            source.begin_block(f"if (router->snapshots[{target}] && router->snapshot_locales[{target}] != ui_i18n_get_locale())")
            for p in project.pages:
                source.line(f"if ({target} == UI_PAGE_ID_{p.name.upper()}) ui_page_{p.name}_apply_locale(&router->active.{p.name});")
            source.end_block()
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
            restore("page")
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
        if project.translations:
            source.line("if (had_page) router->snapshot_locales[previous] = ui_i18n_get_locale();")
    source.line("ui_router_deinit_active(router);")
    source.begin_block("if (!ui_router_init_page(router, page))")
    if checked_assets:
        source.begin_block("if (had_page)")
        source.line("router->restore_cached_assets_only = true;")
        if project.theme_slots or project.overlays or any(p.timelines for p in project.pages):
            source.begin_block("if (ui_router_init_page(router, previous))")
            presentation.page_presented(source, project)
            source.end_block()
        else:
            source.line("(void)ui_router_init_page(router, previous);")
        source.line("router->restore_cached_assets_only = false;")
        source.end_block()
    else:
        source.begin_block("if (had_page && ui_router_init_page(router, previous))")
        if has_snapshots:
            restore("previous")
        source.line("router->current = previous;")
        source.line("router->has_page = true;")
        if controls:
            source.line("ui_router_apply_controls(router, previous, false);")
        presentation.page_presented(source, project)
        source.end_block()
    source.line("return false;")
    source.end_block()
    if project.overlays:
        source.line("while (router->overlay_top) ui_overlay_hide(router->overlay_top);")
    if has_snapshots and not checked_assets:
        restore("page")
    source.line("if (action == UI_ROUTE_BACK) router->history_len--;")
    source.begin_block("else if (action == UI_ROUTE_PUSH && had_page)")
    source.line("if (router->history_len == UI_ROUTER_HISTORY) { memmove(router->history, router->history + 1, (UI_ROUTER_HISTORY - 1) * sizeof(router->history[0])); router->history_len--; }")
    source.line(f"router->history[router->history_len++] = ({history_type})previous;")
    source.end_block()
    if not checked_assets:
        source.line("router->current = page;")
        source.line("router->has_page = true;")
        if controls:
            source.line("ui_router_apply_controls(router, page, false);")
    presentation.page_presented(source, project)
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
    if project.palettes:
        source.line("ui_router_set_theme(router, (ui_theme_t)0);")
    if project.overlays:
        source.line("if (!ui_overlays_mount(router)) return NULL;")
    cleanup = "ui_overlays_dispose(router); " if project.overlays else ""
    source.line(f"if (!ui_router_load(router, UI_PAGE_ID_{project.initial_page.upper()}, UI_ROUTE_REPLACE)) {{ {cleanup}return NULL; }}")
    source.line("return router;")
    source.end_block()
    source.blank()
    source.begin_block("ui_router_t *ui_router_create(lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data)")
    source.line("ui_router_t *router = lv_malloc(sizeof(*router));")
    source.line("if (!router) return NULL;")
    source.line("if (!ui_router_init_in_place(router, sizeof(*router), parent, hooks, user_data)) { lv_free(router); return NULL; }")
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
    source.line("ui_page_id_t page = (ui_page_id_t)router->history[router->history_len - 1];")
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
    if has_standard_controls:
        source.blank()
        source.comment("Publish the cached value immediately only for an active page outside a batch.")
        source.begin_block("static ui_control_result_t ui_control_record(ui_router_t *router, ui_page_id_t page, uint8_t *state)")
        source.line("bool active = router->has_page && router->current == page;")
        source.line("*state = UI_CONTROL_CACHED_BIT;")
        source.line("if (!router->control_update_depth) return active ? UI_CONTROL_OK : UI_CONTROL_DEFERRED;")
        source.line("router->control_batch_dirty = true;")
        source.line("if (active) *state |= UI_CONTROL_PENDING_BIT;")
        source.line("else router->control_batch_deferred = true;")
        source.line("return UI_CONTROL_QUEUED;")
        source.end_block()
    for page, widget, binding in controls:
        value_type = _control_value_type(binding.prop)
        if not value_type:
            continue
        field = control_field(page, widget, binding)
        source.blank()
        source.begin_block(
            f"ui_control_result_t ui_control_{_control_prefix(page, widget)}_set_{binding.prop}"
            f"(ui_router_t *router, {value_type} value)"
        )
        if binding.prop == "value" and widget.type == "arc" and project.lvgl_version == "8":
            source.line("if (value < INT16_MIN || value > INT16_MAX) return UI_CONTROL_INVALID_ARGUMENT;")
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
        source.line(f"ui_control_result_t result = ui_control_record(router, UI_PAGE_ID_{page.name.upper()}, &router->controls.state_{field});")
        source.line("if (result != UI_CONTROL_OK) return result;")
        source.line(f"return {control_apply_call(page, binding, f'router->controls.{field}')} ? UI_CONTROL_OK : UI_CONTROL_APPLY_FAILED;")
        source.end_block()
    source.blank()
    source.begin_block("void ui_router_deinit(ui_router_t *router)")
    if project.overlays:
        source.line("if (router) ui_overlays_dispose(router);")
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
    source.line("if (owns_storage) lv_free(router);")
    source.end_block()
    emit_router_locale(header, source, project)
    header.end_cpp_guard()
    return header.text(), source.text()


def emit_common_header() -> str:
    w = CWriter()
    w.comment("Shared generated UI types")
    w.line("#pragma once")
    with w.cpp_guard():
        w.line("typedef struct ui_router_t ui_router_t;")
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
    with w.cpp_guard():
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


def emit_manifest(project: ProjectIR, *, build: DeviceBuild | None = None) -> str:
    bindings: dict[str, Any] = {}
    for page in project.pages:
        prefix = f"UI_PAGE_{page.name.upper()}"
        bindings[page.name] = binding_keys(prefix, _collect_bindings(page), f"页面 {page.name}")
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
    with w.cpp_guard():
        pass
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
    legacy_root = ordinary_child(output, "user/legacy_slots")
    if legacy_root is None:
        raise ValueError("旧代码迁移目录不可指向链接。")
    report: list[dict[str, Any]] = []
    for path in list(output.rglob("*.c")) + list(output.rglob("*.cpp")):
        relative = path.relative_to(output)
        if relative.parts[0].casefold() == "user" or not ordinary_child(output, relative.as_posix()):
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
        chunks = [f"/* exported {slot['type']} from {path.name} */\n{slot['body']}\n" for slot in slots]
        contents = "\n".join(chunks)
        # Multiple folders (or an earlier migration) can have the same basename.
        suffix = 1
        while True:
            export_name = path.name + ("" if suffix == 1 else f".{suffix}") + ".txt"
            export_path = ordinary_child(legacy_root, export_name)
            if export_path is None:
                raise ValueError(f"旧代码备份路径无效：{export_name}")
            if not export_path.exists() or export_path.read_bytes() == contents.encode("utf-8"):
                break
            suffix += 1
        _write(export_path, contents)
        for slot in slots:
            report.append({
                "source": path.as_posix(),
                "type": slot["type"],
                "export": export_path.as_posix(),
                "lines": slot["lines"],
                "needs_manual_migration": True,
                "suggested_hook": "ui_user_hooks_configure / page hooks",
            })
    if report:
        legacy_root.mkdir(parents=True, exist_ok=True)
        _write(legacy_root / "migration_report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def generate_v2(
    spec: dict[str, Any],
    out: Path,
    *,
    preserve_user: bool = True,
    live_preview: LivePreview = False,
    embed_lvgl_font: bool = False,
    resources: ProjectAssets | None = None,
    per_size_fonts: bool = True,
) -> list[Path]:
    out = Path(out)
    prep = prepare_generation_target(
        spec,
        api_version=2,
        out=out,
        embed_lvgl_font=embed_lvgl_font,
        resources=resources,
        validate_v2_spec=True,
    )
    project_spec = prep.display_spec
    device = prep.device
    embed_lvgl_font = prep.embed_lvgl_font
    project = lower_project(project_spec, generator_api_version=2)
    dependency_paths, font_sources = materialize_generation_assets(
        prep,
        out,
        lvgl_version=project.lvgl_version,
        lvgl8_gif_playback="LV_USE_GIF" in device["required_lvgl_config"],
        per_size_fonts=per_size_fonts,
        live_preview=live_preview,
    )
    delivery = DeliveryCollector(out, dependency_paths)
    catalog = LocaleCatalog(project_spec) if project.translations else None
    if catalog:
        catalog.emit(delivery)
    export_legacy_slots(out)
    if uses_motion(project_spec):
        delivery.write("ui_motion.h", motion_header())
    if project.lvgl_version == "8":
        from codegen.lvgl8 import HEADER
        delivery.write("ui_lvgl8.h", HEADER)

    project_styles = _collect_project_style_pool(project)
    styles_h, styles_c = emit_project_styles_files(project, project_styles)
    delivery.write("ui_styles.h", styles_h)
    delivery.write("ui_styles.c", styles_c)

    for page in project.pages:
        header, source = emit_page_files(
            project, page, live_preview=live_preview, embed_font=embed_lvgl_font,
            catalog=catalog, style_pool=project_styles,
        )
        delivery.write(f"pages/ui_page_{page.name}.h", header)
        delivery.write(f"pages/ui_page_{page.name}.c", source)

    for component in project.components:
        header, source = emit_component_files(
            component, embed_font=embed_lvgl_font, version=project.lvgl_version, live_preview=live_preview,
            catalog=catalog, style_pool=project_styles,
            default_font_size=project.default_font_size, named_fonts=frozenset(project.named_font_ids),
        )
        delivery.write(f"components/ui_component_{component.name}.h", header)
        delivery.write(f"components/ui_component_{component.name}.c", source)

    delivery.write("ui_controls.h", emit_controls_header(project))

    presentation.runtime_headers(delivery, project)
    router_h, router_c = emit_router_files(project, embed_font=embed_lvgl_font)
    delivery.write("router/ui_router.h", router_h)
    delivery.write("lv_conf_ui_requirements.h", "#pragma once\n" + compile_checks(device))
    timeline_impl = "#define UI_TIMELINE_IMPLEMENTATION\n" if any(p.timelines for p in project.pages) else ""
    delivery.write("router/ui_router.c", timeline_impl + '#include "lv_conf_ui_requirements.h"\n' + router_c)

    delivery.write("ui_common.h", emit_common_header())
    delivery.write("ui_hooks.h", emit_hooks_header(project))
    delivery.write("ui_generated.h", emit_ui_generated_header(project))

    stub_h, stub_c = emit_user_hooks_stub()
    delivery.write_user(
        {"user/ui_user_hooks.h": stub_h, "user/ui_user_hooks.c": stub_c},
        preserve=preserve_user,
    )

    build = device_build(project, font_sources)
    delivery.write("CMakeLists.txt", build.cmake(project.project))
    if project.translations:
        delivery.write_json("ui_strings.json", project.translations)
    manifest = json.loads(emit_manifest(project, build=build))
    manifest.update(device)
    manifest["generated_files"] = delivery.inventory()
    delivery.cleanup_stale(
        keep_rel=manifest["generated_files"],
        keep_pages={f"ui_page_{page.name}" for page in project.pages},
        keep_components={f"ui_component_{component.name}" for component in project.components},
    )
    delivery.write_json("ui_manifest.json", manifest)
    return delivery.paths
