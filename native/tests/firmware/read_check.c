#include "core/studio_features.h"
#include "studio_ui.h"
#include "assets/studio_assets.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <string.h>

/* Runs against the sequence fixture exported for a board that reads its
 * images from storage. The working directory is the fixture's firmware. */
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

static FILE *file;
static int context;
static unsigned reads, bytes_read;
static unsigned fail_from = ~0u; /* index of the first read that fails */
static bool partial_failure;
static unsigned header_byte = 12;
#ifdef TEST_STUDIO_PACKED
static bool corrupt;
#endif
static bool foreign; /* the flash holds the file of another export */
static const void *last_buffer;

#ifdef TEST_STUDIO_STAGING
static size_t reject_size, last_size;
static unsigned errors;
#if LVGL_VERSION_MAJOR == 8
#define real_alloc __real_lv_mem_alloc
#define wrap_alloc __wrap_lv_mem_alloc
#else
#define real_alloc __real_lv_malloc
#define wrap_alloc __wrap_lv_malloc
#endif
void *real_alloc(size_t size);
void *wrap_alloc(size_t size) {
    if (reject_size && size == reject_size) {
        reject_size = 0;
        return NULL;
    }
    return real_alloc(size);
}
static void log_line(void *user, studio_log_level_t level, const char *message) {
    assert(user == &context);
    if (level == STUDIO_LOG_ERROR && strstr(message, "asset read failed at offset "))
        ++errors;
}
#endif

static bool read_asset(void *user, uint32_t offset, void *buffer, uint32_t size) {
    assert(user == &context && size && offset <= STUDIO_ASSET_BYTES && size <= STUDIO_ASSET_BYTES - offset);
    last_buffer = buffer;
#ifdef TEST_STUDIO_STAGING
    last_size = size;
#endif
    if (reads++ >= fail_from) {
        if (partial_failure) {
            assert(!fseek(file, (long)offset, SEEK_SET));
            assert(fread(buffer, 1, size / 2, file) == size / 2);
        }
        return false;
    }
    if (fseek(file, (long)offset, SEEK_SET) || fread(buffer, 1, size, file) != size)
        return false;
    if (foreign && offset == 0)
        ((uint8_t *)buffer)[header_byte] ^= 1;
#ifdef TEST_STUDIO_PACKED
    if (corrupt && offset >= 16)
        ((uint8_t *)buffer)[size - 1] ^= 1;
#endif
    bytes_read += size;
    return true;
}

static void check_pixel(const uint8_t *p, uint8_t r, uint8_t g, uint8_t b, uint8_t alpha) {
#if LVGL_VERSION_MAJOR == 8
    const uint16_t rgb565 = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3);
    assert(p[0] == (rgb565 & 255) && p[1] == (rgb565 >> 8) && p[2] == alpha);
#else
    assert(p[0] == b && p[1] == g && p[2] == r && p[3] == alpha);
#endif
}

static const uint16_t colors[] = {0xf800, 0x07e0, 0x001f};
enum { FRAME = 41 * 17 * 2, STILL = 32 * 48 * BYTES_PER_PIXEL };

/* Every pixel of the one frame that a sequence holds in RAM. */
static void check_frame(const image_t *image, unsigned frame) {
    assert(image->data_size == FRAME);
    for (unsigned i = 0; i < FRAME; i += 2)
        assert((image->data[i] | (image->data[i + 1] << 8)) == colors[frame]);
}

