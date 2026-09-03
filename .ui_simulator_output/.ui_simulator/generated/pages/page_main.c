#include "page_main.h"
 #include <string.h>
#include "../dependencies/fonts/ui_project_font.h"


#include "ui_router.h"

void ui_live_register(const char *id, lv_obj_t *obj);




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




lv_obj_t *page_main_create_view(lv_obj_t *parent, ui_router_t *router, page_main_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_main_event_cb, LV_EVENT_CLICKED, NULL);
    lv_obj_t *enabled = NULL;
    lv_obj_t *progress = NULL;
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(page, LV_OPA_COVER, LV_PART_MAIN);
    enabled = lv_switch_create(page);
    lv_obj_set_pos(enabled, 0, 0);
    lv_obj_set_size(enabled, 0, 0);
    lv_obj_add_state(enabled, LV_STATE_CHECKED);
    lv_obj_set_style_bg_color(enabled, lv_color_hex(0x101820), LV_PART_MAIN | LV_STATE_PRESSED);
    ui_live_register("enabled", enabled);
    progress = lv_bar_create(page);
    lv_obj_set_pos(progress, 0, 0);
    lv_obj_set_size(progress, 0, 0);
    lv_bar_set_range(progress, 0, 100);
    lv_bar_set_value(progress, 20, LV_ANIM_OFF);
    ui_live_register("progress", progress);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->enabled = enabled;
    if (view) view->progress = progress;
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
    if (strcmp(key, "enabled") == 0 && view->enabled) { if (value) lv_obj_add_state(view->enabled, LV_STATE_CHECKED); else lv_obj_remove_state(view->enabled, LV_STATE_CHECKED); return; }
}

void page_main_register_group(page_main_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->enabled) lv_group_add_obj(group, view->enabled);
}
