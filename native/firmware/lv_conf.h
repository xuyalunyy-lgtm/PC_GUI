#ifndef LV_CONF_H
#define LV_CONF_H

/* RGB565 before any board-specific byte swap. The owner advances time explicitly. */
#define LV_COLOR_DEPTH 16
#define LV_DPI_DEF 130
#define LV_USE_LOG 0
#define LV_USE_THEME_DEFAULT 0
#define LV_USE_THEME_SIMPLE 0
#define LV_USE_THEME_MONO 0
#define LV_USE_ASSERT_NULL 1
#define LV_USE_ASSERT_MALLOC 1
#define LV_ASSERT_HANDLER_INCLUDE <stdlib.h>
#define LV_ASSERT_HANDLER abort();
#define LV_BUILD_EXAMPLES 0
#define LV_BUILD_DEMOS 0

#ifdef PREVIEW_LVGL8
#define LV_COLOR_16_SWAP 0
#define LV_MEM_CUSTOM 1
#define LV_USE_LARGE_COORD 1
#define LV_DISP_DEF_REFR_PERIOD 16
#define LV_INDEV_DEF_READ_PERIOD 16
#define LV_FONT_SIMSUN_16_CJK 1
#else
#define LV_USE_STDLIB_MALLOC LV_STDLIB_CLIB
#define LV_USE_OS LV_OS_NONE
#define LV_DEF_REFR_PERIOD 16
#define LV_FONT_SOURCE_HAN_SANS_SC_16_CJK 1
#endif

/* A board adds this line without the condition. The editor and its tests keep
   the whole library, and build the trimmed one only to check the generated file. */
#ifdef STUDIO_LV_CONF_TRIM
#include "core/studio_lv_conf.h"
#endif

#endif
