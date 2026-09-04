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

typedef struct page_extra_view_t {
    lv_obj_t *root;
    lv_obj_t *title;
    lv_obj_t *back;
    lv_obj_t *hero;
    lv_obj_t *hero_caption;
    lv_obj_t *box;
    lv_obj_t *box_title;
    lv_obj_t *box_slider;
    lv_obj_t *box_btn;
    lv_obj_t *box_check;
    lv_obj_t *card;
    lv_obj_t *inner;
    lv_obj_t *inner_arc;
    lv_obj_t *inner_bar;
    lv_obj_t *inner_drop;
    lv_obj_t *anim;
    lv_obj_t *anim_caption;
} page_extra_view_t;

UI_EXPORT lv_obj_t *page_extra_create(lv_obj_t *parent, ui_router_t *router);
UI_EXPORT lv_obj_t *page_extra_create_view(lv_obj_t *parent, ui_router_t *router, page_extra_view_t *view);
UI_EXPORT void page_extra_apply_text(page_extra_view_t *view, const char *key, const char *value);
UI_EXPORT void page_extra_apply_value(page_extra_view_t *view, const char *key, int32_t value);
UI_EXPORT void page_extra_register_group(page_extra_view_t *view, lv_group_t *group);
UI_EXPORT void page_extra_user_event(const char *widget_id, const char *event_name, lv_event_t *event);
UI_EXPORT void page_extra_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase);

