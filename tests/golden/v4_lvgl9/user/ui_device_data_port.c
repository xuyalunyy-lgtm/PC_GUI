#include "ui_device_data_port.h"
#include <string.h>

void ui_device_data_port_init(ui_data_port_t *port, void *device_context)
{
    if (!port) return;
    memset(port, 0, sizeof(*port));
    port->context = device_context;
    /* Call every callback the UI passes in on the LVGL/UI thread; post data
       from interrupts and other threads to the UI task first. */
    /* v2 compatibility: add read/write/subscribe callbacks for a synchronous
       port. A successful write() is treated as immediate acceptance. */
    /* v3: prefer write_async, command_async, point subscriptions and the
       metadata sample callback; acknowledgements carry independent request
       ordering and never touch page internals. */
}
