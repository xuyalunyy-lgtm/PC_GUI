#ifndef STUDIO_WIDGET_FACTORY_H
#define STUDIO_WIDGET_FACTORY_H

/* Included after lvgl.h in both the native renderer and the generated UI.
 * Firmware defines only STUDIO_USE_<TYPE> for the controls in its project. */
#ifndef STUDIO_USE_ALL
#define STUDIO_USE_ALL 0
#endif

#include "widget_kind.h"
#include "widget_advanced.h"

#if STUDIO_USE_ALL || STUDIO_USE_LINE
/* Both versions borrow the points for the object's full lifetime. */
static void studio_release_points(lv_event_t *event) {
#if LVGL_VERSION_MAJOR == 8
    lv_mem_free(lv_event_get_user_data(event));
#else
    lv_free(lv_event_get_user_data(event));
#endif
}

static inline lv_obj_t *studio_make_line(lv_obj_t *parent, int w, int h) {
    lv_obj_t *obj = lv_line_create(parent);
    if (!obj)
        return NULL;
#if LVGL_VERSION_MAJOR == 8
    lv_point_t *points = lv_mem_alloc(2 * sizeof(*points));
#else
    lv_point_precise_t *points = lv_malloc(2 * sizeof(*points));
#endif
    if (!points) {
#if LVGL_VERSION_MAJOR == 8
        lv_obj_del(obj);
#else
        lv_obj_delete(obj);
#endif
        return NULL;
    }
    points[0].x = w >= h ? 0 : w / 2;
    points[0].y = w >= h ? h / 2 : 0;
    points[1].x = w >= h ? w - 1 : w / 2;
    points[1].y = w >= h ? h / 2 : h - 1;
    lv_obj_add_event_cb(obj, studio_release_points, LV_EVENT_DELETE, points);
    lv_line_set_points(obj, points, 2);
    return obj;
}
#endif

