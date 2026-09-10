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
    w.line("#define UI_DATA_PORT_VERSION 2u")
    w.comment("A v2 write carries ordering/context so a late device acknowledgement cannot overwrite a newer UI operation.")
    w.begin_block("typedef enum")
    w.line("UI_DATA_WRITE_ACCEPTED = 0,")
    w.line("UI_DATA_WRITE_REJECTED,")
    w.line("UI_DATA_WRITE_TIMEOUT")
    w.end_block(" ui_data_write_status_t;")
    w.begin_block("typedef struct ui_data_write_request_t")
    w.line("uint32_t session_id;")
    w.line("uint32_t point_sequence;")
    w.line("uint32_t request_id;")
    w.line("const char *point;")
    w.line("const ui_data_value_t *value;")
    w.end_block(" ui_data_write_request_t;")
    w.line("typedef void (*ui_data_write_ack_cb_t)(void *callback_context, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value);")
    w.blank()
    w.comment("Call subscribe callbacks on the LVGL/UI thread and emit the current push snapshot after registration. For string values, keep as.string valid until a newer value for that point is supplied or the port is detached.")
    w.line("typedef void (*ui_data_change_cb_t)(void *callback_context, const char *point, const ui_data_value_t *value);")
    w.begin_block("typedef struct ui_data_port_t")
    w.line("void *context;")
    w.line("bool (*read)(void *context, const char *point, ui_data_value_t *out_value);")
    w.line("bool (*write)(void *context, const char *point, const ui_data_value_t *value);")
    w.comment("Optional v2 asynchronous write.  A NULL callback keeps the v1 synchronous write contract fully compatible.")
    w.line("bool (*write_async)(void *context, const ui_data_write_request_t *request, ui_data_write_ack_cb_t callback, void *callback_context);")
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
    w.line("#define UI_DATA_STRING_CAPACITY 256u")
    w.line("#define UI_DATA_EVENT_QUEUE_CAPACITY 32u")
    w.line("#define UI_DATA_DEFAULT_WRITE_TIMEOUT_MS 3000u")
    w.begin_block("typedef struct ui_data_binding_cache_entry_t")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("char value_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t previous_value;")
    w.line("char previous_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t data_value;")
    w.line("char data_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t queued_value;")
    w.line("char queued_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t failed_value;")
    w.line("char failed_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_state_source_t source;")
    w.line("ui_data_state_source_t previous_source;")
    w.line("uint32_t sequence;")
    w.line("uint32_t pending_request_id;")
    w.line("uint32_t pending_point_sequence;")
    w.line("uint32_t pending_started_ms;")
    w.line("bool pending_local;")
    w.line("bool write_pending;")
    w.line("bool has_queued;")
    w.line("bool has_failed;")
    w.line("bool previous_pending;")
    w.line("bool has_previous;")
    w.line("bool has_data;")
    w.line("bool valid;")
    w.end_block(" ui_data_binding_cache_entry_t;")
    w.begin_block("typedef enum")
    w.line("UI_DATA_EVENT_CHANGE = 0,")
    w.line("UI_DATA_EVENT_WRITE_ACK")
    w.end_block(" ui_data_event_kind_t;")
    w.begin_block("typedef struct ui_data_event_t")
    w.line("ui_data_event_kind_t kind;")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("char text[UI_DATA_STRING_CAPACITY];")
    w.line("uint32_t session_id;")
    w.line("uint32_t point_sequence;")
    w.line("uint32_t request_id;")
    w.line("ui_data_write_status_t status;")
    w.line("bool has_value;")
    w.end_block(" ui_data_event_t;")
    w.begin_block("typedef struct ui_data_bindings_t")
    w.line("ui_router_t *router;")
    w.line("const ui_data_port_t *port;")
    w.line("bool subscribed;")
    w.line("bool applying;")
    w.line("uint32_t sequence;")
    w.line("uint32_t session_id;")
    w.line("uint32_t next_request_id;")
    w.line("uint32_t now_ms;")
    w.line("uint32_t write_timeout_ms;")
    w.comment("SPSC queue: a host with multiple producer threads must serialize callbacks in its data adapter.")
    w.line("volatile uint16_t event_head;")
    w.line("volatile uint16_t event_tail;")
    w.line("uint32_t dropped_events;")
    w.line("ui_data_event_t events[UI_DATA_EVENT_QUEUE_CAPACITY];")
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
    w.line("bool ui_data_bindings_retry_failed(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_bind_active(ui_data_bindings_t *bindings);")
    w.line("bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings);")
    w.comment("Call from the LVGL/UI thread. Device callbacks only enqueue owned copies.")
    w.line("void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms);")
    w.line("void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms);")
    w.line("uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings);")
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
    w.line("static uint32_t ui_data_bindings_next_session_id = 1u;")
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
    w.begin_block("static const char *ui_data_bindings_canonical_point(const char *point)")
    w.line("if (!point) return NULL;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {_c_string(point.point_id)};")
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_value_copy(ui_data_value_t *destination, char *text_storage, const ui_data_value_t *source)")
    w.line("if (!destination || !text_storage || !source) return false;")
    w.line("*destination = *source;")
    w.begin_block("if (source->type == UI_DATA_VALUE_STRING)")
    w.line("if (!source->as.string) return false;")
    w.line("size_t length = 0;")
    w.line("while (length < UI_DATA_STRING_CAPACITY && source->as.string[length] != '\\0') ++length;")
    w.line("if (length >= UI_DATA_STRING_CAPACITY) return false;")
    w.line("memcpy(text_storage, source->as.string, length + 1u);")
    w.line("destination->as.string = text_storage;")
    w.end_block()
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_enqueue(ui_data_bindings_t *bindings, ui_data_event_t *event)")
    w.line("if (!bindings || !event) return false;")
    w.line("uint16_t head = bindings->event_head;")
    w.line("uint16_t next = (uint16_t)((head + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);")
    w.begin_block("if (next == bindings->event_tail)")
    w.line("++bindings->dropped_events;")
    w.line("return false;")
    w.end_block()
    w.line("bindings->events[head] = *event;")
    w.begin_block("if (event->has_value && event->value.type == UI_DATA_VALUE_STRING)")
    w.line("bindings->events[head].value.as.string = bindings->events[head].text;")
    w.end_block()
    w.line("bindings->event_head = next;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_remember(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("const char *canonical_point = ui_data_bindings_canonical_point(point);")
    w.line("if (!bindings || !canonical_point || !value) return false;")
    w.line("point = canonical_point;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry)")
    w.line("if (!ui_data_value_copy(&entry->data_value, entry->data_text, value)) return false;")
    w.line("entry->has_data = true;")
    w.end_block()
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.comment("Keep the latest device value even while UI ownership keeps the displayed override.")
    w.line("return true;")
    w.end_block()
    w.begin_block("if (!entry)")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.begin_block("if (!bindings->cache[index].valid)")
    w.line("entry = &bindings->cache[index];")
    w.line("break;")
    w.end_block()
    w.end_block()
    w.end_block()
    w.line("if (!entry) return false;")
    w.begin_block("if (entry->valid && source == UI_DATA_SOURCE_SESSION)")
    w.line("if (!ui_data_value_copy(&entry->previous_value, entry->previous_text, &entry->value)) return false;")
    w.line("entry->previous_source = entry->source;")
    w.line("entry->previous_pending = entry->pending_local;")
    w.line("entry->has_previous = true;")
    w.end_block()
    w.line("if (!ui_data_value_copy(&entry->value, entry->value_text, value)) return false;")
    w.line("entry->point = point;")
    w.line("entry->source = source;")
    w.line("entry->sequence = ++bindings->sequence;")
    w.line("entry->pending_local = source == UI_DATA_SOURCE_SESSION;")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA)")
    w.line("if (!ui_data_value_copy(&entry->data_value, entry->data_text, value)) return false;")
    w.line("entry->has_data = true;")
    w.end_block()
    w.line("entry->valid = true;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_apply_internal(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("if (!bindings || !point || !value) return false;")
    w.line("if (!ui_data_bindings_is_known_point(point)) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.line("if (!ui_data_bindings_remember(bindings, point, value, source)) return false;")
    w.line("return false;")
    w.end_block()
    w.line("if (!ui_data_bindings_remember(bindings, point, value, source)) return false;")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry) return false;")
    w.line("value = &entry->value;")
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
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("ui_data_event_t event = {0};")
    w.line("event.kind = UI_DATA_EVENT_CHANGE;")
    w.line("event.point = ui_data_bindings_canonical_point(point);")
    w.line("if (!bindings || !event.point || !ui_data_value_copy(&event.value, event.text, value)) return;")
    w.line("event.has_value = true;")
    w.line("(void)ui_data_bindings_enqueue(bindings, &event);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("return ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_apply_write_ack(ui_data_bindings_t *bindings, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value)")
    w.line("if (!bindings || !request || request->session_id != bindings->session_id) return;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, request->point);")
    w.line("if (!entry || !entry->write_pending || entry->pending_request_id != request->request_id) return;")
    w.line("entry->write_pending = false;")
    w.begin_block("if (status == UI_DATA_WRITE_ACCEPTED)")
    w.begin_block("if (ui_data_bindings_ownership(request->point) != UI_DATA_OWNERSHIP_UI)")
    w.line("entry->pending_local = false;")
    w.comment("A device push accepted after this write has already advanced the entry sequence. The old acknowledgement may close the request, but must never rewind the visible/device cache.")
    w.line("if (entry->sequence <= request->point_sequence) (void)ui_data_bindings_apply_internal(bindings, request->point, confirmed_value ? confirmed_value : &entry->value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.line("entry->has_failed = false;")
    w.end_block()
    w.begin_block("else")
    w.line("const ui_data_value_t *failed = entry->has_queued ? &entry->queued_value : &entry->value;")
    w.line("if (ui_data_value_copy(&entry->failed_value, entry->failed_text, failed)) entry->has_failed = true;")
    w.line("entry->has_queued = false;")
    w.line("entry->pending_local = false;")
    w.begin_block("if (entry->has_previous)")
    w.line("ui_data_value_t previous = entry->previous_value;")
    w.line("ui_data_state_source_t previous_source = entry->previous_source;")
    w.line("entry->has_previous = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, request->point, &previous, previous_source);")
    w.end_block()
    w.end_block()
    w.begin_block("if (status == UI_DATA_WRITE_ACCEPTED && entry->has_queued)")
    w.line("ui_data_value_t queued = {0};")
    w.line("char queued_text[UI_DATA_STRING_CAPACITY] = {0};")
    w.line("if (!ui_data_value_copy(&queued, queued_text, &entry->queued_value)) return;")
    w.line("entry->has_queued = false;")
    w.line("(void)ui_data_bindings_write(bindings, request->point, &queued);")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_on_write_ack(void *callback_context, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value)")
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("ui_data_event_t event = {0};")
    w.line("if (!bindings || !request || request->session_id != bindings->session_id) return;")
    w.line("event.kind = UI_DATA_EVENT_WRITE_ACK;")
    w.line("event.point = ui_data_bindings_canonical_point(request->point);")
    w.line("event.session_id = request->session_id;")
    w.line("event.point_sequence = request->point_sequence;")
    w.line("event.request_id = request->request_id;")
    w.line("event.status = status;")
    w.begin_block("if (confirmed_value)")
    w.line("if (!ui_data_value_copy(&event.value, event.text, confirmed_value)) return;")
    w.line("event.has_value = true;")
    w.end_block()
    w.line("(void)ui_data_bindings_enqueue(bindings, &event);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms)")
    w.line("if (!bindings) return;")
    w.line("bindings->now_ms = now_ms;")
    w.begin_block("while (bindings->event_tail != bindings->event_head)")
    w.line("uint16_t tail = bindings->event_tail;")
    w.line("ui_data_event_t event = bindings->events[tail];")
    w.begin_block("if (event.has_value && event.value.type == UI_DATA_VALUE_STRING)")
    w.line("event.value.as.string = bindings->events[tail].text;")
    w.end_block()
    w.begin_block("if (event.kind == UI_DATA_EVENT_CHANGE)")
    w.line("(void)ui_data_bindings_apply(bindings, event.point, &event.value);")
    w.end_block()
    w.begin_block("else")
    w.line("ui_data_write_request_t request = { event.session_id, event.point_sequence, event.request_id, event.point, NULL };")
    w.line("ui_data_bindings_apply_write_ack(bindings, &request, event.status, event.has_value ? &event.value : NULL);")
    w.end_block()
    w.line("bindings->event_tail = (uint16_t)((tail + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);")
    w.end_block()
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("ui_data_binding_cache_entry_t *entry = &bindings->cache[index];")
    w.begin_block("if (entry->valid && entry->write_pending && bindings->write_timeout_ms && (uint32_t)(now_ms - entry->pending_started_ms) >= bindings->write_timeout_ms)")
    w.line("ui_data_write_request_t request = { bindings->session_id, entry->pending_point_sequence, entry->pending_request_id, entry->point, NULL };")
    w.line("ui_data_bindings_apply_write_ack(bindings, &request, UI_DATA_WRITE_TIMEOUT, NULL);")
    w.end_block()
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms)")
    w.line("if (bindings) bindings->write_timeout_ms = timeout_ms;")
    w.end_block()
    w.begin_block("uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings)")
    w.line("return bindings ? bindings->dropped_events : 0u;")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("if (!bindings || !point || !value || !ui_data_bindings_is_known_point(point) || !bindings->port || (!bindings->port->write && !bindings->port->write_async)) return false;")
    w.line("ui_data_binding_cache_entry_t *before = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (before && before->write_pending && bindings->port->write_async)")
    w.line("if (!ui_data_value_copy(&before->queued_value, before->queued_text, value)) return false;")
    w.line("before->has_queued = true;")
    w.line("return true;")
    w.end_block()
    w.line("bool had_previous = before && before->valid;")
    w.line("ui_data_value_t previous_value = {0};")
    w.line("char previous_text[UI_DATA_STRING_CAPACITY] = {0};")
    w.line("ui_data_state_source_t previous_source = UI_DATA_SOURCE_DESIGN;")
    w.line("bool previous_pending = false;")
    w.begin_block("if (had_previous)")
    w.line("if (!ui_data_value_copy(&previous_value, previous_text, &before->value)) return false;")
    w.line("previous_source = before->source;")
    w.line("previous_pending = before->pending_local;")
    w.end_block()
    w.line("if (!ui_data_bindings_remember(bindings, point, value, UI_DATA_SOURCE_SESSION)) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry) return false;")
    w.line("entry->has_failed = false;")
    w.begin_block("if (bindings->port->write_async)")
    w.line("ui_data_write_request_t request = {0};")
    w.line("entry->write_pending = true;")
    w.line("entry->pending_request_id = ++bindings->next_request_id;")
    w.line("entry->pending_point_sequence = entry->sequence;")
    w.line("entry->pending_started_ms = bindings->now_ms;")
    w.line("request.session_id = bindings->session_id;")
    w.line("request.point_sequence = entry->pending_point_sequence;")
    w.line("request.request_id = entry->pending_request_id;")
    w.line("request.point = entry->point;")
    w.line("request.value = &entry->value;")
    w.line("if (bindings->port->write_async(bindings->port->context, &request, ui_data_bindings_on_write_ack, bindings)) return true;")
    w.line("entry->write_pending = false;")
    w.end_block()
    w.line("bool ok = bindings->port->write ? bindings->port->write(bindings->port->context, point, value) : false;")
    w.begin_block("if (!ok)")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (!had_previous)")
    w.begin_block("if (entry)")
    w.line("entry->valid = false;")
    w.end_block()
    w.end_block()
    w.begin_block("else if (entry)")
    w.line("if (!ui_data_value_copy(&entry->value, entry->value_text, &previous_value)) return false;")
    w.line("entry->source = previous_source;")
    w.line("entry->pending_local = previous_pending;")
    w.line("entry->has_previous = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, point, &previous_value, previous_source);")
    w.line("entry->has_previous = false;")
    w.end_block()
    w.end_block()
    w.begin_block("else if (ui_data_bindings_ownership(point) != UI_DATA_OWNERSHIP_UI)")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.line("if (entry) entry->pending_local = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.line("return ok;")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_retry_failed(ui_data_bindings_t *bindings, const char *point)")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry || !entry->has_failed || entry->write_pending) return false;")
    w.line("ui_data_value_t failed = {0};")
    w.line("char failed_text[UI_DATA_STRING_CAPACITY] = {0};")
    w.line("if (!ui_data_value_copy(&failed, failed_text, &entry->failed_value)) return false;")
    w.line("entry->has_failed = false;")
    w.line("return ui_data_bindings_write(bindings, point, &failed);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry || !entry->pending_local) return false;")
    w.line("entry->pending_local = false;")
    w.begin_block("if (entry->has_data)")
    w.line("return ui_data_bindings_apply_internal(bindings, point, &entry->data_value, UI_DATA_SOURCE_DATA);")
    w.end_block()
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
    w.line("bindings->session_id = ui_data_bindings_next_session_id++;")
    w.line("bindings->write_timeout_ms = UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    w.line("if (bindings->session_id == 0u) bindings->session_id = ui_data_bindings_next_session_id++;")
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
    header.line("#define UI_MOCK_DATA_STRING_CAPACITY 256u")
    header.begin_block("typedef struct ui_mock_data_entry_t")
    header.line("const char *point;")
    header.line("ui_data_value_t value;")
    header.line("char text[UI_MOCK_DATA_STRING_CAPACITY];")
    header.end_block(" ui_mock_data_entry_t;")
    header.begin_block("typedef struct ui_mock_data_port_t")
    header.line(f"ui_mock_data_entry_t entries[{capacity}];")
    header.line("size_t count;")
    header.line("ui_data_change_cb_t callback;")
    header.line("void *callback_context;")
    header.line("ui_data_write_ack_cb_t write_ack;")
    header.line("void *write_ack_context;")
    header.line("ui_data_write_request_t pending_request;")
    header.line("ui_data_value_t pending_value;")
    header.line("char pending_text[UI_MOCK_DATA_STRING_CAPACITY];")
    header.line("bool pending;")
    header.line("bool connected;")
    header.line("bool reject_writes;")
    header.line("bool delay_ack;")
    header.end_block(" ui_mock_data_port_t;")
    header.line("void ui_mock_data_port_init(ui_mock_data_port_t *mock);")
    header.line("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock);")
    header.line("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value);")
    header.line("void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected);")
    header.line("void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack);")
    header.line("bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock);")

    source = CWriter()
    source.comment("Generated MockDataPort implementation; deterministic test fixture only.")
    source.include_local("ui_mock_data_port.h")
    source.include_sys("string.h")
    source.blank()
    source.begin_block("static bool ui_mock_value_copy(ui_data_value_t *destination, char *text, const ui_data_value_t *source)")
    source.line("if (!destination || !text || !source) return false;")
    source.line("*destination = *source;")
    source.begin_block("if (source->type == UI_DATA_VALUE_STRING)")
    source.line("if (!source->as.string) return false;")
    source.line("size_t length = 0;")
    source.line("while (length < UI_MOCK_DATA_STRING_CAPACITY && source->as.string[length] != '\\0') ++length;")
    source.line("if (length >= UI_MOCK_DATA_STRING_CAPACITY) return false;")
    source.line("memcpy(text, source->as.string, length + 1u);")
    source.line("destination->as.string = text;")
    source.end_block()
    source.line("return true;")
    source.end_block()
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
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("return mock && mock->connected && !mock->reject_writes && ui_mock_data_port_set(mock, point, value);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_write_async(void *context, const ui_data_write_request_t *request, ui_data_write_ack_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock || !request || !request->point || !request->value || !mock->connected || mock->pending) return false;")
    source.line("if (!ui_mock_value_copy(&mock->pending_value, mock->pending_text, request->value)) return false;")
    source.line("mock->pending_request = *request;")
    source.line("mock->pending_request.value = &mock->pending_value;")
    source.line("mock->write_ack = callback;")
    source.line("mock->write_ack_context = callback_context;")
    source.line("mock->pending = true;")
    source.line("return mock->delay_ack ? true : ui_mock_data_port_confirm_pending(mock);")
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
    source.line("mock->connected = true;")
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
    source.line("port.write_async = ui_mock_write_async;")
    source.line("port.subscribe = ui_mock_subscribe;")
    source.line("port.unsubscribe = ui_mock_unsubscribe;")
    source.line("return &port;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value)")
    source.line("if (!mock || !point || !value) return false;")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.begin_block("if (strcmp(mock->entries[index].point, point) == 0)")
    source.line("if (!ui_mock_value_copy(&mock->entries[index].value, mock->entries[index].text, value)) return false;")
    source.line("if (mock->callback) mock->callback(mock->callback_context, point, &mock->entries[index].value);")
    source.line("return true;")
    source.end_block()
    source.end_block()
    source.line("return false;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected)")
    source.line("if (mock) mock->connected = connected;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack)")
    source.line("if (!mock) return;")
    source.line("mock->reject_writes = reject_writes;")
    source.line("mock->delay_ack = delay_ack;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock)")
    source.line("if (!mock || !mock->pending) return false;")
    source.line("ui_data_write_status_t status = mock->reject_writes ? UI_DATA_WRITE_REJECTED : UI_DATA_WRITE_ACCEPTED;")
    source.line("mock->pending = false;")
    source.line("if (status == UI_DATA_WRITE_ACCEPTED) (void)ui_mock_data_port_set(mock, mock->pending_request.point, &mock->pending_value);")
    source.line("if (mock->write_ack) mock->write_ack(mock->write_ack_context, &mock->pending_request, status, status == UI_DATA_WRITE_ACCEPTED ? &mock->pending_value : NULL);")
    source.line("return true;")
    source.end_block()
    return header.text(), source.text()


def emit_device_port_stub() -> tuple[str, str]:
    """A preserved user integration seam for the board/application layer."""
    header = """#pragma once\n#include \"ui_data_port.h\"\n\n/*\n * Populate this port with your board, fieldbus, network or application model.\n * The generated UI never includes a simulator or transport implementation.\n */\nvoid ui_device_data_port_init(ui_data_port_t *port, void *device_context);\n"""
    source = """#include \"ui_device_data_port.h\"\n#include <string.h>\n\nvoid ui_device_data_port_init(ui_data_port_t *port, void *device_context)\n{\n    if (!port) return;\n    memset(port, 0, sizeof(*port));\n    port->context = device_context;\n    /* v1: add read/write/subscribe callbacks for a synchronous port. */\n    /* v2: add write_async and acknowledge with session_id, point_sequence\n       and request_id from ui_data_write_request_t on the LVGL/UI thread. */\n}\n"""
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
        "version": 2,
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
        "state_vectors": [
            {
                "id": "external_confirm",
                "ownership": "external",
                "steps": ["device(10,#10)", "write(20,#11)", "device(30,#12)", "ack(20,#11)"],
                "expected": {"display": "device:30", "late_ack": "discard_value"},
            },
            {
                "id": "ui_release",
                "ownership": "ui",
                "steps": ["device(10,#10)", "write(20,#11)", "device(30,#12)", "ack(20,#11)", "release"],
                "expected": {"before_release": "ui:20", "after_release": "device:30"},
            },
            {
                "id": "last_write_wins",
                "ownership": "last_write_wins",
                "steps": ["device(1,#1)", "write(2,#2)", "device(3,#3)", "ack(2,#2)"],
                "expected": {"display": "device:3", "late_ack": "discard_value"},
            },
            {
                "id": "write_rejected",
                "ownership": "external",
                "steps": ["device(10,#1)", "write(20,#2)", "reject(#2)"],
                "expected": {"display": "device:10", "retry": "available"},
            },
        ],
        "notes": [
            "Replay points through ui_data_port_t; no PC simulator is required.",
            "v2 writes carry session_id, point_sequence and request_id; v1 write() is a synchronous acceptance adapter.",
            "Strings are copied into a 256-byte generated cache and overlong input is rejected.",
        ],
    }
