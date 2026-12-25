"""In-memory test adapter and portable data test vectors."""
from __future__ import annotations

from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.emitters._data_transforms import _c_value_type_for_raw
from codegen.v3.emitters.data_port import _binding_point, _c_string, _value_type_name
from codegen.v3.ir import ProjectIR


def emit_mock_data_port(project: ProjectIR) -> tuple[str, str]:
    """Emit a tiny test-only in-memory adapter; it is never linked by CMake."""
    entries = list(project.data_points)
    capacity = max(1, len(entries))
    header = CWriter()
    header.comment("Generated test-only MockDataPort. Keep this out of production firmware.")
    header.line("#pragma once")
    header.include_local("ui_data_port.h")
    header.include_sys("stddef.h")
    header.begin_cpp_guard()
    header.line(f"#define UI_MOCK_DATA_STRING_CAPACITY {max(2, int(getattr(project, 'string_capacity', 256) or 256))}u")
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
    header.line("ui_data_sample_cb_t sample_callback;")
    header.line("void *sample_callback_context;")
    header.line("uint32_t device_sequence;")
    header.line("uint64_t timestamp_ms;")
    header.line("ui_data_quality_t quality;")
    header.line("ui_data_write_ack_cb_t write_ack;")
    header.line("void *write_ack_context;")
    header.line("ui_data_write_request_t pending_request;")
    header.line("ui_data_value_t pending_value;")
    header.line("char pending_text[UI_MOCK_DATA_STRING_CAPACITY];")
    header.line("bool pending;")
    header.line("bool connected;")
    header.line("bool reject_writes;")
    header.line("bool delay_ack;")
    header.line("ui_data_command_request_t pending_command;")
    header.line("ui_data_command_ack_cb_t command_ack;")
    header.line("void *command_ack_context;")
    header.line("bool command_pending;")
    header.line("bool reject_commands;")
    header.line("bool delay_commands;")
    header.end_block(" ui_mock_data_port_t;")
    header.line("void ui_mock_data_port_init(ui_mock_data_port_t *mock);")
    header.line("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock);")
    header.line("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value);")
    header.line("void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected);")
    header.line("void ui_mock_data_port_set_sample_metadata(ui_mock_data_port_t *mock, uint64_t timestamp_ms, ui_data_quality_t quality);")
    header.line("void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack);")
    header.line("bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock);")
    header.line("void ui_mock_data_port_set_command_behavior(ui_mock_data_port_t *mock, bool reject_commands, bool delay_commands);")
    header.line("bool ui_mock_data_port_confirm_command(ui_mock_data_port_t *mock);")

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
    source.begin_block("static void ui_mock_emit_sample(ui_mock_data_port_t *mock, ui_mock_data_entry_t *entry)")
    source.line("if (!mock || !entry || !mock->sample_callback) return;")
    source.line("ui_data_sample_t sample = {0};")
    source.line("sample.point = entry->point;")
    source.line("sample.value = entry->value;")
    source.line("sample.device_sequence = ++mock->device_sequence;")
    source.line("sample.timestamp_ms = mock->timestamp_ms;")
    source.line("sample.quality = mock->quality;")
    source.line("sample.connected = mock->connected;")
    source.line("mock->sample_callback(mock->sample_callback_context, &sample);")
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
    source.begin_block("static bool ui_mock_subscribe_sample(void *context, ui_data_sample_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock) return false;")
    source.line("mock->sample_callback = callback;")
    source.line("mock->sample_callback_context = callback_context;")
    source.begin_block("if (mock->sample_callback)")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.line("ui_mock_emit_sample(mock, &mock->entries[index]);")
    source.end_block()
    source.end_block()
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_unsubscribe_sample(void *context, ui_data_sample_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (mock && mock->sample_callback == callback && mock->sample_callback_context == callback_context) { mock->sample_callback = NULL; mock->sample_callback_context = NULL; }")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_subscribe_point(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context)")
    source.line("(void)point;")
    source.line("return ui_mock_subscribe(context, callback, callback_context);")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_unsubscribe_point(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context)")
    source.line("(void)point;")
    source.line("ui_mock_unsubscribe(context, callback, callback_context);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_command_async(void *context, const ui_data_command_request_t *request, ui_data_command_ack_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock || !request || !request->command || mock->command_pending) return false;")
    source.line("if (!callback) return !mock->reject_commands;")
    source.line("if (mock->delay_commands) { mock->pending_command = *request; mock->command_ack = callback; mock->command_ack_context = callback_context; mock->command_pending = true; return true; }")
    source.line("callback(callback_context, request, !mock->reject_commands, NULL);")
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_init(ui_mock_data_port_t *mock)")
    source.line("if (!mock) return;")
    source.line("memset(mock, 0, sizeof(*mock));")
    source.line("mock->connected = true;")
    source.line("mock->quality = UI_DATA_QUALITY_GOOD;")
    for index, point in enumerate(entries):
        source.line(f"mock->entries[{index}].point = {_c_string(point.point_id)};")
        source.line(f"mock->entries[{index}].value.type = {_value_type_name(point.value_type)};")
        if point.default is not None:
            member = {"number": "number", "boolean": "boolean", "string": "string", "color": "color"}[point.value_type]
            if point.value_type == "color":
                # A colour travels as 0xRRGGBB, never as the "#RRGGBB" text of the contract.
                typed = _c_value_type_for_raw(point.default, "UI_DATA_VALUE_COLOR")
                if typed is None or typed[0] != "UI_DATA_VALUE_COLOR":
                    continue
                literal = typed[2]
            else:
                literal = _c_string(point.default) if isinstance(point.default, str) else ("true" if point.default is True else "false" if point.default is False else str(point.default))
            source.line(f"mock->entries[{index}].value.as.{member} = {literal};")
    source.line(f"mock->count = {len(entries)};")
    source.end_block()
    source.blank()
    source.begin_block("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock)")
    source.line("static ui_data_port_t port;")
    source.line("memset(&port, 0, sizeof(port));")
    source.line("port.context = mock;")
    source.line("port.read = ui_mock_read;")
    source.line("port.write = ui_mock_write;")
    source.line("port.write_async = ui_mock_write_async;")
    source.line("port.command_async = ui_mock_command_async;")
    source.line("port.subscribe = ui_mock_subscribe;")
    source.line("port.unsubscribe = ui_mock_unsubscribe;")
    source.line("port.subscribe_point = ui_mock_subscribe_point;")
    source.line("port.unsubscribe_point = ui_mock_unsubscribe_point;")
    source.line("port.subscribe_sample = ui_mock_subscribe_sample;")
    source.line("port.unsubscribe_sample = ui_mock_unsubscribe_sample;")
    source.line("return &port;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value)")
    source.line("if (!mock || !point || !value) return false;")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.begin_block("if (strcmp(mock->entries[index].point, point) == 0)")
    source.line("if (!ui_mock_value_copy(&mock->entries[index].value, mock->entries[index].text, value)) return false;")
    source.line("ui_mock_emit_sample(mock, &mock->entries[index]);")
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
    source.begin_block("void ui_mock_data_port_set_sample_metadata(ui_mock_data_port_t *mock, uint64_t timestamp_ms, ui_data_quality_t quality)")
    source.line("if (!mock) return;")
    source.line("mock->timestamp_ms = timestamp_ms;")
    source.line("mock->quality = quality;")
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
    source.blank()
    source.begin_block("void ui_mock_data_port_set_command_behavior(ui_mock_data_port_t *mock, bool reject_commands, bool delay_commands)")
    source.line("if (!mock) return;")
    source.line("mock->reject_commands = reject_commands;")
    source.line("mock->delay_commands = delay_commands;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_confirm_command(ui_mock_data_port_t *mock)")
    source.line("if (!mock || !mock->command_pending) return false;")
    source.line("ui_data_command_request_t request = mock->pending_command;")
    source.line("mock->command_pending = false;")
    source.line("if (mock->command_ack) mock->command_ack(mock->command_ack_context, &request, !mock->reject_commands, NULL);")
    source.line("return true;")
    source.end_block()
    header.end_cpp_guard()
    return header.text(), source.text()


def data_test_vectors(project: ProjectIR) -> dict[str, Any]:
    routes: list[dict[str, Any]] = []
    if project.binding_routes:
        routes.extend({
            "page": str(route.get("page") or ""),
            "instance_path": str(route.get("instance_path") or ""),
            "widget": str(route.get("widget_id") or ""),
            "property": str(route.get("property") or ""),
            "point": route.get("point"),
            "port": route.get("port"),
            "mode": str(route.get("mode") or "read"),
            "transform": route.get("transform") or {"read": [], "write": []},
        } for route in project.binding_routes)
    else:
        for page in project.pages:
            for widget in page.widgets:
                for binding in widget.bindings:
                    routes.append({
                        "page": page.name, "widget": widget.object_id,
                        "property": binding.kind.value, "point": _binding_point(binding),
                        "mode": binding.mode, "port": binding.port or None,
                        "transform": {key: list(value) for key, value in binding.transform.items()} if isinstance(binding.transform, dict) else binding.transform,
                    })
    return {
        "version": 2,
        "runtime": {
            "string_capacity": getattr(project, "string_capacity", 256),
            "event_queue_capacity": getattr(project, "event_queue_capacity", 32),
            "command_queue_capacity": getattr(project, "command_queue_capacity", 8),
        },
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
