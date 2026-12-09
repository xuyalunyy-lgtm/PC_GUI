/* Generated MockDataPort implementation; deterministic test fixture only. */
#include "ui_mock_data_port.h"
#include <string.h>

static bool ui_mock_value_copy(ui_data_value_t *destination, char *text, const ui_data_value_t *source) {
    if (!destination || !text || !source) return false;
    *destination = *source;
    if (source->type == UI_DATA_VALUE_STRING) {
        if (!source->as.string) return false;
        size_t length = 0;
        while (length < UI_MOCK_DATA_STRING_CAPACITY && source->as.string[length] != '\0') ++length;
        if (length >= UI_MOCK_DATA_STRING_CAPACITY) return false;
        memcpy(text, source->as.string, length + 1u);
        destination->as.string = text;
    }
    return true;
}

static void ui_mock_emit_sample(ui_mock_data_port_t *mock, ui_mock_data_entry_t *entry) {
    if (!mock || !entry || !mock->sample_callback) return;
    ui_data_sample_t sample = {0};
    sample.point = entry->point;
    sample.value = entry->value;
    sample.device_sequence = ++mock->device_sequence;
    sample.timestamp_ms = mock->timestamp_ms;
    sample.quality = mock->quality;
    sample.connected = mock->connected;
    mock->sample_callback(mock->sample_callback_context, &sample);
}

static bool ui_mock_read(void *context, const char *point, ui_data_value_t *out_value) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (!mock || !point || !out_value) return false;
    for (size_t index = 0; index < mock->count; ++index) {
        if (strcmp(mock->entries[index].point, point) == 0) { *out_value = mock->entries[index].value; return true; }
    }
    return false;
}

static bool ui_mock_write(void *context, const char *point, const ui_data_value_t *value) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    return mock && mock->connected && !mock->reject_writes && ui_mock_data_port_set(mock, point, value);
}

static bool ui_mock_write_async(void *context, const ui_data_write_request_t *request, ui_data_write_ack_cb_t callback, void *callback_context) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (!mock || !request || !request->point || !request->value || !mock->connected || mock->pending) return false;
    if (!ui_mock_value_copy(&mock->pending_value, mock->pending_text, request->value)) return false;
    mock->pending_request = *request;
    mock->pending_request.value = &mock->pending_value;
    mock->write_ack = callback;
    mock->write_ack_context = callback_context;
    mock->pending = true;
    return mock->delay_ack ? true : ui_mock_data_port_confirm_pending(mock);
}

static bool ui_mock_subscribe(void *context, ui_data_change_cb_t callback, void *callback_context) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (!mock) return false;
    mock->callback = callback;
    mock->callback_context = callback_context;
    if (mock->callback) {
        for (size_t index = 0; index < mock->count; ++index) {
            mock->callback(mock->callback_context, mock->entries[index].point, &mock->entries[index].value);
        }
    }
    return true;
}

static void ui_mock_unsubscribe(void *context, ui_data_change_cb_t callback, void *callback_context) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (mock && mock->callback == callback && mock->callback_context == callback_context) { mock->callback = NULL; mock->callback_context = NULL; }
}

static bool ui_mock_subscribe_sample(void *context, ui_data_sample_cb_t callback, void *callback_context) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (!mock) return false;
    mock->sample_callback = callback;
    mock->sample_callback_context = callback_context;
    if (mock->sample_callback) {
        for (size_t index = 0; index < mock->count; ++index) {
            ui_mock_emit_sample(mock, &mock->entries[index]);
        }
    }
    return true;
}

static void ui_mock_unsubscribe_sample(void *context, ui_data_sample_cb_t callback, void *callback_context) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (mock && mock->sample_callback == callback && mock->sample_callback_context == callback_context) { mock->sample_callback = NULL; mock->sample_callback_context = NULL; }
}

static bool ui_mock_subscribe_point(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context) {
    (void)point;
    return ui_mock_subscribe(context, callback, callback_context);
}

