#pragma once
#include "ui_data_port.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Adapter for applications that still expose the v2 synchronous callbacks.
 * A successful legacy write() is treated as immediate acceptance.  Async
 * commands and metadata samples remain unavailable and return false/null so
 * the application can report a capability error explicitly. */
typedef struct ui_data_port_v2_t {
    void *context;
    bool (*read)(void *context, const char *point, ui_data_value_t *out_value);
    bool (*write)(void *context, const char *point, const ui_data_value_t *value);
    bool (*subscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);
    void (*unsubscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);
} ui_data_port_v2_t;

typedef struct ui_data_port_v2_adapter_t {
    ui_data_port_t port;
    ui_data_port_v2_t legacy;
} ui_data_port_v2_adapter_t;

void ui_data_port_v2_adapter_init(ui_data_port_v2_adapter_t *adapter, const ui_data_port_v2_t *legacy);
const ui_data_port_t *ui_data_port_v2_adapter_port(ui_data_port_v2_adapter_t *adapter);

#ifdef __cplusplus
}
#endif
