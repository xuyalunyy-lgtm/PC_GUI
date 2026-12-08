/* Exercise the actual screen loader, state styles and delivered font on both SDKs. */
#include "ui_generated.h"
#include <stdio.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Failed: %s\n", #expr); return 1; } } while (0)
#if LVGL_VERSION_MAJOR == 8
#define WIDGET(page, id) (ui_router_page_##page(router)->id)
#define CLICK(obj) lv_event_send(obj, LV_EVENT_CLICKED, NULL)
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels) { lv_disp_flush_ready(drv); }
#else
#define WIDGET(page, id) (ui_router_page_##page(router)->widgets.id)
#define CLICK(obj) lv_obj_send_event(obj, LV_EVENT_CLICKED, NULL)
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels) { lv_display_flush_ready(display); }
#endif
static void tick(int count) {
    for (int i = 0; i < count; ++i) { lv_tick_inc(16); lv_timer_handler(); }
}

int main(void)
{
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    static lv_color_t pixels[96 * 64];
    static lv_disp_draw_buf_t buf;
    static lv_disp_drv_t drv;
    lv_disp_draw_buf_init(&buf, pixels, NULL, 96 * 64);
    lv_disp_drv_init(&drv);
    drv.hor_res = 96; drv.ver_res = 64; drv.draw_buf = &buf; drv.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&drv);
    lv_obj_t *screen = lv_scr_act();
    ui_router_t *router = ui_router_create(screen, NULL, NULL);
    CHECK(router);
    lv_obj_t *button = ui_router_page_home(router)->go;
#else
    static uint8_t pixels[96 * 64 * 4];
    lv_display_t *display = lv_display_create(96, 64);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *screen = lv_screen_active();
    ui_project_t project = {0};
    CHECK(ui_project_init(&project, screen, NULL, NULL));
    ui_router_t *router = &project.router;
    lv_obj_t *button = ui_router_page_home(router)->widgets.go;
#endif
    CHECK(button && display);
    const lv_font_t *font = lv_obj_get_style_text_font(button, LV_PART_MAIN);
    CHECK(font != LV_FONT_DEFAULT);
    lv_font_glyph_dsc_t glyph;
    const uint32_t chars[] = {0x98CE, 'A', 0x304B}; /* 风, A, か */
    for (unsigned i = 0; i < 3; i++) CHECK(lv_font_get_glyph_dsc(font, &glyph, chars[i], 0));
    lv_obj_add_state(button, LV_STATE_PRESSED);
    tick(24);
#if LVGL_VERSION_MAJOR == 8
    CHECK(lv_obj_get_style_transform_zoom(button, LV_PART_MAIN) == 232);
    lv_event_send(button, LV_EVENT_CLICKED, NULL);
#else
    CHECK(lv_obj_get_style_transform_scale_x(button, LV_PART_MAIN) == 232);
    lv_obj_send_event(button, LV_EVENT_CLICKED, NULL);
#endif
    CHECK(ui_router_current_page(router) == UI_PAGE_ID_OTHER);
    CHECK(lv_obj_get_parent(ui_router_current_root(router)) == screen);
    tick(3);
#if LVGL_VERSION_MAJOR == 8
    CHECK(lv_disp_get_scr_prev(display) != NULL);
#else
    CHECK(lv_display_get_screen_prev(display) != NULL);
#endif
    tick(20);
#if LVGL_VERSION_MAJOR == 8
    CHECK(lv_scr_act() == screen && !lv_disp_get_scr_prev(display));
    CHECK(lv_obj_get_style_anim_time(ui_router_page_other(router)->level, LV_PART_MAIN) == 120);
#else
    CHECK(lv_screen_active() == screen && !lv_display_get_screen_prev(display));
    CHECK(lv_obj_get_style_anim_duration(ui_router_page_other(router)->widgets.level, LV_PART_MAIN) == 120);
#endif
    CHECK(ui_router_back(router) && ui_router_current_page(router) == UI_PAGE_ID_HOME);
    CLICK(WIDGET(home, go));
    tick(3);
    CLICK(WIDGET(other, again));
    tick(24);
    CHECK(ui_router_current_page(router) == UI_PAGE_ID_HOME);
    CHECK(lv_obj_get_parent(ui_router_current_root(router)) == screen);
#if LVGL_VERSION_MAJOR == 8
    ui_router_destroy(router);
    lv_obj_t *panel = lv_obj_create(screen);
    router = ui_router_create(panel, NULL, NULL);
    CHECK(router);
#else
    ui_project_deinit(&project);
    lv_obj_t *panel = lv_obj_create(screen);
    CHECK(ui_project_init(&project, panel, NULL, NULL));
#endif
    CLICK(WIDGET(home, go));
    tick(24);
    CHECK(lv_obj_get_parent(ui_router_current_root(router)) == panel);
    CHECK(lv_obj_get_parent(panel) == screen);
    uint16_t animations = lv_anim_count_running();
    CLICK(WIDGET(other, update));
    CHECK(lv_anim_count_running() > animations);
    tick(20);
    CHECK(lv_slider_get_value(WIDGET(other, level)) == 80);
#if LVGL_VERSION_MAJOR == 8
    ui_router_destroy(router);
#else
    ui_project_deinit(&project);
#endif
    puts("OK: pressed scale, snapshot screen transition, parent lifetime, easing, back, and Chinese/Latin/Japanese glyphs");
    return 0;
}
