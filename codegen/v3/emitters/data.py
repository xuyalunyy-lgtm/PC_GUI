"""Emission of the portable data-port boundary for Generator API v3."""
from __future__ import annotations

import json
from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.enums import BindingKind, WidgetKind
from codegen.v3.ir import ComponentIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.emitters._util import enum_token, page_prefix, page_type_name, widget_access


def _c_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _value_type_name(value_type: str) -> str:
    return {
        "number": "UI_DATA_VALUE_NUMBER",
        "boolean": "UI_DATA_VALUE_BOOLEAN",
        "string": "UI_DATA_VALUE_STRING",
    }.get(value_type, "UI_DATA_VALUE_STRING")


def _ownership_token(ownership: str) -> str:
    return {
        "external": "UI_DATA_OWNERSHIP_EXTERNAL",
        "ui": "UI_DATA_OWNERSHIP_UI",
        "last_write_wins": "UI_DATA_OWNERSHIP_LAST_WRITE_WINS",
    }.get(str(ownership), "UI_DATA_OWNERSHIP_EXTERNAL")


def _binding_value_type(binding: Any) -> str:
    return {
        BindingKind.TEXT: "UI_DATA_VALUE_STRING",
        BindingKind.OPTIONS: "UI_DATA_VALUE_STRING",
        BindingKind.VALUE: "UI_DATA_VALUE_NUMBER",
        BindingKind.CHECKED: "UI_DATA_VALUE_BOOLEAN",
        BindingKind.VISIBLE: "UI_DATA_VALUE_BOOLEAN",
    }[binding.kind]


def _setter_kind(binding: Any) -> str:
    return "text" if binding.kind == BindingKind.OPTIONS else binding.kind.value


def _write_callback_name(page: PageIR, widget: WidgetIR, binding: Any) -> str:
    return f"ui_data_write_{page.name}_{widget.c_ident}_{binding.kind.value}"


def _write_component_callback_name(component: ComponentIR, widget: WidgetIR, binding: Any) -> str:
    return f"ui_data_write_component_{component.name}_{widget.c_ident}_{binding.kind.value}"


def _component_instances(project: ProjectIR, page: PageIR) -> list[tuple[WidgetIR, ComponentIR]]:
    components = {component.name: component for component in project.components}
    return [
        (widget, components[widget.component_name])
        for widget in page.widgets
        if widget.kind == WidgetKind.COMPONENT and widget.component_name in components
    ]


def _read_expression(widget: WidgetIR, binding: Any) -> tuple[str, str]:
    target = "lv_event_get_target(event)"
    if binding.kind == BindingKind.VALUE:
        getter = {
            WidgetKind.SLIDER: "lv_slider_get_value",
            WidgetKind.BAR: "lv_bar_get_value",
            WidgetKind.ARC: "lv_arc_get_value",
        }.get(widget.kind)
        if getter:
            return "UI_DATA_VALUE_NUMBER", f"{getter}({target})"
    if binding.kind == BindingKind.CHECKED:
        return "UI_DATA_VALUE_BOOLEAN", f"lv_obj_has_state({target}, LV_STATE_CHECKED)"
    if binding.kind == BindingKind.TEXT and widget.kind == WidgetKind.TEXTAREA:
        return "UI_DATA_VALUE_STRING", f"lv_textarea_get_text({target})"
    # Validation rejects this branch, but keeping generated C safe makes an
    # imported, hand-edited DSL fail closed rather than dereference a widget.
    return "UI_DATA_VALUE_STRING", '""'


def emit_data_port_header() -> str:
    w = CWriter()
    w.comment("Portable device data port. No simulator, OS or transport dependency.")
    w.line("#pragma once")
    w.include_sys("stdbool.h")
    w.include_sys("stdint.h")
    w.blank()
    w.begin_block("typedef enum")
    w.line("UI_DATA_VALUE_NUMBER = 0,")
    w.line("UI_DATA_VALUE_BOOLEAN,")
    w.line("UI_DATA_VALUE_STRING")
    w.end_block(" ui_data_value_type_t;")
    w.blank()
    w.begin_block("typedef struct ui_data_value_t")
    w.line("ui_data_value_type_t type;")
    w.begin_block("union")
    w.line("double number;")
    w.line("bool boolean;")
    w.line("const char *string;")
    w.end_block(" as;")
    w.end_block(" ui_data_value_t;")
    w.blank()
    w.comment("Call subscribe callbacks on the LVGL/UI thread and emit the current push snapshot after registration. For string values, keep as.string valid until a newer value for that point is supplied or the port is detached.")
    w.line("typedef void (*ui_data_change_cb_t)(void *callback_context, const char *point, const ui_data_value_t *value);")
    w.begin_block("typedef struct ui_data_port_t")
    w.line("void *context;")
    w.line("bool (*read)(void *context, const char *point, ui_data_value_t *out_value);")
    w.line("bool (*write)(void *context, const char *point, const ui_data_value_t *value);")
    w.line("bool (*subscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);")
    w.line("void (*unsubscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);")
    w.end_block(" ui_data_port_t;")
    return w.text()


