#pragma once
#include "ui_data_port.h"

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Populate this port with your board, fieldbus, network or application model.
 * The generated UI never includes a simulator or transport implementation.
 */
void ui_device_data_port_init(ui_data_port_t *port, void *device_context);

#ifdef __cplusplus
}
#endif
