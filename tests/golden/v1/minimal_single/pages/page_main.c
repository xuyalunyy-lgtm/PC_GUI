#include "page_main.h"
 #include <string.h>


#include "ui_router.h"



static lv_obj_t *title;
static lv_obj_t *go;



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
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    title = lv_label_create(page);
    lv_obj_set_pos(title, 8, 8);
    lv_obj_set_size(title, 120, 24);
    lv_label_set_text(title, "Hello");
    go = lv_button_create(page);
    lv_obj_set_pos(go, 8, 40);
    lv_obj_set_size(go, 64, 28);
    {
        lv_obj_t *go_label = lv_label_create(go);
        lv_label_set_text(go_label, "OK");
        lv_obj_center(go_label);
    }
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->go = go;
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
    (void)value;
}

void page_main_register_group(page_main_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->go) lv_group_add_obj(group, view->go);
}
