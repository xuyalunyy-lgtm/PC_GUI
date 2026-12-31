/* A floating viewport keeps the list layout independent of the number
 * of rows. LVGL handles scrolling; only rows entering the viewport need
 * new text. Each label borrows a fixed slot in the list's text block. */
#ifndef STUDIO_WIDGET_ROWS_H
#define STUDIO_WIDGET_ROWS_H

/* UI thread. Copy the text of one row, with its terminator, into text
 * (capacity bytes). False shows the row empty. */
typedef bool (*studio_row_text_t)(void *context, uint32_t row, char *text, uint16_t capacity);

typedef struct {
    studio_row_text_t text;
    void *context;
    uint32_t count;     /* rows the application has */
    int32_t chosen;     /* the row the user chose, -1 for none */
    int32_t first;      /* the row the first row object shows */
    uint16_t slots;     /* row objects */
    uint16_t pitch;     /* height of a row and of the gap below it */
    uint16_t gap;
    uint16_t row_bytes; /* capacity of one text */
    char texts[1];      /* slots * row_bytes */
} studio_row_window_t;

static void studio_rows_event(lv_event_t *event);

static inline studio_row_window_t *studio_rows_of(lv_obj_t *list) {
#if LVGL_VERSION_MAJOR == 8
    /* Independent of LV_USE_USER_DATA. */
    return (studio_row_window_t *)lv_obj_get_event_user_data(list, studio_rows_event);
#else
    return (studio_row_window_t *)lv_obj_get_user_data(list);
#endif
}

static inline void studio_rows_state(lv_obj_t *obj, lv_state_t state, bool on) {
    if (on)
        lv_obj_add_state(obj, state);
    else {
#if LVGL_VERSION_MAJOR == 8
        lv_obj_clear_state(obj, state);
#else
        lv_obj_remove_state(obj, state);
#endif
    }
}

static inline void studio_rows_flag(lv_obj_t *obj, lv_obj_flag_t flag, bool on) {
    if (on)
        lv_obj_add_flag(obj, flag);
    else {
#if LVGL_VERSION_MAJOR == 8
        lv_obj_clear_flag(obj, flag);
#else
        lv_obj_remove_flag(obj, flag);
#endif
    }
}

