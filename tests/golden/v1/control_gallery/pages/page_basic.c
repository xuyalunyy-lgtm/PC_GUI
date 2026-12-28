#include "page_basic.h"
 #include <string.h>


#include "ui_router.h"



static lv_obj_t *title;
static lv_obj_t *next;
static lv_obj_t *save;
static lv_obj_t *enable;
static lv_obj_t *accept;
static lv_obj_t *volume;
static lv_obj_t *progress;
static lv_obj_t *temperature;
static lv_obj_t *panel;
static lv_obj_t *hint;
static lv_obj_t *panel_btn;
static lv_obj_t *panel_led;
static lv_obj_t *panel_spin;

static void next_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_navigate(router, "input");
}

UI_EXPORT void page_basic_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_basic_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_basic_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    /* === USER PAGE LIFECYCLE BEGIN === */
    /* === USER PAGE LIFECYCLE END === */
}

static lv_style_t ui_style_0;

static uint8_t ui_styles_ready = 0;
static void ui_init_shared_styles(void) {
    if (ui_styles_ready) return;
    lv_style_init(&ui_style_0);
    lv_style_set_bg_color(&ui_style_0, lv_color_hex(0xF3F5F7));
    lv_style_set_border_color(&ui_style_0, lv_color_hex(0xD7DEE9));
    lv_style_set_border_width(&ui_style_0, 1);
    lv_style_set_radius(&ui_style_0, 8);
    ui_styles_ready = 1;
}


