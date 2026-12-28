#include "page_main.h"
 #include <string.h>


#include "ui_router.h"



static lv_obj_t *title;
static lv_obj_t *body;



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
    lv_obj_set_size(title, 200, 28);
    lv_label_set_text(title, "\xE4\xB8\xAD\xE6\x96\x87\xE6\xA0\x87\xE9\xA2\x98");
    lv_obj_set_style_text_font(title, &ui_project_font_18, LV_PART_MAIN);
    body = lv_label_create(page);
    lv_obj_set_pos(body, 8, 48);
    lv_obj_set_size(body, 200, 24);
    lv_label_set_text(body, "\xE6\xA0\x87\xE7\xAD\xBE\xE9\xA1\xB5\xE5\xAD\x90\xE6\x8E\xA7\xE4\xBB\xB6");
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->body = body;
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

}
