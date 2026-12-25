/* Portable device data port. No simulator, OS or transport dependency. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    UI_DATA_VALUE_NUMBER = 0,
    UI_DATA_VALUE_BOOLEAN,
    UI_DATA_VALUE_STRING,
    UI_DATA_VALUE_COLOR
} ui_data_value_type_t;

typedef struct ui_data_value_t {
    ui_data_value_type_t type;
    union {
        double number;
        bool boolean;
        uint32_t color;
        const char *string;
    } as;
} ui_data_value_t;

#define UI_DATA_PORT_VERSION 3u
/* A v2 write carries ordering/context so a late device acknowledgement cannot overwrite a newer UI operation. */
typedef enum {
    UI_DATA_WRITE_ACCEPTED = 0,
    UI_DATA_WRITE_REJECTED,
    UI_DATA_WRITE_TIMEOUT
} ui_data_write_status_t;
typedef struct ui_data_write_request_t {
    uint32_t session_id;
    uint32_t point_sequence;
    uint32_t request_id;
    const char *point;
    const ui_data_value_t *value;
} ui_data_write_request_t;
typedef void (*ui_data_write_ack_cb_t)(void *callback_context, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value);
/* One-shot commands are independent from state-point writes and are never coalesced or retried. */
typedef struct ui_data_command_request_t {
    uint32_t session_id;
    uint32_t command_request_id;
    /* request_id is retained as a source-compatible alias for v2 adapters. */
    uint32_t request_id;
    const char *command;
    const ui_data_value_t *payload;
} ui_data_command_request_t;
typedef void (*ui_data_command_ack_cb_t)(void *callback_context, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result);

/* Threading: call every callback the UI hands to this port (changes, samples, write and command */
/* acknowledgements) on the LVGL/UI thread, as LVGL itself requires; the generated runtime takes no */
/* locks. Post data from interrupts, network or worker threads to the UI task first. */
/* Subscribe callbacks emit the current push snapshot after registration. For string values, keep as.string valid until a newer value for that point is supplied or the port is detached. */
typedef void (*ui_data_change_cb_t)(void *callback_context, const char *point, const ui_data_value_t *value);
typedef enum {
    UI_DATA_QUALITY_UNKNOWN = 0,
    UI_DATA_QUALITY_GOOD,
    UI_DATA_QUALITY_STALE,
    UI_DATA_QUALITY_BAD,
    UI_DATA_QUALITY_OFFLINE
} ui_data_quality_t;
typedef struct ui_data_sample_t {
    const char *point;
    ui_data_value_t value;
    uint32_t device_sequence;
    uint64_t timestamp_ms;
    ui_data_quality_t quality;
    bool connected;
} ui_data_sample_t;
typedef void (*ui_data_sample_cb_t)(void *callback_context, const ui_data_sample_t *sample);
typedef struct ui_data_port_t {
    void *context;
    bool (*read)(void *context, const char *point, ui_data_value_t *out_value);
    bool (*write)(void *context, const char *point, const ui_data_value_t *value);
    /* Optional v2 asynchronous write.  A NULL callback keeps the v1 synchronous write contract fully compatible. */
    bool (*write_async)(void *context, const ui_data_write_request_t *request, ui_data_write_ack_cb_t callback, void *callback_context);
    bool (*command_async)(void *context, const ui_data_command_request_t *request, ui_data_command_ack_cb_t callback, void *callback_context);
    /* Resolve a stable resource ID to an LVGL image source. Raw IDs are never passed to lv_image_set_src. */
    const void *(*resolve_asset)(void *context, const char *asset_id);
    bool (*subscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);
    void (*unsubscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);
    bool (*subscribe_point)(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context);
    void (*unsubscribe_point)(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context);
    /* Optional v3 metadata path. Legacy subscribe callbacks remain supported by the adapter. */
    bool (*subscribe_sample)(void *context, ui_data_sample_cb_t callback, void *callback_context);
    void (*unsubscribe_sample)(void *context, ui_data_sample_cb_t callback, void *callback_context);
    bool (*subscribe_sample_point)(void *context, const char *point, ui_data_sample_cb_t callback, void *callback_context);
    void (*unsubscribe_sample_point)(void *context, const char *point, ui_data_sample_cb_t callback, void *callback_context);
} ui_data_port_t;

#ifdef __cplusplus
}
#endif
