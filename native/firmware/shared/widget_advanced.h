#ifndef STUDIO_WIDGET_ADVANCED_H
#define STUDIO_WIDGET_ADVANCED_H
#include <string.h>

/* LVGL 8 takes 16-bit indices, counts and values where LVGL 9 takes 32-bit ones. */
#if LVGL_VERSION_MAJOR == 8
typedef uint16_t studio_index_t;
typedef int16_t studio_value_t;
#else
typedef uint32_t studio_index_t;
typedef int32_t studio_value_t;
#endif

#if STUDIO_USE_ALL || STUDIO_USE_LIST
static void studio_list_select(lv_event_t *event) {
    lv_obj_t *button = (lv_obj_t *)lv_event_get_user_data(event);
    lv_obj_t *list = lv_obj_get_parent(button);
    if (lv_obj_has_state(button, LV_STATE_CHECKED))
        return;
#if LVGL_VERSION_MAJOR == 8
    uint32_t count = lv_obj_get_child_cnt(list);
#else
    uint32_t count = lv_obj_get_child_count(list);
#endif
    for (uint32_t i = 0; i < count; i++) {
        lv_obj_t *item = lv_obj_get_child(list, (int32_t)i);
        if (item == button)
            lv_obj_add_state(item, LV_STATE_CHECKED);
        else {
#if LVGL_VERSION_MAJOR == 8
            lv_obj_clear_state(item, LV_STATE_CHECKED);
#else
            lv_obj_remove_state(item, LV_STATE_CHECKED);
#endif
        }
    }
#if LVGL_VERSION_MAJOR == 8
    lv_event_send(list, LV_EVENT_VALUE_CHANGED, button);
#else
    lv_obj_send_event(list, LV_EVENT_VALUE_CHANGED, button);
#endif
}
#endif

#if STUDIO_USE_ALL || STUDIO_USE_LIST || STUDIO_USE_TABVIEW || STUDIO_USE_KEYBOARD
static inline void studio_button_states(lv_obj_t *obj, uint32_t part, lv_color_t ink) {
    lv_obj_set_style_bg_color(obj, ink, part);
    lv_obj_set_style_bg_opa(obj, LV_OPA_10, part);
    lv_obj_set_style_bg_opa(obj, LV_OPA_30, part | LV_STATE_CHECKED);
    lv_obj_set_style_bg_opa(obj, LV_OPA_50, part | LV_STATE_PRESSED);
    lv_obj_set_style_radius(obj, 3, part);
}
#endif

#if STUDIO_USE_ALL || STUDIO_USE_LIST || STUDIO_USE_TABLE || STUDIO_USE_TABVIEW || STUDIO_USE_TILEVIEW ||    \
    STUDIO_USE_SPANGROUP
/* Every receiving LVGL API copies its string. One temporary buffer suffices,
 * including for empty table cells and UTF-8 text. Never retain a preview pointer. */
