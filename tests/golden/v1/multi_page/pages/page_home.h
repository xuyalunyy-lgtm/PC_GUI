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

typedef struct page_home_view_t {
    lv_obj_t *root;
    lv_obj_t *title;
    lv_obj_t *settings_button;
} page_home_view_t;

UI_EXPORT lv_obj_t *page_home_create(lv_obj_t *parent, ui_router_t *router);
UI_EXPORT lv_obj_t *page_home_create_view(lv_obj_t *parent, ui_router_t *router, page_home_view_t *view);
UI_EXPORT void page_home_apply_text(page_home_view_t *view, const char *key, const char *value);
UI_EXPORT void page_home_apply_value(page_home_view_t *view, const char *key, int32_t value);
UI_EXPORT void page_home_register_group(page_home_view_t *view, lv_group_t *group);
UI_EXPORT void page_home_user_event(const char *widget_id, const char *event_name, lv_event_t *event);
UI_EXPORT void page_home_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase);

