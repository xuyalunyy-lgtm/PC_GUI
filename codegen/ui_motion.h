/* Shared by the device export and the preview kernel. */
#pragma once
#include "lvgl.h"
#if LVGL_VERSION_MAJOR >= 9 && LV_USE_SNAPSHOT
#include "src/misc/cache/instance/lv_image_cache.h"
#endif

#ifdef __cplusplus
extern "C" {
#endif

enum { UI_FADE = 1, UI_MOVE_LEFT, UI_MOVE_RIGHT, UI_OVER_LEFT, UI_OVER_RIGHT };

static inline void ui_motion_x(void *obj, int32_t value)
{
    lv_obj_set_style_translate_x((lv_obj_t *)obj, value, LV_PART_MAIN);
}

static inline void ui_motion_opacity(void *obj, int32_t value)
{
    lv_obj_set_style_opa((lv_obj_t *)obj, value, LV_PART_MAIN);
}

static inline void ui_motion_clear_opacity(lv_anim_t *a)
{
    lv_obj_remove_local_style_prop((lv_obj_t *)a->var, LV_STYLE_OPA, LV_PART_MAIN);
}

static inline void ui_object_enter_ex(lv_obj_t *obj, int kind, uint32_t ms, int distance, uint32_t delay_ms, lv_anim_path_cb_t path_cb)
{
    if (!obj || !ms) return;
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, obj);
    if (kind == UI_FADE) {
        lv_style_value_t local;
        bool has_local = lv_obj_get_local_style_prop(obj, LV_STYLE_OPA, &local, LV_PART_MAIN) == LV_STYLE_RES_FOUND;
        lv_anim_set_exec_cb(&a, ui_motion_opacity);
        lv_anim_set_values(&a, 0, has_local ? local.num : lv_obj_get_style_opa(obj, LV_PART_MAIN));
        if (!has_local) lv_anim_set_ready_cb(&a, ui_motion_clear_opacity);
    } else {
        lv_anim_set_exec_cb(&a, ui_motion_x);
        lv_anim_set_values(&a, kind == UI_MOVE_LEFT || kind == UI_OVER_LEFT ? distance : -distance, 0);
    }
    lv_anim_set_path_cb(&a, path_cb ? path_cb : lv_anim_path_ease_out);
    if (delay_ms) lv_anim_set_delay(&a, delay_ms);
    lv_anim_set_time(&a, ms);
    lv_anim_start(&a);
}

static inline void ui_object_enter(lv_obj_t *obj, int kind, uint32_t ms, int distance)
{
    ui_object_enter_ex(obj, kind, ms, distance, 0, lv_anim_path_ease_out);
}

#if LV_USE_SNAPSHOT
/* Only the outgoing *pixels* survive route teardown. No event user_data,
 * font, component context or caller-owned parent is retained by this layer. */
static inline void ui_motion_free_pixels(lv_event_t *e)
{
    void *pixels = lv_event_get_user_data(e);
#if LVGL_VERSION_MAJOR == 8
    lv_img_cache_invalidate_src(pixels);
    lv_snapshot_free((lv_img_dsc_t *)pixels);
#else
    lv_image_cache_drop(pixels);
    lv_draw_buf_destroy((lv_draw_buf_t *)pixels);
#endif
}
#if LVGL_VERSION_MAJOR == 8
typedef lv_img_dsc_t ui_motion_pixels_t;
#else
typedef lv_draw_buf_t ui_motion_pixels_t;
#endif

static inline lv_obj_t *ui_motion_image_layer(ui_motion_pixels_t *pixels)
{
    if (!pixels) return NULL;
    lv_obj_t *layer = lv_obj_create(NULL);
#if LVGL_VERSION_MAJOR == 8
    lv_obj_t *image = layer ? lv_img_create(layer) : NULL;
    if (!image) { if (layer) lv_obj_del(layer); lv_snapshot_free(pixels); return NULL; }
    lv_img_set_src(image, pixels);
#else
    lv_obj_t *image = layer ? lv_image_create(layer) : NULL;
    if (!image) { if (layer) lv_obj_delete(layer); lv_draw_buf_destroy(pixels); return NULL; }
    lv_image_set_src(image, pixels);
#endif
    lv_obj_remove_style_all(layer);
    lv_obj_align(image, LV_ALIGN_CENTER, 0, 0);
    lv_obj_add_event_cb(image, ui_motion_free_pixels, LV_EVENT_DELETE, pixels);
    return layer;
}
#endif

static inline lv_obj_t *ui_motion_capture(lv_obj_t *screen)
{
#if LV_USE_SNAPSHOT
    /* Only load screens on the active display. Starting a second loader while
     * LVGL 8 is still deleting its previous screen can delete the router mount. */
    if (!screen || lv_obj_get_parent(screen)) return NULL;
#if LVGL_VERSION_MAJOR == 8
    if (lv_scr_act() != screen || lv_disp_get_scr_prev(NULL)) return NULL;
    return ui_motion_image_layer(lv_snapshot_take(screen, LV_IMG_CF_TRUE_COLOR_ALPHA));
#else
    if (lv_screen_active() != screen || lv_display_get_screen_prev(NULL)) return NULL;
    return ui_motion_image_layer(lv_snapshot_take(screen, LV_COLOR_FORMAT_ARGB8888));
#endif
#else
    (void)screen;
    return NULL;
#endif
}

static inline void ui_motion_present(lv_obj_t *old_pixels, lv_obj_t *page, int kind, uint32_t ms)
{
    if (!old_pixels) {
        if (page) ui_object_enter(page, kind, ms, lv_obj_get_width(lv_obj_get_screen(page)));
        return;
    }
    if (!page) {
#if LVGL_VERSION_MAJOR == 8
        lv_obj_del(old_pixels);
#else
        lv_obj_delete(old_pixels);
#endif
        return;
    }
    lv_obj_t *screen = lv_obj_get_screen(page);
#if LVGL_VERSION_MAJOR == 8
    const lv_scr_load_anim_t effects[] = {LV_SCR_LOAD_ANIM_NONE, LV_SCR_LOAD_ANIM_FADE_IN,
        LV_SCR_LOAD_ANIM_MOVE_LEFT, LV_SCR_LOAD_ANIM_MOVE_RIGHT, LV_SCR_LOAD_ANIM_OVER_LEFT, LV_SCR_LOAD_ANIM_OVER_RIGHT};
    lv_scr_load(old_pixels);
    lv_scr_load_anim(screen, effects[kind], ms, 0, true);
#else
    const lv_screen_load_anim_t effects[] = {LV_SCREEN_LOAD_ANIM_NONE, LV_SCREEN_LOAD_ANIM_FADE_IN,
        LV_SCREEN_LOAD_ANIM_MOVE_LEFT, LV_SCREEN_LOAD_ANIM_MOVE_RIGHT, LV_SCREEN_LOAD_ANIM_OVER_LEFT, LV_SCREEN_LOAD_ANIM_OVER_RIGHT};
    lv_screen_load(old_pixels);
    lv_screen_load_anim(screen, effects[kind], ms, 0, true);
#endif
}

#ifdef __cplusplus
}
#endif
