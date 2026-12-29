/* Native simulator only. A chart shows the load history ending at the listed value. */
#ifndef UI_SIMULATOR_DEMO_H
#define UI_SIMULATOR_DEMO_H
#include <stdlib.h>
#include "ui_project_font.h"

typedef enum {
    UI_SERIES_LABEL, UI_SERIES_BUTTON, UI_SERIES_CHECKBOX, UI_SERIES_DROPDOWN,
    UI_SERIES_ROLLER, UI_SERIES_TEXTAREA, UI_SERIES_SLIDER, UI_SERIES_BAR,
    UI_SERIES_ARC, UI_SERIES_SPINBOX, UI_SERIES_CHECKED, UI_SERIES_VISIBLE,
    UI_SERIES_ENABLED, UI_SERIES_BG_COLOR, UI_SERIES_TEXT_COLOR,
    UI_SERIES_LIST, UI_SERIES_TABLE, UI_SERIES_CHART
} ui_demo_channel_t;

typedef struct {
    unsigned count, columns;
    union {
        int32_t number;
        const char *text;
        const char *const *cells;
        const int16_t *samples;
    };
} ui_demo_frame_t;

typedef struct {
    ui_demo_channel_t channel;
    uint32_t period, count;
    int32_t minimum, maximum;
    const ui_demo_frame_t *frames;
} ui_demo_series_t;

#include "simulator_demo_data.h"

