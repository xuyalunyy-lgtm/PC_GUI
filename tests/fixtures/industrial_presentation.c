/* Run the exported page/router code, with counters at the LVGL allocator boundary. */
#include "ui_generated.h"
#include <stdio.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Failed at %d: %s\n", __LINE__, #expr); return 1; } } while (0)
static unsigned allocations;
void *probe_malloc(size_t);
void *probe_realloc(void *, size_t);
#if LVGL_VERSION_MAJOR == 8
#define ALLOC lv_mem_alloc
#define REALLOC lv_mem_realloc
#define WIDGET(p, id) (ui_router_page_##p(router)->id)
#define COLOR_EQ(a, b) ((a).full == lv_color_hex(b).full)
#define COUNT lv_obj_get_child_cnt
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels) { lv_disp_flush_ready(drv); }
static void read_key(lv_indev_drv_t *drv, lv_indev_data_t *data) { data->state = LV_INDEV_STATE_RELEASED; }
#else
#define ALLOC lv_malloc_core
#define REALLOC lv_realloc_core
#define WIDGET(p, id) (ui_router_page_##p(router)->widgets.id)
#define COLOR_EQ(a, b) lv_color_eq(a, lv_color_hex(b))
#define COUNT lv_obj_get_child_count
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels) { lv_display_flush_ready(display); }
static void read_key(lv_indev_t *indev, lv_indev_data_t *data) { data->state = LV_INDEV_STATE_RELEASED; }
#endif
void *ALLOC(size_t n) { allocations++; return probe_malloc(n); }
void *REALLOC(void *p, size_t n) { allocations++; return probe_realloc(p, n); }

static void tick(unsigned ms)
{
    for (unsigned i = 0; i < ms; i += 10) { lv_tick_inc(10); lv_timer_handler(); }
}

#if LVGL_VERSION_MAJOR == 9
static bool save_frame(const char *path, const uint8_t *pixels)
{
    FILE *fp = fopen(path, "wb");
    if (!fp) return false;
    for (unsigned i = 0; i < 320 * 240 * 2; i += 2) {
        unsigned p = pixels[i] | (pixels[i + 1] << 8);
        unsigned r = p >> 11, g = (p >> 5) & 63, b = p & 31;
        uint8_t rgba[4] = {(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2), 255};
        if (fwrite(rgba, sizeof(rgba), 1, fp) != 1) { fclose(fp); return false; }
    }
    return fclose(fp) == 0;
}
#endif

