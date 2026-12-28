#include "page_data.h"
 #include <string.h>


#include "ui_router.h"



static lv_obj_t *title;
static lv_obj_t *back;
static lv_obj_t *next;
static lv_obj_t *list;
static lv_obj_t *list_item;
static lv_obj_t *list_item_2;
static lv_obj_t *table;
static lv_obj_t *table_cell;
static lv_obj_t *chart;
static lv_obj_t *tabs;
static lv_obj_t *tab_body;
static lv_obj_t *tiles;
static lv_obj_t *tile_body;
static lv_obj_t *scale;
static lv_obj_t *meter;

static void back_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_back(router);
}
static void next_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_navigate(router, "extra");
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

static lv_style_t ui_style_0;

static uint8_t ui_styles_ready = 0;
static void ui_init_shared_styles(void) {
    if (ui_styles_ready) return;
    lv_style_init(&ui_style_0);
    lv_style_set_bg_color(&ui_style_0, lv_color_hex(0xFFFFFF));
    lv_style_set_border_color(&ui_style_0, lv_color_hex(0xD7DEE9));
    lv_style_set_border_width(&ui_style_0, 1);
    ui_styles_ready = 1;
}


lv_obj_t *page_data_create_view(lv_obj_t *parent, ui_router_t *router, page_data_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_data_event_cb, LV_EVENT_CLICKED, NULL);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    ui_init_shared_styles();
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 250, 28);
    lv_label_set_text(title, "\xE6\x95\xB0\xE6\x8D\xAE\xE3\x80\x81\xE9\xA1\xB5\xE9\x9D\xA2\xE4\xB8\x8E\xE5\xB8\x83\xE5\xB1\x80\xE6\x8E\xA7\xE4\xBB\xB6");
    lv_obj_set_style_text_font(title, &ui_project_font_16, LV_PART_MAIN);
    back = lv_button_create(page);
    lv_obj_set_pos(back, 286, 10);
    lv_obj_set_size(back, 84, 34);
    {
        lv_obj_t *back_label = lv_label_create(back);
        lv_label_set_text(back_label, "\xE2\x86\x90 \xE8\xBF\x94\xE5\x9B\x9E");
        lv_obj_center(back_label);
    }
    lv_obj_add_event_cb(back, back_clicked_event_cb, LV_EVENT_CLICKED, router);
    next = lv_button_create(page);
    lv_obj_set_pos(next, 376, 10);
    lv_obj_set_size(next, 88, 34);
    {
        lv_obj_t *next_label = lv_label_create(next);
        lv_label_set_text(next_label, "\xE5\x9B\xBE\xE7\x89\x87\xE7\xBB\x84\xE4\xBB\xB6 \xE2\x86\x92");
        lv_obj_center(next_label);
    }
    lv_obj_add_event_cb(next, next_clicked_event_cb, LV_EVENT_CLICKED, router);
    list = lv_list_create(page);
    lv_obj_set_pos(list, 16, 58);
    lv_obj_set_size(list, 120, 100);
    lv_obj_set_style_pad_all(list, 0, LV_PART_MAIN);
    lv_obj_remove_flag(list, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(list, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(list, &ui_style_0, LV_PART_MAIN);
    list_item = lv_label_create(list);
    lv_obj_set_pos(list_item, 8, 8);
    lv_obj_set_size(list_item, 100, 20);
    lv_label_set_text(list_item, "\xE5\x88\x97\xE8\xA1\xA8\xE5\xAD\x90\xE9\xA1\xB9");
    list_item_2 = lv_button_create(list);
    lv_obj_set_pos(list_item_2, 8, 36);
    lv_obj_set_size(list_item_2, 100, 28);
    {
        lv_obj_t *list_item_2_label = lv_label_create(list_item_2);
        lv_label_set_text(list_item_2_label, "\xE5\x88\x97\xE8\xA1\xA8\xE6\x8C\x89\xE9\x92\xAE");
        lv_obj_center(list_item_2_label);
    }
    table = lv_table_create(page);
    lv_obj_set_pos(table, 152, 58);
    lv_obj_set_size(table, 150, 100);
    lv_obj_set_style_pad_all(table, 0, LV_PART_MAIN);
    lv_obj_remove_flag(table, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(table, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(table, &ui_style_0, LV_PART_MAIN);
    table_cell = lv_label_create(table);
    lv_obj_set_pos(table_cell, 8, 8);
    lv_obj_set_size(table_cell, 120, 20);
    lv_label_set_text(table_cell, "\xE8\xA1\xA8\xE6\xA0\xBC\xE5\xAD\x90\xE9\xA1\xB9");
    chart = lv_chart_create(page);
    lv_obj_set_pos(chart, 318, 58);
    lv_obj_set_size(chart, 146, 100);
    tabs = lv_tabview_create(page);
    lv_obj_set_pos(tabs, 16, 176);
    lv_obj_set_size(tabs, 160, 120);
    lv_obj_set_style_pad_all(tabs, 0, LV_PART_MAIN);
    lv_obj_remove_flag(tabs, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(tabs, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(tabs, &ui_style_0, LV_PART_MAIN);
    tab_body = lv_label_create(tabs);
    lv_obj_set_pos(tab_body, 10, 36);
    lv_obj_set_size(tab_body, 140, 22);
    lv_label_set_text(tab_body, "\xE6\xA0\x87\xE7\xAD\xBE\xE9\xA1\xB5\xE5\xAD\x90\xE6\x8E\xA7\xE4\xBB\xB6");
    tiles = lv_tileview_create(page);
    lv_obj_set_pos(tiles, 192, 176);
    lv_obj_set_size(tiles, 130, 120);
    lv_obj_set_style_pad_all(tiles, 0, LV_PART_MAIN);
    lv_obj_remove_flag(tiles, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(tiles, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(tiles, &ui_style_0, LV_PART_MAIN);
    tile_body = lv_label_create(tiles);
    lv_obj_set_pos(tile_body, 10, 12);
    lv_obj_set_size(tile_body, 108, 22);
    lv_label_set_text(tile_body, "\xE5\xB9\xB3\xE9\x93\xBA\xE5\xAD\x90\xE9\xA1\xB9");
    scale = lv_scale_create(page);
    lv_obj_set_pos(scale, 338, 184);
    lv_obj_set_size(scale, 120, 36);
    meter = lv_scale_create(page);
    lv_obj_set_pos(meter, 360, 230);
    lv_obj_set_size(meter, 80, 64);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->back = back;
    if (view) view->next = next;
    if (view) view->list = list;
    if (view) view->list_item = list_item;
    if (view) view->list_item_2 = list_item_2;
    if (view) view->table = table;
    if (view) view->table_cell = table_cell;
    if (view) view->chart = chart;
    if (view) view->tabs = tabs;
    if (view) view->tab_body = tab_body;
    if (view) view->tiles = tiles;
    if (view) view->tile_body = tile_body;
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
    (void)value;
}

void page_data_register_group(page_data_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->back) lv_group_add_obj(group, view->back);
    if (view->next) lv_group_add_obj(group, view->next);
    if (view->list) lv_group_add_obj(group, view->list);
    if (view->list_item_2) lv_group_add_obj(group, view->list_item_2);
    if (view->table) lv_group_add_obj(group, view->table);
    if (view->tabs) lv_group_add_obj(group, view->tabs);
    if (view->tiles) lv_group_add_obj(group, view->tiles);
}