static void ui_demo_apply_list(lv_obj_t *obj, unsigned group)
{
#if LVGL_VERSION_MAJOR == 8
    uint32_t count = lv_obj_get_child_cnt(obj);
#else
    uint32_t count = lv_obj_get_child_count(obj);
#endif
    if (count && count != UI_DEMO_ROWS) return;
    if (!count) {
        lv_obj_set_flex_flow(obj, LV_FLEX_FLOW_COLUMN);
        lv_obj_set_style_pad_all(obj, 4, 0);
        lv_obj_set_style_pad_row(obj, 0, 0);
        lv_obj_set_style_text_font(obj, &ui_project_font, 0);
        for (unsigned i = 0; i < UI_DEMO_ROWS; ++i) {
            lv_obj_t *row = lv_obj_create(obj);
            if (!row) { lv_obj_clean(obj); return; }
            lv_obj_remove_style_all(row);
#if LVGL_VERSION_MAJOR == 8
            lv_obj_clear_flag(row, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
#else
            lv_obj_remove_flag(row, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
#endif
            lv_obj_set_size(row, LV_PCT(100), LV_PCT(100 / UI_DEMO_ROWS));
            lv_obj_set_style_min_height(row, lv_font_get_line_height(&ui_project_font) + 2, 0);
            lv_obj_set_style_pad_hor(row, 8, 0);
            lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
            lv_obj_set_flex_align(row, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
            if (!i) {
                lv_obj_set_style_radius(row, 5, 0);
                lv_obj_set_style_bg_opa(row, LV_OPA_COVER, 0);
                lv_obj_set_style_text_color(row, lv_color_white(), 0);
            } else if (!(i % 2)) {
                lv_obj_set_style_bg_color(row, lv_color_hex(0x7890AC), 0);
                lv_obj_set_style_bg_opa(row, LV_OPA_10, 0);
            }
            lv_obj_t *key = lv_label_create(row);
            if (!key || !lv_label_create(row)) { lv_obj_clean(obj); return; }
            lv_label_set_text_static(key, ui_demo_keys[i]);
        }
    }
    /* Keep the same rows and scroll position when the readings change. */
    for (unsigned i = 0; i < UI_DEMO_ROWS; ++i) {
        lv_obj_t *row = lv_obj_get_child(obj, i);
        if (!row) return;
        lv_obj_t *value = lv_obj_get_child(row, 1);
        if (!value || !lv_obj_check_type(value, &lv_label_class)) return;
        if (!i) lv_obj_set_style_bg_color(row, lv_color_hex(ui_demo_colors[group]), 0);
        lv_label_set_text_static(value, ui_demo_values[group][i]);
    }
}

static void ui_demo_fit_table(lv_obj_t *obj)
{
    int width = lv_obj_get_content_width(obj);
    if (width < 2) return;
    int height = lv_obj_get_content_height(obj);
    int pad = (height / UI_DEMO_ROWS - (int)lv_font_get_line_height(&ui_project_font) - 2) / 2;
    if (pad < 1) pad = 1;
    if (lv_obj_get_style_pad_top(obj, LV_PART_ITEMS) != pad)
        lv_obj_set_style_pad_ver(obj, pad, LV_PART_ITEMS);
    int key = (width + 1) * 2 / 5;
#if LVGL_VERSION_MAJOR == 8
    if (lv_table_get_col_width(obj, 0) != key) lv_table_set_col_width(obj, 0, key);
    if (lv_table_get_col_width(obj, 1) != width - key) lv_table_set_col_width(obj, 1, width - key);
#else
    if (lv_table_get_column_width(obj, 0) != key) lv_table_set_column_width(obj, 0, key);
    if (lv_table_get_column_width(obj, 1) != width - key) lv_table_set_column_width(obj, 1, width - key);
#endif
}

static void ui_demo_table_resized(lv_event_t *event)
{
    ui_demo_fit_table(lv_event_get_current_target(event));
}

static void ui_demo_table_size(lv_obj_t *obj, unsigned rows, unsigned columns)
{
#if LVGL_VERSION_MAJOR == 8
    /* 8.4 dereferences cell->user_data when shrinking, even for empty cells.
     * Materialize empty cells being discarded (including ragged project rows)
     * and shrink first, before adding any uninitialized rows or columns. */
    unsigned old_rows = lv_table_get_row_cnt(obj);
    unsigned old_columns = lv_table_get_col_cnt(obj);
    if (rows < old_rows || columns < old_columns) {
        for (unsigned r = 0; r < old_rows; ++r)
            for (unsigned c = r < rows ? columns : 0; c < old_columns; ++c)
                if (!*lv_table_get_cell_value(obj, r, c)) lv_table_set_cell_value(obj, r, c, "");
    }
    if (rows < old_rows) lv_table_set_row_cnt(obj, rows);
    lv_table_set_col_cnt(obj, columns);
    if (rows > old_rows) lv_table_set_row_cnt(obj, rows);
#else
    lv_table_set_column_count(obj, columns);
    lv_table_set_row_count(obj, rows);
#endif
}

static void ui_demo_apply_table(lv_obj_t *obj, unsigned group)
{
#if LVGL_VERSION_MAJOR == 8
    if (lv_table_get_row_cnt(obj) != UI_DEMO_ROWS || lv_table_get_col_cnt(obj) != 2) {
#else
    if (lv_table_get_row_count(obj) != UI_DEMO_ROWS || lv_table_get_column_count(obj) != 2) {
#endif
        ui_demo_table_size(obj, UI_DEMO_ROWS, 2);
        lv_obj_set_style_text_font(obj, &ui_project_font, LV_PART_ITEMS);
        lv_obj_set_style_pad_ver(obj, 1, LV_PART_ITEMS);
        lv_obj_set_style_pad_hor(obj, 5, LV_PART_ITEMS);
        lv_obj_add_event_cb(obj, ui_demo_table_resized, LV_EVENT_SIZE_CHANGED, NULL);
        ui_demo_fit_table(obj);
        for (unsigned i = 0; i < UI_DEMO_ROWS; ++i)
            lv_table_set_cell_value(obj, i, 0, ui_demo_keys[i]);
    }
    for (unsigned i = 0; i < UI_DEMO_ROWS; ++i)
        lv_table_set_cell_value(obj, i, 1, ui_demo_values[group][i]);
}

static void ui_demo_apply_chart(lv_obj_t *obj, unsigned group)
{
    lv_color_t color = lv_color_hex(ui_demo_colors[group]);
    lv_chart_series_t *series = lv_chart_get_series_next(obj, NULL);
    if (!series) {
        lv_chart_set_type(obj, LV_CHART_TYPE_LINE);
        series = lv_chart_add_series(obj, color, LV_CHART_AXIS_PRIMARY_Y);
        if (!series) return;
    } else {
        lv_chart_set_series_color(obj, series, color);
    }
    if (lv_chart_get_point_count(obj) != UI_DEMO_POINTS) lv_chart_set_point_count(obj, UI_DEMO_POINTS);
    for (unsigned i = 0; i < UI_DEMO_POINTS; ++i)
        lv_chart_set_next_value(obj, series, ui_demo_history[group][i]);
}

/* All pages and component instances share one clock. LVGL owns the objects
 * and notifies us when a page is closed, even if its creation failed. */
typedef struct ui_demo_item {
    lv_obj_t *obj;
    struct ui_demo_item *next;
} ui_demo_item_t;
static ui_demo_item_t *ui_demo_items;
static lv_timer_t *ui_demo_timer;
static unsigned ui_demo_group;

static int32_t ui_demo_value(int32_t lo, int32_t hi, unsigned group)
{
    return (int32_t)(lo + ((int64_t)hi - lo) * ui_demo_history[group][UI_DEMO_POINTS - 1] / 100);
}

static void ui_demo_apply(lv_obj_t *obj, unsigned group)
{
    if (lv_obj_check_type(obj, &lv_list_class)) ui_demo_apply_list(obj, group);
    else if (lv_obj_check_type(obj, &lv_table_class)) ui_demo_apply_table(obj, group);
    else if (lv_obj_check_type(obj, &lv_chart_class)) ui_demo_apply_chart(obj, group);
    else if (lv_obj_check_type(obj, &lv_bar_class)) {
        int32_t value = ui_demo_value(lv_bar_get_min_value(obj), lv_bar_get_max_value(obj), group);
        lv_bar_set_value(obj, value, LV_ANIM_OFF);
    } else if (lv_obj_check_type(obj, &lv_arc_class)) {
        int32_t value = ui_demo_value(lv_arc_get_min_value(obj), lv_arc_get_max_value(obj), group);
        lv_arc_set_value(obj, value);
        lv_obj_t *label = lv_obj_get_child(obj, 0);
        if (label && lv_obj_check_type(label, &lv_label_class))
            lv_label_set_text_fmt(label, "%d", (int)value);
    } else if (lv_obj_check_type(obj, &lv_led_class)) {
        lv_led_set_color(obj, lv_color_hex(ui_demo_colors[group]));
        lv_led_on(obj);
    } else {
        /* Scale and meter have no shared value API in LVGL 8 and 9. */
        lv_obj_t *label = lv_obj_get_child(obj, 0);
        if (!label) {
            label = lv_label_create(obj);
            if (!label) return;
            lv_obj_set_style_text_font(label, &ui_project_font, 0);
#if LVGL_VERSION_MAJOR == 8
            /* Leave the meter's central pivot visible. */
            lv_obj_align(label, LV_ALIGN_BOTTOM_MID, 0, 0);
#else
            /* The default scale draws its ticks along the top edge. */
            lv_obj_align(label, LV_ALIGN_TOP_MID, 0, lv_font_get_line_height(&ui_project_font) + 8);
#endif
        }
        if (!lv_obj_check_type(label, &lv_label_class)) return;
        lv_obj_set_style_text_color(label, lv_color_hex(ui_demo_colors[group]), 0);
        lv_label_set_text_static(label, ui_demo_values[group][1]);
    }
}

static void ui_demo_tick(lv_timer_t *timer)
{
    (void)timer;
    ui_demo_group = (ui_demo_group + 1) % UI_DEMO_GROUPS;
    for (ui_demo_item_t *item = ui_demo_items; item; item = item->next)
        ui_demo_apply(item->obj, ui_demo_group);
}

static void ui_demo_detach(lv_event_t *event)
{
    ui_demo_item_t *item = lv_event_get_user_data(event);
    ui_demo_item_t **link = &ui_demo_items;
    while (*link && *link != item) link = &(*link)->next;
    if (!*link) return;
    *link = item->next;
    free(item);
    if (!ui_demo_items && ui_demo_timer) {
#if LVGL_VERSION_MAJOR == 8
        lv_timer_del(ui_demo_timer);
#else
        lv_timer_delete(ui_demo_timer);
#endif
        ui_demo_timer = NULL;
        ui_demo_group = 0;
    }
}

void ui_sim_demo_attach(lv_obj_t *obj)
{
    if (!obj) return;
    ui_demo_item_t *item = malloc(sizeof(*item));
    if (!item) return;
    item->obj = obj;
    item->next = ui_demo_items;
    if (!lv_obj_add_event_cb(obj, ui_demo_detach, LV_EVENT_DELETE, item)) {
        free(item);
        return;
    }
    ui_demo_items = item;
    ui_demo_apply(obj, ui_demo_group);
    if (!ui_demo_timer) ui_demo_timer = lv_timer_create(ui_demo_tick, 3000, NULL);
}

#ifdef UI_SIM_HAS_SERIES
/* Explicit wizard selections supersede automatic demo content for this widget.
 * Each property has its own period; pages and component instances share a clock. */
typedef struct {
    lv_obj_t *obj;
    const ui_demo_series_t *series;
    lv_timer_t *timer;
    unsigned list_rows;
} ui_series_item_t;
static unsigned ui_series_count;
static uint32_t ui_series_epoch;

static void ui_series_show(lv_obj_t *obj, bool visible)
{
    if (!visible) lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
#if LVGL_VERSION_MAJOR == 8
    else lv_obj_clear_flag(obj, LV_OBJ_FLAG_HIDDEN);
#else
    else lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
#endif
}

static void ui_series_list(ui_series_item_t *item, const ui_demo_frame_t *frame)
{
    lv_obj_t *obj = item->obj;
#if LVGL_VERSION_MAJOR == 8
    unsigned count = lv_obj_get_child_cnt(obj);
#else
    unsigned count = lv_obj_get_child_count(obj);
#endif
    /* Never clean or replace children added by the project. */
    if (count != item->list_rows) return;
    if (!count) lv_obj_set_flex_flow(obj, LV_FLEX_FLOW_COLUMN);
    while (item->list_rows < frame->count) {
        lv_obj_t *row = lv_label_create(obj);
        if (!row) return;
        lv_obj_set_width(row, LV_PCT(100));
        lv_obj_set_style_pad_all(row, 4, 0);
        ++item->list_rows;
    }
    for (unsigned i = 0; i < item->list_rows; ++i) {
        lv_obj_t *row = lv_obj_get_child(obj, i);
        if (!row || !lv_obj_check_type(row, &lv_label_class)) return;
        ui_series_show(row, i < frame->count);
        if (i < frame->count) lv_label_set_text_static(row, frame->cells[i]);
    }
}

static void ui_series_table(lv_obj_t *obj, const ui_demo_frame_t *frame)
{
    int width = lv_obj_get_content_width(obj) / (int)frame->columns;
    ui_demo_table_size(obj, frame->count, frame->columns);
#if LVGL_VERSION_MAJOR == 8
    if (width > 0) for (unsigned c = 0; c < frame->columns; ++c) lv_table_set_col_width(obj, c, width);
#else
    if (width > 0) for (unsigned c = 0; c < frame->columns; ++c) lv_table_set_column_width(obj, c, width);
#endif
    for (unsigned r = 0; r < frame->count; ++r)
        for (unsigned c = 0; c < frame->columns; ++c)
            lv_table_set_cell_value(obj, r, c, frame->cells[r * frame->columns + c]);
}

static void ui_series_chart(lv_obj_t *obj, const ui_demo_series_t *series, const ui_demo_frame_t *frame)
{
    lv_chart_series_t *line = lv_chart_get_series_next(obj, NULL);
    if (!line) {
        lv_chart_set_type(obj, LV_CHART_TYPE_LINE);
        line = lv_chart_add_series(obj, lv_color_hex(0x3478C9), LV_CHART_AXIS_PRIMARY_Y);
        if (!line) return;
    }
#if LVGL_VERSION_MAJOR == 8
    lv_chart_set_range(obj, LV_CHART_AXIS_PRIMARY_Y, series->minimum, series->maximum);
#else
    lv_chart_set_axis_range(obj, LV_CHART_AXIS_PRIMARY_Y, series->minimum, series->maximum);
#endif
    if (lv_chart_get_point_count(obj) != frame->count) lv_chart_set_point_count(obj, frame->count);
    for (unsigned i = 0; i < frame->count; ++i) lv_chart_set_next_value(obj, line, frame->samples[i]);
}

static void ui_series_apply(ui_series_item_t *item, const ui_demo_frame_t *frame)
{
    lv_obj_t *obj = item->obj;
    const ui_demo_series_t *series = item->series;
    switch (series->channel) {
    case UI_SERIES_LABEL: lv_label_set_text_static(obj, frame->text); break;
    case UI_SERIES_BUTTON: {
        lv_obj_t *label = lv_obj_get_child(obj, 0);
        if (!label) {
            label = lv_label_create(obj);
            if (label) lv_obj_center(label);
        }
        if (label && lv_obj_check_type(label, &lv_label_class)) lv_label_set_text_static(label, frame->text);
        break;
    }
    case UI_SERIES_CHECKBOX: lv_checkbox_set_text(obj, frame->text); break;
    case UI_SERIES_DROPDOWN: lv_dropdown_set_options(obj, frame->text); break;
    case UI_SERIES_ROLLER: lv_roller_set_options(obj, frame->text, LV_ROLLER_MODE_NORMAL); break;
    case UI_SERIES_TEXTAREA: lv_textarea_set_text(obj, frame->text); break;
    case UI_SERIES_SLIDER: lv_slider_set_value(obj, frame->number, LV_ANIM_OFF); break;
    case UI_SERIES_BAR: lv_bar_set_value(obj, frame->number, LV_ANIM_OFF); break;
    case UI_SERIES_SPINBOX: lv_spinbox_set_value(obj, frame->number); break;
    case UI_SERIES_ARC: {
        lv_arc_set_value(obj, frame->number);
        lv_obj_t *label = lv_obj_get_child(obj, 0);
        if (label && lv_obj_check_type(label, &lv_label_class))
            lv_label_set_text_fmt(label, "%d", (int)lv_arc_get_value(obj));
        break;
    }
    case UI_SERIES_CHECKED:
    case UI_SERIES_ENABLED: {
        bool checked = series->channel == UI_SERIES_CHECKED;
        lv_state_t state = checked ? LV_STATE_CHECKED : LV_STATE_DISABLED;
        if (checked ? frame->number : !frame->number) lv_obj_add_state(obj, state);
#if LVGL_VERSION_MAJOR == 8
        else lv_obj_clear_state(obj, state);
#else
        else lv_obj_remove_state(obj, state);
#endif
        break;
    }
    case UI_SERIES_VISIBLE: ui_series_show(obj, frame->number != 0); break;
    case UI_SERIES_BG_COLOR:
        lv_obj_set_style_bg_color(obj, lv_color_hex(frame->number), LV_PART_MAIN);
        lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
        break;
    case UI_SERIES_TEXT_COLOR: lv_obj_set_style_text_color(obj, lv_color_hex(frame->number), LV_PART_MAIN); break;
    case UI_SERIES_LIST: ui_series_list(item, frame); break;
    case UI_SERIES_TABLE: ui_series_table(obj, frame); break;
    case UI_SERIES_CHART: ui_series_chart(obj, series, frame); break;
    }
}

static void ui_series_tick(lv_timer_t *timer)
{
#if LVGL_VERSION_MAJOR == 8
    ui_series_item_t *item = timer->user_data;
#else
    ui_series_item_t *item = lv_timer_get_user_data(timer);
#endif
    const ui_demo_series_t *series = item->series;
    uint32_t elapsed = lv_tick_elaps(ui_series_epoch);
    /* Account for delayed frames without accumulating drift. Set the timer
     * before applying the value, as a value-changed event may close the page. */
    lv_timer_set_period(timer, series->period - elapsed % series->period);
    ui_series_apply(item, &series->frames[(elapsed / series->period) % series->count]);
}

static void ui_series_release(ui_series_item_t *item)
{
#if LVGL_VERSION_MAJOR == 8
    lv_timer_del(item->timer);
#else
    lv_timer_delete(item->timer);
#endif
    free(item);
}

static void ui_series_detach(lv_event_t *event)
{
    ui_series_release(lv_event_get_user_data(event));
    --ui_series_count;
}

void ui_sim_series_attach(lv_obj_t *obj, unsigned first, unsigned end)
{
    if (!obj || end > sizeof(ui_demo_series) / sizeof(*ui_demo_series)) return;
    for (unsigned i = first; i < end; ++i) {
        ui_series_item_t *item = calloc(1, sizeof(*item));
        if (!item) return;
        item->obj = obj;
        item->series = &ui_demo_series[i];
        item->timer = lv_timer_create(ui_series_tick, item->series->period, item);
        if (!item->timer) { free(item); return; }
        if (!lv_obj_add_event_cb(obj, ui_series_detach, LV_EVENT_DELETE, item)) {
            ui_series_release(item);
            return;
        }
        if (!ui_series_count++) ui_series_epoch = lv_tick_get();
        /* First frame follows component props and initial device bindings. */
        lv_timer_ready(item->timer);
    }
}
#endif

#endif
