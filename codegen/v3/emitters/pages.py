#!/usr/bin/env python3
"""Page header/source emission for Generator API v3."""
from __future__ import annotations
from codegen.theme_tokens import is_token, mark_style
from codegen.presentation import page_timeline_init
from codegen.component_props import instance_assets

from codegen.cwriter import CWriter
from codegen.widget_emit_shared import include_font_helpers
from codegen.pipeline import include_styles_header
from codegen.i18n import LocaleCatalog, emit_locale_binding_flags
from codegen.runtime_state import (
    emit_runtime_state_declarations,
    emit_runtime_state_functions,
    emit_runtime_state_header,
)
from codegen.v3.enums import WidgetKind
from codegen.v3.ir import PageIR, ProjectIR
from codegen.v3.emitters._util import (
    collect_bindings,
    enum_token,
    image_symbol,
    page_hooks_name,
    page_prefix,
    page_type_name,
    widget_access,
    widgets_by_id,
)
from codegen.v3.emitters.bindings import (
    emit_binding_setters,
    emit_external_control_declarations,
    emit_external_control_wrappers,
)
from codegen.v3.emitters.events import emit_event_callbacks, emit_event_registrations
from codegen.v3.emitters.styles import StylePoolPlan, build_style_pool_plan
from codegen.v3.emitters.widgets import emit_all_widgets, emit_frame_state_callback
from codegen.c_support import BEGIN, END


