#include "ui_data_port_v2_compat.h"
#include <string.h>

static bool ui_v2_read(void *context, const char *point, ui_data_value_t *out_value)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; return adapter && adapter->legacy.read && adapter->legacy.read(adapter->legacy.context, point, out_value); }
static bool ui_v2_write(void *context, const char *point, const ui_data_value_t *value)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; return adapter && adapter->legacy.write && adapter->legacy.write(adapter->legacy.context, point, value); }
static bool ui_v2_subscribe(void *context, ui_data_change_cb_t callback, void *callback_context)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; return adapter && adapter->legacy.subscribe && adapter->legacy.subscribe(adapter->legacy.context, callback, callback_context); }
static void ui_v2_unsubscribe(void *context, ui_data_change_cb_t callback, void *callback_context)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; if (adapter && adapter->legacy.unsubscribe) adapter->legacy.unsubscribe(adapter->legacy.context, callback, callback_context); }

void ui_data_port_v2_adapter_init(ui_data_port_v2_adapter_t *adapter, const ui_data_port_v2_t *legacy)
{
    if (!adapter) return;
    memset(adapter, 0, sizeof(*adapter));
    if (legacy) adapter->legacy = *legacy;
    adapter->port.context = adapter;
    adapter->port.read = ui_v2_read;
    adapter->port.write = ui_v2_write;
    adapter->port.subscribe = ui_v2_subscribe;
    adapter->port.unsubscribe = ui_v2_unsubscribe;
}

const ui_data_port_t *ui_data_port_v2_adapter_port(ui_data_port_v2_adapter_t *adapter)
{ return adapter ? &adapter->port : NULL; }
