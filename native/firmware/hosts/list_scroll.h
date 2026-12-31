#pragma once

#include "lvgl.h"

/* Hit-test in the real viewport. Rows and their labels belong to the list,
   but a popup or a control above it must take precedence. */
static inline void studio_wheel_list(lv_indev_t *pointer, lv_obj_t *screen, int x, int y, int dy) {
#if LV_USE_LIST
    lv_point_t point = {x, y};
    lv_obj_t *obj = lv_indev_search_obj(screen, &point);
    while (obj && (!lv_obj_check_type(obj, &lv_list_class) || !lv_obj_has_flag(obj, LV_OBJ_FLAG_SCROLLABLE)))
        obj = lv_obj_get_parent(obj);
    if (obj && dy) {
        /* A wheel takes over an unfinished throw on this list. scroll_to_y
           also cancels any bounce animation and clamps to the content. */
        if (lv_indev_get_scroll_obj(pointer) == obj)
            lv_indev_reset(pointer, NULL);
        lv_obj_scroll_to_y(obj, lv_obj_get_scroll_y(obj) - dy, LV_ANIM_OFF);
    }
#else
    (void)pointer;
    (void)screen;
    (void)x;
    (void)y;
    (void)dy;
#endif
}

/* LVGL 8 advances the throw on pointer reads. LVGL 9 uses an animation. */
static inline bool studio_input_animating(lv_indev_t *pointer) {
    return lv_indev_get_scroll_obj(pointer) != NULL || lv_anim_count_running() != 0;
}
