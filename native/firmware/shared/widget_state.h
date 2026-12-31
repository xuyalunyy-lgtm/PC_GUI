#ifndef STUDIO_WIDGET_STATE_H
#define STUDIO_WIDGET_STATE_H

#if defined(STUDIO_MAP_ENABLED) || STUDIO_USE_ALL
static inline void studio_set_enabled(lv_obj_t *obj, bool enabled) {
    if (lv_obj_has_state(obj, LV_STATE_DISABLED) == !enabled)
        return;
    if (enabled) {
        lv_obj_clear_state(obj, LV_STATE_DISABLED);
        lv_obj_add_flag(obj, LV_OBJ_FLAG_CLICKABLE);
        return;
    }
#if STUDIO_USE_ALL || STUDIO_USE_DROPDOWN
    if (lv_obj_check_type(obj, &lv_dropdown_class) && lv_dropdown_is_open(obj))
        lv_dropdown_close(obj);
#endif
    if (lv_obj_has_state(obj, LV_STATE_PRESSED)) {
#if LVGL_VERSION_MAJOR == 8
        lv_event_send(obj, LV_EVENT_PRESS_LOST, NULL);
#else
        lv_obj_send_event(obj, LV_EVENT_PRESS_LOST, NULL);
#endif
        for (lv_indev_t *i = lv_indev_get_next(NULL); i; i = lv_indev_get_next(i))
            lv_indev_wait_release(i);
        lv_obj_clear_state(obj, LV_STATE_PRESSED);
    }
    lv_obj_set_style_opa(obj, LV_OPA_50, LV_STATE_DISABLED);
    lv_obj_add_state(obj, LV_STATE_DISABLED);
    lv_obj_clear_flag(obj, LV_OBJ_FLAG_CLICKABLE);
}
#endif

#if defined(STUDIO_MAP_COLOR) || STUDIO_USE_ALL
static inline bool studio_equal_color(lv_color_t a, lv_color_t b) {
#if LVGL_VERSION_MAJOR == 8
    return a.full == b.full;
#else
    return lv_color_eq(a, b);
#endif
}

static inline void studio_set_colors(lv_obj_t *obj, bool button, uint32_t bg, uint32_t fg) {
    const lv_color_t ink = lv_color_hex(fg);
#if STUDIO_USE_ALL || STUDIO_USE_LED
    if (lv_obj_check_type(obj, &lv_led_class)) {
        if (!lv_obj_has_flag(obj, LV_OBJ_FLAG_USER_4) ||
            !studio_equal_color(lv_obj_get_style_text_color(obj, 0), ink)) {
            lv_led_set_color(obj, ink);
            lv_obj_set_style_text_color(obj, ink, 0);
            lv_obj_add_flag(obj, LV_OBJ_FLAG_USER_4);
        }
        return;
    }
#endif
    const lv_color_t fill = lv_color_hex(bg);
    if (!studio_equal_color(lv_obj_get_style_bg_color(obj, 0), fill)) {
        lv_obj_set_style_bg_color(obj, fill, 0);
        if (button)
            lv_obj_set_style_bg_color(obj, lv_color_make(((bg >> 16) & 255) * 3 / 4,
                                                       ((bg >> 8) & 255) * 3 / 4, (bg & 255) * 3 / 4),
                                       LV_STATE_PRESSED);
    }
    lv_obj_t *label = lv_obj_get_child(obj, 0);
    if (label && !studio_equal_color(lv_obj_get_style_text_color(label, 0), ink))
        lv_obj_set_style_text_color(label, ink, 0);
}
#endif
#endif