def emit_data_bindings_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data-to-widget routing API; backed by ui_data_port_t.")
    w.line("#pragma once")
    w.include_local("ui_data_port.h")
    w.include_sys("stdbool.h")
    w.include_sys("stdint.h")
    w.blank()
    w.begin_block("typedef enum")
    w.line("UI_DATA_SOURCE_DESIGN = 0,")
    w.line("UI_DATA_SOURCE_PAGE,")
    w.line("UI_DATA_SOURCE_SESSION,")
    w.line("UI_DATA_SOURCE_DATA")
    w.end_block(" ui_data_state_source_t;")
    w.begin_block("typedef enum")
    w.line("UI_DATA_OWNERSHIP_EXTERNAL = 0,")
    w.line("UI_DATA_OWNERSHIP_UI,")
    w.line("UI_DATA_OWNERSHIP_LAST_WRITE_WINS")
    w.end_block(" ui_data_ownership_t;")
    w.blank()
    w.line("typedef struct ui_router_t ui_router_t;")
    cache_capacity = max(1, len(project.data_points))
    w.line(f"#define UI_DATA_BINDING_CACHE_CAPACITY {cache_capacity}")
    w.begin_block("typedef struct ui_data_binding_cache_entry_t")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("ui_data_value_t previous_value;")
    w.line("ui_data_state_source_t source;")
    w.line("ui_data_state_source_t previous_source;")
    w.line("uint32_t sequence;")
    w.line("bool pending_local;")
    w.line("bool previous_pending;")
    w.line("bool has_previous;")
    w.line("bool valid;")
    w.end_block(" ui_data_binding_cache_entry_t;")
    w.begin_block("typedef struct ui_data_bindings_t")
    w.line("ui_router_t *router;")
    w.line("const ui_data_port_t *port;")
    w.line("bool subscribed;")
    w.line("bool applying;")
    w.line("uint32_t sequence;")
    w.line("ui_data_binding_cache_entry_t cache[UI_DATA_BINDING_CACHE_CAPACITY];")
    w.end_block(" ui_data_bindings_t;")
    w.blank()
    w.line("void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port);")
    w.line("void ui_data_bindings_deinit(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port);")
    w.line("void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value);")
    w.line("bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value);")
    w.line("bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value);")
    w.line("bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_bind_active(ui_data_bindings_t *bindings);")
    w.line("bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings);")
    return w.text()


def _emit_apply_for_page(w: CWriter, project: ProjectIR, page: PageIR) -> None:
    prefix = page_prefix(page)
    page_type = page_type_name(page)
    w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
    w._indent += 1
    w.line("{")
    w._indent += 1
    w.line(f"{page_type} *page = &bindings->router->slots[bindings->router->active_slot].{page.name};")
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.mode not in {"read", "two_way"}:
                continue
            setter_kind = _setter_kind(binding)
            token = enum_token(f"{prefix}_{setter_kind.upper()}", binding.key)
            value_type = _binding_value_type(binding)
            if binding.kind in {BindingKind.TEXT, BindingKind.OPTIONS}:
                value_expr = "value->as.string"
            elif binding.kind == BindingKind.VALUE:
                value_expr = "(int32_t)value->as.number"
            else:
                value_expr = "value->as.boolean"
            w.line(
                f"if (value->type == {value_type} && strcmp(point, {_c_string(binding.key)}) == 0) "
                f"applied = ui_page_{page.name}_set_{setter_kind}(page, {token}, {value_expr}) || applied;"
            )
    for instance, component in _component_instances(project, page):
        component_prefix = f"UI_COMPONENT_{component.name.upper()}"
        for widget in component.widgets:
            for binding in widget.bindings:
                if binding.mode not in {"read", "two_way"}:
                    continue
                setter_kind = _setter_kind(binding)
                token = enum_token(f"{component_prefix}_{setter_kind.upper()}", binding.key)
                value_type = _binding_value_type(binding)
                if binding.kind in {BindingKind.TEXT, BindingKind.OPTIONS}:
                    value_expr = "value->as.string"
                elif binding.kind == BindingKind.VALUE:
                    value_expr = "(int32_t)value->as.number"
                else:
                    value_expr = "value->as.boolean"
                w.line(
                    f"if (value->type == {value_type} && strcmp(point, {_c_string(binding.key)}) == 0) "
                    f"applied = ui_component_{component.name}_set_{setter_kind}(&page->components.{instance.c_ident}, "
                    f"{token}, {value_expr}) || applied;"
                )
    w.line("break;")
    w._indent -= 1
    w.line("}")
    w._indent -= 1


