#pragma once
#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

extern const lv_font_t ui_project_font_14;

#ifdef __cplusplus
}
#endif

#define ui_project_font ui_project_font_14

/*
 * Fallback font
 * The project fonts hold only the characters this UI shows.  Other characters,
 * such as LV_SYMBOL_* icons (never put in the project fonts) or text set at run
 * time, are looked up in LV_FONT_DEFAULT, or in UI_PROJECT_FONT_FALLBACK when
 * lv_conf.h or the build defines it (NULL: no fallback).  LVGL's default
 * LV_FONT_DEFAULT, Montserrat 14, holds the LV_SYMBOL_* icons.
 *
 * To leave Montserrat out of the firmware, make a project font the default
 * font in lv_conf.h:
 *     #define LV_FONT_MONTSERRAT_14 0
 *     #define LV_FONT_CUSTOM_DECLARE LV_FONT_DECLARE(ui_project_font_14)
 *     #define LV_FONT_DEFAULT &ui_project_font_14
 * The other project fonts then fall back to ui_project_font_14, which has no
 * fallback: a font falling back to itself would make LVGL loop forever on a
 * missing glyph.  That check needs GCC or Clang; with another compiler also
 * define UI_PROJECT_FONT_FALLBACK as NULL.  LV_SYMBOL_* icons then need a font
 * of your own, named as UI_PROJECT_FONT_FALLBACK.
 */