/* A row object shows another row. */
static void studio_rows_bind(studio_row_window_t *rows, lv_obj_t *item, int32_t row, bool recycled) {
    if ((uint32_t)row >= rows->count) {
        lv_obj_add_flag(item, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    lv_obj_t *label = lv_obj_get_child(item, 0);
    char *text = lv_label_get_text(label); /* the buffer of this row object */
    if (!rows->text || !rows->text(rows->context, (uint32_t)row, text, rows->row_bytes))
        text[0] = 0;
    text[rows->row_bytes - 1] = 0;
    /* The same buffer with other bytes: measured and drawn again. */
    lv_label_set_text_static(label, text);
    studio_rows_state(item, LV_STATE_CHECKED, row == rows->chosen);
    /* LVGL 8 leaves the row under the finger pressed while it is dragged.
       Another row must not inherit that. */
    if (recycled)
        studio_rows_state(item, LV_STATE_PRESSED, false);
    studio_rows_flag(item, LV_OBJ_FLAG_HIDDEN, false);
}

/* The window follows the scroll position. */
static void studio_rows_place(lv_obj_t *list, studio_row_window_t *rows, bool reload) {
    lv_obj_t *mover = lv_obj_get_child(list, 0);
    lv_obj_t *strip = lv_obj_get_child(mover, 0);
    const int32_t top = lv_obj_get_scroll_y(list);
    const int32_t last = (int32_t)rows->count - rows->slots; /* the window stays inside the rows */
    int32_t first = top > 0 ? top / rows->pitch : 0;
    if (first > last)
        first = last > 0 ? last : 0;
    const int32_t delta = first - rows->first;
    if (reload || delta >= rows->slots || -delta >= rows->slots) {
        for (int32_t n = 0; n < rows->slots; n++)
            studio_rows_bind(rows, lv_obj_get_child(strip, n), first + n, !reload);
    } else if (delta > 0) {
        for (int32_t n = 0; n < delta; n++) {
            lv_obj_t *item = lv_obj_get_child(strip, 0);
            lv_obj_move_to_index(item, -1);
            studio_rows_bind(rows, item, rows->first + rows->slots + n, true);
        }
    } else {
        for (int32_t n = 1; n <= -delta; n++) {
            lv_obj_t *item = lv_obj_get_child(strip, -1);
            lv_obj_move_to_index(item, 0);
            studio_rows_bind(rows, item, rows->first - n, true);
        }
    }
    rows->first = first;
    lv_obj_set_y(mover, (lv_coord_t)(first * rows->pitch - top));
}

static void studio_rows_select(lv_event_t *event) {
    lv_obj_t *item = (lv_obj_t *)lv_event_get_user_data(event);
    lv_obj_t *strip = lv_obj_get_parent(item);
    lv_obj_t *list = lv_obj_get_parent(lv_obj_get_parent(strip));
    studio_row_window_t *rows = studio_rows_of(list);
    const int32_t row = rows->first + (int32_t)lv_obj_get_index(item);
    if ((uint32_t)row >= rows->count || row == rows->chosen)
        return;
    rows->chosen = row;
    for (int32_t slot = 0; slot < rows->slots; slot++) {
        lv_obj_t *other = lv_obj_get_child(strip, slot);
        studio_rows_state(other, LV_STATE_CHECKED, other == item);
    }
#if LVGL_VERSION_MAJOR == 8
    lv_event_send(list, LV_EVENT_VALUE_CHANGED, item);
#else
    lv_obj_send_event(list, LV_EVENT_VALUE_CHANGED, item);
#endif
}

static void studio_rows_event(lv_event_t *event) {
    studio_row_window_t *rows = (studio_row_window_t *)lv_event_get_user_data(event);
    const lv_event_code_t code = lv_event_get_code(event);
    if (code == LV_EVENT_SCROLL)
        studio_rows_place(lv_event_get_target(event), rows, false);
    else if (code == LV_EVENT_GET_SELF_SIZE) {
        lv_point_t *size = (lv_point_t *)lv_event_get_param(event);
        if (rows->count)
            size->y = (lv_coord_t)(rows->count * rows->pitch - rows->gap);
    } else if (code == LV_EVENT_DELETE) {
#if LVGL_VERSION_MAJOR == 8
        lv_mem_free(rows);
#else
        lv_free(rows);
#endif
    }
}

/* How many rows the coordinates of this LVGL build can scroll over. */
static inline uint32_t studio_rows_limit(const studio_row_window_t *rows, uint32_t count) {
    const uint32_t limit = (sizeof(lv_coord_t) < 4 ? 32767u : INT32_MAX) / rows->pitch;
    return count > limit ? limit : count;
}

/* The application has other rows now. The viewport stays, bounded by the
 * new end; the chosen row stays chosen while it exists. Only the rows of
 * the window are asked for. */
static inline void studio_rows_changed(lv_obj_t *list, uint32_t count) {
    studio_row_window_t *rows = studio_rows_of(list);
    rows->count = studio_rows_limit(rows, count);
    if (rows->chosen >= (int32_t)rows->count)
        rows->chosen = -1;
    /* Not further down than the new end. (lv_obj_readjust_scroll is not
       enough with 16-bit coordinates: without real children LVGL 8 reports
       a scroll range of at least LV_COORD_MIN = -8191.) */
    const int32_t end = (int32_t)(rows->count * rows->pitch) - rows->gap - lv_obj_get_content_height(list);
    if (lv_obj_get_scroll_y(list) > (end > 0 ? end : 0))
        lv_obj_scroll_to_y(list, (lv_coord_t)(end > 0 ? end : 0), LV_ANIM_OFF);
    studio_rows_place(list, rows, true);
    lv_obj_invalidate(list);
}

static inline int32_t studio_rows_chosen(lv_obj_t *list) { return studio_rows_of(list)->chosen; }

static lv_obj_t *studio_rows_slot(lv_obj_t *strip, lv_color_t ink) {
#if LVGL_VERSION_MAJOR == 8
    lv_obj_t *item = lv_list_add_btn(strip, NULL, "");
#else
    lv_obj_t *item = lv_list_add_button(strip, NULL, "");
#endif
    if (!item)
        return NULL;
    /* As studio_fill_rows. */
    lv_obj_set_size(item, lv_pct(100), LV_SIZE_CONTENT);
    lv_obj_set_style_pad_all(item, 5, 0);
    studio_button_states(item, LV_PART_MAIN, ink);
    lv_obj_add_event_cb(item, studio_rows_select, LV_EVENT_CLICKED, item);
    return item;
}

static inline lv_obj_t *studio_rows_create(lv_obj_t *parent, int x, int y, int w, int h, uint32_t bg, uint32_t fg,
                                           int radius, int opacity, const lv_font_t *font, uint16_t row_bytes,
                                           studio_row_text_t text, void *context, uint32_t count, int32_t chosen) {
    const lv_color_t ink = lv_color_hex(fg);
    /* The list itself as the product makes it; its one designed row goes. */
    lv_obj_t *list = studio_create_control(parent, STUDIO_WIDGET_LIST, x, y, w, h, bg, fg, radius, opacity, font, " ",
                                           0, 0, 100);
    if (!list)
        return NULL;
    lv_obj_clean(list);
    const int32_t gap = lv_obj_get_style_pad_row(list, 0);
    /* The list has nothing to lay out any more: without this LVGL runs its
       flex layout after every move of the mover. */
    lv_obj_set_style_layout(list, 0, 0);
    lv_obj_t *mover = lv_obj_create(list);
    lv_obj_t *strip = mover ? lv_list_create(mover) : NULL;
    if (!strip)
        goto fail;
    lv_obj_remove_style_all(mover);
    lv_obj_set_size(mover, lv_pct(100), LV_SIZE_CONTENT);
    studio_rows_flag(mover, LV_OBJ_FLAG_SCROLLABLE, false);
    studio_rows_flag(mover, LV_OBJ_FLAG_CLICKABLE, false);
    lv_obj_add_flag(mover, LV_OBJ_FLAG_FLOATING);
    lv_obj_remove_style_all(strip);
    lv_obj_set_flex_flow(strip, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(strip, (lv_coord_t)gap, 0);
    lv_obj_set_size(strip, lv_pct(100), LV_SIZE_CONTENT);
    studio_rows_flag(strip, LV_OBJ_FLAG_SCROLLABLE, false);
    studio_rows_flag(strip, LV_OBJ_FLAG_CLICKABLE, false);
    lv_obj_t *item = studio_rows_slot(strip, ink);
    if (!item)
        goto fail;
    lv_obj_update_layout(list);
    const int32_t pitch = lv_obj_get_height(item) + gap;
    if (pitch < 1 || pitch > UINT16_MAX || row_bytes < 2)
        goto fail;
    const int32_t slots = lv_obj_get_content_height(list) / pitch + 2;
    if (slots < 2 || slots > UINT16_MAX)
        goto fail;
    /* A fixed height: nothing to measure when the mover moves. */
    lv_obj_set_height(mover, (lv_coord_t)(slots * pitch));
    const size_t size = sizeof(studio_row_window_t) + (size_t)slots * row_bytes;
#if LVGL_VERSION_MAJOR == 8
    studio_row_window_t *rows = (studio_row_window_t *)lv_mem_alloc(size);
#else
    studio_row_window_t *rows = (studio_row_window_t *)lv_malloc(size);
#endif
    if (!rows)
        goto fail;
    memset(rows, 0, size);
    rows->text = text;
    rows->context = context;
    rows->slots = (uint16_t)slots;
    rows->pitch = (uint16_t)pitch;
    rows->gap = (uint16_t)gap;
    rows->row_bytes = row_bytes;
    rows->count = studio_rows_limit(rows, count);
    rows->chosen = chosen >= 0 && (uint32_t)chosen < rows->count ? chosen : -1;
    /* From here on the list owns the block: LV_EVENT_DELETE frees it. */
    lv_obj_add_event_cb(list, studio_rows_event, LV_EVENT_ALL, rows);
#if LVGL_VERSION_MAJOR != 8
    lv_obj_set_user_data(list, rows);
#endif
    for (int32_t slot = 0; slot < slots; slot++) {
        if (slot && !(item = studio_rows_slot(strip, ink)))
            goto fail;
        lv_label_set_text_static(lv_obj_get_child(item, 0), rows->texts + (size_t)slot * row_bytes);
    }
    studio_rows_place(list, rows, true);
    return list;
fail:
#if LVGL_VERSION_MAJOR == 8
    lv_obj_del(list);
#else
    lv_obj_delete(list);
#endif
    return NULL;
}

#endif