def _emit_write_callback(w: CWriter, page: PageIR, widget: WidgetIR, binding: Any) -> None:
    callback = _write_callback_name(page, widget, binding)
    value_type, expression = _read_expression(widget, binding)
    member = {"UI_DATA_VALUE_NUMBER": "number", "UI_DATA_VALUE_BOOLEAN": "boolean", "UI_DATA_VALUE_STRING": "string"}[value_type]
    w.begin_block(f"static void {callback}(lv_event_t *event)")
    w.line("ui_data_bindings_t *bindings = lv_event_get_user_data(event);")
    w.line("if (!bindings || bindings->applying) return;")
    w.line(f"ui_data_value_t value = {{ .type = {value_type} }};")
    w.line(f"value.as.{member} = {expression};")
    w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(binding.key)}, &value);")
    w.end_block()
    w.blank()


def _emit_component_write_callback(w: CWriter, component: ComponentIR, widget: WidgetIR, binding: Any) -> None:
    callback = _write_component_callback_name(component, widget, binding)
    value_type, expression = _read_expression(widget, binding)
    member = {"UI_DATA_VALUE_NUMBER": "number", "UI_DATA_VALUE_BOOLEAN": "boolean", "UI_DATA_VALUE_STRING": "string"}[value_type]
    w.begin_block(f"static void {callback}(lv_event_t *event)")
    w.line("ui_data_bindings_t *bindings = lv_event_get_user_data(event);")
    w.line("if (!bindings || bindings->applying) return;")
    w.line(f"ui_data_value_t value = {{ .type = {value_type} }};")
    w.line(f"value.as.{member} = {expression};")
    w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(binding.key)}, &value);")
    w.end_block()
    w.blank()


def _emit_bind_for_page(w: CWriter, project: ProjectIR, page: PageIR) -> None:
    w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
    w._indent += 1
    w.line("{")
    w._indent += 1
    page_type = page_type_name(page)
    w.line(f"{page_type} *page = &bindings->router->slots[bindings->router->active_slot].{page.name};")
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.mode not in {"write", "two_way"}:
                continue
            event_code = "LV_EVENT_READY" if binding.kind == BindingKind.TEXT else "LV_EVENT_VALUE_CHANGED"
            w.line(
                f"if ({widget_access(widget)}) lv_obj_add_event_cb({widget_access(widget)}, "
                f"{_write_callback_name(page, widget, binding)}, {event_code}, bindings);"
            )
    for instance, component in _component_instances(project, page):
        for widget in component.widgets:
            for binding in widget.bindings:
                if binding.mode not in {"write", "two_way"}:
                    continue
                event_code = "LV_EVENT_READY" if binding.kind == BindingKind.TEXT else "LV_EVENT_VALUE_CHANGED"
                target = f"page->components.{instance.c_ident}.widgets.{widget.c_ident}"
                w.line(
                    f"if ({target}) lv_obj_add_event_cb({target}, "
                    f"{_write_component_callback_name(component, widget, binding)}, {event_code}, bindings);"
                )
    w.line("break;")
    w._indent -= 1
    w.line("}")
    w._indent -= 1


def _read_bindings(project: ProjectIR, update_modes: frozenset[str]) -> list[tuple[str, str]]:
    """Unique pullable points for the requested refresh policy.

    ``push`` values are retained by the generated cache and arrive through the
    port subscription.  ``manual`` values are deliberately omitted here: the
    host calls ``ui_data_bindings_refresh_point`` when it has a suitable
    scheduling boundary.
    """
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    points = {point.point_id: point for point in project.data_points}

    def add(binding: Any) -> None:
        point = points.get(binding.key)
        if (
            binding.mode not in {"read", "two_way"}
            or binding.key in seen
            or point is None
            or point.update not in update_modes
        ):
            return
        seen.add(binding.key)
        pairs.append((binding.key, _binding_value_type(binding)))

    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                add(binding)
        for _instance, component in _component_instances(project, page):
            for widget in component.widgets:
                for binding in widget.bindings:
                    add(binding)
    return pairs


