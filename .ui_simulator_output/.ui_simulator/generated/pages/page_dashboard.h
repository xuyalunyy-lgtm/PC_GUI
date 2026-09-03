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

typedef struct page_dashboard_view_t {
    lv_obj_t *root;
    lv_obj_t *title;
    lv_obj_t *save_button;
    lv_obj_t *volume;
    lv_obj_t *hero_image;
    lv_obj_t *content_panel;
    lv_obj_t *custom_zone;
    lv_obj_t *meter_view;
} page_dashboard_view_t;

UI_EXPORT lv_obj_t *page_dashboard_create(lv_obj_t *parent, ui_router_t *router);
UI_EXPORT lv_obj_t *page_dashboard_create_view(lv_obj_t *parent, ui_router_t *router, page_dashboard_view_t *view);
UI_EXPORT void page_dashboard_apply_text(page_dashboard_view_t *view, const char *key, const char *value);
UI_EXPORT void page_dashboard_apply_value(page_dashboard_view_t *view, const char *key, int32_t value);
UI_EXPORT void page_dashboard_register_group(page_dashboard_view_t *view, lv_group_t *group);
UI_EXPORT void page_dashboard_user_event(const char *widget_id, const char *event_name, lv_event_t *event);
UI_EXPORT void page_dashboard_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase);

