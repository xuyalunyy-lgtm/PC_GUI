#include "page_home.h"
 #include <string.h>


#include "ui_router.h"



static lv_obj_t *title;
static lv_obj_t *settings_button;

static void settings_button_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_navigate(router, "settings");
}

UI_EXPORT void page_home_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_home_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_home_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    /* === USER PAGE LIFECYCLE BEGIN === */
    /* === USER PAGE LIFECYCLE END === */
}




lv_obj_t *page_home_create_view(lv_obj_t *parent, ui_router_t *router, page_home_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_home_event_cb, LV_EVENT_CLICKED, NULL);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 16);
    lv_obj_set_size(title, 200, 28);
    lv_label_set_text(title, "Home");
    settings_button = lv_button_create(page);
    lv_obj_set_pos(settings_button, 16, 60);
    lv_obj_set_size(settings_button, 120, 36);
    {
        lv_obj_t *settings_button_label = lv_label_create(settings_button);
        lv_label_set_text(settings_button_label, "Settings");
        lv_obj_center(settings_button_label);
    }
    lv_obj_add_event_cb(settings_button, settings_button_clicked_event_cb, LV_EVENT_CLICKED, router);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->settings_button = settings_button;
    }
    return page;
}

lv_obj_t *page_home_create(lv_obj_t *parent, ui_router_t *router) {
    return page_home_create_view(parent, router, NULL);
}

void page_home_apply_text(page_home_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_home_apply_value(page_home_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;
    (void)value;
}

void page_home_register_group(page_home_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->settings_button) lv_group_add_obj(group, view->settings_button);
}
