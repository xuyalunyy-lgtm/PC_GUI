"""Emit the data binding context and orchestrate device-to-UI updates."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.v3.emitters._data_routes import (
    _active_page_points,
    _emit_apply_for_page,
    _emit_bind_for_page,
    _emit_component_route_write_callback,
    _emit_component_write_callback,
    _emit_write_callback,
    _read_bindings,
    _read_bindings_for_page,
)
from codegen.v3.emitters._data_transforms import (
    _emit_transform_function,
    _transform_catalog,
    _transform_name,
)
from codegen.v3.emitters.data_port import (
    _binding_point,
    _c_string,
    _ownership_token,
    _value_type_name,
    emit_cache_and_queue,
    emit_port_transactions,
)
from codegen.v3.enums import BindingKind, WidgetKind
from codegen.v3.ir import ProjectIR
from codegen.v3.resources import data_binding_layout


def emit_data_bindings_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data-to-widget routing API; backed by ui_data_port_t.")
    w.line("#pragma once")
    w.include_local("ui_data_port.h")
    w.include_sys("stdbool.h")
    w.include_sys("stdint.h")
    w.begin_cpp_guard()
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
    w.include_local("ui_common.h")
    layout = data_binding_layout(project)
    w.line(f"#define UI_DATA_BINDING_CACHE_CAPACITY {max(1, layout.points)}")
    w.line(f"#define UI_DATA_STRING_CAPACITY {layout.string_capacity}u")
    w.comment("Queues and text buffers the data contract cannot use hold one element (see ui_budget_report.json).")
    w.line(f"#define UI_DATA_EVENT_QUEUE_CAPACITY {layout.event_queue}u")
    w.line(f"#define UI_DATA_COMMAND_QUEUE_CAPACITY {layout.command_queue}u")
    w.line(f"#define UI_DATA_POINT_TEXT_CAPACITY {layout.point_text}u")
    w.line(f"#define UI_DATA_COMMAND_NAME_CAPACITY {layout.command_name}u")
    w.line(f"#define UI_DATA_COMMAND_PAYLOAD_CAPACITY {layout.command_payload}u")
    w.line(f"#define UI_DATA_COMMAND_RESULT_CAPACITY {layout.command_result}u")
    w.line("#define UI_DATA_DEFAULT_WRITE_TIMEOUT_MS 3000u")
    w.begin_block("typedef struct ui_data_binding_cache_entry_t")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("char value_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("ui_data_value_t previous_value;")
    w.line("char previous_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("ui_data_value_t data_value;")
    w.line("char data_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("ui_data_value_t queued_value;")
    w.line("char queued_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("ui_data_value_t failed_value;")
    w.line("char failed_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("ui_data_state_source_t source;")
    w.line("ui_data_state_source_t previous_source;")
    w.line("uint32_t sequence;")
    w.line("uint32_t data_sequence;")
    w.line("uint64_t timestamp_ms;")
    w.line("ui_data_quality_t quality;")
    w.line("bool connected;")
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
    w.line("char text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("uint32_t device_sequence;")
    w.line("uint64_t timestamp_ms;")
    w.line("ui_data_quality_t quality;")
    w.line("bool connected;")
    w.line("uint32_t session_id;")
    w.line("uint32_t point_sequence;")
    w.line("uint32_t request_id;")
    w.line("ui_data_write_status_t status;")
    w.line("bool has_value;")
    w.end_block(" ui_data_event_t;")
    w.begin_block("typedef struct ui_data_command_event_t")
    w.line("ui_data_command_request_t request;")
    w.line("char command[UI_DATA_COMMAND_NAME_CAPACITY];")
    w.line("ui_data_value_t payload;")
    w.line("char payload_text[UI_DATA_COMMAND_PAYLOAD_CAPACITY];")
    w.line("bool has_payload;")
    w.line("ui_data_value_t result;")
    w.line("char result_text[UI_DATA_COMMAND_RESULT_CAPACITY];")
    w.line("bool has_result;")
    w.line("bool accepted;")
    w.end_block(" ui_data_command_event_t;")
    w.begin_block("typedef struct ui_data_pending_command_t")
    w.line("ui_data_command_request_t request;")
    w.line("char command[UI_DATA_COMMAND_NAME_CAPACITY];")
    w.line("ui_data_value_t payload;")
    w.line("char payload_text[UI_DATA_COMMAND_PAYLOAD_CAPACITY];")
    w.line("uint32_t started_ms;")
    w.line("uint32_t timeout_ms;")
    w.line("bool has_payload;")
    w.line("bool requires_confirmation;")
    w.line("bool active;")
    w.end_block(" ui_data_pending_command_t;")
    w.begin_block("typedef struct ui_data_bindings_t")
    w.line("ui_router_t *router;")
    w.line("const ui_data_port_t *port;")
    w.line("bool subscribed;")
    w.line("bool applying;")
    w.line("uint32_t sequence;")
    w.line("uint32_t session_id;")
    w.line("uint32_t next_request_id;")
    w.line("uint32_t next_command_request_id;")
    w.line("ui_data_command_ack_cb_t command_ack;")
    w.line("void *command_ack_context;")
    w.line("uint32_t now_ms;")
    w.line("uint32_t poll_last_ms[UI_DATA_BINDING_CACHE_CAPACITY];")
    w.line("uint32_t write_timeout_ms;")
    w.comment("SPSC queue: a host with multiple producer threads must serialize callbacks in its data adapter.")
    w.line("volatile uint16_t event_head;")
    w.line("volatile uint16_t event_tail;")
    w.line("uint32_t dropped_events;")
    w.line("ui_data_event_t events[UI_DATA_EVENT_QUEUE_CAPACITY];")
    w.line("volatile uint16_t command_head;")
    w.line("volatile uint16_t command_tail;")
    w.line("uint32_t dropped_commands;")
    w.line("ui_data_command_event_t command_events[UI_DATA_COMMAND_QUEUE_CAPACITY];")
    w.line("ui_data_pending_command_t pending_commands[UI_DATA_COMMAND_QUEUE_CAPACITY];")
    w.line("ui_data_binding_cache_entry_t cache[UI_DATA_BINDING_CACHE_CAPACITY];")
    w.end_block(" ui_data_bindings_t;")
    w.blank()
    w.line("void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port);")
    w.line("void ui_data_bindings_deinit(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port);")
    w.line("void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value);")
    w.line("void ui_data_bindings_on_sample(void *callback_context, const ui_data_sample_t *sample);")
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
    w.line("uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings);")
    w.line("bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload);")
    w.line("void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context);")
    w.end_cpp_guard()
    return w.text()


def emit_data_bindings_source(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data routing implementation; device data arrives through ui_data_port_t.")
    w.include_local("ui_data_bindings.h")
    w.include_local("ui_router.h")
    w.include_sys("stddef.h")
    w.include_sys("stdio.h")
    w.include_sys("string.h")
    w.blank()
    transform_catalog, transform_definitions = _transform_catalog(project)
    for name, pipeline, input_type, output_type in transform_definitions:
        _emit_transform_function(w, name, pipeline, input_type, output_type)
    if transform_definitions:
        w.blank()
    w.line("static uint32_t ui_data_bindings_next_session_id = 1u;")
    w.line("static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result);")
    w.blank()
    w.begin_block("static void ui_data_bindings_on_command_ack(void *callback_context, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result)")
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("(void)ui_data_bindings_enqueue_command_ack(bindings, request, accepted, result);")
    w.end_block()
    w.blank()
    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                if binding.mode in {"write", "two_way"}:
                    transform_name = _transform_name(transform_catalog, project, _binding_point(binding), binding.kind.value, binding.transform, "write")
                    _emit_write_callback(w, project, page, widget, binding, transform_name)
    for component in project.components:
        for widget in component.widgets:
            for binding in widget.bindings:
                # A v4 component definition exposes a port, not a device
                # point.  Its concrete write callback is emitted below from
                # the expanded instance route; only legacy direct bindings
                # have a point here.
                if binding.mode in {"write", "two_way"} and _binding_point(binding):
                    transform_name = _transform_name(transform_catalog, project, _binding_point(binding), binding.kind.value, binding.transform, "write")
                    _emit_component_write_callback(w, project, component, widget, binding, transform_name)
    component_by_name = {component.name: component for component in project.components}
    for page in project.pages:
        instance_widgets = {
            widget.object_id: widget
            for widget in page.widgets
            if widget.kind == WidgetKind.COMPONENT
        }
        for route in project.binding_routes:
            if str(route.get("page") or "") != page.name or route.get("source") != "component_instance":
                continue
            if str(route.get("mode") or "") not in {"write", "two_way"} or not route.get("point"):
                continue
            instance_id = str(route.get("instance_path") or "").rsplit("/", 1)[-1]
            instance = instance_widgets.get(instance_id)
            component = component_by_name.get(str(route.get("component") or "")) if instance else None
            if instance is None or component is None:
                continue
            child = next((item for item in component.widgets if item.object_id == str(route.get("widget_id") or "")), None)
            if child is not None:
                _emit_component_route_write_callback(
                    w, page, instance, component, child,
                    str(route.get("property") or ""), str(route.get("point") or ""),
                    _transform_name(transform_catalog, project, str(route.get("point") or ""), str(route.get("property") or ""), route.get("transform") or {}, "write"),
                )
    w.begin_block("static bool ui_data_bindings_is_known_point(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return true;")
    w.line("return false;")
    w.end_block()
    w.blank()
    if any(binding.kind == BindingKind.ASSET and binding.mode in {"read", "two_way"}
           for scope in (*project.pages, *project.components) for widget in scope.widgets for binding in widget.bindings):
        w.begin_block("static const void *ui_data_bindings_resolve_asset(const ui_data_bindings_t *bindings, const char *asset_id)")
        w.line("if (!bindings || !bindings->port || !bindings->port->resolve_asset || !asset_id) return NULL;")
        w.line("return bindings->port->resolve_asset(bindings->port->context, asset_id);")
        w.end_block()
        w.blank()
    w.begin_block("static bool ui_data_bindings_is_known_command(const char *command, const ui_data_value_t *payload)")
    w.line("(void)payload;")
    w.line("if (!command) return false;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        payload_type = str(command.get("payload_type") or "none")
        if not command_id:
            continue
        if payload_type == "none":
            condition = "payload == NULL"
        else:
            token = _value_type_name(payload_type)
            condition = f"payload != NULL && payload->type == {token}"
        w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {condition};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_command_requires_confirmation(const char *command)")
    w.line("if (!command) return false;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        if command_id:
            w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {'true' if bool(command.get('requires_confirmation', True)) else 'false'};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static uint32_t ui_data_bindings_command_timeout(const char *command)")
    w.line("if (!command) return UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        if command_id:
            timeout = max(0, int(command.get("timeout_ms", 3000) or 3000))
            w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {timeout}u;")
    w.line("return UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_pending_command_t *ui_data_bindings_find_pending_command(ui_data_bindings_t *bindings, uint32_t session_id, uint32_t request_id)")
    w.line("if (!bindings) return NULL;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index)")
    w.line("ui_data_pending_command_t *pending = &bindings->pending_commands[index];")
    w.line("if (pending->active && pending->request.session_id == session_id && pending->request.command_request_id == request_id) return pending;")
    w.end_block()
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_can_read(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        can_read = point.access in {"read", "read_write"}
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {'true' if can_read else 'false'};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_can_write(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        can_write = point.access in {"write", "read_write"}
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {'true' if can_write else 'false'};")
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
    w.begin_block("static bool ui_data_bindings_accept_push(const ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return false;")
    for point in project.data_points:
        if point.subscription == "session":
            w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return true;")
        elif point.subscription == "active_page":
            active_pages = [page for page in project.pages if point.point_id in _active_page_points(project, page)]
            w.begin_block(f"if (strcmp(point, {_c_string(point.point_id)}) == 0)")
            if active_pages:
                checks = " || ".join(f"ui_router_current_page(bindings->router) == UI_PAGE_ID_{page.name.upper()}" for page in active_pages)
                w.line(f"return bindings->router && ui_router_has_page(bindings->router) && ({checks});")
            else:
                w.line("return false;")
            w.end_block()
    w.line("return false;")
    w.end_block()
    w.blank()
    emit_cache_and_queue(w)
    w.begin_block("static bool ui_data_bindings_apply_internal(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("if (!bindings || !point || !value) return false;")
    w.line("if (!ui_data_bindings_is_known_point(point)) return false;")
    w.line("if (source == UI_DATA_SOURCE_DATA && !ui_data_bindings_can_read(point)) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.line("if (!ui_data_bindings_remember(bindings, point, value, source)) return false;")
    w.line("return false;")
    w.end_block()
    w.line("if (!ui_data_bindings_remember(bindings, point, value, source)) return false;")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry) return false;")
    w.line("value = &entry->value;")
    w.line("if (!bindings->router || !ui_router_has_page(bindings->router)) return false;")
    w.line("bool applied = false;")
    w.line("bindings->applying = true;")
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        _emit_apply_for_page(w, project, page, transform_catalog)
    w.line("default: break;")
    w.end_block()
    w.line("bindings->applying = false;")
    w.line("return applied;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_unsubscribe_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port) return;")
    w.begin_block("if (bindings->port->unsubscribe_sample)")
    w.line("bindings->port->unsubscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);")
    w.end_block()
    for point in project.data_points:
        if point.subscription in {"session", "active_page"}:
            w.line(f"if (bindings->port->unsubscribe_sample_point) bindings->port->unsubscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings);")
    w.begin_block("if (bindings->subscribed && bindings->port->unsubscribe)")
    w.line("bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    w.end_block()
    for point in project.data_points:
        if point.subscription == "active_page":
            w.line(f"if (bindings->port->unsubscribe_point) bindings->port->unsubscribe_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_change, bindings);")
    w.line("bindings->subscribed = false;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_subscribe_if_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) return;")
    w.line("bool sample_subscribed = false;")
    w.begin_block("if (bindings->port && bindings->port->subscribe_sample_point)")
    for point in project.data_points:
        if point.subscription == "session":
            w.line(f"sample_subscribed = bindings->port->subscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings) || sample_subscribed;")
    if any(point.subscription == "active_page" for point in project.data_points):
        active_points_by_page = {page.name: _active_page_points(project, page) for page in project.pages}
        w.begin_block("switch (ui_router_current_page(bindings->router))")
        for page in project.pages:
            w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
            w._indent += 1
            for point in project.data_points:
                if point.subscription == "active_page" and point.point_id in active_points_by_page.get(page.name, set()):
                    w.line(f"sample_subscribed = bindings->port->subscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings) || sample_subscribed;")
            w.line("break;")
            w._indent -= 1
        w.line("default: break;")
        w.end_block()
    w.end_block()
    w.begin_block("if (bindings->port && bindings->port->subscribe_sample)")
    w.line("if (!sample_subscribed) sample_subscribed = bindings->port->subscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);")
    w.end_block()
    # A v3 adapter exposes the metadata callback as the authoritative stream;
    # do not also register the legacy callback or every sample would repaint
    # twice.  Legacy point subscriptions remain the fallback when the adapter
    # only implements the v1/v2 surface.
    w.begin_block("if (!sample_subscribed)")
    if any(point.subscription == "session" for point in project.data_points):
        w.line("if (bindings->port && bindings->port->subscribe)")
        w.line("    bindings->subscribed = bindings->port->subscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    if any(point.subscription == "active_page" for point in project.data_points):
        active_points_by_page = {page.name: _active_page_points(project, page) for page in project.pages}
        w.begin_block("switch (ui_router_current_page(bindings->router))")
        for page in project.pages:
            w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
            w._indent += 1
            for point in project.data_points:
                if point.subscription == "active_page" and point.point_id in active_points_by_page.get(page.name, set()):
                    w.line(f"if (bindings->port && bindings->port->subscribe_point) (void)bindings->port->subscribe_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_change, bindings);")
            w.line("break;")
            w._indent -= 1
        w.line("default: break;")
        w.end_block()
    w.end_block()
    w.end_block()
    w.blank()
    emit_port_transactions(w)
    w.begin_block("static void ui_data_bindings_apply_cached_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings) return;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("if (bindings->cache[index].valid) (void)ui_data_bindings_apply_internal(bindings, bindings->cache[index].point, &bindings->cache[index].value, bindings->cache[index].source);")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_bind_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("ui_data_bindings_subscribe_if_active(bindings);")
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        _emit_bind_for_page(w, project, page)
    w.line("default: break;")
    w.end_block()
    w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !bindings->port || !bindings->port->read || !point || !ui_data_bindings_can_read(point)) return false;")
    w.line("ui_data_value_t value = {0};")
    w.line("if (!bindings->port->read(bindings->port->context, point, &value)) return false;")
    w.line("return ui_data_bindings_apply(bindings, point, &value);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings)")
    w.line("/* page-show policy only; refresh the visible page, not the whole project. */")
    w.begin_block("if (!bindings || !bindings->router || !ui_router_has_page(bindings->router))")
    w.line("return;")
    w.end_block()
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        w._indent += 1
        for point, _value_type in _read_bindings_for_page(project, page, frozenset({"on_page_show"})):
            w.line(f"(void)ui_data_bindings_refresh_point(bindings, {_c_string(point)});")
        w.line("break;")
        w._indent -= 1
    w.line("default: break;")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port || !bindings->port->read) return;")
    poll_rows = _read_bindings(project, frozenset({"poll"}))
    poll_indices = {point: index for index, (point, _value_type) in enumerate(poll_rows)}
    w.begin_block("if (!bindings->router || !ui_router_has_page(bindings->router))")
    w.line("return;")
    w.end_block()
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        w._indent += 1
        for point, _value_type in _read_bindings_for_page(project, page, frozenset({"poll"})):
            index = poll_indices.get(point)
            if index is None:
                continue
            interval = next((item.interval_ms for item in project.data_points if item.point_id == point), 1000)
            w.begin_block(f"if ((uint32_t)(bindings->now_ms - bindings->poll_last_ms[{index}]) >= {max(50, int(interval))}u)")
            w.line(f"(void)ui_data_bindings_refresh_point(bindings, {_c_string(point)});")
            w.line(f"bindings->poll_last_ms[{index}] = bindings->now_ms;")
            w.end_block()
        w.line("break;")
        w._indent -= 1
    w.line("default: break;")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("bindings->port = port;")
    w.line("bindings->subscribed = false;")
    w.line("ui_data_bindings_subscribe_if_active(bindings);")
    w.line("ui_data_bindings_refresh_active(bindings);")
    w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload)")
    w.line("if (!bindings || !bindings->port || !bindings->port->command_async || !ui_data_bindings_is_known_command(command, payload)) return false;")
    w.line("ui_data_pending_command_t *pending = NULL;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index)")
    w.line("if (!bindings->pending_commands[index].active) { pending = &bindings->pending_commands[index]; break; }")
    w.end_block()
    w.line("if (!pending) { ++bindings->dropped_commands; return false; }")
    w.line("memset(pending, 0, sizeof(*pending));")
    w.line("size_t command_length = strlen(command);")
    w.line("if (command_length >= sizeof(pending->command)) return false;")
    w.line("memcpy(pending->command, command, command_length + 1u);")
    w.line("pending->request.session_id = bindings->session_id;")
    w.line("pending->request.command_request_id = bindings->next_command_request_id++;")
    w.line("if (pending->request.command_request_id == 0u) pending->request.command_request_id = bindings->next_command_request_id++;")
    w.line("pending->request.request_id = pending->request.command_request_id;")
    w.line("pending->request.command = pending->command;")
    w.begin_block("if (payload)")
    w.line("if (!ui_data_value_copy(&pending->payload, pending->payload_text, sizeof(pending->payload_text), payload)) return false;")
    w.line("pending->has_payload = true;")
    w.line("pending->request.payload = &pending->payload;")
    w.end_block()
    w.line("pending->started_ms = bindings->now_ms;")
    w.line("pending->timeout_ms = ui_data_bindings_command_timeout(command);")
    w.line("pending->requires_confirmation = ui_data_bindings_command_requires_confirmation(command);")
    w.line("pending->active = true;")
    w.line("bool dispatched = bindings->port->command_async(bindings->port->context, &pending->request, pending->requires_confirmation ? ui_data_bindings_on_command_ack : NULL, bindings);")
    w.comment("No-confirm adapters must consume/copy the request before returning; there is deliberately no pending command afterward.")
    w.line("if (!dispatched || !pending->requires_confirmation) memset(pending, 0, sizeof(*pending));")
    w.line("return dispatched;")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.line("memset(bindings, 0, sizeof(*bindings));")
    w.line("bindings->router = router;")
    w.line("bindings->port = port;")
    w.line("bindings->session_id = ui_data_bindings_next_session_id++;")
    w.line("bindings->write_timeout_ms = UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    w.line("bindings->next_command_request_id = 1u;")
    w.line("if (bindings->session_id == 0u) bindings->session_id = ui_data_bindings_next_session_id++;")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_deinit(ui_data_bindings_t *bindings)")
    w.line("if (!bindings) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("memset(bindings, 0, sizeof(*bindings));")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context)")
    w.line("if (!bindings) return;")
    w.line("bindings->command_ack = callback;")
    w.line("bindings->command_ack_context = callback_context;")
    w.end_block()
    return w.text()