static inline lv_obj_t *studio_create_control(lv_obj_t *parent, int kind, int x, int y, int w, int h,
                                              uint32_t bg, uint32_t fg, int radius, int opacity,
                                              const lv_font_t *font, const char *text, int value, int minimum,
                                              int maximum) {
    lv_obj_t *obj;
    if (!text)
        text = "";
    if (minimum >= maximum) {
        minimum = 0;
        maximum = 100;
    }
    const int bounded = value < minimum ? minimum : value > maximum ? maximum : value;
    (void)bounded;
    switch (kind) {
#if STUDIO_USE_ALL || STUDIO_USE_BAR
    case STUDIO_WIDGET_BAR:
        obj = lv_bar_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SLIDER
    case STUDIO_WIDGET_SLIDER:
        obj = lv_slider_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SWITCH
    case STUDIO_WIDGET_SWITCH:
        obj = lv_switch_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_CHECKBOX
    case STUDIO_WIDGET_CHECKBOX:
        obj = lv_checkbox_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_ARC
    case STUDIO_WIDGET_ARC:
        obj = lv_arc_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_LED
    case STUDIO_WIDGET_LED:
        obj = lv_led_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SPINBOX
    case STUDIO_WIDGET_SPINBOX:
        obj = lv_spinbox_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TEXTAREA
    case STUDIO_WIDGET_TEXTAREA:
        obj = lv_textarea_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_DROPDOWN
    case STUDIO_WIDGET_DROPDOWN:
        obj = lv_dropdown_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_ROLLER
    case STUDIO_WIDGET_ROLLER:
        obj = lv_roller_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SPINNER
    case STUDIO_WIDGET_SPINNER:
#if LVGL_VERSION_MAJOR == 8
        obj = lv_spinner_create(parent, 1000, 60);
#else
        obj = lv_spinner_create(parent);
        if (obj)
            lv_spinner_set_anim_params(obj, 1000, 60);
#endif
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_LINE
    case STUDIO_WIDGET_LINE:
        obj = studio_make_line(parent, w, h);
        break;
#endif
    default:
        return studio_advanced_create(parent, kind, x, y, w, h, bg, fg, radius, opacity, font, text, value,
                                      minimum, maximum);
    }
    if (!obj)
        return NULL;
    lv_obj_remove_style_all(obj);
    lv_obj_set_pos(obj, x, y);
    lv_obj_set_size(obj, w, h);
    lv_obj_set_style_bg_color(obj, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(obj, (lv_opa_t)opacity, 0);
    lv_obj_set_style_radius(obj, radius, 0);
    lv_obj_set_style_text_color(obj, lv_color_hex(fg), 0);
    lv_obj_set_style_text_font(obj, font ? font : LV_FONT_DEFAULT, 0);
    switch (kind) {
#if STUDIO_USE_ALL || STUDIO_USE_BAR || STUDIO_USE_SLIDER
    case STUDIO_WIDGET_SLIDER:
    case STUDIO_WIDGET_BAR:
#if STUDIO_USE_ALL || STUDIO_USE_SLIDER
        if (kind == STUDIO_WIDGET_SLIDER) {
            lv_obj_set_style_bg_color(obj, lv_color_hex(fg), LV_PART_KNOB);
            lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, LV_PART_KNOB);
            lv_obj_set_style_radius(obj, LV_RADIUS_CIRCLE, LV_PART_KNOB);
            lv_obj_set_style_pad_all(obj, 2, LV_PART_KNOB);
        }
#endif
        lv_obj_set_style_bg_color(obj, lv_color_hex(fg), LV_PART_INDICATOR);
        lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, LV_PART_INDICATOR);
        lv_obj_set_style_radius(obj, radius, LV_PART_INDICATOR);
        lv_bar_set_range(obj, minimum, maximum);
        lv_bar_set_value(obj, bounded, LV_ANIM_OFF);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SWITCH
    case STUDIO_WIDGET_SWITCH:
        lv_obj_set_style_radius(obj, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_radius(obj, LV_RADIUS_CIRCLE, LV_PART_INDICATOR);
        lv_obj_set_style_bg_color(obj, lv_color_hex(fg), LV_PART_INDICATOR | LV_STATE_CHECKED);
        lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, LV_PART_INDICATOR | LV_STATE_CHECKED);
        lv_obj_set_style_bg_color(obj, lv_color_hex(0xffffff), LV_PART_KNOB);
        lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, LV_PART_KNOB);
        lv_obj_set_style_radius(obj, LV_RADIUS_CIRCLE, LV_PART_KNOB);
        lv_obj_set_style_pad_all(obj, h > 6 ? -2 : 0, LV_PART_KNOB);
        if (value)
            lv_obj_add_state(obj, LV_STATE_CHECKED);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_CHECKBOX
    case STUDIO_WIDGET_CHECKBOX:
        lv_obj_set_style_pad_column(obj, 6, 0);
        lv_obj_set_style_border_width(obj, 2, LV_PART_INDICATOR);
        lv_obj_set_style_border_color(obj, lv_color_hex(fg), LV_PART_INDICATOR);
        lv_obj_set_style_radius(obj, 3, LV_PART_INDICATOR);
        lv_obj_set_style_bg_color(obj, lv_color_hex(fg), LV_PART_INDICATOR | LV_STATE_CHECKED);
        lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, LV_PART_INDICATOR | LV_STATE_CHECKED);
        lv_checkbox_set_text(obj, text);
        if (value)
            lv_obj_add_state(obj, LV_STATE_CHECKED);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_ARC || STUDIO_USE_SPINNER
    case STUDIO_WIDGET_ARC:
    case STUDIO_WIDGET_SPINNER: {
        const int diameter = w < h ? w : h;
        const int stroke = diameter >= 20 ? diameter / 10 : 1;
        lv_obj_set_style_bg_opa(obj, LV_OPA_TRANSP, 0);
        lv_obj_set_style_arc_width(obj, stroke, 0);
        lv_obj_set_style_arc_width(obj, stroke, LV_PART_INDICATOR);
        lv_obj_set_style_arc_color(obj, lv_color_hex(bg), 0);
        lv_obj_set_style_arc_opa(obj, (lv_opa_t)opacity, 0);
        lv_obj_set_style_arc_color(obj, lv_color_hex(fg), LV_PART_INDICATOR);
        lv_obj_set_style_arc_rounded(obj, true, LV_PART_INDICATOR);
#if STUDIO_USE_ALL || STUDIO_USE_ARC
        if (kind == STUDIO_WIDGET_ARC) {
            lv_arc_set_range(obj, (studio_value_t)minimum, (studio_value_t)maximum);
            lv_arc_set_value(obj, (studio_value_t)bounded);
        }
#endif
        break;
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_LED
    case STUDIO_WIDGET_LED:
        lv_obj_set_style_radius(obj, LV_RADIUS_CIRCLE, 0);
        lv_led_set_color(obj, lv_color_hex(fg));
        lv_led_set_brightness(obj, (uint8_t)(LV_LED_BRIGHT_MIN + (int32_t)(bounded - minimum) *
                                                                     (LV_LED_BRIGHT_MAX - LV_LED_BRIGHT_MIN) /
                                                                     (maximum - minimum)));
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SPINBOX
    case STUDIO_WIDGET_SPINBOX: {
        int digits = 1;
        for (int n = -minimum > maximum ? -minimum : maximum; n >= 10; n /= 10)
            ++digits;
#if LVGL_VERSION_MAJOR == 8
        lv_spinbox_set_digit_format(obj, (uint8_t)digits, 0);
#else
        lv_spinbox_set_digit_format(obj, (uint32_t)digits, 0);
#endif
        lv_spinbox_set_range(obj, minimum, maximum);
        lv_spinbox_set_value(obj, bounded);
        lv_obj_set_style_pad_all(obj, 3, 0);
        lv_obj_set_style_bg_color(obj, lv_color_hex(fg), LV_PART_CURSOR);
        lv_obj_set_style_bg_opa(obj, LV_OPA_30, LV_PART_CURSOR);
        break;
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TEXTAREA
    case STUDIO_WIDGET_TEXTAREA:
        lv_obj_set_style_pad_all(obj, 3, 0);
        lv_obj_set_style_border_color(obj, lv_color_hex(fg), LV_PART_CURSOR);
        lv_obj_set_style_border_width(obj, 1, LV_PART_CURSOR | LV_STATE_FOCUSED);
        lv_obj_set_style_border_side(obj, LV_BORDER_SIDE_LEFT, LV_PART_CURSOR);
        lv_textarea_set_text(obj, text);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_DROPDOWN || STUDIO_USE_ROLLER
    case STUDIO_WIDGET_DROPDOWN:
    case STUDIO_WIDGET_ROLLER: {
        unsigned last = 0;
        for (const char *p = text; *p; ++p)
            if (*p == '\n')
                ++last;
        const unsigned index = value < 0 ? 0 : (unsigned)value > last ? last : (unsigned)value;
#if STUDIO_USE_ALL || STUDIO_USE_DROPDOWN
        if (kind == STUDIO_WIDGET_DROPDOWN) {
            lv_dropdown_set_options(obj, *text ? text : " ");
            lv_dropdown_set_selected(obj, (studio_index_t)index);
            lv_obj_set_style_pad_hor(obj, 5, 0);
            lv_obj_set_style_text_font(obj, LV_FONT_DEFAULT, LV_PART_INDICATOR);
            lv_obj_t *popup = lv_dropdown_get_list(obj);
            lv_obj_set_style_bg_color(popup, lv_color_hex(bg), 0);
            lv_obj_set_style_bg_opa(popup, LV_OPA_COVER, 0);
            lv_obj_set_style_text_color(popup, lv_color_hex(fg), 0);
            lv_obj_set_style_text_font(popup, font ? font : LV_FONT_DEFAULT, 0);
            lv_obj_set_style_text_line_space(popup, 6, 0);
            lv_obj_set_style_bg_color(popup, lv_color_hex(fg), LV_PART_SELECTED);
            lv_obj_set_style_bg_opa(popup, LV_OPA_20, LV_PART_SELECTED);
        }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_ROLLER
        if (kind == STUDIO_WIDGET_ROLLER) {
            lv_obj_set_style_text_line_space(obj, 4, 0);
            lv_obj_set_style_bg_color(obj, lv_color_hex(fg), LV_PART_SELECTED);
            lv_obj_set_style_bg_opa(obj, LV_OPA_20, LV_PART_SELECTED);
            lv_roller_set_options(obj, *text ? text : " ", LV_ROLLER_MODE_NORMAL);
            lv_roller_set_selected(obj, (studio_index_t)index, LV_ANIM_OFF);
        }
#endif
        break;
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_LINE
    case STUDIO_WIDGET_LINE:
        lv_obj_set_style_bg_opa(obj, LV_OPA_TRANSP, 0);
        lv_obj_set_style_line_color(obj, lv_color_hex(fg), 0);
        lv_obj_set_style_line_width(obj, w < 2 || h < 2 ? 1 : 2, 0);
        break;
#endif
    default:
        break;
    }
    return obj;
}
#endif
