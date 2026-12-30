#include "studio_ui.h"

#undef NDEBUG
#include <assert.h>

static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
typedef lv_img_dsc_t image_t;
#define image_source lv_img_get_src
#define BYTES_PER_PIXEL 3
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
typedef lv_image_dsc_t image_t;
#define image_source lv_image_get_src
#define BYTES_PER_PIXEL 4
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    lv_display_flush_ready(display);
}
#endif

static void check_pixel(const uint8_t *p, uint8_t r, uint8_t g, uint8_t b, uint8_t alpha) {
#if LVGL_VERSION_MAJOR == 8
    const uint16_t rgb565 = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3);
    assert(p[0] == (rgb565 & 255) && p[1] == (rgb565 >> 8) && p[2] == alpha);
#else
    assert(p[0] == b && p[1] == g && p[2] == r && p[3] == alpha);
#endif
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
    const image_t *fast = image_source(lv_obj_get_child(page, 0));
    const image_t *slow = image_source(lv_obj_get_child(page, 1));
    const image_t *still = image_source(lv_obj_get_child(page, 2));
    const uint8_t *start = fast->data;
    const unsigned stride = 41 * 17 * 2;
    assert(fast != slow && start == slow->data && fast->data_size == stride);
#if LVGL_VERSION_MAJOR == 8
    assert(fast->header.cf == LV_IMG_CF_TRUE_COLOR && still->header.cf == LV_IMG_CF_TRUE_COLOR_ALPHA);
#else
    assert(fast->header.cf == LV_COLOR_FORMAT_RGB565 && fast->header.stride == 82);
    assert(still->header.cf == LV_COLOR_FORMAT_ARGB8888 && still->header.stride == 128);
#endif
    assert(still->data_size == 32 * 48 * BYTES_PER_PIXEL);
    /* Inspect every source byte, including boundaries between literal rows
       and frames. A terminator or padding byte here would shift the image. */
    for (unsigned i = 0; i < 32 * 48; ++i)
        check_pixel(still->data + i * BYTES_PER_PIXEL, i * 4, i * 4 + 1, i * 4 + 2, i * 4 + 3);
    const uint16_t colors[] = {0xf800, 0x07e0, 0x001f};
    for (int frame = 0; frame < 3; ++frame)
        for (unsigned i = 0; i < 41 * 17; ++i) {
            const uint8_t *pixel = start + frame * stride + i * 2;
            assert((pixel[0] | (pixel[1] << 8)) == colors[frame]);
        }
    const unsigned samples[] = {0, 79, 80, 160, 240, 480, 650};
    unsigned elapsed = 0;
    for (unsigned i = 0; i < sizeof samples / sizeof *samples; ++i) {
        lv_tick_inc(samples[i] - elapsed);
        elapsed = samples[i];
        lv_timer_handler();
        lv_refr_now(display);
        const unsigned a = elapsed / 80 % 3, b = elapsed / 160 % 3;
        assert(fast->data == start + a * stride && slow->data == start + b * stride);
        assert(pixels[0] == colors[a] && pixels[41] == colors[b]);
    }
    /* At t=650 both sequences have 10 ms into a frame. Parent timers
       must freeze while the child is visible, then resume without a jump. */
    assert(studio_post(STUDIO_PUSH, studio_page_index("child")) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    const uint8_t *frozen = fast->data, *other = slow->data;
    lv_tick_inc(320);
    lv_timer_handler();
    assert(fast->data == frozen && slow->data == other);
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(page == lv_obj_get_child(host, 0));
    lv_tick_inc(69);
    lv_timer_handler();
    assert(fast->data == frozen && slow->data == other);
    lv_tick_inc(1);
    lv_timer_handler();
    assert(fast->data == start && slow->data == other);
    assert(studio_stop() == STUDIO_OK);
    lv_tick_inc(500);
    lv_timer_handler();
    assert(studio_start(host, NULL) == STUDIO_OK);
    lv_refr_now(display);
    assert(pixels[0] == colors[0] && pixels[41] == colors[0]);
    assert(studio_stop() == STUDIO_OK);
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    return 0;
}