static inline bool studio_fill_rows(lv_obj_t *obj, int kind, const char *text, int value, int w,
                                    lv_color_t ink, bool refill) {
    int rows = 1, columns = 1, current = 1, segments = 1;
    (void)refill;
    for (const char *p = text; *p; p++) {
        if (*p == '\n') {
            rows++;
            current = 1;
        }
        if (*p == '\t' && ++current > columns)
            columns = current;
        if (*p == '\t' || *p == '\n')
            segments++;
    }
    if (rows > (kind == STUDIO_WIDGET_LIST ? 128 : 64) || (kind == STUDIO_WIDGET_TABLE && columns > 16) ||
        ((kind == STUDIO_WIDGET_TABVIEW || kind == STUDIO_WIDGET_TILEVIEW) && rows > 16) ||
        (kind == STUDIO_WIDGET_SPANGROUP && segments > 64))
        return false;
    if (value < 0 || value >= rows)
        value = refill ? -1 : 0;
    (void)value;
    /* Obtain the parser's scratch space before discarding anything on screen. */
    const size_t size = strlen(text) + 1;
#if LVGL_VERSION_MAJOR == 8
    char *copy = (char *)lv_mem_alloc(size);
#else
    char *copy = (char *)lv_malloc(size);
#endif
    if (!copy)
        return false;
    memcpy(copy, text, size);
#if STUDIO_USE_ALL || STUDIO_USE_LIST
    /* New rows replace the old ones. Nothing is changed before this point. */
    if (refill && kind == STUDIO_WIDGET_LIST)
        lv_obj_clean(obj);
#endif
    (void)w;
    (void)ink;
#if STUDIO_USE_ALL || STUDIO_USE_TABLE
    bool fill_empty = refill;
#if (LVGL_VERSION_MAJOR != 8 || LV_USE_USER_DATA) && (STUDIO_USE_ALL || defined(STUDIO_HAS_CONTENT_BINDING))
    /* LVGL 8, and LVGL 9 before 9.3, read user_data from every cell they
     * remove, even an omitted trailing cell. Give short rows real empty
     * cells from the first draw. */
    fill_empty = true;
#endif
    if (kind == STUDIO_WIDGET_TABLE) {
        lv_obj_set_style_pad_all(obj, 4, LV_PART_ITEMS);
        lv_obj_set_style_border_width(obj, 1, LV_PART_ITEMS);
        lv_obj_set_style_border_color(obj, ink, LV_PART_ITEMS);
        lv_obj_set_style_border_opa(obj, LV_OPA_30, LV_PART_ITEMS);
        lv_obj_set_style_bg_color(obj, ink, LV_PART_ITEMS);
        lv_obj_set_style_bg_opa(obj, LV_OPA_TRANSP, LV_PART_ITEMS);
        lv_obj_set_style_bg_opa(obj, LV_OPA_30, LV_PART_ITEMS | LV_STATE_PRESSED);
#if LVGL_VERSION_MAJOR == 8
        /* Remove surplus rows before adding columns. Otherwise the new
         * columns on those rows would still contain null cell pointers. */
        if (rows < lv_table_get_row_cnt(obj))
            lv_table_set_row_cnt(obj, (uint16_t)rows);
        lv_table_set_col_cnt(obj, (uint16_t)columns);
        lv_table_set_row_cnt(obj, (uint16_t)rows);
#else
        lv_table_set_column_count(obj, (uint32_t)columns);
        lv_table_set_row_count(obj, (uint32_t)rows);
#endif
        for (int i = 0; i < columns; i++) {
            int width = w / columns + (i < w % columns);
            if (width < 9)
                width = 9;
#if LVGL_VERSION_MAJOR == 8
            lv_table_set_col_width(obj, (uint16_t)i, (lv_coord_t)width);
#else
            lv_table_set_column_width(obj, (uint32_t)i, width);
#endif
        }
    }
#endif
    int row = 0, column = 0;
    (void)column; /* a list has rows only */
    bool ok = true;
    char *field = copy;
    for (char *p = copy;; p++) {
        const char delimiter = *p;
        if (delimiter == '\t' && kind != STUDIO_WIDGET_TABLE && kind != STUDIO_WIDGET_SPANGROUP)
            continue;
        if (delimiter && delimiter != '\t' && delimiter != '\n')
            continue;
        *p = 0;
        switch (kind) {
#if STUDIO_USE_ALL || STUDIO_USE_LIST
        case STUDIO_WIDGET_LIST: {
#if LVGL_VERSION_MAJOR == 8
            lv_obj_t *item = lv_list_add_btn(obj, NULL, field);
#else
            lv_obj_t *item = lv_list_add_button(obj, NULL, field);
#endif
            if (!item) {
                ok = false;
                break;
            }
            lv_obj_set_size(item, lv_pct(100), LV_SIZE_CONTENT);
            lv_obj_set_style_pad_all(item, 5, 0);
            studio_button_states(item, LV_PART_MAIN, ink);
            if (value == row)
                lv_obj_add_state(item, LV_STATE_CHECKED);
            lv_obj_add_event_cb(item, studio_list_select, LV_EVENT_CLICKED, item);
            break;
        }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TABLE
        case STUDIO_WIDGET_TABLE:
            lv_table_set_cell_value(obj, (studio_index_t)row, (studio_index_t)column, field);
            break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TABVIEW || STUDIO_USE_TILEVIEW
        case STUDIO_WIDGET_TABVIEW:
        case STUDIO_WIDGET_TILEVIEW: {
            lv_obj_t *page = NULL;
#if STUDIO_USE_ALL || STUDIO_USE_TABVIEW
            if (kind == STUDIO_WIDGET_TABVIEW) {
                /* An empty label is the end-of-map marker on the 8.4 button matrix. */
                page = lv_tabview_add_tab(obj, *field ? field : " ");
#if LVGL_VERSION_MAJOR != 8
                if (page)
                    studio_button_states(lv_tabview_get_tab_button(obj, row), LV_PART_MAIN, ink);
#endif
            }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TILEVIEW
            if (kind == STUDIO_WIDGET_TILEVIEW)
                page = lv_tileview_add_tile(obj, (uint8_t)row, 0, LV_DIR_HOR);
#endif
            if (!page) {
                ok = false;
                break;
            }
            lv_obj_t *label = lv_label_create(page);
            if (!label) {
                ok = false;
                break;
            }
            lv_label_set_text(label, field);
            lv_obj_center(label);
            break;
        }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SPANGROUP
        case STUDIO_WIDGET_SPANGROUP: {
#if LVGL_VERSION_MAJOR == 8
            lv_span_t *span = lv_spangroup_new_span(obj);
#else
            lv_span_t *span = lv_spangroup_add_span(obj);
#endif
            if (!span) {
                ok = false;
                break;
            }
            lv_span_set_text(span, field);
            if (column % 2) {
#if LVGL_VERSION_MAJOR == 8
                lv_style_t *style = &span->style;
#else
                lv_style_t *style = lv_span_get_style(span);
#endif
                lv_style_set_text_decor(style, LV_TEXT_DECOR_UNDERLINE);
                lv_style_set_text_opa(style, LV_OPA_70);
            }
            break;
        }
#endif
        default:
            ok = false;
            break;
        }
#if STUDIO_USE_ALL || STUDIO_USE_TABLE
        /* A shorter row must not keep the cells of the text before. */
        if (fill_empty && kind == STUDIO_WIDGET_TABLE && delimiter != '\t')
            for (int rest = column + 1; rest < columns; rest++)
                lv_table_set_cell_value(obj, (studio_index_t)row, (studio_index_t)rest, "");
#endif
        if (!delimiter || !ok)
            break;
        if (delimiter == '\n') {
            row++;
            column = 0;
        } else
            column++;
        if (kind == STUDIO_WIDGET_SPANGROUP && delimiter == '\n') {
            *p = '\n';
            field = p;
        } else
            field = p + 1;
    }
#if LVGL_VERSION_MAJOR == 8
    lv_mem_free(copy);
#else
    lv_free(copy);
#endif
    if (!ok)
        return false;
#if STUDIO_USE_ALL || STUDIO_USE_TABVIEW
    if (kind == STUDIO_WIDGET_TABVIEW) {
#if LVGL_VERSION_MAJOR == 8
        studio_button_states(lv_tabview_get_tab_btns(obj), LV_PART_ITEMS, ink);
        lv_tabview_set_act(obj, (uint32_t)value, LV_ANIM_OFF);
#else
        lv_tabview_set_active(obj, (uint32_t)value, LV_ANIM_OFF);
#endif
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TILEVIEW
    if (kind == STUDIO_WIDGET_TILEVIEW) {
#if LVGL_VERSION_MAJOR == 8
        lv_obj_set_tile_id(obj, (uint32_t)value, 0, LV_ANIM_OFF);
#else
        lv_tileview_set_tile_by_index(obj, (uint32_t)value, 0, LV_ANIM_OFF);
#endif
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SPANGROUP
    if (kind == STUDIO_WIDGET_SPANGROUP) {
#if LVGL_VERSION_MAJOR == 8
        lv_spangroup_refr_mode(obj);
#else
        lv_spangroup_refresh(obj);
#endif
    }
#endif
    return true;
}
#endif

#if STUDIO_USE_ALL || STUDIO_USE_CHART
static inline bool studio_fill_chart(lv_obj_t *obj, const char *p, lv_color_t ink, bool refill) {
    uint8_t points[64];
    unsigned count = 0;
    for (;;) {
        while (*p == ' ' || *p == '\t')
            p++;
        if (count >= 64 || *p < '0' || *p > '9')
            return false;
        unsigned point = 0;
        do {
            point = point * 10 + (unsigned)(*p++ - '0');
            if (point > 100)
                return false;
        } while (*p >= '0' && *p <= '9');
        points[count++] = (uint8_t)point;
        while (*p == ' ' || *p == '\t')
            p++;
        if (!*p)
            break;
        if (*p++ != ',')
            return false;
    }
    if (count < 2)
        return false;
    if (refill) {
        /* As many values as there are points come back to where they began. */
        lv_chart_series_t *shown = lv_chart_get_series_next(obj, NULL);
        if (!shown)
            return false;
        lv_chart_set_point_count(obj, (studio_index_t)count);
        for (unsigned i = 0; i < count; i++)
            lv_chart_set_next_value(obj, shown, points[i]);
        lv_chart_refresh(obj);
        return true;
    }
    lv_chart_set_type(obj, LV_CHART_TYPE_LINE);
    lv_chart_set_point_count(obj, (studio_index_t)count);
#if LVGL_VERSION_MAJOR == 8
    lv_chart_set_range(obj, LV_CHART_AXIS_PRIMARY_Y, 0, 100);
#else
    lv_chart_set_axis_range(obj, LV_CHART_AXIS_PRIMARY_Y, 0, 100);
#endif
    lv_obj_set_style_line_color(obj, ink, 0);
    lv_obj_set_style_line_opa(obj, LV_OPA_20, 0);
    lv_obj_set_style_line_width(obj, 1, 0);
    lv_obj_set_style_line_width(obj, 2, LV_PART_ITEMS);
    lv_obj_set_style_line_opa(obj, LV_OPA_COVER, LV_PART_ITEMS);
    lv_obj_set_style_width(obj, 4, LV_PART_INDICATOR);
    lv_obj_set_style_height(obj, 4, LV_PART_INDICATOR);
    lv_chart_series_t *series = lv_chart_add_series(obj, ink, LV_CHART_AXIS_PRIMARY_Y);
    if (!series)
        return false;
    for (unsigned i = 0; i < count; i++)
        lv_chart_set_next_value(obj, series, points[i]);
    return true;
}
#endif

#if STUDIO_USE_ALL || STUDIO_USE_SCALE || STUDIO_USE_METER
/* 8.4 owns the indicator in lv_meter. 9.5 replaced that class with
 * lv_scale, whose line needle requires an exactly square scale. */
static inline bool studio_fill_gauge(lv_obj_t *obj, int kind, int side, lv_color_t ink, int value,
                                     int minimum, int maximum) {
    const int major = side >= 80 ? 9 : side >= 32 ? 5 : 2;
    if (minimum >= maximum)
        return false;
    if (value < minimum)
        value = minimum;
    if (value > maximum)
        value = maximum;
#if LVGL_VERSION_MAJOR == 8
    lv_obj_set_style_text_color(obj, ink, LV_PART_TICKS);
    lv_meter_scale_t *ticks = lv_meter_add_scale(obj);
    if (!ticks)
        return false;
    lv_meter_set_scale_range(obj, ticks, minimum, maximum, 270, 135);
    lv_meter_set_scale_ticks(obj, ticks, 21, 1, (uint16_t)(major / 2), ink);
    if (side >= 80)
        lv_meter_set_scale_major_ticks(obj, ticks, 5, 2, (uint16_t)major, ink, 2);
    lv_meter_indicator_t *indicator = NULL;
#if STUDIO_USE_ALL || STUDIO_USE_METER
    if (kind == STUDIO_WIDGET_METER)
        indicator = lv_meter_add_needle_line(obj, ticks, 3, ink, (int16_t)-major);
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SCALE
    if (kind == STUDIO_WIDGET_SCALE) {
        indicator = lv_meter_add_arc(obj, ticks, 3, ink, (int16_t)-major);
        if (indicator)
            lv_meter_set_indicator_start_value(obj, indicator, minimum);
    }
#endif
    if (!indicator)
        return false;
    lv_meter_set_indicator_end_value(obj, indicator, value);
#else
    lv_obj_set_style_text_color(obj, ink, LV_PART_INDICATOR);
    lv_scale_set_mode(obj, LV_SCALE_MODE_ROUND_INNER);
    lv_scale_set_range(obj, minimum, maximum);
    lv_scale_set_angle_range(obj, 270);
    lv_scale_set_rotation(obj, 135);
    lv_scale_set_total_tick_count(obj, 21);
    lv_scale_set_major_tick_every(obj, 5);
    lv_scale_set_label_show(obj, side >= 80);
    lv_obj_set_style_arc_width(obj, 1, LV_PART_MAIN);
    lv_obj_set_style_arc_color(obj, ink, LV_PART_MAIN);
    lv_obj_set_style_length(obj, major / 2, LV_PART_ITEMS);
    lv_obj_set_style_length(obj, major, LV_PART_INDICATOR);
    lv_obj_set_style_line_color(obj, ink, LV_PART_ITEMS);
    lv_obj_set_style_line_color(obj, ink, LV_PART_INDICATOR);
    lv_obj_set_style_line_width(obj, 1, LV_PART_ITEMS);
    lv_obj_set_style_line_width(obj, 2, LV_PART_INDICATOR);
#if STUDIO_USE_ALL || STUDIO_USE_METER
    if (kind == STUDIO_WIDGET_METER) {
        lv_obj_t *needle = lv_line_create(obj);
        if (!needle)
            return false;
        lv_obj_set_style_line_width(needle, 3, 0);
        lv_obj_set_style_line_color(needle, ink, 0);
        lv_scale_set_line_needle_value(obj, needle, -major, value);
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SCALE
    if (kind == STUDIO_WIDGET_SCALE) {
        lv_obj_t *arc = lv_arc_create(obj);
        if (!arc)
            return false;
        int diameter = side > major * 2 ? side - major * 2 : 1;
        lv_obj_remove_style_all(arc);
        lv_obj_remove_flag(arc, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_size(arc, diameter, diameter);
        lv_obj_center(arc);
        lv_obj_set_style_arc_width(arc, 3, LV_PART_INDICATOR);
        lv_obj_set_style_arc_color(arc, ink, LV_PART_INDICATOR);
        lv_obj_set_style_arc_opa(arc, LV_OPA_TRANSP, LV_PART_MAIN);
        lv_obj_set_style_bg_opa(arc, LV_OPA_TRANSP, LV_PART_KNOB);
        lv_arc_set_rotation(arc, 135);
        lv_arc_set_bg_angles(arc, 0, 270);
        lv_arc_set_angles(arc, 0, 270 * (value - minimum) / (maximum - minimum));
    }
#endif
#endif
    return true;
}
#endif

#if STUDIO_USE_ALL || defined(STUDIO_HAS_VALUE_BINDING)
/* Moves the needle of a meter, or the arc of a scale, that studio_fill_gauge
 * made. */
static inline void studio_gauge_set(lv_obj_t *obj, int kind, int value, int minimum, int maximum) {
    (void)obj;
    (void)kind;
    (void)value;
    (void)minimum;
    (void)maximum;
#if STUDIO_USE_ALL || STUDIO_USE_SCALE || STUDIO_USE_METER
#if LVGL_VERSION_MAJOR == 8
    lv_meter_indicator_t *indicator = (lv_meter_indicator_t *)_lv_ll_get_head(&((lv_meter_t *)obj)->indicator_ll);
    if (indicator)
        lv_meter_set_indicator_end_value(obj, indicator, value);
#else
    lv_obj_t *part = lv_obj_get_child(obj, 0);
    if (!part)
        return;
#if STUDIO_USE_ALL || STUDIO_USE_METER
    if (kind == STUDIO_WIDGET_METER) {
        const int side = lv_obj_get_style_width(obj, 0);
        lv_scale_set_line_needle_value(obj, part, -(side >= 80 ? 9 : side >= 32 ? 5 : 2), value);
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SCALE
    if (kind == STUDIO_WIDGET_SCALE)
        lv_arc_set_angles(part, 0, (studio_value_t)(270 * (value - minimum) / (maximum - minimum)));
#endif
#endif
#endif
}
#endif

#if STUDIO_USE_ALL || defined(STUDIO_HAS_CONTENT_BINDING)
/* Replaces what a list, a table or a chart shows by text in the format of
 * the design: rows on lines, table cells between tabs, chart values between
 * commas. False, with the widget as it was, when the text does not fit. */
static inline bool studio_advanced_content(lv_obj_t *obj, int kind, const char *text, int w, uint32_t fg) {
    const lv_color_t ink = lv_color_hex(fg);
    (void)obj;
    (void)text;
    (void)w;
    (void)ink;
    switch (kind) {
#if STUDIO_USE_ALL || STUDIO_USE_CHART
    case STUDIO_WIDGET_CHART:
        return studio_fill_chart(obj, text, ink, true);
#endif
#if STUDIO_USE_ALL || STUDIO_USE_LIST
    case STUDIO_WIDGET_LIST: {
        /* The row the user chose stays chosen while it exists. */
        int chosen = -1;
#if LVGL_VERSION_MAJOR == 8
        const uint32_t count = lv_obj_get_child_cnt(obj);
#else
        const uint32_t count = lv_obj_get_child_count(obj);
#endif
        for (uint32_t i = 0; i < count; i++)
            if (lv_obj_has_state(lv_obj_get_child(obj, (int32_t)i), LV_STATE_CHECKED))
                chosen = (int)i;
        /* lv_obj_clean resets the scroll position. Keep the viewport on
         * refresh, bounded by the end of the replacement rows. */
        const int offset = lv_obj_get_scroll_y(obj);
        if (!studio_fill_rows(obj, kind, text, chosen, w, ink, true))
            return false;
        if (offset > 0)
            lv_obj_scroll_to_y(obj, offset, LV_ANIM_OFF);
        return true;
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TABLE
    case STUDIO_WIDGET_TABLE:
        return studio_fill_rows(obj, kind, text, 0, w, ink, true);
#endif
    default:
        return false;
    }
}
#endif

static inline lv_obj_t *studio_advanced_create(lv_obj_t *parent, int kind, int x, int y, int w, int h,
                                               uint32_t bg, uint32_t fg, int radius, int opacity,
                                               const lv_font_t *font, const char *text, int value,
                                               int minimum, int maximum) {
    (void)parent;
    (void)text;
    (void)value;
    (void)minimum;
    (void)maximum;
    lv_obj_t *obj = NULL;
    const lv_color_t ink = lv_color_hex(fg);
    switch (kind) {
#if STUDIO_USE_ALL || STUDIO_USE_LIST
    case STUDIO_WIDGET_LIST:
        obj = lv_list_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TABLE
    case STUDIO_WIDGET_TABLE:
        obj = lv_table_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_CHART
    case STUDIO_WIDGET_CHART:
        obj = lv_chart_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_KEYBOARD
    case STUDIO_WIDGET_KEYBOARD:
        obj = lv_keyboard_create(parent);
        font = LV_FONT_DEFAULT; /* Includes the symbols used by the standard key map. */
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TABVIEW
    case STUDIO_WIDGET_TABVIEW: {
        int bar = h > 64 ? 32 : h / 2;
#if LVGL_VERSION_MAJOR == 8
        obj = lv_tabview_create(parent, LV_DIR_TOP, bar);
#else
        obj = lv_tabview_create(parent);
        if (obj)
            lv_tabview_set_tab_bar_size(obj, bar);
#endif
        break;
    }
#endif
#if STUDIO_USE_ALL || STUDIO_USE_TILEVIEW
    case STUDIO_WIDGET_TILEVIEW:
        obj = lv_tileview_create(parent);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SPANGROUP
    case STUDIO_WIDGET_SPANGROUP:
        obj = lv_spangroup_create(parent);
        if (obj)
            lv_spangroup_set_mode(obj, LV_SPAN_MODE_FIXED);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SCALE || STUDIO_USE_METER
#if STUDIO_USE_ALL || STUDIO_USE_SCALE
    case STUDIO_WIDGET_SCALE:
#endif
#if STUDIO_USE_ALL || STUDIO_USE_METER
    case STUDIO_WIDGET_METER:
#endif
        /* A radius smaller than the tick inset can stall the 8.4 arc
         * rasterizer. Oversized off-screen circles also fail to render
         * reliably on both engines. Match the editor's diameter limits. */
        if (w < 8 || h < 8 || (w > 1024 && h > 1024))
            return NULL;
        if (w > h) {
            x += (w - h) / 2;
            w = h;
        }
        if (h > w) {
            y += (h - w) / 2;
            h = w;
        }
#if LVGL_VERSION_MAJOR == 8
        obj = lv_meter_create(parent);
#else
        obj = lv_scale_create(parent);
#endif
        break;
#endif
    default:
        return NULL;
    }
    if (!obj)
        return NULL;
    lv_obj_set_align(obj, LV_ALIGN_TOP_LEFT);
    lv_obj_set_size(obj, w, h);
    lv_obj_set_pos(obj, x, y);
    lv_obj_set_style_border_width(obj, 0, 0);
    lv_obj_set_style_pad_all(obj, 0, 0);
    lv_obj_set_style_bg_color(obj, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(obj, (lv_opa_t)opacity, 0);
    lv_obj_set_style_radius(obj, radius, 0);
    lv_obj_set_style_text_color(obj, ink, 0);
    if (font)
        lv_obj_set_style_text_font(obj, font, 0);
    bool ok = true;
    switch (kind) {
#if STUDIO_USE_ALL || STUDIO_USE_LIST
    case STUDIO_WIDGET_LIST:
        /* Both hosts run without an LVGL theme. Draw a thumb only on overflow. */
        lv_obj_add_flag(obj, LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_set_scroll_dir(obj, LV_DIR_VER);
        lv_obj_set_scrollbar_mode(obj, LV_SCROLLBAR_MODE_AUTO);
        lv_obj_set_style_width(obj, 4, LV_PART_SCROLLBAR);
        lv_obj_set_style_radius(obj, 2, LV_PART_SCROLLBAR);
        lv_obj_set_style_bg_color(obj, ink, LV_PART_SCROLLBAR);
        lv_obj_set_style_bg_opa(obj, LV_OPA_50, LV_PART_SCROLLBAR);
        lv_obj_set_style_pad_row(obj, 2, 0);
        ok = studio_fill_rows(obj, kind, text ? text : "", value, w, ink, false);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_KEYBOARD
    case STUDIO_WIDGET_KEYBOARD:
        lv_keyboard_set_mode(obj, value == 2   ? LV_KEYBOARD_MODE_NUMBER
                                  : value == 1 ? LV_KEYBOARD_MODE_TEXT_UPPER
                                               : LV_KEYBOARD_MODE_TEXT_LOWER);
        studio_button_states(obj, LV_PART_ITEMS, ink);
        lv_obj_set_style_pad_row(obj, 2, 0);
        lv_obj_set_style_pad_column(obj, 2, 0);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_CHART
    case STUDIO_WIDGET_CHART:
        ok = studio_fill_chart(obj, text ? text : "", ink, false);
        break;
#endif
#if STUDIO_USE_ALL || STUDIO_USE_SCALE || STUDIO_USE_METER
    case STUDIO_WIDGET_SCALE:
    case STUDIO_WIDGET_METER:
        ok = studio_fill_gauge(obj, kind, w, ink, value, minimum, maximum);
        break;
#endif
    default:
#if STUDIO_USE_ALL || STUDIO_USE_LIST || STUDIO_USE_TABLE || STUDIO_USE_TABVIEW || STUDIO_USE_TILEVIEW ||    \
    STUDIO_USE_SPANGROUP
        ok = studio_fill_rows(obj, kind, text ? text : "", value, w, ink, false);
#endif
        break;
    }
    if (ok)
        return obj;
#if LVGL_VERSION_MAJOR == 8
    lv_obj_del(obj);
#else
    lv_obj_delete(obj);
#endif
    return NULL;
}
#endif
