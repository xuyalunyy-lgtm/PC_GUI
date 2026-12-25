/* Deliberately links only the exported v2 UI and its target SDK. */
#include "ui_generated.h"
#include <stdio.h>

#define WIDTH 480
#define HEIGHT 320
static uint8_t frame[HEIGHT][WIDTH][4];
static unsigned clicks;

static void on_save(ui_page_home_t *page, lv_event_t *event, void *context)
{
    (void)page;
    (void)context;
    if(lv_event_get_code(event) == LV_EVENT_CLICKED) ++clicks;
}

static void copy_rect(const lv_area_t *area, const uint8_t *pixels)
{
    for(int y = area->y1; y <= area->y2; ++y) {
        for(int x = area->x1; x <= area->x2; ++x, pixels += 4) {
            frame[y][x][0] = pixels[2];
            frame[y][x][1] = pixels[1];
            frame[y][x][2] = pixels[0];
            frame[y][x][3] = 255;
        }
    }
}

#if LVGL_VERSION_MAJOR == 8
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *colors)
{
    copy_rect(area, (const uint8_t *)colors);
    lv_disp_flush_ready(driver);
}
#else
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    copy_rect(area, pixels);
    lv_display_flush_ready(display);
}
#endif

int main(int argc, char **argv)
{
    if(argc != 2) return 1;
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    static lv_color_t pixels[WIDTH * HEIGHT];
    static lv_disp_draw_buf_t buf;
    static lv_disp_drv_t drv;
    lv_disp_draw_buf_init(&buf, pixels, NULL, WIDTH * HEIGHT);
    lv_disp_drv_init(&drv);
    drv.hor_res = WIDTH;
    drv.ver_res = HEIGHT;
    drv.draw_buf = &buf;
    drv.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&drv);
    lv_obj_t *screen = lv_scr_act();
#else
    static uint8_t pixels[WIDTH * HEIGHT * 4];
    lv_display_t *display = lv_display_create(WIDTH, HEIGHT);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *screen = lv_screen_active();
#endif
    ui_project_hooks_t hooks = {0};
    hooks.home.on_save = on_save;
    ui_router_t *router = ui_router_create(screen, &hooks, NULL);
    if(!router) return 2;
    lv_tick_inc(32);
    lv_timer_handler();
    lv_refr_now(display);
    ui_page_home_t *page = ui_router_page_home(router);
    if(!page || lv_slider_get_value(page->level) != 50 || !lv_obj_has_state(page->power, LV_STATE_CHECKED)) return 3;
    FILE *file = fopen(argv[1], "wb");
    if(!file || fwrite(frame, 1, sizeof(frame), file) != sizeof(frame) || fclose(file)) return 4;
    for(unsigned i = 1; i <= 2; ++i) {
#if LVGL_VERSION_MAJOR == 8
        lv_event_send(ui_router_page_home(router)->save, LV_EVENT_CLICKED, NULL);
#else
        lv_obj_send_event(ui_router_page_home(router)->save, LV_EVENT_CLICKED, NULL);
#endif
        if(clicks != i || !ui_router_navigate(router, UI_PAGE_ID_SETTINGS) || !ui_router_back(router)) return 5;
    }
    printf("LVGL %d.%d.%d clicks=%u\n", LVGL_VERSION_MAJOR, LVGL_VERSION_MINOR, LVGL_VERSION_PATCH, clicks);
    ui_router_destroy(router);
    return 0;
}