def emit_data_bindings_source(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data routing implementation; device data arrives through ui_data_port_t.")
    w.include_local("ui_data_bindings.h")
    w.include_local("ui_router.h")
    w.include_sys("stddef.h")
    w.include_sys("string.h")
    w.blank()
    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                if binding.mode in {"write", "two_way"}:
                    _emit_write_callback(w, page, widget, binding)
    for component in project.components:
        for widget in component.widgets:
            for binding in widget.bindings:
                if binding.mode in {"write", "two_way"}:
                    _emit_component_write_callback(w, component, widget, binding)
    w.begin_block("static bool ui_data_bindings_is_known_point(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return true;")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_ownership_t ui_data_bindings_ownership(const char *point)")
    w.line("if (!point) return UI_DATA_OWNERSHIP_EXTERNAL;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {_ownership_token(point.ownership)};")
    w.line("return UI_DATA_OWNERSHIP_EXTERNAL;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_binding_cache_entry_t *ui_data_bindings_find(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return NULL;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("if (bindings->cache[index].valid && strcmp(bindings->cache[index].point, point) == 0) return &bindings->cache[index];")
    w.end_block()
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_remember(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("if (!bindings || !point || !value || !ui_data_bindings_is_known_point(point)) return;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.line("return;")
    w.end_block()
    w.begin_block("if (!entry)")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.begin_block("if (!bindings->cache[index].valid)")
    w.line("entry = &bindings->cache[index];")
    w.line("break;")
    w.end_block()
    w.end_block()
    w.end_block()
    w.line("if (!entry) return;")
    w.begin_block("if (entry->valid && source == UI_DATA_SOURCE_SESSION)")
    w.line("entry->previous_value = entry->value;")
    w.line("entry->previous_source = entry->source;")
    w.line("entry->previous_pending = entry->pending_local;")
    w.line("entry->has_previous = true;")
    w.end_block()
    w.line("entry->point = point;")
    w.line("entry->value = *value;")
    w.line("entry->source = source;")
    w.line("entry->sequence = ++bindings->sequence;")
    w.line("entry->pending_local = source == UI_DATA_SOURCE_SESSION;")
    w.line("entry->valid = true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_apply_internal(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("if (!bindings || !point || !value) return false;")
    w.line("if (!ui_data_bindings_is_known_point(point)) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.line("return false;")
    w.end_block()
    w.line("ui_data_bindings_remember(bindings, point, value, source);")
    w.line("if (!bindings->router || !bindings->router->has_page) return false;")
    w.line("bool applied = false;")
    w.line("bindings->applying = true;")
    w.begin_block("switch (bindings->router->current)")
    for page in project.pages:
        _emit_apply_for_page(w, project, page)
    w.line("default: break;")
    w.end_block()
    w.line("bindings->applying = false;")
    w.line("return applied;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_subscribe_if_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || bindings->subscribed || !bindings->router || !bindings->router->has_page) return;")
    w.line("if (bindings->port && bindings->port->subscribe)")
    w.line("    bindings->subscribed = bindings->port->subscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value)")
    w.line("(void)ui_data_bindings_apply((ui_data_bindings_t *)callback_context, point, value);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("return ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("if (!bindings || !point || !value || !ui_data_bindings_is_known_point(point) || !bindings->port || !bindings->port->write) return false;")
    w.line("ui_data_binding_cache_entry_t *before = ui_data_bindings_find(bindings, point);")
    w.line("bool had_previous = before && before->valid;")
    w.line("ui_data_value_t previous_value = {0};")
    w.line("ui_data_state_source_t previous_source = UI_DATA_SOURCE_DESIGN;")
    w.line("bool previous_pending = false;")
    w.begin_block("if (had_previous)")
    w.line("previous_value = before->value;")
    w.line("previous_source = before->source;")
    w.line("previous_pending = before->pending_local;")
    w.end_block()
    w.line("ui_data_bindings_remember(bindings, point, value, UI_DATA_SOURCE_SESSION);")
    w.line("bool ok = bindings->port->write(bindings->port->context, point, value);")
    w.begin_block("if (!ok)")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (!had_previous)")
    w.begin_block("if (entry)")
    w.line("entry->valid = false;")
    w.end_block()
    w.end_block()
    w.begin_block("else if (entry)")
    w.line("entry->value = previous_value;")
    w.line("entry->source = previous_source;")
    w.line("entry->pending_local = previous_pending;")
    w.line("entry->has_previous = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, point, &previous_value, previous_source);")
    w.line("entry->has_previous = false;")
    w.end_block()
    w.end_block()
    w.line("return ok;")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry || !entry->pending_local) return false;")
    w.line("entry->pending_local = false;")
    w.line("if (bindings->port && bindings->port->read) return ui_data_bindings_refresh_point(bindings, point);")
    w.begin_block("if (entry->has_previous)")
    w.line("ui_data_value_t previous = entry->previous_value;")
    w.line("ui_data_state_source_t previous_source = entry->previous_source;")
    w.line("entry->has_previous = false;")
    w.line("bool restored = ui_data_bindings_apply_internal(bindings, point, &previous, previous_source);")
    w.line("entry->has_previous = false;")
    w.line("return restored;")
    w.end_block()
    w.line("entry->valid = false;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_apply_cached_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings) return;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("if (bindings->cache[index].valid) (void)ui_data_bindings_apply_internal(bindings, bindings->cache[index].point, &bindings->cache[index].value, bindings->cache[index].source);")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_bind_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->router || !bindings->router->has_page) return;")
    w.line("ui_data_bindings_subscribe_if_active(bindings);")
    w.begin_block("switch (bindings->router->current)")
    for page in project.pages:
        _emit_bind_for_page(w, project, page)
    w.line("default: break;")
    w.end_block()
    w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !bindings->port || !bindings->port->read || !point) return false;")
    w.line("ui_data_value_t value = {0};")
    w.line("if (!bindings->port->read(bindings->port->context, point, &value)) return false;")
    w.line("return ui_data_bindings_apply(bindings, point, &value);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings)")
    w.line("/* page-show policy only; push is subscribed, poll/manual are explicit. */")
    for point, _value_type in _read_bindings(project, frozenset({"on_page_show"})):
        w.line(f"(void)ui_data_bindings_refresh_point(bindings, {_c_string(point)});")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings)")
    w.line("/* Call from the target's LVGL/UI timer at the application's chosen cadence. */")
    for point, _value_type in _read_bindings(project, frozenset({"poll"})):
        w.line(f"(void)ui_data_bindings_refresh_point(bindings, {_c_string(point)});")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.begin_block("if (bindings->subscribed && bindings->port && bindings->port->unsubscribe)")
    w.line("bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    w.end_block()
    w.line("bindings->port = port;")
    w.line("bindings->subscribed = false;")
    w.line("ui_data_bindings_subscribe_if_active(bindings);")
    w.line("ui_data_bindings_refresh_active(bindings);")
    w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.line("memset(bindings, 0, sizeof(*bindings));")
    w.line("bindings->router = router;")
    w.line("bindings->port = port;")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_deinit(ui_data_bindings_t *bindings)")
    w.line("if (!bindings) return;")
    w.begin_block("if (bindings->subscribed && bindings->port && bindings->port->unsubscribe)")
    w.line("bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    w.end_block()
    w.line("memset(bindings, 0, sizeof(*bindings));")
    w.end_block()
    return w.text()


def emit_mock_data_port(project: ProjectIR) -> tuple[str, str]:
    """Emit a tiny test-only in-memory adapter; it is never linked by CMake."""
    entries = list(project.data_points)
    capacity = max(1, len(entries))
    header = CWriter()
    header.comment("Generated test-only MockDataPort. Keep this out of production firmware.")
    header.line("#pragma once")
    header.include_local("ui_data_port.h")
    header.include_sys("stddef.h")
    header.blank()
    header.begin_block("typedef struct ui_mock_data_entry_t")
    header.line("const char *point;")
    header.line("ui_data_value_t value;")
    header.end_block(" ui_mock_data_entry_t;")
    header.begin_block("typedef struct ui_mock_data_port_t")
    header.line(f"ui_mock_data_entry_t entries[{capacity}];")
    header.line("size_t count;")
    header.line("ui_data_change_cb_t callback;")
    header.line("void *callback_context;")
    header.end_block(" ui_mock_data_port_t;")
    header.line("void ui_mock_data_port_init(ui_mock_data_port_t *mock);")
    header.line("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock);")
    header.line("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value);")

    source = CWriter()
    source.comment("Generated MockDataPort implementation; deterministic test fixture only.")
    source.include_local("ui_mock_data_port.h")
    source.include_sys("string.h")
    source.blank()
    source.begin_block("static bool ui_mock_read(void *context, const char *point, ui_data_value_t *out_value)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock || !point || !out_value) return false;")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.line("if (strcmp(mock->entries[index].point, point) == 0) { *out_value = mock->entries[index].value; return true; }")
    source.end_block()
    source.line("return false;")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_write(void *context, const char *point, const ui_data_value_t *value)")
    source.line("return ui_mock_data_port_set((ui_mock_data_port_t *)context, point, value);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_subscribe(void *context, ui_data_change_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock) return false;")
    source.line("mock->callback = callback;")
    source.line("mock->callback_context = callback_context;")
    source.begin_block("if (mock->callback)")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.line("mock->callback(mock->callback_context, mock->entries[index].point, &mock->entries[index].value);")
    source.end_block()
    source.end_block()
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_unsubscribe(void *context, ui_data_change_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (mock && mock->callback == callback && mock->callback_context == callback_context) { mock->callback = NULL; mock->callback_context = NULL; }")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_init(ui_mock_data_port_t *mock)")
    source.line("if (!mock) return;")
    source.line("memset(mock, 0, sizeof(*mock));")
    for index, point in enumerate(entries):
        source.line(f"mock->entries[{index}].point = {_c_string(point.point_id)};")
        source.line(f"mock->entries[{index}].value.type = {_value_type_name(point.value_type)};")
        if point.default is not None:
            member = {"number": "number", "boolean": "boolean", "string": "string"}[point.value_type]
            literal = _c_string(point.default) if isinstance(point.default, str) else ("true" if point.default is True else "false" if point.default is False else str(point.default))
            source.line(f"mock->entries[{index}].value.as.{member} = {literal};")
    source.line(f"mock->count = {len(entries)};")
    source.end_block()
    source.blank()
    source.begin_block("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock)")
    source.line("static ui_data_port_t port;")
    source.line("port.context = mock;")
    source.line("port.read = ui_mock_read;")
    source.line("port.write = ui_mock_write;")
    source.line("port.subscribe = ui_mock_subscribe;")
    source.line("port.unsubscribe = ui_mock_unsubscribe;")
    source.line("return &port;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value)")
    source.line("if (!mock || !point || !value) return false;")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.begin_block("if (strcmp(mock->entries[index].point, point) == 0)")
    source.line("mock->entries[index].value = *value;")
    source.line("if (mock->callback) mock->callback(mock->callback_context, point, value);")
    source.line("return true;")
    source.end_block()
    source.end_block()
    source.line("return false;")
    source.end_block()
    return header.text(), source.text()


def emit_device_port_stub() -> tuple[str, str]:
    """A preserved user integration seam for the board/application layer."""
    header = """#pragma once\n#include \"ui_data_port.h\"\n\n/*\n * Populate this port with your board, fieldbus, network or application model.\n * The generated UI never includes a simulator or transport implementation.\n */\nvoid ui_device_data_port_init(ui_data_port_t *port, void *device_context);\n"""
    source = """#include \"ui_device_data_port.h\"\n#include <string.h>\n\nvoid ui_device_data_port_init(ui_data_port_t *port, void *device_context)\n{\n    if (!port) return;\n    memset(port, 0, sizeof(*port));\n    port->context = device_context;\n    /* Add read/write/subscribe callbacks for the target device here. */\n}\n"""
    return header, source


def data_test_vectors(project: ProjectIR) -> dict[str, Any]:
    routes: list[dict[str, str]] = []
    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                routes.append({
                    "page": page.name,
                    "widget": widget.object_id,
                    "property": binding.kind.value,
                    "point": binding.key,
                    "mode": binding.mode,
                })
    for component in project.components:
        for widget in component.widgets:
            for binding in widget.bindings:
                routes.append({
                    "page": f"component:{component.name}",
                    "widget": widget.object_id,
                    "property": binding.kind.value,
                    "point": binding.key,
                    "mode": binding.mode,
                })
    return {
        "version": 1,
        "points": [
            {
                "id": point.point_id,
                "type": point.value_type,
                "access": point.access,
                "update": point.update,
                "ownership": point.ownership,
                "default": point.default,
            }
            for point in project.data_points
        ],
        "routes": routes,
        "notes": ["Replay points through ui_data_port_t; no PC simulator is required."],
    }
