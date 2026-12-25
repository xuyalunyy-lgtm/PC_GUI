/* Generated data-to-widget routing API; backed by ui_data_port_t. */
#pragma once
#include "lvgl.h"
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
/* Capacities sized by the data contract (see ui_budget_report.json); a queue or text buffer the */
/* contract cannot use holds one element. A board may define any of them, for every translation */
/* unit (for example with -D), to resize the data runtime. */
/* One entry per data point. */
#ifndef UI_DATA_BINDING_CACHE_CAPACITY
#define UI_DATA_BINDING_CACHE_CAPACITY 1
#endif
/* Bytes of one text value, terminator included. */
#ifndef UI_DATA_STRING_CAPACITY
#define UI_DATA_STRING_CAPACITY 256u
#endif
/* Holds the snapshot sent on subscription (one event per point) plus one free slot. */
#ifndef UI_DATA_EVENT_QUEUE_CAPACITY
#define UI_DATA_EVENT_QUEUE_CAPACITY 32u
#endif
/* Queued events that carry text share these text slots. */
#ifndef UI_DATA_TEXT_EVENT_QUEUE_CAPACITY
#define UI_DATA_TEXT_EVENT_QUEUE_CAPACITY 1u
#endif
#ifndef UI_DATA_COMMAND_QUEUE_CAPACITY
#define UI_DATA_COMMAND_QUEUE_CAPACITY 1u
#endif
/* Bytes of each text buffer of a text point and of a text slot. */
#ifndef UI_DATA_POINT_TEXT_CAPACITY
#define UI_DATA_POINT_TEXT_CAPACITY 1u
#endif
#ifndef UI_DATA_COMMAND_NAME_CAPACITY
#define UI_DATA_COMMAND_NAME_CAPACITY 2u
#endif
#ifndef UI_DATA_COMMAND_PAYLOAD_CAPACITY
#define UI_DATA_COMMAND_PAYLOAD_CAPACITY 1u
#endif
#ifndef UI_DATA_COMMAND_RESULT_CAPACITY
#define UI_DATA_COMMAND_RESULT_CAPACITY 1u
#endif
#if UI_DATA_BINDING_CACHE_CAPACITY < 1
#error "UI_DATA_BINDING_CACHE_CAPACITY must hold every data point"
#endif
#if UI_DATA_COMMAND_NAME_CAPACITY < 2
#error "UI_DATA_COMMAND_NAME_CAPACITY must hold the longest command id"
#endif
/* Text points (type string), and those of them the UI writes; only they own text buffers. */
#define UI_DATA_TEXT_POINTS 0
#define UI_DATA_WRITE_TEXT_POINTS 0
#define UI_DATA_DEFAULT_WRITE_TIMEOUT_MS 3000u
/* Period of the project's data timer, which calls ui_data_bindings_process_pending(): it drains */
/* device callbacks, polls `poll` points at their interval and times out writes and commands. */
/* Projects without data points and commands create no timer. */
#ifndef UI_DATA_POLL_PERIOD_MS
#define UI_DATA_POLL_PERIOD_MS 10u
#endif
typedef struct ui_data_point_text_t {
    char value_text[UI_DATA_POINT_TEXT_CAPACITY];
    char data_text[UI_DATA_POINT_TEXT_CAPACITY];
} ui_data_point_text_t;
typedef struct ui_data_write_text_t {
    char previous_text[UI_DATA_POINT_TEXT_CAPACITY];
    char queued_text[UI_DATA_POINT_TEXT_CAPACITY];
    char failed_text[UI_DATA_POINT_TEXT_CAPACITY];
} ui_data_write_text_t;
typedef struct ui_data_binding_cache_entry_t {
    const char *point;
    ui_data_value_t value;
    ui_data_value_t previous_value;
    ui_data_value_t data_value;
    ui_data_value_t queued_value;
    ui_data_value_t failed_value;
    /* Text storage of a text point (NULL otherwise); write_text only for a writable one. */
    ui_data_point_text_t *text;
    ui_data_write_text_t *write_text;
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
    UI_DATA_EVENT_WRITE_ACK,
    /* A text change replaced by a newer one of the same point; processing skips it. */
    UI_DATA_EVENT_SKIPPED
} ui_data_event_kind_t;
typedef struct ui_data_event_t {
    ui_data_event_kind_t kind;
    const char *point;
    ui_data_value_t value;
    uint32_t device_sequence;
    uint64_t timestamp_ms;
    ui_data_quality_t quality;
    bool connected;
    uint32_t session_id;
    uint32_t point_sequence;
    uint32_t request_id;
    ui_data_write_status_t status;
    bool has_value;
    /* A string value lives in event_texts[text_slot] until the event is processed. */
    bool has_text;
    uint16_t text_slot;
} ui_data_event_t;
/* A queued command acknowledgement; the command itself stays in its pending slot. */
typedef struct ui_data_command_event_t {
    uint32_t session_id;
    uint32_t command_request_id;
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
    bool session_points_subscribed;
    bool sample_stream;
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
    /* Filled by the port callbacks and drained by ui_data_bindings_process_pending(), all on the LVGL/UI */
    /* thread: the queues take no locks and are not safe to fill from other threads or interrupts. */
    volatile uint16_t event_head;
    volatile uint16_t event_tail;
    uint32_t dropped_events;
    uint32_t rejected_values;
    ui_data_event_t events[UI_DATA_EVENT_QUEUE_CAPACITY];
    bool event_text_used[UI_DATA_TEXT_EVENT_QUEUE_CAPACITY];
    char event_texts[UI_DATA_TEXT_EVENT_QUEUE_CAPACITY][UI_DATA_POINT_TEXT_CAPACITY];
    volatile uint16_t command_head;
    volatile uint16_t command_tail;
    uint32_t dropped_commands;
    uint32_t late_command_acks;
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
/* Shows point's current value again on the active page (a timeline that animated it has ended). */
bool ui_data_bindings_show_cached(ui_data_bindings_t *bindings, const char *point);
void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings);
void ui_data_bindings_poll_active(ui_data_bindings_t *bindings);
/* Every function here, like every ui_data_port_t callback, runs on the LVGL/UI thread. Callbacks only */
/* queue owned copies; the project's data timer applies them by calling process_pending every */
/* UI_DATA_POLL_PERIOD_MS, which also polls `poll` points and times out writes and commands. */
void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms);
void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms);
uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings);
/* Device values refused because their type differs from the point's or a number is NaN or infinite. */
uint32_t ui_data_bindings_rejected_values(const ui_data_bindings_t *bindings);
uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings);
/* Command acknowledgements ignored because the command had already timed out or belonged to an earlier session. */
uint32_t ui_data_bindings_late_command_acks(const ui_data_bindings_t *bindings);
bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload);
void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context);
/* Write obj's bound value(s) now, as if LVGL had sent `trigger` (LV_EVENT_VALUE_CHANGED or LV_EVENT_READY), */
/* without running other callbacks for that event. Generated code calls it before an event leaves the */
/* page and after set/toggle actions and timelines change a bound widget. */
void ui_data_bindings_write_widget(lv_obj_t *obj, lv_event_code_t trigger);
lv_event_code_t ui_data_bindings_write_event(void);

#ifdef __cplusplus
}
#endif
