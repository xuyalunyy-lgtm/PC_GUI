#pragma once
// Target LVGL version: 9
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"
typedef struct ui_router_t ui_router_t;

typedef struct page_data_view_t {
    lv_obj_t *root;
    lv_obj_t *title;
    lv_obj_t *back;
    lv_obj_t *next;
    lv_obj_t *list;
    lv_obj_t *list_item;
    lv_obj_t *list_item_2;
    lv_obj_t *table;
    lv_obj_t *table_cell;
    lv_obj_t *chart;
    lv_obj_t *tabs;
    lv_obj_t *tab_body;
    lv_obj_t *tiles;
    lv_obj_t *tile_body;
    lv_obj_t *scale;
    lv_obj_t *meter;
} page_data_view_t;

UI_EXPORT lv_obj_t *page_data_create(lv_obj_t *parent, ui_router_t *router);
UI_EXPORT lv_obj_t *page_data_create_view(lv_obj_t *parent, ui_router_t *router, page_data_view_t *view);
UI_EXPORT void page_data_apply_text(page_data_view_t *view, const char *key, const char *value);
UI_EXPORT void page_data_apply_value(page_data_view_t *view, const char *key, int32_t value);
UI_EXPORT void page_data_register_group(page_data_view_t *view, lv_group_t *group);
UI_EXPORT void page_data_user_event(const char *widget_id, const char *event_name, lv_event_t *event);
UI_EXPORT void page_data_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase);

