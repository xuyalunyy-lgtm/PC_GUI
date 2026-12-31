#include "studio_ui.h"

#include <math.h>
#undef NDEBUG
#include <assert.h>
#include <string.h>

#include <stdio.h>
static unsigned flushes;
static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
#define send(obj, code) lv_event_send(obj, code, NULL)
#define clear_state lv_obj_clear_state
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    ++flushes;
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
#define send(obj, code) lv_obj_send_event(obj, code, NULL)
#define clear_state lv_obj_remove_state
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    ++flushes;
    (void)area;
    (void)data;
    lv_display_flush_ready(display);
}
#endif

#if LVGL_VERSION_MAJOR == 8
#define MAX_ROWS 910
#define children lv_obj_get_child_cnt
#else
#define MAX_ROWS 10000
#define children lv_obj_get_child_count
#endif

static uint32_t total, reads;
static int32_t selected = -1;
static bool ready = true;

static bool row(void *context, uint32_t index, char *text, size_t capacity) {
    assert(context == &total && index < total && capacity == 32);
    ++reads;
    if (!ready)
        return false;
    snprintf(text, capacity, "song %lu", (unsigned long)index);
    return true;
}

static void pick(void *ctx, const studio_event_t *event) {
    (void)ctx;
    selected = event->value;
    // Event handlers can rebind the source and coalesce several updates.
    assert(studio_rows_source(STUDIO_DATA_SONGS, row, &total) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_SONGS, (int32_t)total - 1) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_SONGS, (int32_t)total) == STUDIO_OK);
}

static void change(uint32_t count) {
    total = count;
    reads = 0;
    assert(studio_data_set(STUDIO_DATA_SONGS, (int32_t)count) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
}

static const char *label(lv_obj_t *strip, int i) {
    return lv_label_get_text(lv_obj_get_child(lv_obj_get_child(strip, i), 0));
}

int main(void) {
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_t buffer;
    lv_disp_drv_t driver;
    lv_disp_draw_buf_init(&buffer, pixels, NULL, STUDIO_WIDTH * STUDIO_HEIGHT);
    lv_disp_drv_init(&driver);
    driver.hor_res = STUDIO_WIDTH;
    driver.ver_res = STUDIO_HEIGHT;
    driver.full_refresh = true;
    driver.draw_buf = &buffer;
    driver.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&driver);
    lv_obj_t *host = lv_disp_get_scr_act(display);
#else
    lv_display_t *display = lv_display_create(STUDIO_WIDTH, STUDIO_HEIGHT);
    lv_display_set_buffers(display, pixels, NULL, sizeof pixels, LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *host = lv_display_get_screen_active(display);
#endif
    assert(studio_start(host, NULL) == STUDIO_OK);
    lv_obj_t *page = lv_obj_get_child(host, 0);
    lv_obj_t *list = lv_obj_get_child(page, 0);
    lv_obj_t *strip = lv_obj_get_child(lv_obj_get_child(list, 0), 0);
    assert(!strcmp(label(strip, 0), "One"));
    lv_refr_now(display);
    assert(flushes);
    for (int y = 0; y < 106; ++y)
        for (int x = 0; x < 140; ++x)
            assert(pixels[y * STUDIO_WIDTH + x] == pixels[y * STUDIO_WIDTH + x + 160]);
    const uint32_t slots = children(strip);
    assert(slots >= 3 && slots <= 6);
    assert(studio_rows_source(STUDIO_DATA_DOOR, row, &total) == STUDIO_INVALID);
    const studio_data_info_t *info = studio_data_info(STUDIO_DATA_SONGS);
    assert(info && info->type == STUDIO_TYPE_ROWS && info->minimum == 0 && info->maximum == MAX_ROWS);
    assert(studio_rows_source(STUDIO_DATA_SONGS, row, &total) == STUDIO_OK);
    assert(studio_on(STUDIO_EVENT_PICK, pick, NULL) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_SONGS, MAX_ROWS + 1) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_SONGS, -1) == STUDIO_INVALID);
    change(0);
    assert(!reads && lv_obj_has_flag(lv_obj_get_child(strip, 0), LV_OBJ_FLAG_HIDDEN));
    change(1);
    assert(reads == 1 && !strcmp(label(strip, 0), "song 0"));
    change(3);
    lv_obj_update_layout(list);
    assert(reads == 3 && lv_obj_get_scroll_bottom(list) == 0);
    change(4);
    lv_obj_update_layout(list);
    assert(reads == 4 && lv_obj_get_scroll_bottom(list) > 0);
    change(MAX_ROWS);
    lv_obj_update_layout(list);
    assert(reads == slots);
    reads = 0;
    for (int i = 1; i < 80; ++i)
        lv_obj_scroll_to_y(list, (lv_coord_t)(36 * i), LV_ANIM_OFF);
    assert(reads == 79 && !strcmp(label(strip, 0), "song 79"));
    const int32_t end = lv_obj_get_scroll_y(list) + lv_obj_get_scroll_bottom(list);
    lv_obj_scroll_to_y(list, (lv_coord_t)end, LV_ANIM_OFF);
    lv_obj_update_layout(list);
    assert(children(strip) == slots);
    lv_obj_t *last = lv_obj_get_child(strip, (int32_t)slots - 1);
    send(last, LV_EVENT_CLICKED);
    assert(selected == MAX_ROWS - 1);
    reads = 0;
    assert(studio_process() == STUDIO_OK && reads == slots);
    ready = false;
    change(MAX_ROWS);
    assert(reads == slots && !*label(strip, (int)slots - 1));
    ready = true;
    change(MAX_ROWS);
    char expected[32];
    snprintf(expected, sizeof expected, "song %d", MAX_ROWS - 1);
    assert(!strcmp(label(strip, (int)slots - 1), expected));
    assert(lv_obj_has_state(last, LV_STATE_CHECKED) && lv_obj_get_scroll_y(list) == end);
    change(1);
    lv_obj_update_layout(list);
    assert(lv_obj_get_scroll_y(list) == 0 && !strcmp(label(strip, 0), "song 0"));
    assert(studio_rows_source(STUDIO_DATA_SONGS, NULL, NULL) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK && !strcmp(label(strip, 0), "One"));
    assert(studio_stop() == STUDIO_OK);
    return 0;
}
