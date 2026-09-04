#include "page_main.h"
 #include <string.h>

#include "comp_status_card.h"
#include "ui_router.h"



static lv_obj_t *root_widget;
static lv_obj_t *title;
static lv_obj_t *enabled;
static lv_obj_t *progress;
static lv_obj_t *choice;
static lv_obj_t *card;

static void enabled_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    lv_bar_set_value(progress, 75, LV_ANIM_OFF);
}

UI_EXPORT void page_main_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_main_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_main_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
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
    lv_style_set_pad_all(&ui_style_0, 12);
    ui_styles_ready = 1;
}


lv_obj_t *page_main_create_view(lv_obj_t *parent, ui_router_t *router, page_main_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_main_event_cb, LV_EVENT_CLICKED, NULL);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    ui_init_shared_styles();
    lv_obj_t *root_widget__visual = lv_obj_create(page);
    lv_obj_set_pos(root_widget__visual, 0, 0);
    lv_obj_set_size(root_widget__visual, LV_PCT(100), LV_PCT(100));
    lv_obj_remove_flag(root_widget__visual, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(root_widget__visual, LV_SCROLLBAR_MODE_OFF);
    root_widget = lv_obj_create(page);
    lv_obj_remove_style_all(root_widget);
    lv_obj_set_pos(root_widget, 0, 0);
    lv_obj_set_size(root_widget, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_pad_all(root_widget, 0, LV_PART_MAIN);
    lv_obj_remove_flag(root_widget, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(root_widget, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(root_widget__visual, &ui_style_0, LV_PART_MAIN);
    lv_obj_set_layout(root_widget, LV_LAYOUT_FLEX);
    lv_obj_set_flex_flow(root_widget, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(root_widget, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);
    lv_obj_set_style_pad_row(root_widget, 8, LV_PART_MAIN);
    title = lv_label_create(root_widget);
    lv_obj_set_pos(title, 0, 0);
    lv_obj_set_size(title, LV_SIZE_CONTENT, 24);
    lv_label_set_text(title, "Extended LVGL");
    lv_obj_set_style_text_align(title, LV_TEXT_ALIGN_CENTER, LV_PART_MAIN | LV_STATE_DEFAULT);
    lv_obj_set_style_text_letter_space(title, 1, LV_PART_MAIN | LV_STATE_DEFAULT);
    enabled = lv_switch_create(root_widget);
    lv_obj_set_pos(enabled, 0, 0);
    lv_obj_set_size(enabled, 56, 32);
    lv_obj_add_state(enabled, LV_STATE_CHECKED);
    lv_obj_add_event_cb(enabled, enabled_clicked_event_cb, LV_EVENT_CLICKED, router);
    progress = lv_bar_create(root_widget);
    lv_obj_set_pos(progress, 0, 0);
    lv_obj_set_size(progress, LV_PCT(80), 18);
    lv_bar_set_range(progress, 0, 100);
    lv_bar_set_value(progress, 60, LV_ANIM_OFF);
    lv_obj_remove_flag(progress, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(progress, LV_OBJ_FLAG_SCROLL_CHAIN);
    lv_obj_set_style_pad_ver(progress, 6, LV_PART_MAIN);
    lv_obj_set_style_bg_color(progress, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_bg_color(progress, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(progress, lv_color_hex(0x3478C9), LV_PART_INDICATOR | LV_STATE_DEFAULT);
    choice = lv_dropdown_create(root_widget);
    lv_obj_set_pos(choice, 0, 0);
    lv_obj_set_size(choice, 150, 36);
    lv_dropdown_set_options(choice, "Normal\nEco\nBoost");
    comp_status_card_props_t card_props = { .title = "Runtime ready" };
    card = comp_status_card_create_with_props(root_widget, 130, 42, &card_props);
    lv_obj_set_pos(card, 0, 0);
    lv_obj_set_size(card, 130, 42);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->root_widget = root_widget;
    if (view) view->title = title;
    if (view) view->enabled = enabled;
    if (view) view->progress = progress;
    if (view) view->choice = choice;
    if (view) view->card = card;
    }
    return page;
}

lv_obj_t *page_main_create(lv_obj_t *parent, ui_router_t *router) {
    return page_main_create_view(parent, router, NULL);
}

void page_main_apply_text(page_main_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_main_apply_value(page_main_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;
    if (strcmp(key, "feature_enabled") == 0 && view->enabled) { if (value) lv_obj_add_state(view->enabled, LV_STATE_CHECKED); else lv_obj_remove_state(view->enabled, LV_STATE_CHECKED); return; }
    if (strcmp(key, "progress") == 0 && view->progress) { lv_bar_set_value(view->progress, value, LV_ANIM_OFF); return; }
}

void page_main_register_group(page_main_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->enabled) lv_group_add_obj(group, view->enabled);
    if (view->choice) lv_group_add_obj(group, view->choice);
}
