#pragma once
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"

UI_EXPORT lv_obj_t *comp_status_card_create(lv_obj_t *parent, int w, int h);
typedef struct comp_status_card_props_t {
    const char *title;
} comp_status_card_props_t;
UI_EXPORT lv_obj_t *comp_status_card_create_with_props(lv_obj_t *parent, int w, int h, const comp_status_card_props_t *props);