static void ui_mock_unsubscribe_point(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context) {
    (void)point;
    ui_mock_unsubscribe(context, callback, callback_context);
}

static bool ui_mock_command_async(void *context, const ui_data_command_request_t *request, ui_data_command_ack_cb_t callback, void *callback_context) {
    ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;
    if (!mock || !request || !request->command || mock->command_pending) return false;
    if (!callback) return !mock->reject_commands;
    if (mock->delay_commands) { mock->pending_command = *request; mock->command_ack = callback; mock->command_ack_context = callback_context; mock->command_pending = true; return true; }
    callback(callback_context, request, !mock->reject_commands, NULL);
    return true;
}

void ui_mock_data_port_init(ui_mock_data_port_t *mock) {
    if (!mock) return;
    memset(mock, 0, sizeof(*mock));
    mock->connected = true;
    mock->quality = UI_DATA_QUALITY_GOOD;
    mock->entries[0].point = "motor_speed";
    mock->entries[0].value.type = UI_DATA_VALUE_NUMBER;
    mock->count = 1;
}

const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock) {
    static ui_data_port_t port;
    memset(&port, 0, sizeof(port));
    port.context = mock;
    port.read = ui_mock_read;
    port.write = ui_mock_write;
    port.write_async = ui_mock_write_async;
    port.command_async = ui_mock_command_async;
    port.subscribe = ui_mock_subscribe;
    port.unsubscribe = ui_mock_unsubscribe;
    port.subscribe_point = ui_mock_subscribe_point;
    port.unsubscribe_point = ui_mock_unsubscribe_point;
    port.subscribe_sample = ui_mock_subscribe_sample;
    port.unsubscribe_sample = ui_mock_unsubscribe_sample;
    return &port;
}

bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value) {
    if (!mock || !point || !value) return false;
    for (size_t index = 0; index < mock->count; ++index) {
        if (strcmp(mock->entries[index].point, point) == 0) {
            if (!ui_mock_value_copy(&mock->entries[index].value, mock->entries[index].text, value)) return false;
            ui_mock_emit_sample(mock, &mock->entries[index]);
            if (mock->callback) mock->callback(mock->callback_context, point, &mock->entries[index].value);
            return true;
        }
    }
    return false;
}

void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected) {
    if (mock) mock->connected = connected;
}

void ui_mock_data_port_set_sample_metadata(ui_mock_data_port_t *mock, uint64_t timestamp_ms, ui_data_quality_t quality) {
    if (!mock) return;
    mock->timestamp_ms = timestamp_ms;
    mock->quality = quality;
}

void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack) {
    if (!mock) return;
    mock->reject_writes = reject_writes;
    mock->delay_ack = delay_ack;
}

bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock) {
    if (!mock || !mock->pending) return false;
    ui_data_write_status_t status = mock->reject_writes ? UI_DATA_WRITE_REJECTED : UI_DATA_WRITE_ACCEPTED;
    mock->pending = false;
    if (status == UI_DATA_WRITE_ACCEPTED) (void)ui_mock_data_port_set(mock, mock->pending_request.point, &mock->pending_value);
    if (mock->write_ack) mock->write_ack(mock->write_ack_context, &mock->pending_request, status, status == UI_DATA_WRITE_ACCEPTED ? &mock->pending_value : NULL);
    return true;
}

void ui_mock_data_port_set_command_behavior(ui_mock_data_port_t *mock, bool reject_commands, bool delay_commands) {
    if (!mock) return;
    mock->reject_commands = reject_commands;
    mock->delay_commands = delay_commands;
}

bool ui_mock_data_port_confirm_command(ui_mock_data_port_t *mock) {
    if (!mock || !mock->command_pending) return false;
    ui_data_command_request_t request = mock->pending_command;
    mock->command_pending = false;
    if (mock->command_ack) mock->command_ack(mock->command_ack_context, &request, !mock->reject_commands, NULL);
    return true;
}