def emit_page_header(project: ProjectIR, page: PageIR) -> str:
    type_name = page_type_name(page)
    hooks_name = page_hooks_name(page)
    prefix = page_prefix(page)
    bindings = collect_bindings(page)

    header = CWriter()
    header.comment(f"Generated page API v{project.generator_api_version}: {page.name}")
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_local("ui_common.h")
    header.include_sys("stdbool.h")
    header.include_sys("stdint.h")
    for widget in page.widgets:
        if widget.kind == WidgetKind.COMPONENT and widget.component_name:
            header.include_local(f"ui_component_{widget.component_name}.h")
    header.begin_cpp_guard()
    header.line(f"typedef struct {type_name} {type_name};")
    header.line(f"typedef struct {hooks_name} {hooks_name};")

    for kind in ("text", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color"):
        entries = bindings.get(kind, [])
        keys = []
        seen: dict[str, str] = {}
        for _widget, binding in entries:
            token = enum_token(f"{prefix}_{kind.upper()}", binding.key)
            prev_key = seen.get(token)
            if prev_key is not None and prev_key != binding.key:
                raise ValueError(
                    f"页面 {page.name} 的 {kind} 绑定键名折叠后冲突："
                    f"{prev_key!r} 与 {binding.key!r} 均生成枚举 {token}"
                )
            if prev_key is None:
                seen[token] = binding.key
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
    header.begin_block("struct")
    for widget in page.widgets:
        header.line(f"lv_obj_t *{widget.c_ident};")
    header.end_block(" widgets;")
    header.begin_block("struct")
    internals = []
    for widget in page.widgets:
        if widget.visual_ident:
            internals.append(widget.visual_ident)
        if widget.button_label_ident:
            internals.append(widget.button_label_ident)
        if widget.arc_label_ident:
            internals.append(widget.arc_label_ident)
    if not internals:
        header.line("uint8_t _unused;")
    else:
        for ident in internals:
            header.line(f"lv_obj_t *{ident};")
    header.end_block(" internal;")
    component_widgets = [w for w in page.widgets if w.kind == WidgetKind.COMPONENT and w.component_name]
    header.begin_block("struct")
    if component_widgets:
        for widget in component_widgets:
            header.line(f"ui_component_{widget.component_name}_t {widget.c_ident};")
    else:
        header.line("uint8_t _unused;")
    header.end_block(" components;")
    header.line("ui_router_t *router;")
    header.line(f"const {hooks_name} *hooks;")
    header.line("void *user_data;")
    header.line("bool initialized;")
    header.line("bool visible;")
    header.line("bool restoring_runtime_state;")
    if project.translations:
        emit_locale_binding_flags(header, page)
    header.end_block(";")
    emit_runtime_state_header(header, page, localized=bool(project.translations),
                              text_capacity=project.control_text_capacity)

    header.blank()
    header.line(f"bool ui_page_{page.name}_init({type_name} *page, lv_obj_t *parent, ui_router_t *router, const {hooks_name} *hooks, void *user_data);")
    header.line(f"void ui_page_{page.name}_show({type_name} *page);")
    header.line(f"void ui_page_{page.name}_hide({type_name} *page);")
    header.line(f"void ui_page_{page.name}_deinit({type_name} *page);")
    header.line(f"lv_obj_t *ui_page_{page.name}_root({type_name} *page);")
    header.line(f"bool ui_page_{page.name}_set_text({type_name} *page, {prefix.lower()}_text_key_t key, const char *value);")
    header.line(f"bool ui_page_{page.name}_set_value({type_name} *page, {prefix.lower()}_value_key_t key, int32_t value);")
    header.line(f"bool ui_page_{page.name}_set_checked({type_name} *page, {prefix.lower()}_checked_key_t key, bool checked);")
    header.line(f"bool ui_page_{page.name}_set_visible({type_name} *page, {prefix.lower()}_visible_key_t key, bool visible);")
    header.line(f"bool ui_page_{page.name}_set_enabled({type_name} *page, {prefix.lower()}_enabled_key_t key, bool enabled);")
    header.line(f"bool ui_page_{page.name}_set_asset({type_name} *page, {prefix.lower()}_asset_key_t key, const void *asset);")
    header.line(f"bool ui_page_{page.name}_set_bg_color({type_name} *page, {prefix.lower()}_bg_color_key_t key, uint32_t color);")
    header.line(f"bool ui_page_{page.name}_set_text_color({type_name} *page, {prefix.lower()}_text_color_key_t key, uint32_t color);")
    emit_external_control_declarations(header, page)
    header.line(f"void ui_page_{page.name}_register_group({type_name} *page, lv_group_t *group);")
    if project.translations:
        header.line(f"void ui_page_{page.name}_apply_locale({type_name} *page);")
    emit_runtime_state_declarations(header, page, type_name)
    header.end_cpp_guard()
    return header.text()


def emit_page_source(
    project: ProjectIR,
    page: PageIR,
    *,
    live_preview: bool = False,
    embed_font: bool = False,
    pool_plan: StylePoolPlan | None = None,
    catalog: LocaleCatalog | None = None,
) -> str:
    type_name = page_type_name(page)
    pool_plan = pool_plan or build_style_pool_plan(page)
    by_id = widgets_by_id(page)

    source = CWriter()
    source.comment(f"Generated page source v{project.generator_api_version}: {page.name}")
    source.include_local(f"ui_page_{page.name}.h")
    source.include_local("ui_router.h")
    # ui_styles.h goes here once the body shows it is needed (pooled or centering styles).
    styles_include = source.mark()
    source.include_sys("string.h")
    source.include_sys("stdbool.h")
    if embed_font:
        source.include_local("ui_project_font.h")
    for widget in page.widgets:
        if widget.kind == WidgetKind.COMPONENT and widget.component_name:
            source.include_local(f"ui_component_{widget.component_name}.h")
    image_assets = sorted({
        image_symbol(widget.asset) for widget in page.widgets
        if widget.kind == WidgetKind.IMAGE and widget.asset
    } | {image_symbol(asset) for _, asset in instance_assets(project, page.widgets)})
    for symbol in image_assets:
        source.line(f"LV_IMAGE_DECLARE({symbol});")
    if live_preview:
        source.line("void ui_sim_widget_created(lv_obj_t *obj);")
    source.blank()
    source.line(BEGIN)

    has_keyboard = any(w.kind == WidgetKind.KEYBOARD for w in page.widgets)
    has_textarea = any(w.kind == WidgetKind.TEXTAREA for w in page.widgets)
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

    emit_frame_state_callback(source, page.widgets, pool_plan, project.lvgl_version)
    emit_event_callbacks(source, page, project)

    source.blank()
    source.begin_block(
        f"bool ui_page_{page.name}_init({type_name} *page, lv_obj_t *parent, ui_router_t *router, "
        f"const {page_hooks_name(page)} *hooks, void *user_data)"
    )
    source.line("if (!page || !parent) return false;")
    source.line("if (page->initialized) return false;")
    source.line("memset(page, 0, sizeof(*page));")
    source.line("page->router = router;")
    source.line("page->hooks = hooks;")
    source.line("page->user_data = user_data;")
    source.line("page->root = lv_obj_create(parent);")
    source.line("if (!page->root) return false;")
    source.line("lv_obj_remove_style_all(page->root);")
    source.line("lv_obj_set_size(page->root, LV_PCT(100), LV_PCT(100));")
    source.line("lv_obj_set_pos(page->root, 0, 0);")
    source.line("lv_obj_remove_flag(page->root, LV_OBJ_FLAG_SCROLLABLE);")
    source.line("lv_obj_add_flag(page->root, LV_OBJ_FLAG_HIDDEN);")
    if page.bg_color is not None:
        if is_token(page.bg_color):
            mark_style(source, "page->root", "bg_color", page.bg_color, "LV_PART_MAIN")
        else:
            source.line(f"lv_obj_set_style_bg_color(page->root, lv_color_hex({page.bg_color.as_hex_c()}), LV_PART_MAIN);")
        source.line("lv_obj_set_style_bg_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);")
    if embed_font:
        source.line("lv_obj_set_style_text_font(page->root, &ui_project_font, LV_PART_MAIN);")
        source.line("lv_obj_set_style_text_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);")

    emit_all_widgets(source, page, project, embed_font=embed_font, live_preview=live_preview, pool_plan=pool_plan)
    emit_event_registrations(source, page)
    page_timeline_init(source, page)

    keyboards = [w for w in page.widgets if w.kind == WidgetKind.KEYBOARD]
    textareas = [w for w in page.widgets if w.kind == WidgetKind.TEXTAREA]
    if keyboards and textareas:
        kb = keyboards[0]
        for ta in textareas:
            source.line(
                f"lv_obj_add_event_cb({widget_access(ta)}, ui_keyboard_bind_event, LV_EVENT_ALL, {widget_access(kb)});"
            )
        if kb.target and kb.target in by_id:
            source.line(f"lv_keyboard_set_textarea({widget_access(kb)}, {widget_access(by_id[kb.target])});")
        else:
            source.line(f"lv_keyboard_set_textarea({widget_access(kb)}, {widget_access(textareas[0])});")

    source.line("page->initialized = true;")
    if catalog:
        source.line(f"ui_page_{page.name}_apply_locale(page);")
    source.line("page->visible = false;")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);")
    source.line("return true;")
    source.end_block()

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_show({type_name} *page)")
    source.line("if (!page || !page->initialized || page->visible) return;")
    source.line("if (page->root) lv_obj_remove_flag(page->root, LV_OBJ_FLAG_HIDDEN);")
    source.line("page->visible = true;")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);")
    source.end_block()

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_hide({type_name} *page)")
    source.line("if (!page || !page->initialized || !page->visible) return;")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);")
    source.line("if (page->root) lv_obj_add_flag(page->root, LV_OBJ_FLAG_HIDDEN);")
    source.line("page->visible = false;")
    source.end_block()

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_deinit({type_name} *page)")
    source.line("if (!page) return;")
    source.begin_block("if (page->initialized)")
    source.line(f"if (page->visible) ui_page_{page.name}_hide(page);")
    source.line("if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);")
    source.end_block()
    source.line("if (page->root) lv_obj_delete(page->root);")
    source.line("memset(page, 0, sizeof(*page));")
    source.end_block()

    source.blank()
    source.begin_block(f"lv_obj_t *ui_page_{page.name}_root({type_name} *page)")
    source.line("return (page && page->initialized) ? page->root : NULL;")
    source.end_block()

    emit_runtime_state_functions(
        source,
        page,
        type_name,
        localized=bool(catalog),
        widget_access=widget_access,
        button_label_access=lambda widget: (
            f"page->internal.{widget.button_label_ident}" if widget.button_label_ident else None
        ),
        arc_label_access=lambda widget: (
            f"page->internal.{widget.arc_label_ident}" if widget.arc_label_ident else None
        ),
        frame_access=lambda widget: f"page->internal.{widget.visual_ident}" if widget.visual_ident else None,
    )

    emit_binding_setters(source, page, localized=bool(catalog))
    if catalog:
        catalog.page_function(source, project, page)
    emit_external_control_wrappers(source, page)

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_register_group({type_name} *page, lv_group_t *group)")
    source.line("if (!page || !page->initialized || !group) return;")
    ordered = sorted(
        (w for w in page.widgets if w.focusable),
        key=lambda item: (item.focus_order is None, item.focus_order or 0),
    )
    for widget in ordered:
        source.line(f"if ({widget_access(widget)}) lv_group_add_obj(group, {widget_access(widget)});")
    source.end_block()
    source.line(END)
    include_font_helpers(source, styles_include)
    include_styles_header(source, styles_include, pooled=bool(pool_plan.pools))
    return source.text()


def emit_page_files(
    project: ProjectIR,
    page: PageIR,
    *,
    live_preview: bool = False,
    embed_font: bool = False,
    pool_plan: StylePoolPlan | None = None,
    catalog: LocaleCatalog | None = None,
) -> tuple[str, str]:
    return (
        emit_page_header(project, page),
        emit_page_source(project, page, live_preview=live_preview, embed_font=embed_font, pool_plan=pool_plan,
                         catalog=catalog),
    )