int main(int argc, char **argv)
{
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    static lv_color_t pixels[320 * 16];
    static lv_disp_draw_buf_t buffer;
    static lv_disp_drv_t drv;
    lv_disp_draw_buf_init(&buffer, pixels, NULL, 320 * 16);
    lv_disp_drv_init(&drv);
    drv.hor_res = 320; drv.ver_res = 240; drv.draw_buf = &buffer; drv.flush_cb = flush;
    CHECK(lv_disp_drv_register(&drv));
    static lv_indev_drv_t key_drv;
    lv_indev_drv_init(&key_drv);
    key_drv.type = LV_INDEV_TYPE_KEYPAD; key_drv.read_cb = read_key;
    lv_indev_t *device = lv_indev_drv_register(&key_drv);
    ui_router_t *router = ui_router_create(lv_scr_act(), NULL, NULL);
    CHECK(router);
#else
    static uint8_t pixels[320 * 240 * 2];
    lv_display_t *display = lv_display_create(320, 240);
    lv_display_set_color_format(display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(display, flush);
    lv_indev_t *device = lv_indev_create();
    lv_indev_set_type(device, LV_INDEV_TYPE_KEYPAD);
    lv_indev_set_read_cb(device, read_key);
    ui_project_t project = {0};
    CHECK(ui_project_init(&project, lv_screen_active(), NULL, NULL));
    ui_router_t *router = &project.router;
#endif
    lv_obj_t *top = lv_layer_top(), *status = lv_obj_get_child(top, 0), *nav = lv_obj_get_child(top, 1);
    lv_obj_t *alarm = WIDGET(process, alarm_button), *reading = WIDGET(process, reading);
    CHECK(COUNT(top) == 4 && allocations > 0);
    CHECK(lv_obj_get_style_x(reading, 0) == -40);
    tick(120);
    CHECK(lv_obj_get_style_x(reading, 0) > -40 && lv_obj_get_style_x(reading, 0) < 16);
    CHECK(lv_obj_get_style_opa(WIDGET(process, separator), 0) < 255);
    tick(300);
    CHECK(lv_obj_get_style_x(reading, 0) == 16 && lv_obj_get_style_opa(WIDGET(process, separator), 0) == 255);
    CHECK(lv_obj_get_style_bg_grad_dir(alarm, 0) == LV_GRAD_DIR_HOR);
    CHECK(lv_obj_get_style_line_width(WIDGET(process, separator), 0) == 2);
    unsigned before = allocations;
    for (int i = 0; i < 100; ++i) ui_router_set_theme(router, (ui_theme_t)(i % UI_THEME_COUNT));
    ui_router_set_theme(router, UI_THEME_DARK);
    CHECK(allocations == before);
    CHECK(COLOR_EQ(lv_obj_get_style_bg_color(status, 0), 0x335568));
    CHECK(COLOR_EQ(lv_obj_get_style_bg_color(WIDGET(process, pressure), LV_PART_INDICATOR), 0x63D4BF));
    lv_obj_t *trend = WIDGET(process, trend);
    lv_chart_series_t *series = lv_chart_get_series_next(trend, NULL);
#if LVGL_VERSION_MAJOR == 8
    CHECK(series && COLOR_EQ(series->color, 0x63D4BF));
#else
    CHECK(series && COLOR_EQ(lv_chart_get_series_color(trend, series), 0x63D4BF));
    tick(50);
    if (argc > 2) CHECK(save_frame(argv[2], pixels));
#endif
    CHECK(COLOR_EQ(lv_obj_get_style_bg_color(ui_router_current_root(router), 0), 0x182128));
    CHECK(ui_page_process_set_value(ui_router_page_process(router), UI_PAGE_PROCESS_VALUE_PRESSURE, 71));
    CHECK(lv_obj_get_style_opa(reading, 0) == 80);
    tick(120);
    int opacity = lv_obj_get_style_opa(reading, 0);
    CHECK(opacity > 80 && opacity < 255);
    CHECK(ui_page_process_set_value(ui_router_page_process(router), UI_PAGE_PROCESS_VALUE_PRESSURE, 71));
    CHECK(lv_obj_get_style_opa(reading, 0) == opacity);
    lv_group_t *original = lv_group_create();
    lv_group_add_obj(original, alarm);
    lv_indev_set_group(device, original);
    ui_presentation_event(alarm, LV_EVENT_CLICKED);
    lv_group_t *dialog = ui_overlay_indev_group(device);
    CHECK(dialog && dialog != original && lv_group_get_focused(dialog));
#if LVGL_VERSION_MAJOR == 8
    #define SCALE(o) lv_obj_get_style_transform_zoom(o, 0)
#else
    #define SCALE(o) lv_obj_get_style_transform_scale_x(o, 0)
#endif
    CHECK(SCALE(alarm) == 224);
    tick(80);
    CHECK(SCALE(alarm) > 224);
    ui_presentation_event(alarm, LV_EVENT_CLICKED);
    CHECK(SCALE(alarm) == 224);
    lv_point_t behind = {180, 155};
    lv_obj_update_layout(top);
    CHECK(lv_indev_search_obj(top, &behind));
    CHECK(ui_overlay_saved_show(router) && ui_overlay_indev_group(device) != dialog);
    tick(1250);
    CHECK(ui_overlay_indev_group(device) == dialog);
    ui_overlay_alarm_hide(router);
    CHECK(ui_overlay_indev_group(device) == original && lv_group_get_focused(original) == alarm);
    CHECK(ui_overlay_saved_show(router) && ui_overlay_alarm_show(router));
    tick(1250); /* Toast expires beneath the modal. */
    ui_overlay_alarm_hide(router);
    CHECK(ui_overlay_indev_group(device) == original);
    ui_presentation_event(alarm, LV_EVENT_CLICKED);
    CHECK(ui_router_navigate(router, UI_PAGE_ID_SETUP));
    CHECK(ui_router_get_theme(router) == UI_THEME_DARK && ui_overlay_indev_group(device) == original);
    CHECK(lv_obj_get_child(top, 0) == status && lv_obj_get_child(top, 1) == nav);
    CHECK(COLOR_EQ(lv_obj_get_style_bg_color(WIDGET(setup, save), 0), 0x335568));
    CHECK(lv_obj_get_scrollbar_mode(WIDGET(setup, modes)) == LV_SCROLLBAR_MODE_OFF);
    CHECK(lv_obj_get_scroll_snap_x(WIDGET(setup, modes)) == LV_SCROLL_SNAP_START);
    CHECK(lv_obj_get_scroll_snap_y(WIDGET(setup, modes)) == LV_SCROLL_SNAP_CENTER);
    lv_obj_t *spinbox = WIDGET(setup, setpoint);
    CHECK(lv_spinbox_get_value(spinbox) == 684);
    lv_spinbox_step_prev(spinbox);
    lv_spinbox_increment(spinbox);
    CHECK(lv_spinbox_get_value(spinbox) == 694);
    lv_spinbox_set_value(spinbox, 684);
    lv_spinbox_set_step(spinbox, 1);
    tick(50);
#if LVGL_VERSION_MAJOR == 9
    if (argc > 1) CHECK(save_frame(argv[1], pixels));
#endif
    CHECK(ui_router_back(router) && lv_obj_get_child(top, 0) == status);
    ui_presentation_event(WIDGET(process, alarm_button), LV_EVENT_CLICKED);
#if LVGL_VERSION_MAJOR == 8
    ui_router_destroy(router);
    lv_group_del(original);
#else
    ui_project_deinit(&project);
    lv_group_delete(original);
#endif
    tick(1300);
    CHECK(COUNT(top) == 0);
    puts("PASS: 101 theme switches, zero allocations; persistent bars, mask, nested focus, toast, timelines, spinbox");
    return 0;
}
