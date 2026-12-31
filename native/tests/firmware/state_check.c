#include "studio_ui.h"

#include <math.h>
#undef NDEBUG
#include <assert.h>
#include <string.h>

/* Runs against the project of data_tests.cpp: data points of every type,
   every bound property, and every control that reports what the user did. */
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
    lv_obj_t *button = lv_obj_get_child(page, 0);
    lv_obj_t *label = lv_obj_get_child(button, 0);
    lv_obj_t *slider = lv_obj_get_child(page, 2);
    const lv_color_t original = lv_obj_get_style_bg_color(button, 0);
    assert(!strcmp(lv_label_get_text(label), "Idle"));
    for (int i = 1; i <= 5; ++i) {
        assert(studio_data_set(STUDIO_DATA_MODE, i) == STUDIO_OK);
        assert(studio_process() == STUDIO_OK);
        assert(!strcmp(lv_label_get_text(label), i >= 2 && i <= 4 ? "运行" : "Idle"));
        lv_color_t color = lv_obj_get_style_bg_color(button, 0);
        lv_color_t expected = i >= 2 && i <= 4 ? lv_color_hex(0xff0000) : original;
        assert(!memcmp(&color, &expected, sizeof color));
        const unsigned before = flushes;
        lv_refr_now(display);
        if (i == 3 || i == 4) assert(flushes == before);
        assert(pixels[8 * STUDIO_WIDTH + 148] == (i == 1 ? 0x07e0 : 0xf800));
    }
    lv_obj_add_state(button, LV_STATE_PRESSED);
    lv_obj_add_state(slider, LV_STATE_PRESSED);
    assert(studio_data_set(STUDIO_DATA_TEMPERATURE, 76) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(lv_slider_get_value(slider) != 76);
    assert(studio_data_set(STUDIO_DATA_DOOR, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(lv_slider_get_value(slider) == 76);
    assert(!lv_obj_has_state(button, LV_STATE_PRESSED));
    assert(lv_obj_has_state(button, LV_STATE_DISABLED));
    assert(!lv_obj_has_flag(button, LV_OBJ_FLAG_CLICKABLE));
    send(button, LV_EVENT_CLICKED);
    assert(studio_process() == STUDIO_OK && studio_stack_size() == 1);
    assert(studio_data_set(STUDIO_DATA_DOOR, 1) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK && lv_obj_has_flag(button, LV_OBJ_FLAG_CLICKABLE));
    send(button, LV_EVENT_CLICKED);
    assert(studio_process() == STUDIO_OK && studio_stack_size() == 2);
    assert(studio_data_set(STUDIO_DATA_MODE, 3) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(!strcmp(lv_label_get_text(label), "运行"));
    assert(studio_stop() == STUDIO_OK);
    return 0;
}
