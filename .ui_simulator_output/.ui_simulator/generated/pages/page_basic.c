#include "page_basic.h"
 #include <string.h>
#include "../dependencies/fonts/ui_project_font.h"


#include "ui_router.h"

void ui_live_register(const char *id, lv_obj_t *obj);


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
    lv_obj_t *title = NULL;
    lv_obj_t *next = NULL;
    lv_obj_t *save = NULL;
    lv_obj_t *enable = NULL;
    lv_obj_t *accept = NULL;
    lv_obj_t *volume = NULL;
    lv_obj_t *progress = NULL;
    lv_obj_t *temperature = NULL;
    lv_obj_t *panel = NULL;
    lv_obj_t *hint = NULL;
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    ui_init_shared_styles();
    lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(page, LV_OPA_COVER, LV_PART_MAIN);
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 220, 28);
    lv_label_set_text(title, "\xE5\x9F\xBA\xE7\xA1\x80\xE4\xBA\xA4\xE4\xBA\x92\xE6\x8E\xA7\xE4\xBB\xB6");
    ui_live_register("title", title);
    next = lv_button_create(page);
    lv_obj_set_pos(next, 330, 10);
    lv_obj_set_size(next, 130, 34);
    {
        lv_obj_t *next_label = lv_label_create(next);
        lv_label_set_text(next_label, "\xE8\xBE\x93\xE5\x85\xA5\xE4\xB8\x8E\xE9\x80\x89\xE6\x8B\xA9 \xE2\x86\x92");
        lv_obj_center(next_label);
    }
    ui_live_register("next", next);
    lv_obj_add_event_cb(next, next_clicked_event_cb, LV_EVENT_CLICKED, router);
    save = lv_button_create(page);
    lv_obj_set_pos(save, 16, 58);
    lv_obj_set_size(save, 100, 36);
    {
        lv_obj_t *save_label = lv_label_create(save);
        lv_label_set_text(save_label, "\xE6\x8C\x89\xE9\x92\xAE");
        lv_obj_center(save_label);
    }
    ui_live_register("save", save);
    enable = lv_switch_create(page);
    lv_obj_set_pos(enable, 140, 60);
    lv_obj_set_size(enable, 58, 32);
    lv_obj_add_state(enable, LV_STATE_CHECKED);
    ui_live_register("enable", enable);
    accept = lv_checkbox_create(page);
    lv_obj_set_pos(accept, 230, 62);
    lv_obj_set_size(accept, 110, 30);
    lv_checkbox_set_text(accept, "\xE5\xA4\x8D\xE9\x80\x89\xE6\xA1\x86");
    lv_obj_add_state(accept, LV_STATE_CHECKED);
    ui_live_register("accept", accept);
    volume = lv_slider_create(page);
    lv_obj_set_pos(volume, 16, 116);
    lv_obj_set_size(volume, 230, 24);
    lv_slider_set_range(volume, 0, 100);
    lv_slider_set_value(volume, 65, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(volume, lv_color_hex(0x3478C9), LV_PART_INDICATOR | LV_STATE_DEFAULT);
    ui_live_register("volume", volume);
    progress = lv_bar_create(page);
    lv_obj_set_pos(progress, 16, 158);
    lv_obj_set_size(progress, 230, 18);
    lv_bar_set_range(progress, 0, 100);
    lv_bar_set_value(progress, 60, LV_ANIM_OFF);
    ui_live_register("progress", progress);
    temperature = lv_arc_create(page);
    lv_obj_set_pos(temperature, 290, 86);
    lv_obj_set_size(temperature, 110, 110);
    lv_arc_set_range(temperature, 0, 100);
    lv_arc_set_value(temperature, 72);
    ui_live_register("temperature", temperature);
    lv_obj_t *panel__visual = lv_obj_create(page);
    lv_obj_set_pos(panel__visual, 16, 210);
    lv_obj_set_size(panel__visual, 430, 84);
    lv_obj_remove_flag(panel__visual, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(panel__visual, LV_SCROLLBAR_MODE_OFF);
    panel = lv_obj_create(page);
    lv_obj_remove_style_all(panel);
    lv_obj_set_pos(panel, 16, 210);
    lv_obj_set_size(panel, 430, 84);
    lv_obj_set_style_pad_all(panel, 0, LV_PART_MAIN);
    lv_obj_remove_flag(panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(panel, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(panel__visual, &ui_style_0, LV_PART_MAIN);
    lv_obj_set_layout(panel, LV_LAYOUT_FLEX);
    lv_obj_set_flex_flow(panel, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(panel, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);
    lv_obj_set_style_pad_row(panel, 8, LV_PART_MAIN);
    lv_obj_set_style_pad_column(panel, 10, LV_PART_MAIN);
    ui_live_register("panel", panel);
    ui_live_register("panel__visual", panel__visual);
    hint = lv_label_create(panel);
    lv_obj_set_pos(hint, 12, 12);
    lv_obj_set_size(hint, LV_SIZE_CONTENT, 24);
    lv_label_set_text(hint, "\xE5\xAE\xB9\xE5\x99\xA8\xE5\x8F\xAF\xE6\x89\xBF\xE8\xBD\xBD\xE5\xAD\x90\xE6\x8E\xA7\xE4\xBB\xB6\xEF\xBC\x8C\xE5\xB9\xB6\xE6\x94\xAF\xE6\x8C\x81 Flex / Grid \xE5\xB8\x83\xE5\xB1\x80");
    ui_live_register("hint", hint);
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

}

void page_basic_register_group(page_basic_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->enable) lv_group_add_obj(group, view->enable);
    if (view->accept) lv_group_add_obj(group, view->accept);
    if (view->next) lv_group_add_obj(group, view->next);
    if (view->save) lv_group_add_obj(group, view->save);
    if (view->volume) lv_group_add_obj(group, view->volume);
}
