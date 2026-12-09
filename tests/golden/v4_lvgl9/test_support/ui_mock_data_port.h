/* Generated test-only MockDataPort. Keep this out of production firmware. */
#pragma once
#include "ui_data_port.h"
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define UI_MOCK_DATA_STRING_CAPACITY 256u
typedef struct ui_mock_data_entry_t {
    const char *point;
    ui_data_value_t value;
    char text[UI_MOCK_DATA_STRING_CAPACITY];
} ui_mock_data_entry_t;
typedef struct ui_mock_data_port_t {
    ui_mock_data_entry_t entries[1];
    size_t count;
    ui_data_change_cb_t callback;
    void *callback_context;
    ui_data_sample_cb_t sample_callback;
    void *sample_callback_context;
    uint32_t device_sequence;
    uint64_t timestamp_ms;
    ui_data_quality_t quality;
    ui_data_write_ack_cb_t write_ack;
    void *write_ack_context;
    ui_data_write_request_t pending_request;
    ui_data_value_t pending_value;
    char pending_text[UI_MOCK_DATA_STRING_CAPACITY];
    bool pending;
    bool connected;
    bool reject_writes;
    bool delay_ack;
    ui_data_command_request_t pending_command;
    ui_data_command_ack_cb_t command_ack;
    void *command_ack_context;
    bool command_pending;
    bool reject_commands;
    bool delay_commands;
} ui_mock_data_port_t;
void ui_mock_data_port_init(ui_mock_data_port_t *mock);
const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock);
bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value);
void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected);
void ui_mock_data_port_set_sample_metadata(ui_mock_data_port_t *mock, uint64_t timestamp_ms, ui_data_quality_t quality);
void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack);
bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock);
void ui_mock_data_port_set_command_behavior(ui_mock_data_port_t *mock, bool reject_commands, bool delay_commands);
bool ui_mock_data_port_confirm_command(ui_mock_data_port_t *mock);

#ifdef __cplusplus
}
#endif
