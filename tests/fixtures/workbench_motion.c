/* Exercise the actual screen loader, state styles and delivered font on both SDKs. */
#include "ui_generated.h"
#include <stdio.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Failed: %s\n", #expr); return 1; } } while (0)
#if LVGL_VERSION_MAJOR == 8
#define WIDGET(page, id) (ui_router_page_##page(router)->id)
#define CLICK(obj) lv_event_send(obj, LV_EVENT_CLICKED, NULL)
#define IMAGE_SOURCE(box) lv_img_get_src(lv_obj_get_child(box, 0))
#define SAME_COLOR(a, b) ((a).full == (b).full)
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels) { lv_disp_flush_ready(drv); }
#else
#define WIDGET(page, id) (ui_router_page_##page(router)->widgets.id)
#define CLICK(obj) lv_obj_send_event(obj, LV_EVENT_CLICKED, NULL)
#define IMAGE_SOURCE(obj) lv_image_get_src(obj)
#define SAME_COLOR(a, b) lv_color_eq(a, b)
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels) { lv_display_flush_ready(display); }
static unsigned reads;
static bool read_point(void *context, const char *point, ui_data_value_t *value) {
    ++reads;
    if (strcmp(point, "poll") != 0) return false;
    *value = (ui_data_value_t){ .type = UI_DATA_VALUE_STRING, .as.string = "polled" };
    return true;
}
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
    ui_router_set_locale(router, UI_LOCALE_EN);
    CHECK(ui_i18n_get_locale() == UI_LOCALE_EN);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(button, 0)), "Air") == 0);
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
    CHECK(strcmp(lv_label_get_text(WIDGET(other, caption)), "Settings") == 0);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(other, shortcut), 0)), "Shortcut") == 0);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(other, badge1), 0)), "Default") == 0);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(other, badge2), 0)), "Override") == 0);
    lv_obj_t *badge1 = WIDGET(other, badge1), *badge2 = WIDGET(other, badge2);
    const void *left_icon = IMAGE_SOURCE(lv_obj_get_child(badge1, 1));
    const void *right_icon = IMAGE_SOURCE(lv_obj_get_child(badge2, 1));
    CHECK(left_icon && right_icon && left_icon != right_icon);
    CHECK(strcmp(lv_checkbox_get_text(WIDGET(other, flag)), "Enabled") == 0);
    CHECK(strcmp(lv_textarea_get_placeholder_text(WIDGET(other, input)), "Name") == 0);
    CHECK(strcmp(lv_dropdown_get_options(WIDGET(other, modes)), "Low\nHigh") == 0);
    CHECK(strcmp(lv_roller_get_options(WIDGET(other, wheel)), "Low\nHigh") == 0);
#if LVGL_VERSION_MAJOR == 8
    CHECK(strcmp(lv_btnmatrix_get_btn_text(lv_tabview_get_tab_btns(WIDGET(other, tabs)), 1), "High") == 0);
#else
    lv_obj_t *tab = lv_obj_get_child(lv_tabview_get_tab_bar(WIDGET(other, tabs)), 1);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(tab, 0)), "High") == 0);
#endif
    lv_textarea_set_text(WIDGET(other, input), "operator");
    lv_dropdown_set_selected(WIDGET(other, modes), 1);
#if LVGL_VERSION_MAJOR == 8
    CHECK(ui_control_other_caption_set_text(router, "device") == UI_CONTROL_OK);
    CHECK(ui_component_badge_name_set_text(WIDGET(other, badge1), "component device"));
#else
    CHECK(ui_page_other_caption_set_text(ui_router_page_other(router), "device"));
    CHECK(ui_component_badge_name_set_text(&ui_router_page_other(router)->components.badge1, "component device"));
    const ui_data_port_t port = { .read = read_point };
    ui_project_set_data_port(&project, &port);
    ui_data_value_t pushed = { .type = UI_DATA_VALUE_STRING, .as.string = "pushed" };
    ui_data_bindings_on_change(&project.data_bindings, "push", &pushed);
    ui_project_process_data(&project, 1000);
    CHECK(reads > 0 && strcmp(lv_label_get_text(WIDGET(other, poll)), "polled") == 0);
    CHECK(strcmp(lv_label_get_text(WIDGET(other, push)), "pushed") == 0);
    const unsigned previous_reads = reads;
#endif
    ui_router_set_locale(router, UI_LOCALE_JA);
    CHECK(SAME_COLOR(lv_obj_get_style_text_color(lv_obj_get_child(badge1, 0), LV_PART_MAIN), lv_color_hex(0x223344)));
    CHECK(SAME_COLOR(lv_obj_get_style_text_color(lv_obj_get_child(badge2, 0), LV_PART_MAIN), lv_color_hex(0xaa5500)));
    CHECK(IMAGE_SOURCE(lv_obj_get_child(badge1, 1)) == left_icon);
    CHECK(IMAGE_SOURCE(lv_obj_get_child(badge2, 1)) == right_icon);
    CHECK(strcmp(lv_label_get_text(WIDGET(other, caption)), "device") == 0);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(other, badge1), 0)), "component device") == 0);
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(other, badge2), 0)), ui_i18n_tr(UI_STR_PAGES_OTHER_BADGE2_PROPS_CAPTION)) == 0);
#if LVGL_VERSION_MAJOR != 8
    CHECK(reads == previous_reads);
    CHECK(strcmp(lv_label_get_text(WIDGET(other, poll)), "polled") == 0);
    CHECK(strcmp(lv_label_get_text(WIDGET(other, push)), "pushed") == 0);
#endif
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(other, shortcut), 0)), "") == 0);
    CHECK(strcmp(lv_textarea_get_text(WIDGET(other, input)), "operator") == 0);
    CHECK(lv_dropdown_get_selected(WIDGET(other, modes)) == 1);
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
    CHECK(strcmp(lv_label_get_text(lv_obj_get_child(WIDGET(home, go), 0)), ui_i18n_tr(UI_STR_TITLE)) == 0);
    CHECK(strcmp(ui_i18n_tr(UI_STR_TITLE), "Air") != 0);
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
