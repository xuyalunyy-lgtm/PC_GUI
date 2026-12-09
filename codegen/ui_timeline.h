#pragma once
#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Register once per project, even when the source and receiver are in different
 * translation units. A router page isn't necessarily the display's screen. */
lv_event_code_t ui_timeline_data_event(void);
lv_event_code_t ui_timeline_enter_event(void);
#ifdef UI_TIMELINE_IMPLEMENTATION
lv_event_code_t ui_timeline_data_event(void)
{
    static uint32_t code;
    if (!code) code = lv_event_register_id();
    return (lv_event_code_t)code;
}
lv_event_code_t ui_timeline_enter_event(void)
{
    static uint32_t code;
    if (!code) code = lv_event_register_id();
    return (lv_event_code_t)code;
}
#endif

static inline void ui_track_x(void *obj, int32_t n) { lv_obj_set_x((lv_obj_t *)obj, n); }
static inline void ui_track_y(void *obj, int32_t n) { lv_obj_set_y((lv_obj_t *)obj, n); }
static inline void ui_track_width(void *obj, int32_t n) { lv_obj_set_width((lv_obj_t *)obj, n < 0 ? 0 : n); }
static inline void ui_track_height(void *obj, int32_t n) { lv_obj_set_height((lv_obj_t *)obj, n < 0 ? 0 : n); }
static inline void ui_track_opa(void *obj, int32_t n) { lv_obj_set_style_opa((lv_obj_t *)obj, n < 0 ? 0 : n > 255 ? 255 : n, 0); }
static inline void ui_track_scale(void *obj, int32_t n) {
#if LVGL_VERSION_MAJOR == 8
    lv_obj_set_style_transform_zoom((lv_obj_t *)obj, n > 0 ? n : 1, 0);
#else
    lv_obj_set_style_transform_scale((lv_obj_t *)obj, n > 0 ? n : 1, 0);
#endif
}
#if LV_USE_BAR
static inline void ui_track_bar(void *obj, int32_t n) { lv_bar_set_value((lv_obj_t *)obj, n, LV_ANIM_OFF); }
#endif
#if LV_USE_SLIDER
static inline void ui_track_slider(void *obj, int32_t n) { lv_slider_set_value((lv_obj_t *)obj, n, LV_ANIM_OFF); }
#endif
#if LV_USE_ARC
static inline void ui_track_arc(void *obj, int32_t n) { lv_arc_set_value((lv_obj_t *)obj, n); }
#endif
#if LV_USE_SPINBOX
static inline void ui_track_spinbox(void *obj, int32_t n) { lv_spinbox_set_value((lv_obj_t *)obj, n); }
#endif

static inline void ui_timeline_track(lv_anim_timeline_t *timeline, lv_obj_t *obj, lv_anim_exec_xcb_t exec,
                                     int32_t start, int32_t end, uint32_t delay, uint32_t duration,
                                     lv_anim_path_cb_t curve)
{
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, obj);
    lv_anim_set_exec_cb(&a, exec);
    lv_anim_set_values(&a, start, end);
#if LVGL_VERSION_MAJOR == 8
    lv_anim_set_time(&a, duration);
#else
    lv_anim_set_duration(&a, duration);
#endif
    lv_anim_set_path_cb(&a, curve);
    lv_anim_set_early_apply(&a, true);
    lv_anim_timeline_add(timeline, delay, &a);
}

static inline void ui_timeline_play(lv_event_t *e)
{
    lv_anim_timeline_t *timeline = (lv_anim_timeline_t *)lv_event_get_user_data(e);
    lv_anim_timeline_set_progress(timeline, 0);
    lv_anim_timeline_start(timeline);
}

static inline void ui_timeline_dispose(lv_event_t *e)
{
#if LVGL_VERSION_MAJOR == 8
    lv_anim_timeline_del((lv_anim_timeline_t *)lv_event_get_user_data(e));
#else
    lv_anim_timeline_delete((lv_anim_timeline_t *)lv_event_get_user_data(e));
#endif
}

static inline void ui_presentation_event(lv_obj_t *obj, lv_event_code_t code)
{
#if LVGL_VERSION_MAJOR == 8
    lv_event_send(obj, code, NULL);
#else
    lv_obj_send_event(obj, code, NULL);
#endif
}

#ifdef __cplusplus
}
#endif
