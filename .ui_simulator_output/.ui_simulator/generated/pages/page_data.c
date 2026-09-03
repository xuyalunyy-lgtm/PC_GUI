#include "page_data.h"
 #include <string.h>
#include "../dependencies/fonts/ui_project_font.h"


#include "ui_router.h"

void ui_live_register(const char *id, lv_obj_t *obj);


static void back_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_back(router);
}

UI_EXPORT void page_data_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_data_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_data_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    /* === USER PAGE LIFECYCLE BEGIN === */
    /* === USER PAGE LIFECYCLE END === */
}




lv_obj_t *page_data_create_view(lv_obj_t *parent, ui_router_t *router, page_data_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_data_event_cb, LV_EVENT_CLICKED, NULL);
    lv_obj_t *title = NULL;
    lv_obj_t *back = NULL;
    lv_obj_t *list = NULL;
    lv_obj_t *table = NULL;
    lv_obj_t *chart = NULL;
    lv_obj_t *tabs = NULL;
    lv_obj_t *tiles = NULL;
    lv_obj_t *scale = NULL;
    lv_obj_t *meter = NULL;
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(page, LV_OPA_COVER, LV_PART_MAIN);
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 250, 28);
    lv_label_set_text(title, "\xE6\x95\xB0\xE6\x8D\xAE\xE3\x80\x81\xE9\xA1\xB5\xE9\x9D\xA2\xE4\xB8\x8E\xE5\xB8\x83\xE5\xB1\x80\xE6\x8E\xA7\xE4\xBB\xB6");
    ui_live_register("title", title);
    back = lv_button_create(page);
    lv_obj_set_pos(back, 380, 10);
    lv_obj_set_size(back, 84, 34);
    {
        lv_obj_t *back_label = lv_label_create(back);
        lv_label_set_text(back_label, "\xE2\x86\x90 \xE8\xBF\x94\xE5\x9B\x9E");
        lv_obj_center(back_label);
    }
    ui_live_register("back", back);
    lv_obj_add_event_cb(back, back_clicked_event_cb, LV_EVENT_CLICKED, router);
    list = lv_list_create(page);
    lv_obj_set_pos(list, 16, 58);
    lv_obj_set_size(list, 120, 100);
    lv_obj_set_style_pad_all(list, 0, LV_PART_MAIN);
    lv_obj_remove_flag(list, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(list, LV_SCROLLBAR_MODE_OFF);
    ui_live_register("list", list);
    table = lv_table_create(page);
    lv_obj_set_pos(table, 152, 58);
    lv_obj_set_size(table, 150, 100);
    lv_obj_set_style_pad_all(table, 0, LV_PART_MAIN);
    lv_obj_remove_flag(table, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(table, LV_SCROLLBAR_MODE_OFF);
    ui_live_register("table", table);
    chart = lv_chart_create(page);
    lv_obj_set_pos(chart, 318, 58);
    lv_obj_set_size(chart, 146, 100);
    ui_live_register("chart", chart);
    tabs = lv_tabview_create(page);
    lv_obj_set_pos(tabs, 16, 176);
    lv_obj_set_size(tabs, 160, 120);
    lv_obj_set_style_pad_all(tabs, 0, LV_PART_MAIN);
    lv_obj_remove_flag(tabs, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(tabs, LV_SCROLLBAR_MODE_OFF);
    ui_live_register("tabs", tabs);
    tiles = lv_tileview_create(page);
    lv_obj_set_pos(tiles, 192, 176);
    lv_obj_set_size(tiles, 130, 120);
    lv_obj_set_style_pad_all(tiles, 0, LV_PART_MAIN);
    lv_obj_remove_flag(tiles, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(tiles, LV_SCROLLBAR_MODE_OFF);
    ui_live_register("tiles", tiles);
    scale = lv_scale_create(page);
    lv_obj_set_pos(scale, 338, 184);
    lv_obj_set_size(scale, 120, 36);
    ui_live_register("scale", scale);
    meter = lv_scale_create(page);
    lv_obj_set_pos(meter, 360, 230);
    lv_obj_set_size(meter, 80, 64);
    ui_live_register("meter", meter);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->back = back;
    if (view) view->list = list;
    if (view) view->table = table;
    if (view) view->chart = chart;
    if (view) view->tabs = tabs;
    if (view) view->tiles = tiles;
    if (view) view->scale = scale;
    if (view) view->meter = meter;
    }
    return page;
}

lv_obj_t *page_data_create(lv_obj_t *parent, ui_router_t *router) {
    return page_data_create_view(parent, router, NULL);
}

void page_data_apply_text(page_data_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_data_apply_value(page_data_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;

}

void page_data_register_group(page_data_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->back) lv_group_add_obj(group, view->back);
    if (view->list) lv_group_add_obj(group, view->list);
    if (view->table) lv_group_add_obj(group, view->table);
    if (view->tabs) lv_group_add_obj(group, view->tabs);
    if (view->tiles) lv_group_add_obj(group, view->tiles);
}
