"""Emit the data binding context and orchestrate device-to-UI updates."""
from __future__ import annotations

from collections.abc import Iterable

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
    emit_port_status,
    emit_port_transactions,
)
from codegen.v3.enums import WidgetKind
from codegen.v3.ir import ProjectIR
from codegen.v3.resources import data_binding_layout, text_data_points, writable_text_data_points
from codegen.v3.types import DataPointIR


def emit_data_bindings_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data-to-widget routing API; backed by ui_data_port_t.")
    w.line("#pragma once")
    w.include_local("lvgl.h")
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
    text = "UI_DATA_STRING_CAPACITY" if layout.point_text > 1 else "1u"
    if layout.empty:
        w.comment("No device points or commands. Public limits and types remain available to adapters,")
        w.comment("but the project stores no cache, polling table, queues or text buffers.")
        w.line("#define UI_DATA_NO_RUNTIME_STORAGE 1")
    else:
        w.comment("Capacities sized by the data contract (see ui_budget_report.json); a queue or text buffer the")
        w.comment("contract cannot use holds one element. A board may define any of them, for every translation")
        w.comment("unit (for example with -D), to resize the data runtime.")
    for name, value, note in (
        ("UI_DATA_BINDING_CACHE_CAPACITY", f"{max(1, layout.points)}", "One entry per data point."),
        ("UI_DATA_STRING_CAPACITY", f"{layout.string_capacity}u", "Bytes of one text value, terminator included."),
        ("UI_DATA_EVENT_QUEUE_CAPACITY", f"{layout.event_queue}u", "Holds the snapshot sent on subscription (one event per point) plus one free slot."),
        ("UI_DATA_TEXT_EVENT_QUEUE_CAPACITY", f"{layout.text_event_queue}u", "Queued events that carry text share these text slots."),
        ("UI_DATA_COMMAND_QUEUE_CAPACITY", f"{layout.command_queue}u", None),
        ("UI_DATA_POINT_TEXT_CAPACITY", text, "Bytes of each text buffer of a text point and of a text slot."),
        ("UI_DATA_COMMAND_NAME_CAPACITY", f"{layout.command_name}u", None),
        ("UI_DATA_COMMAND_PAYLOAD_CAPACITY", "UI_DATA_STRING_CAPACITY" if layout.command_payload > 1 else "1u", None),
        ("UI_DATA_COMMAND_RESULT_CAPACITY", "UI_DATA_STRING_CAPACITY" if layout.command_result > 1 else "1u", None),
    ):
        if note:
            w.comment(note)
        w.line(f"#ifndef {name}")
        w.line(f"#define {name} {value}")
        w.line("#endif")
    w.line(f"#if UI_DATA_BINDING_CACHE_CAPACITY < {max(1, layout.points)}")
    w.line('#error "UI_DATA_BINDING_CACHE_CAPACITY must hold every data point"')
    w.line("#endif")
    w.line(f"#if UI_DATA_COMMAND_NAME_CAPACITY < {layout.command_name}")
    w.line('#error "UI_DATA_COMMAND_NAME_CAPACITY must hold the longest command id"')
    w.line("#endif")
    w.comment("Text points (type string), and those of them the UI writes; only they own text buffers.")
    w.line(f"#define UI_DATA_TEXT_POINTS {layout.text_points}")
    w.line(f"#define UI_DATA_WRITE_TEXT_POINTS {layout.write_text_points}")
    w.line("#define UI_DATA_DEFAULT_WRITE_TIMEOUT_MS 3000u")
    w.comment("Period of the project's data timer, which calls ui_data_bindings_process_pending(): it drains")
    w.comment("device callbacks, polls `poll` points at their interval and times out writes and commands.")
    w.comment("Projects without data points and commands create no timer.")
    w.line("#ifndef UI_DATA_POLL_PERIOD_MS")
    w.line("#define UI_DATA_POLL_PERIOD_MS 10u")
    w.line("#endif")
    w.begin_block("typedef struct ui_data_point_text_t")
    w.line("char value_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("char data_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.end_block(" ui_data_point_text_t;")
    w.begin_block("typedef struct ui_data_write_text_t")
    w.line("char previous_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("char queued_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("char failed_text[UI_DATA_POINT_TEXT_CAPACITY];")
    w.end_block(" ui_data_write_text_t;")
    w.begin_block("typedef struct ui_data_binding_cache_entry_t")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("ui_data_value_t previous_value;")
    w.line("ui_data_value_t data_value;")
    w.line("ui_data_value_t queued_value;")
    w.line("ui_data_value_t failed_value;")
    w.comment("Text storage of a text point (NULL otherwise); write_text only for a writable one.")
    w.line("ui_data_point_text_t *text;")
    w.line("ui_data_write_text_t *write_text;")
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
    w.line("UI_DATA_EVENT_WRITE_ACK,")
    w.comment("A text change replaced by a newer one of the same point; processing skips it.")
    w.line("UI_DATA_EVENT_SKIPPED")
    w.end_block(" ui_data_event_kind_t;")
    w.begin_block("typedef struct ui_data_event_t")
    w.line("ui_data_event_kind_t kind;")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("uint32_t device_sequence;")
    w.line("uint64_t timestamp_ms;")
    w.line("ui_data_quality_t quality;")
    w.line("bool connected;")
    w.line("uint32_t session_id;")
    w.line("uint32_t point_sequence;")
    w.line("uint32_t request_id;")
    w.line("ui_data_write_status_t status;")
    w.line("bool has_value;")
    w.comment("A string value lives in event_texts[text_slot] until the event is processed.")
    w.line("bool has_text;")
    w.line("uint16_t text_slot;")
    w.end_block(" ui_data_event_t;")
    w.comment("A queued command acknowledgement; the command itself stays in its pending slot.")
    w.begin_block("typedef struct ui_data_command_event_t")
    w.line("uint32_t session_id;")
    w.line("uint32_t command_request_id;")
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
    w.line("bool session_points_subscribed;")
    w.line("bool sample_stream;")
    w.line("bool applying;")
    w.line("uint32_t sequence;")
    w.line("uint32_t session_id;")
    w.line("uint32_t next_request_id;")
    w.line("uint32_t next_command_request_id;")
    w.line("ui_data_command_ack_cb_t command_ack;")
    w.line("void *command_ack_context;")
    w.line("uint32_t now_ms;")
    if not layout.empty:
        w.line("uint32_t poll_last_ms[UI_DATA_BINDING_CACHE_CAPACITY];")
    w.line("uint32_t write_timeout_ms;")
    if not layout.empty:
        w.comment("Filled by the port callbacks and drained by ui_data_bindings_process_pending(), all on the LVGL/UI")
        w.comment("thread: the queues take no locks and are not safe to fill from other threads or interrupts.")
    w.line("volatile uint16_t event_head;")
    w.line("volatile uint16_t event_tail;")
    w.line("uint32_t dropped_events;")
    w.line("uint32_t rejected_values;")
    if not layout.empty:
        w.line("ui_data_event_t events[UI_DATA_EVENT_QUEUE_CAPACITY];")
        w.line("bool event_text_used[UI_DATA_TEXT_EVENT_QUEUE_CAPACITY];")
        w.line("char event_texts[UI_DATA_TEXT_EVENT_QUEUE_CAPACITY][UI_DATA_POINT_TEXT_CAPACITY];")
    w.line("volatile uint16_t command_head;")
    w.line("volatile uint16_t command_tail;")
    w.line("uint32_t dropped_commands;")
    w.line("uint32_t late_command_acks;")
    if not layout.empty:
        w.line("ui_data_command_event_t command_events[UI_DATA_COMMAND_QUEUE_CAPACITY];")
        w.line("ui_data_pending_command_t pending_commands[UI_DATA_COMMAND_QUEUE_CAPACITY];")
        w.line("ui_data_binding_cache_entry_t cache[UI_DATA_BINDING_CACHE_CAPACITY];")
    if layout.text_points:
        w.line("ui_data_point_text_t point_texts[UI_DATA_TEXT_POINTS];")
    if layout.write_text_points:
        w.line("ui_data_write_text_t write_texts[UI_DATA_WRITE_TEXT_POINTS];")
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
    w.comment("Shows point's current value again on the active page (a timeline that animated it has ended).")
    w.line("bool ui_data_bindings_show_cached(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings);")
    w.comment("Every function here, like every ui_data_port_t callback, runs on the LVGL/UI thread. Callbacks only")
    w.comment("queue owned copies; the project's data timer applies them by calling process_pending every")
    w.comment("UI_DATA_POLL_PERIOD_MS, which also polls `poll` points and times out writes and commands.")
    w.line("void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms);")
    w.line("void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms);")
    w.line("uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings);")
    w.comment("Device values refused because their type differs from the point's or a number is NaN or infinite.")
    w.line("uint32_t ui_data_bindings_rejected_values(const ui_data_bindings_t *bindings);")
    w.line("uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings);")
    w.comment("Command acknowledgements ignored because the command had already timed out or belonged to an earlier session.")
    w.line("uint32_t ui_data_bindings_late_command_acks(const ui_data_bindings_t *bindings);")
    w.line("bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload);")
    w.line("void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context);")
    w.comment("Write obj's bound value(s) now, as if LVGL had sent `trigger` (LV_EVENT_VALUE_CHANGED or LV_EVENT_READY),")
    w.comment("without running other callbacks for that event. Generated code calls it before an event leaves the")
    w.comment("page and after set/toggle actions and timelines change a bound widget.")
    w.line("void ui_data_bindings_write_widget(lv_obj_t *obj, lv_event_code_t trigger);")
    w.line("lv_event_code_t ui_data_bindings_write_event(void);")
    w.end_cpp_guard()
    return w.text()


def _emit_unsubscribe(w: CWriter, session_points: Iterable[DataPointIR], *, empty: bool = False) -> None:
    w.begin_block("static void ui_data_bindings_unsubscribe_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port) return;")
    if not empty:
        w.line("ui_data_bindings_unsubscribe_page(bindings);")
    w.begin_block("if (bindings->port->unsubscribe_sample)")
    w.line("bindings->port->unsubscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);")
    w.end_block()
    for point in session_points:
        w.line(f"if (bindings->port->unsubscribe_sample_point) bindings->port->unsubscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings);")
    w.begin_block("if (bindings->subscribed && bindings->port->unsubscribe)")
    w.line("bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    w.end_block()
    w.line("bindings->subscribed = false;")
    w.line("bindings->sample_stream = false;")
    w.line("bindings->session_points_subscribed = false;")
    w.end_block()
    w.blank()


def _emit_set_port(w: CWriter, *, empty: bool = False) -> None:
    w.begin_block("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("bindings->port = port;")
    w.line("bindings->subscribed = false;")
    if not empty:
        w.line("ui_data_bindings_subscribe_if_active(bindings);")
        w.line("ui_data_bindings_refresh_active(bindings);")
        w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()


def _emit_empty_contract(w: CWriter) -> None:
    """Keep the device adapter API without the queue, cache and dispatch machinery."""
    w.include_sys("string.h")
    w.blank()
    w.line("static uint32_t ui_data_bindings_next_session_id = 1u;")
    w.blank()
    _emit_unsubscribe(w, (), empty=True)
    _emit_set_port(w, empty=True)
    w.comment("This project declares no points or commands. Every device key is unknown.")
    for name in ("bind_active", "refresh_active", "poll_active"):
        with w.block(f"void ui_data_bindings_{name}(ui_data_bindings_t *bindings)"):
            w.line("(void)bindings;")
    for name in ("refresh_point", "reset_local", "retry_failed", "show_cached"):
        with w.block(f"bool ui_data_bindings_{name}(ui_data_bindings_t *bindings, const char *point)"):
            w.line("(void)bindings; (void)point;")
            w.line("return false;")
    for name in ("apply", "write", "command"):
        key, value = ("command", "payload") if name == "command" else ("point", "value")
        with w.block(f"bool ui_data_bindings_{name}(ui_data_bindings_t *bindings, const char *{key}, const ui_data_value_t *{value})"):
            w.line(f"(void)bindings; (void){key}; (void){value};")
            w.line("return false;")
    with w.block("void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value)"):
        w.line("(void)callback_context; (void)point; (void)value;")
    with w.block("void ui_data_bindings_on_sample(void *callback_context, const ui_data_sample_t *sample)"):
        w.line("(void)callback_context; (void)sample;")
    with w.block("void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms)"):
        w.line("if (bindings) bindings->now_ms = now_ms;")
    w.blank()
    emit_port_status(w)


def emit_data_bindings_source(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data routing implementation; device data arrives through ui_data_port_t.")
    w.include_local("ui_data_bindings.h")
    if not project.data_points and not project.commands:
        _emit_empty_contract(w)
        _emit_lifecycle(w)
        return w.text()
    w.include_local("ui_router.h")
    w.include_sys("float.h")
    w.include_sys("stddef.h")
    w.include_sys("stdio.h")
    w.include_sys("string.h")
    w.blank()
    w.comment("Device values are untrusted: a number is used only when it is finite.")
    w.begin_block("static bool ui_data_number_is_finite(double number)")
    w.line("return number == number && number <= DBL_MAX && number >= -DBL_MAX;")
    w.end_block()
    w.blank()
    helpers_at = w.mark()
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
    w.line("if (!bindings || !request) return;")
    w.comment("Command request ids restart with every session: an ack for an earlier session is not this one's.")
    w.line("if (request->session_id != bindings->session_id) { ++bindings->late_command_acks; return; }")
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
    w.comment("A value is kept only when it has the point's declared type; NaN and infinities are rejected.")
    w.begin_block("static bool ui_data_bindings_value_ok(const char *point, const ui_data_value_t *value)")
    w.line("if (!point || !value) return false;")
    w.line("if (value->type == UI_DATA_VALUE_NUMBER && !ui_data_number_is_finite(value->as.number)) return false;")
    w.line("if (value->type == UI_DATA_VALUE_STRING && !value->as.string) return false;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return value->type == {_value_type_name(point.value_type)};")
    w.line("return false;")
    w.end_block()
    w.blank()
    # Only a device route converts an asset ID to an LVGL source. External
    # controls receive the source directly, and unwired ports have no reader.
    if any(route.get("property") == "asset" and route.get("point") and route.get("mode") in {"read", "two_way"}
           for route in project.binding_routes):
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
    w.comment("Kind of result a command's acknowledgement may carry (data_contract result_type; text by default).")
    w.begin_block("static bool ui_data_bindings_command_result_ok(const char *command, const ui_data_value_t *result)")
    w.line("if (!command || !result) return false;")
    w.line("if (result->type == UI_DATA_VALUE_NUMBER && !ui_data_number_is_finite(result->as.number)) return false;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        result_type = str(command.get("result_type") or "text")
        if not command_id or result_type == "text":
            continue
        condition = "false" if result_type == "none" else f"result->type == {_value_type_name(result_type)}"
        w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {condition};")
    w.line("return true;")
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
    w.begin_block("static ui_data_point_text_t *ui_data_bindings_point_text(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return NULL;")
    if not text_data_points(project):
        w.line("(void)bindings;")
    for index, point in enumerate(text_data_points(project)):
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return &bindings->point_texts[{index}];")
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_write_text_t *ui_data_bindings_write_text(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return NULL;")
    if not writable_text_data_points(project):
        w.line("(void)bindings;")
    for index, point in enumerate(writable_text_data_points(project)):
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return &bindings->write_texts[{index}];")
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
    w.comment("Shows value on the widgets of the active page bound to point; the cache is left as it is.")
    w.begin_block("static bool ui_data_bindings_show(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("(void)point;")
    w.line("(void)value;")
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
    w.line("return ui_data_bindings_show(bindings, entry->point, &entry->value);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_show_cached(ui_data_bindings_t *bindings, const char *point)")
    w.line("const char *canonical_point = ui_data_bindings_canonical_point(point);")
    w.line("ui_data_binding_cache_entry_t *entry = bindings && canonical_point ? ui_data_bindings_find(bindings, canonical_point) : NULL;")
    w.line("return entry && entry->valid && ui_data_bindings_show(bindings, entry->point, &entry->value);")
    w.end_block()
    w.blank()
    session_points = [point for point in project.data_points if point.subscription == "session"]
    page_points = [point for point in project.data_points if point.subscription == "active_page"]
    active_points_by_page = {page.name: _active_page_points(project, page) for page in project.pages}
    # Session points stay subscribed across page changes (the cache repaints a new page), so a
    # page change does not make the adapter send their snapshot again. Only active_page points
    # follow the visible page.
    w.begin_block("static void ui_data_bindings_unsubscribe_page(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port) return;")
    if not page_points:
        w.line("(void)bindings;")
    for point in page_points:
        w.line(f"if (bindings->port->unsubscribe_sample_point) bindings->port->unsubscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings);")
        w.line(f"if (bindings->port->unsubscribe_point) bindings->port->unsubscribe_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_change, bindings);")
    w.end_block()
    w.blank()
    _emit_unsubscribe(w, session_points)
    w.begin_block("static void ui_data_bindings_subscribe_if_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port || !bindings->router || !ui_router_has_page(bindings->router)) return;")
    w.line("const ui_data_port_t *port = bindings->port;")
    w.line("(void)port;")
    pages_with_points = [page for page in project.pages
                         if any(point.point_id in active_points_by_page.get(page.name, set()) for point in page_points)]
    stream = "stream_subscribed = " if pages_with_points else ""
    if pages_with_points:
        w.comment("A whole-port stream (sample or v1/v2) subscribed by this call has just sent its snapshot,")
        w.comment("the current page's points included.")
        w.line("bool stream_subscribed = false;")
    if session_points:
        # A v3 adapter exposes the metadata callback as the authoritative stream;
        # do not also register the legacy callback or every sample would repaint
        # twice.  Legacy subscriptions remain the fallback when the adapter only
        # implements the v1/v2 surface.  Session points are subscribed once: by
        # point, or through a whole-port stream, which carries every point.  When
        # every call fails (for example while the link is down) nothing is kept,
        # so the next page change tries again.
        w.begin_block("if (!bindings->session_points_subscribed && !bindings->sample_stream && !bindings->subscribed)")
        w.line("bool sample_subscribed = false;")
        w.begin_block("if (port->subscribe_sample_point)")
        for point in session_points:
            w.line(f"sample_subscribed = port->subscribe_sample_point(port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings) || sample_subscribed;")
        w.end_block()
        w.line("bindings->session_points_subscribed = sample_subscribed;")
        w.line(f"if (!sample_subscribed && port->subscribe_sample) {stream}bindings->sample_stream = port->subscribe_sample(port->context, ui_data_bindings_on_sample, bindings);")
        w.line(f"if (!sample_subscribed && !bindings->sample_stream && port->subscribe) {stream}bindings->subscribed = port->subscribe(port->context, ui_data_bindings_on_change, bindings);")
        w.end_block()
    if pages_with_points:
        w.line("bool page_subscribed = stream_subscribed;")
        w.begin_block("switch (ui_router_current_page(bindings->router))")
        for page in pages_with_points:
            ids = [point.point_id for point in page_points if point.point_id in active_points_by_page.get(page.name, set())]
            w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
            w._indent += 1
            w.begin_block("if (!page_subscribed && port->subscribe_sample_point)")
            for point_id in ids:
                w.line(f"page_subscribed = port->subscribe_sample_point(port->context, {_c_string(point_id)}, ui_data_bindings_on_sample, bindings) || page_subscribed;")
            w.end_block()
            w.begin_block("if (!page_subscribed && port->subscribe_sample)")
            w.comment("A whole-port stream sends its snapshot when subscribed: renew it for this page's points.")
            w.line("if (bindings->sample_stream && port->unsubscribe_sample) port->unsubscribe_sample(port->context, ui_data_bindings_on_sample, bindings);")
            w.line("page_subscribed = bindings->sample_stream = port->subscribe_sample(port->context, ui_data_bindings_on_sample, bindings);")
            w.end_block()
            w.begin_block("if (!page_subscribed && port->subscribe_point)")
            for point_id in ids:
                w.line(f"page_subscribed = port->subscribe_point(port->context, {_c_string(point_id)}, ui_data_bindings_on_change, bindings) || page_subscribed;")
            w.end_block()
            w.begin_block("if (!page_subscribed && port->subscribe)")
            w.comment("The same for a v1/v2 port that only streams the whole port.")
            w.line("if (bindings->subscribed && port->unsubscribe) port->unsubscribe(port->context, ui_data_bindings_on_change, bindings);")
            w.line("bindings->subscribed = port->subscribe(port->context, ui_data_bindings_on_change, bindings);")
            w.end_block()
            w.line("break;")
            w._indent -= 1
        w.line("default: break;")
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
    w.line("ui_data_bindings_unsubscribe_page(bindings);")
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
    _emit_set_port(w)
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
    _emit_lifecycle(w)
    if w.mentions("ui_data_to_i32(", since=helpers_at):
        w.insert_line(helpers_at, _TO_I32_HELPER)
    return w.text()


def _emit_lifecycle(w: CWriter) -> None:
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
    w.blank()
    w.begin_block("lv_event_code_t ui_data_bindings_write_event(void)")
    w.line("static uint32_t code;")
    w.line("if (!code) code = lv_event_register_id();")
    w.line("return (lv_event_code_t)code;")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_write_widget(lv_obj_t *obj, lv_event_code_t trigger)")
    w.comment("Only the data writers listen to this private event; the user's VALUE_CHANGED/READY actions do not run.")
    w.line("if (obj) lv_obj_send_event(obj, ui_data_bindings_write_event(), &trigger);")
    w.end_block()


_TO_I32_HELPER = """\
/* LVGL values are int32_t; a cast of a double outside that range is undefined, so saturate. */
static int32_t ui_data_to_i32(double number)
{
    if (!(number == number)) return 0;
    if (number >= 2147483647.0) return INT32_MAX;
    if (number <= -2147483648.0) return INT32_MIN;
    return (int32_t)number;
}
"""