int main(void) {
    file = fopen("assets/studio_assets.bin", "rb");
    assert(file && !fseek(file, 0, SEEK_END) && ftell(file) == (long)STUDIO_ASSET_BYTES);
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
    const studio_port_t port = {.context = &context, .read_asset = read_asset};
    const studio_port_t unreadable = {.context = &context};

    /* The callback is required, and the file must be the one of this export. */
    assert(studio_start(host, NULL) == STUDIO_INVALID);
    assert(studio_start(host, &unreadable) == STUDIO_INVALID && reads == 0);
    fail_from = 0;
    assert(studio_start(host, &port) == STUDIO_INVALID && reads == 1);
    fail_from = ~0u;
    foreign = true;
    assert(studio_start(host, &port) == STUDIO_INVALID && reads == 2);
    for (header_byte = 0; header_byte <= 8; header_byte += 8)
        assert(studio_start(host, &port) == STUDIO_INVALID);
    foreign = false;
#ifdef TEST_STUDIO_PACKED
    corrupt = true;
    assert(studio_start(host, &port) == STUDIO_BUILD_FAILED);
    corrupt = false;
#endif
    assert(studio_current_page() == STUDIO_PAGE_INVALID && lv_obj_get_child(host, 0) == NULL);

    /* A read that fails while the page is built leaves nothing behind. The
       header is read 0, the three images are reads 1 to 3. */
    for (unsigned failing = 1; failing <= 3; ++failing) {
        reads = 0;
        fail_from = failing;
        assert(studio_start(host, &port) == STUDIO_BUILD_FAILED && reads == failing + 1);
        assert(studio_current_page() == STUDIO_PAGE_INVALID && lv_obj_get_child(host, 0) == NULL);
    }
    fail_from = ~0u;

    reads = bytes_read = 0;
    assert(studio_start(host, &port) == STUDIO_OK);
    /* One frame of each sequence and the still image, never all frames. */
#ifdef TEST_STUDIO_PACKED
    assert(reads == 4 && bytes_read < (16 + 2 * FRAME + STILL) / 8);
#else
    assert(reads == 4 && bytes_read == 16 + 2 * FRAME + STILL);
#endif
    lv_obj_t *page = lv_obj_get_child(host, 0);
    const image_t *fast = image_source(lv_obj_get_child(page, 0));
    const image_t *slow = image_source(lv_obj_get_child(page, 1));
    const image_t *still = image_source(lv_obj_get_child(page, 2));
    const uint8_t *const fast_buffer = fast->data, *const slow_buffer = slow->data;
    assert(fast_buffer != slow_buffer && still->data_size == STILL);
#if LVGL_VERSION_MAJOR == 8
    assert(fast->header.cf == LV_IMG_CF_TRUE_COLOR && still->header.cf == LV_IMG_CF_TRUE_COLOR_ALPHA);
#else
    assert(fast->header.cf == LV_COLOR_FORMAT_RGB565 && fast->header.stride == 82);
    assert(still->header.cf == LV_COLOR_FORMAT_ARGB8888 && still->header.stride == 128);
#endif
    for (unsigned i = 0; i < 32 * 48; ++i)
        check_pixel(still->data + i * BYTES_PER_PIXEL, i * 4, i * 4 + 1, i * 4 + 2, i * 4 + 3);

    /* A frame is read when it is due, into the buffer of its own object. */
    const unsigned samples[] = {0, 79, 80, 160, 240, 480, 650};
    unsigned elapsed = 0, expected = reads;
    unsigned a = 0, b = 0;
    for (unsigned i = 0; i < sizeof samples / sizeof *samples; ++i) {
        lv_tick_inc(samples[i] - elapsed);
        elapsed = samples[i];
        lv_timer_handler();
        lv_refr_now(display);
        const unsigned next_a = elapsed / 80 % 3, next_b = elapsed / 160 % 3;
        expected += (next_a != a) + (next_b != b);
        a = next_a;
        b = next_b;
        assert(reads == expected && fast->data == fast_buffer && slow->data == slow_buffer);
        check_frame(fast, a);
        check_frame(slow, b);
        assert(pixels[0] == colors[a] && pixels[41] == colors[b]);
    }

    /* The frame that is due is read into a buffer of its own and copied when
       it is whole, or with STUDIO_IMAGE_INPLACE straight over the pixels on
       screen. At t=650 the last read was for the fast sequence. */
#ifdef STUDIO_IMAGE_INPLACE
#ifdef TEST_STUDIO_PACKED
    assert((uintptr_t)last_buffer > (uintptr_t)fast_buffer &&
           (uintptr_t)last_buffer < (uintptr_t)fast_buffer + FRAME);
#else
    assert(last_buffer == fast_buffer);
#endif
#else
    assert(last_buffer != fast_buffer && last_buffer != slow_buffer);
#endif

    /* t=650: fast shows frame 2, slow frame 1. A failed read keeps the frame
       on screen, and the next tick reads the frame that is due by then. */
    fail_from = reads;
    lv_tick_inc(70); /* t=720: fast is due for frame 0 */
    lv_timer_handler();
    lv_refr_now(display);
    assert(reads == expected + 1 && pixels[0] == colors[2] && pixels[41] == colors[1]);
    fail_from = ~0u;
    lv_tick_inc(80); /* t=800: fast frame 1, slow frame 2 */
    lv_timer_handler();
    lv_refr_now(display);
    assert(reads == expected + 3 && pixels[0] == colors[1] && pixels[41] == colors[2]);
    check_frame(fast, 1);
    check_frame(slow, 2);
    expected = reads;

    /* A hidden parent keeps its frames and reads nothing. Both sequences
       were 0 ms into their frames and continue from there. */
    assert(studio_post(STUDIO_PUSH, studio_page_index("child")) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    lv_tick_inc(320);
    lv_timer_handler();
    assert(reads == expected);
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(page == lv_obj_get_child(host, 0) && reads == expected);
    lv_tick_inc(79);
    lv_timer_handler();
    assert(reads == expected);
    lv_tick_inc(1);
    lv_timer_handler();
    lv_refr_now(display);
    assert(reads == expected + 1 && pixels[0] == colors[2] && pixels[41] == colors[2]);

    /* A page that cannot be read is not shown, and the current one stays. */
    assert(studio_post(STUDIO_PUSH, studio_page_index("child")) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    assert(studio_post(STUDIO_PUSH, studio_page_index("child")) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK); /* evicts the home page */
    fail_from = reads + 1;
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_BUILD_FAILED);
    assert(studio_current_page() == studio_page_index("child") && studio_stack_size() == 3);
    fail_from = ~0u;
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK && studio_stack_size() == 1);
    lv_refr_now(display);
    assert(pixels[0] == colors[0] && pixels[41] == colors[0]);

    assert(studio_stop() == STUDIO_OK);
    lv_tick_inc(500);
    lv_timer_handler();
    reads = 0;
    assert(studio_start(host, &port) == STUDIO_OK && reads == 4);
    lv_refr_now(display);
    assert(pixels[0] == colors[0] && pixels[41] == colors[0]);
    /* A short read can already have overwritten the first half of the
       supplied buffer. Even an unrelated full redraw must stay intact. */
    fast = image_source(lv_obj_get_child(lv_obj_get_child(host, 0), 0));
    fail_from = reads;
    partial_failure = true;
    lv_tick_inc(80);
    lv_timer_handler();
    assert(reads == 5);
#ifdef STUDIO_IMAGE_INPLACE
    /* Read in place, the frame is torn: frame 1 above, frame 0 below. No
       frame is whole until a read succeeds, so 160 ms later, when frame 0
       is due again, it is read although it was the frame shown before. */
    assert(fast->data_size == FRAME);
#ifdef TEST_STUDIO_PACKED
    /* Only the tail of the block was read before failure. */
    assert((fast->data[0] | (fast->data[1] << 8)) == colors[0]);
#else
    for (unsigned i = 0; i < FRAME / 2 - 1; i += 2)
        assert((fast->data[i] | (fast->data[i + 1] << 8)) == colors[1]);
    for (unsigned i = FRAME / 2 + 1; i < FRAME; i += 2)
        assert((fast->data[i] | (fast->data[i + 1] << 8)) == colors[0]);
#endif
    fail_from = ~0u;
    lv_tick_inc(160);
    lv_timer_handler();
    assert(reads == 7); /* this one and the slow sequence */
    check_frame(fast, 0);
    lv_obj_invalidate(host);
    lv_refr_now(display);
    assert(pixels[0] == colors[0] && pixels[16 * STUDIO_WIDTH + 40] == colors[0]);
    lv_tick_inc(80);
    lv_timer_handler();
    check_frame(fast, 1);
#else
    check_frame(fast, 0);
    lv_obj_invalidate(host);
    lv_refr_now(display);
    assert(pixels[0] == colors[0] && pixels[16 * STUDIO_WIDTH + 40] == colors[0]);
    fail_from = ~0u;
    lv_tick_inc(80);
    lv_timer_handler();
    check_frame(fast, 2);
#endif
    assert(studio_stop() == STUDIO_OK);
#ifdef TEST_STUDIO_STAGING
    /* All three solid frames have the same stored size. Only the fast
       animation is due on the first tick. */
    const studio_port_t logging = {.context = &context, .read_asset = read_asset, .log = log_line};
    assert(studio_start(host, &logging) == STUDIO_OK);
    fast = image_source(lv_obj_get_child(lv_obj_get_child(host, 0), 0));
    corrupt = true;
    lv_tick_inc(80);
    lv_timer_handler();
    check_frame(fast, 0);
    assert(studio_process() == STUDIO_OK);
    studio_stats_t stats;
    assert(studio_stats(&stats) && stats.asset_failures == 1 && errors == 1);
    corrupt = false;
    const size_t size = last_size;
    assert(studio_stop() == STUDIO_OK);
    assert(studio_start(host, &logging) == STUDIO_OK);
    fast = image_source(lv_obj_get_child(lv_obj_get_child(host, 0), 0));
    reject_size = size;
    expected = reads;
    lv_tick_inc(80);
    lv_timer_handler();
    assert(!reject_size && reads == expected);
    check_frame(fast, 0);
    lv_tick_inc(80);
    lv_timer_handler();
    check_frame(fast, 2);
    assert(studio_stop() == STUDIO_OK);
#endif
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    fclose(file);
    return 0;
}
