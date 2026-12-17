/* Generated data-to-widget routing API; backed by ui_data_port_t. */
#pragma once
#include "ui_data_port.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    UI_DATA_SOURCE_DESIGN = 0,
    UI_DATA_SOURCE_PAGE,
    UI_DATA_SOURCE_SESSION,
    UI_DATA_SOURCE_DATA
} ui_data_state_source_t;
typedef enum {
    UI_DATA_OWNERSHIP_EXTERNAL = 0,
    UI_DATA_OWNERSHIP_UI,
    UI_DATA_OWNERSHIP_LAST_WRITE_WINS
} ui_data_ownership_t;

#include "ui_common.h"
#define UI_DATA_BINDING_CACHE_CAPACITY 1
#define UI_DATA_STRING_CAPACITY 256u
/* Queues and text buffers the data contract cannot use hold one element (see ui_budget_report.json). */
#define UI_DATA_EVENT_QUEUE_CAPACITY 32u
#define UI_DATA_COMMAND_QUEUE_CAPACITY 1u
#define UI_DATA_POINT_TEXT_CAPACITY 1u
#define UI_DATA_COMMAND_NAME_CAPACITY 2u
#define UI_DATA_COMMAND_PAYLOAD_CAPACITY 1u
#define UI_DATA_COMMAND_RESULT_CAPACITY 1u
#define UI_DATA_DEFAULT_WRITE_TIMEOUT_MS 3000u
typedef struct ui_data_binding_cache_entry_t {
    const char *point;
    ui_data_value_t value;
    char value_text[UI_DATA_POINT_TEXT_CAPACITY];
    ui_data_value_t previous_value;
    char previous_text[UI_DATA_POINT_TEXT_CAPACITY];
    ui_data_value_t data_value;
    char data_text[UI_DATA_POINT_TEXT_CAPACITY];
    ui_data_value_t queued_value;
    char queued_text[UI_DATA_POINT_TEXT_CAPACITY];
    ui_data_value_t failed_value;
    char failed_text[UI_DATA_POINT_TEXT_CAPACITY];
    ui_data_state_source_t source;
    ui_data_state_source_t previous_source;
    uint32_t sequence;
    uint32_t data_sequence;
    uint64_t timestamp_ms;
    ui_data_quality_t quality;
    bool connected;
    uint32_t pending_request_id;
    uint32_t pending_point_sequence;
    uint32_t pending_started_ms;
    bool pending_local;
    bool write_pending;
    bool has_queued;
    bool has_failed;
    bool previous_pending;
    bool has_previous;
    bool has_data;
    bool valid;
} ui_data_binding_cache_entry_t;
typedef enum {
    UI_DATA_EVENT_CHANGE = 0,
    UI_DATA_EVENT_WRITE_ACK
} ui_data_event_kind_t;
typedef struct ui_data_event_t {
    ui_data_event_kind_t kind;
    const char *point;
    ui_data_value_t value;
    char text[UI_DATA_POINT_TEXT_CAPACITY];
    uint32_t device_sequence;
    uint64_t timestamp_ms;
    ui_data_quality_t quality;
    bool connected;
    uint32_t session_id;
    uint32_t point_sequence;
    uint32_t request_id;
    ui_data_write_status_t status;
    bool has_value;
} ui_data_event_t;
typedef struct ui_data_command_event_t {
    ui_data_command_request_t request;
    char command[UI_DATA_COMMAND_NAME_CAPACITY];
    ui_data_value_t payload;
    char payload_text[UI_DATA_COMMAND_PAYLOAD_CAPACITY];
    bool has_payload;
    ui_data_value_t result;
    char result_text[UI_DATA_COMMAND_RESULT_CAPACITY];
    bool has_result;
    bool accepted;
} ui_data_command_event_t;
typedef struct ui_data_pending_command_t {
    ui_data_command_request_t request;
    char command[UI_DATA_COMMAND_NAME_CAPACITY];
    ui_data_value_t payload;
    char payload_text[UI_DATA_COMMAND_PAYLOAD_CAPACITY];
    uint32_t started_ms;
    uint32_t timeout_ms;
    bool has_payload;
    bool requires_confirmation;
    bool active;
} ui_data_pending_command_t;
typedef struct ui_data_bindings_t {
    ui_router_t *router;
    const ui_data_port_t *port;
    bool subscribed;
    bool applying;
    uint32_t sequence;
    uint32_t session_id;
    uint32_t next_request_id;
    uint32_t next_command_request_id;
    ui_data_command_ack_cb_t command_ack;
    void *command_ack_context;
    uint32_t now_ms;
    uint32_t poll_last_ms[UI_DATA_BINDING_CACHE_CAPACITY];
    uint32_t write_timeout_ms;
    /* SPSC queue: a host with multiple producer threads must serialize callbacks in its data adapter. */
    volatile uint16_t event_head;
    volatile uint16_t event_tail;
    uint32_t dropped_events;
    ui_data_event_t events[UI_DATA_EVENT_QUEUE_CAPACITY];
    volatile uint16_t command_head;
    volatile uint16_t command_tail;
    uint32_t dropped_commands;
    ui_data_command_event_t command_events[UI_DATA_COMMAND_QUEUE_CAPACITY];
    ui_data_pending_command_t pending_commands[UI_DATA_COMMAND_QUEUE_CAPACITY];
    ui_data_binding_cache_entry_t cache[UI_DATA_BINDING_CACHE_CAPACITY];
} ui_data_bindings_t;

void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port);
void ui_data_bindings_deinit(ui_data_bindings_t *bindings);
void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port);
void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value);
void ui_data_bindings_on_sample(void *callback_context, const ui_data_sample_t *sample);
bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value);
bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value);
bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point);
bool ui_data_bindings_retry_failed(ui_data_bindings_t *bindings, const char *point);
void ui_data_bindings_bind_active(ui_data_bindings_t *bindings);
bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point);
void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings);
void ui_data_bindings_poll_active(ui_data_bindings_t *bindings);
/* Call from the LVGL/UI thread. Device callbacks only enqueue owned copies. */
void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms);
void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms);
uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings);
uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings);
bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload);
void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context);

#ifdef __cplusplus
}
#endif
