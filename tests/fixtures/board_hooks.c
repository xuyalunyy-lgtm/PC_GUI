/* Link both emitted v2 starter paths against the same generated project. */
#include "ui_board_glue.h"
#include <stdio.h>

extern ui_router_t *ui_esp_start(lv_obj_t *, ui_project_hooks_t *, lv_group_t *);
extern unsigned calls[2];
extern const ui_page_home_hooks_t *expected[2];
#define CHECK(test) do { if (!(test)) { fprintf(stderr, "Failed: %s\n", #test); return 1; } } while (0)
#if LVGL_VERSION_MAJOR == 8
#define CLICK(button) lv_event_send(button, LV_EVENT_CLICKED, NULL)
static void flush(lv_disp_drv_t *drv, const lv_area_t *a, lv_color_t *p) { lv_disp_flush_ready(drv); }
#else
#define CLICK(button) lv_obj_send_event(button, LV_EVENT_CLICKED, NULL)
static void flush(lv_display_t *d, const lv_area_t *a, uint8_t *p) { lv_display_flush_ready(d); }
#endif

int main(void)
{
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    static lv_color_t pixels[160 * 80];
    static lv_disp_draw_buf_t buf;
    static lv_disp_drv_t drv;
    lv_disp_draw_buf_init(&buf, pixels, NULL, 160 * 80);
    lv_disp_drv_init(&drv);
    drv.hor_res = 160; drv.ver_res = 80; drv.draw_buf = &buf; drv.flush_cb = flush;
    CHECK(lv_disp_drv_register(&drv));
    lv_obj_t *screen = lv_scr_act();
#else
    static uint8_t pixels[160 * 80 * 4];
    lv_display_t *display = lv_display_create(160, 80);
    CHECK(display);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *screen = lv_screen_active();
#endif
    for (unsigned cycle = 0; cycle < 2; ++cycle) {
        ui_board_app_t stm;
        ui_project_hooks_t esp;
        CHECK(ui_board_start(&stm, screen, NULL));
        ui_router_t *router = ui_esp_start(screen, &esp, NULL);
        CHECK(router);
        expected[0] = &stm.hooks.home;
        expected[1] = &esp.home;
        for (unsigned visit = 0; visit < 2; ++visit) {
            unsigned before = cycle * 2 + visit;
            CHECK(ui_router_page_home(stm.router) && ui_router_page_home(router));
            CLICK(ui_router_page_home(stm.router)->save);
            CHECK(calls[0] == before + 1 && calls[1] == before);
            CLICK(ui_router_page_home(router)->save);
            CHECK(calls[1] == before + 1 && calls[0] == before + 1);
            CHECK(ui_router_navigate(stm.router, UI_PAGE_ID_SETTINGS));
            CHECK(ui_router_navigate(router, UI_PAGE_ID_SETTINGS));
            CHECK(ui_router_back(stm.router) && ui_router_back(router));
        }
        ui_board_deinit(&stm);
        ui_router_destroy(router);
    }
    printf("STM32=%u ESP=%u\n", calls[0], calls[1]);
    return 0;
}
