#pragma once
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#include "lvgl.h"

UI_EXPORT lv_obj_t *comp_meter_create(lv_obj_t *parent, int w, int h);
