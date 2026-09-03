#pragma once
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"

UI_EXPORT lv_obj_t *comp_meter_create(lv_obj_t *parent, int w, int h);
typedef struct comp_meter_props_t {
    uint8_t _unused;
} comp_meter_props_t;
UI_EXPORT lv_obj_t *comp_meter_create_with_props(lv_obj_t *parent, int w, int h, const comp_meter_props_t *props);
