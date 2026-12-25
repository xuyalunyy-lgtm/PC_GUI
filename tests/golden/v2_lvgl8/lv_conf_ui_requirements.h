#pragma once
#include "lvgl.h"
#if LVGL_VERSION_MAJOR != 8
#error "UI targets LVGL 8.4.0; incompatible SDK major version"
#endif
#if !LV_USE_BAR
#error "UI requires LV_USE_BAR=1 in lv_conf.h"
#endif
#if !LV_USE_BTN
#error "UI requires LV_USE_BTN=1 in lv_conf.h"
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

/*
 * Optional flash savings (suggestions only, nothing here is checked)
 * The generated UI does not use the LVGL features below.  Switching them off
 * in lv_conf.h saves flash (about 10 KB for the bundled control gallery on
 * LVGL 9.5), unless other firmware code (your own screens, drivers, libraries)
 * uses them.  Keep a theme if the display uses it instead of the default one.
 *
 *     #define LV_USE_ANIMIMG 0
 *     #define LV_USE_ARC 0
 *     #define LV_USE_CALENDAR 0
 *     #define LV_USE_CHART 0
 *     #define LV_USE_CHECKBOX 0
 *     #define LV_USE_COLORWHEEL 0
 *     #define LV_USE_IMGBTN 0
 *     #define LV_USE_KEYBOARD 0
 *     #define LV_USE_LED 0
 *     #define LV_USE_LINE 0
 *     #define LV_USE_LIST 0
 *     #define LV_USE_MENU 0
 *     #define LV_USE_METER 0
 *     #define LV_USE_MSGBOX 0
 *     #define LV_USE_ROLLER 0
 *     #define LV_USE_SPAN 0
 *     #define LV_USE_SPINBOX 0
 *     #define LV_USE_SPINNER 0
 *     #define LV_USE_SWITCH 0
 *     #define LV_USE_TABLE 0
 *     #define LV_USE_TABVIEW 0
 *     #define LV_USE_TEXTAREA 0
 *     #define LV_USE_TILEVIEW 0
 *     #define LV_USE_WIN 0
 *     #define LV_USE_THEME_BASIC 0
 *     #define LV_USE_THEME_MONO 0
 *     #define LV_USE_GRID 0
 *     #define LV_USE_SNAPSHOT 0
 *
 * The UI does not use these either, but other LVGL modules build on them:
 * LV_USE_GIF on the image widget, LV_USE_QRCODE on the canvas, and
 * LV_USE_PERF_MONITOR and LV_USE_MEM_MONITOR on the label.  Switch them off
 * only if lv_conf.h enables nothing that needs them:
 *
 *     #define LV_USE_BTNMATRIX 0
 *     #define LV_USE_CANVAS 0
 *     #define LV_USE_IMG 0
 *     #define LV_USE_FLEX 0
 *
 * LV_FONT_MONTSERRAT_* sizes not required above can go too, except the one
 * LV_FONT_DEFAULT names.  An export with project fonts explains in
 * dependencies/fonts/ui_project_font.h how a project font can replace it.
 */

