#include "page_settings.h"

#include "ui_router.h"



static void back_button_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
        ui_router_back(router);
    }
}

static void page_settings_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

lv_obj_t *page_settings_create(lv_obj_t *parent, ui_router_t *router) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_t *settings_title = NULL;
    lv_obj_t *back_button = NULL;
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    settings_title = lv_label_create(page);
    lv_obj_set_pos(settings_title, 16, 16);
    lv_obj_set_size(settings_title, 200, 28);
    lv_label_set_text(settings_title, "Settings");
    back_button = lv_button_create(page);
    lv_obj_set_pos(back_button, 16, 60);
    lv_obj_set_size(back_button, 120, 36);
    lv_obj_add_event_cb(back_button, back_button_event_cb, LV_EVENT_CLICKED, router);
/* --- GUI GENERATED CODE END --- */
    return page;
}