lv_obj_t *page_basic_create_view(lv_obj_t *parent, ui_router_t *router, page_basic_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_basic_event_cb, LV_EVENT_CLICKED, NULL);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    ui_init_shared_styles();
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 220, 28);
    lv_label_set_text(title, "\xE5\x9F\xBA\xE7\xA1\x80\xE4\xBA\xA4\xE4\xBA\x92\xE6\x8E\xA7\xE4\xBB\xB6");
    lv_obj_set_style_text_font(title, &ui_project_font_18, LV_PART_MAIN);
    next = lv_button_create(page);
    lv_obj_set_pos(next, 330, 10);
    lv_obj_set_size(next, 130, 34);
    {
        lv_obj_t *next_label = lv_label_create(next);
        lv_label_set_text(next_label, "\xE8\xBE\x93\xE5\x85\xA5\xE4\xB8\x8E\xE9\x80\x89\xE6\x8B\xA9 \xE2\x86\x92");
        lv_obj_center(next_label);
    }
    lv_obj_add_event_cb(next, next_clicked_event_cb, LV_EVENT_CLICKED, router);
    save = lv_button_create(page);
    lv_obj_set_pos(save, 16, 58);
    lv_obj_set_size(save, 100, 36);
    {
        lv_obj_t *save_label = lv_label_create(save);
        lv_label_set_text(save_label, "\xE6\x8C\x89\xE9\x92\xAE");
        lv_obj_center(save_label);
    }
    enable = lv_switch_create(page);
    lv_obj_set_pos(enable, 140, 60);
    lv_obj_set_size(enable, 58, 32);
    lv_obj_add_state(enable, LV_STATE_CHECKED);
    accept = lv_checkbox_create(page);
    lv_obj_set_pos(accept, 230, 62);
    lv_obj_set_size(accept, 110, 30);
    lv_checkbox_set_text(accept, "\xE5\xA4\x8D\xE9\x80\x89\xE6\xA1\x86");
    lv_obj_add_state(accept, LV_STATE_CHECKED);
    volume = lv_slider_create(page);
    lv_obj_set_pos(volume, 16, 116);
    lv_obj_set_size(volume, 230, 24);
    lv_slider_set_range(volume, 0, 100);
    lv_slider_set_value(volume, 65, LV_ANIM_OFF);
    lv_obj_set_style_pad_ver(volume, 8, LV_PART_MAIN);
    lv_obj_set_style_bg_color(volume, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_bg_color(volume, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(volume, lv_color_hex(0xFFFFFF), LV_PART_KNOB);
    lv_obj_set_style_border_color(volume, lv_color_hex(0x8B96A3), LV_PART_KNOB);
    lv_obj_set_style_border_width(volume, 1, LV_PART_KNOB);
    lv_obj_set_style_pad_all(volume, 4, LV_PART_KNOB);
    lv_obj_set_style_radius(volume, LV_RADIUS_CIRCLE, LV_PART_KNOB);
    lv_obj_set_style_bg_color(volume, lv_color_hex(0x3478C9), LV_PART_INDICATOR | LV_STATE_DEFAULT);
    progress = lv_bar_create(page);
    lv_obj_set_pos(progress, 16, 158);
    lv_obj_set_size(progress, 230, 18);
    lv_bar_set_range(progress, 0, 100);
    lv_bar_set_value(progress, 60, LV_ANIM_OFF);
    lv_obj_remove_flag(progress, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(progress, LV_OBJ_FLAG_SCROLL_CHAIN);
    lv_obj_set_style_pad_ver(progress, 6, LV_PART_MAIN);
    lv_obj_set_style_bg_color(progress, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_bg_color(progress, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    temperature = lv_arc_create(page);
    lv_obj_set_pos(temperature, 290, 86);
    lv_obj_set_size(temperature, 110, 110);
    lv_arc_set_range(temperature, 0, 100);
    lv_arc_set_value(temperature, 72);
    lv_obj_set_style_arc_width(temperature, 6, LV_PART_MAIN);
    lv_obj_set_style_arc_width(temperature, 6, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(temperature, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_arc_color(temperature, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    lv_obj_remove_style(temperature, NULL, LV_PART_KNOB);
    {
        lv_obj_t *temperature_label = lv_label_create(temperature);
        lv_label_set_text(temperature_label, "72");
        lv_obj_center(temperature_label);
    }
    lv_obj_t *panel__visual = lv_obj_create(page);
    lv_obj_set_pos(panel__visual, 16, 210);
    lv_obj_set_size(panel__visual, 448, 94);
    lv_obj_remove_flag(panel__visual, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(panel__visual, LV_SCROLLBAR_MODE_OFF);
    panel = lv_obj_create(page);
    lv_obj_remove_style_all(panel);
    lv_obj_set_pos(panel, 16, 210);
    lv_obj_set_size(panel, 448, 94);
    lv_obj_set_style_pad_all(panel, 0, LV_PART_MAIN);
    lv_obj_remove_flag(panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(panel, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(panel__visual, &ui_style_0, LV_PART_MAIN);
    hint = lv_label_create(panel);
    lv_obj_set_pos(hint, 12, 10);
    lv_obj_set_size(hint, 120, 22);
    lv_label_set_text(hint, "\xE5\xAE\xB9\xE5\x99\xA8\xE5\xAD\x90\xE6\x8E\xA7\xE4\xBB\xB6");
    panel_btn = lv_button_create(panel);
    lv_obj_set_pos(panel_btn, 12, 42);
    lv_obj_set_size(panel_btn, 88, 36);
    {
        lv_obj_t *panel_btn_label = lv_label_create(panel_btn);
        lv_label_set_text(panel_btn_label, "\xE5\xAD\x90\xE6\x8C\x89\xE9\x92\xAE");
        lv_obj_center(panel_btn_label);
    }
    panel_led = lv_led_create(panel);
    lv_obj_set_pos(panel_led, 116, 50);
    lv_obj_set_size(panel_led, 22, 22);
    panel_spin = lv_spinner_create(panel);
    lv_obj_set_pos(panel_spin, 154, 40);
    lv_obj_set_size(panel_spin, 36, 36);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->next = next;
    if (view) view->save = save;
    if (view) view->enable = enable;
    if (view) view->accept = accept;
    if (view) view->volume = volume;
    if (view) view->progress = progress;
    if (view) view->temperature = temperature;
    if (view) view->panel = panel;
    if (view) view->hint = hint;
    if (view) view->panel_btn = panel_btn;
    if (view) view->panel_led = panel_led;
    if (view) view->panel_spin = panel_spin;
    }
    return page;
}

lv_obj_t *page_basic_create(lv_obj_t *parent, ui_router_t *router) {
    return page_basic_create_view(parent, router, NULL);
}

void page_basic_apply_text(page_basic_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_basic_apply_value(page_basic_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;
    (void)value;
}

void page_basic_register_group(page_basic_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->enable) lv_group_add_obj(group, view->enable);
    if (view->accept) lv_group_add_obj(group, view->accept);
    if (view->next) lv_group_add_obj(group, view->next);
    if (view->save) lv_group_add_obj(group, view->save);
    if (view->volume) lv_group_add_obj(group, view->volume);
    if (view->panel_btn) lv_group_add_obj(group, view->panel_btn);
}
