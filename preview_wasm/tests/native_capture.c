/* 固定时间、无窗口的 Native LVGL 截图基准。 */
#include "preview_host.h"
#include <stdio.h>

int main(int argc, char **argv)
{
    const char *output = argc > 1 ? argv[1] : "native.rgba";
    preview_host_t *host = preview_host_create(160, 80);
    if(!host) return 2;
    if(preview_host_reset(host, 1) != 0 ||
       preview_host_create_object(host, 1, 1, PREVIEW_WIDGET_BUTTON) != 0 ||
       preview_host_attach(host, 1, 1, 0) != 0 ||
       preview_host_set_geometry(host, 1, 1, PREVIEW_SIZE_PX, 20, PREVIEW_SIZE_PX, 20,
                                 PREVIEW_SIZE_PX, 120, PREVIEW_SIZE_PX, 40) != 0 ||
       preview_host_set_text(host, 1, 1, "LVGL WASM", 1) != 0 ||
       preview_host_set_style(host, 1, 1, PREVIEW_STYLE_BG_COLOR, 0, 0x3478c9, 0, 0) != 0 ||
       preview_host_set_visible(host, 1, 1, 1) != 0 ||
       preview_host_commit(host, 1) != 0) {
        preview_host_destroy(host);
        return 3;
    }
    preview_host_tick(host, 32);
    preview_host_commit(host, 1);
    FILE *stream = fopen(output, "wb");
    if(!stream) { preview_host_destroy(host); return 4; }
    fwrite(preview_host_rgba(host), 1, preview_host_stride(host) * preview_host_height(host), stream);
    fclose(stream);
    preview_host_destroy(host);
    return 0;
}

