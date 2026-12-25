/* Deliberately links only the exported v2 UI and its target SDK. */
#include "ui_generated.h"
#include <stdio.h>

#define WIDTH 480
#define HEIGHT 320
#if (LV_COLOR_DEPTH != 16 && LV_COLOR_DEPTH != 32) || LV_COLOR_DEPTH != EXPECTED_COLOR_DEPTH
#error Wrong LVGL color depth for the requested test
#endif
#if LVGL_VERSION_MAJOR == 8 && LV_COLOR_DEPTH == 16 && LV_COLOR_16_SWAP
#error The test display uses native RGB565 byte order
#endif
static uint8_t frame[HEIGHT][WIDTH][4];
static const lv_area_t patch = {266, 110, 296, 126};
static unsigned clicks, patch_stride;

static void on_save(ui_page_home_t *page, lv_event_t *event, void *context)
{
    (void)page;
    (void)context;
    if(lv_event_get_code(event) == LV_EVENT_CLICKED) ++clicks;
}

static void copy_rect(const lv_area_t *area, const uint8_t *pixels, uint32_t stride)
{
    if(area->x1 == patch.x1 && area->x2 == patch.x2 && area->y1 == patch.y1 && area->y2 == patch.y2)
        patch_stride = stride;
    for(int y = area->y1; y <= area->y2; ++y) {
        const uint8_t *p = pixels + (y - area->y1) * stride;
        for(int x = area->x1; x <= area->x2; ++x, p += LV_COLOR_DEPTH / 8) {
#if LV_COLOR_DEPTH == 16
            uint16_t raw = p[0] | ((uint16_t)p[1] << 8);
            uint8_t red = raw >> 11, green = (raw >> 5) & 63, blue = raw & 31;
            frame[y][x][0] = (red << 3) | (red >> 2);
            frame[y][x][1] = (green << 2) | (green >> 4);
            frame[y][x][2] = (blue << 3) | (blue >> 2);
#else
            frame[y][x][0] = p[2];
            frame[y][x][1] = p[1];
            frame[y][x][2] = p[0];
#endif
            frame[y][x][3] = 255;
        }
    }
}

static int save_frame(const char *path)
{
    FILE *file = fopen(path, "wb");
    if(!file) return 0;
    size_t size = fwrite(frame, 1, sizeof(frame), file);
    return fclose(file) == 0 && size == sizeof(frame);
}

static void settle(void)
{
    for(int i = 0; i < 20; ++i) {
        lv_tick_inc(16);
        lv_timer_handler();
    }
    lv_refr_now(NULL);
}

#if LVGL_VERSION_MAJOR == 8
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *colors)
{
    copy_rect(area, (const uint8_t *)colors, lv_area_get_width(area) * sizeof(*colors));
    lv_disp_flush_ready(driver);
}
#else
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    copy_rect(area, pixels, lv_display_get_buf_active(display)->header.stride);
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
    static uint8_t pixels[WIDTH * HEIGHT * (LV_COLOR_DEPTH / 8)] LV_ATTRIBUTE_MEM_ALIGN;
    lv_display_t *display = lv_display_create(WIDTH, HEIGHT);
    lv_display_set_color_format(display, LV_COLOR_DEPTH == 16 ? LV_COLOR_FORMAT_RGB565 : LV_COLOR_FORMAT_XRGB8888);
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
    /* Force a non-origin, odd-width partial refresh through the image. */
    lv_area_t damage = patch;
#if LVGL_VERSION_MAJOR == 8
    /* lv_obj_get_transformed_area in 8.4 adds a 5 px margin on every side. */
    lv_area_increase(&damage, -5, -5);
#endif
    lv_obj_invalidate_area(screen, &damage);
    lv_refr_now(display);
    if(!patch_stride || !save_frame(argv[1])) return 4;
    lv_obj_add_state(page->save, LV_STATE_PRESSED);
    settle();
    if(!save_frame("native_pressed.rgba")) return 6;
#if LVGL_VERSION_MAJOR == 8
    lv_obj_clear_state(page->save, LV_STATE_PRESSED);
#else
    lv_obj_remove_state(page->save, LV_STATE_PRESSED);
#endif
    settle();
    for(unsigned i = 1; i <= 2; ++i) {
#if LVGL_VERSION_MAJOR == 8
        lv_event_send(ui_router_page_home(router)->save, LV_EVENT_CLICKED, NULL);
#else
        lv_obj_send_event(ui_router_page_home(router)->save, LV_EVENT_CLICKED, NULL);
#endif
        if(clicks != i || !ui_router_navigate(router, UI_PAGE_ID_SETTINGS)) return 5;
        settle();
        if(!save_frame("native_settings.rgba") || !ui_router_back(router)) return 7;
        settle();
        if(!save_frame("native_returned.rgba")) return 8;
    }
    printf("LVGL %d.%d.%d clicks=%u depth=%d patch_stride=%u\n", LVGL_VERSION_MAJOR, LVGL_VERSION_MINOR,
           LVGL_VERSION_PATCH, clicks, LV_COLOR_DEPTH, patch_stride);
    ui_router_destroy(router);
    return 0;
}
