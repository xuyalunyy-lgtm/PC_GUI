#pragma once
#include "lvgl.h"
#if LVGL_VERSION_MAJOR != 9
#error "UI targets LVGL 9.5.0; incompatible SDK major version"
#endif
#if !LV_USE_BAR
#error "UI requires LV_USE_BAR=1 in lv_conf.h"
#endif
#if !LV_USE_BUTTON
#error "UI requires LV_USE_BUTTON=1 in lv_conf.h"
#endif
#if !LV_USE_DROPDOWN
#error "UI requires LV_USE_DROPDOWN=1 in lv_conf.h"
#endif
#if !LV_USE_LABEL
#error "UI requires LV_USE_LABEL=1 in lv_conf.h"
#endif
#if !LV_USE_SLIDER
#error "UI requires LV_USE_SLIDER=1 in lv_conf.h"
#endif

