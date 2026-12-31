#include "studio_ui.h"

#undef NDEBUG
#include <assert.h>
#include <string.h>

static uint16_t screen[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    lv_display_flush_ready(display);
}
#endif

#ifdef TEST_STUDIO_READ
#include <stdio.h>
/* Runs in the firmware directory of a fixture that reads its images. */
static unsigned reads, failing, passing; /* the next reads: first these pass, then those fail */
static bool partial_failure;
static bool read_asset(void *context, uint32_t offset, void *buffer, uint32_t size) {
    static FILE *file;
    (void)context;
    ++reads;
    if (passing)
        --passing;
    else if (failing && failing--) {
        if (partial_failure) {
            assert(file && !fseek(file, (long)offset, SEEK_SET));
            assert(fread(buffer, 1, size / 2, file) == size / 2);
        }
        return false;
    }
    if (!file)
        file = fopen("assets/studio_assets.bin", "rb");
    return file && !fseek(file, (long)offset, SEEK_SET) && fread(buffer, 1, size, file) == size;
}
static const studio_port_t reader = {.read_asset = read_asset};
#define PLAIN_PORT &reader
#else
#define PLAIN_PORT NULL
#endif

static bool owner = true;
static void noop(void *context) {
    (void)context;
}
static bool is_owner(void *context) {
    (void)context;
    return owner;
}

static void apply(studio_operation_t op, int32_t value) {
    assert(studio_post(op, value) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
}

static uint16_t screen_color(uint16_t color) {
#if LVGL_VERSION_MAJOR == 8 && LV_COLOR_16_SWAP
    return (uint16_t)((color >> 8) | (color << 8));
#else
    return color;
#endif
}

static void expect_color(uint16_t color) {
    lv_refr_now(NULL);
    assert(screen[STUDIO_WIDTH + 9] == screen_color(color));
}

static studio_video_t current(const char *id, uint16_t poster) {
    studio_video_t out;
    assert(studio_video_get(&out) == STUDIO_OK && out.token && !strcmp(out.id, id));
    assert(out.width == 8 && out.height == 4 && out.frame_bytes == 32 * STUDIO_VIDEO_BYTES_PER_PIXEL);
    expect_color(poster);
    return out;
}

static void show_blue(studio_video_t target) {
    uint8_t pixels[32 * STUDIO_VIDEO_BYTES_PER_PIXEL] = {0};
#ifdef TEST_STUDIO_PLANAR
    /* RGB565A8 of LVGL 9: 32 colours, then their 32 alpha bytes. */
    for (size_t i = 0; i < 32; ++i) {
        pixels[i * 2] = 31;
        pixels[64 + i] = 255;
    }
#else
    for (size_t i = 0; i < sizeof pixels; i += STUDIO_VIDEO_BYTES_PER_PIXEL) {
#if LVGL_VERSION_MAJOR == 8
        const uint16_t blue = screen_color(0x001f);
        memcpy(pixels + i, &blue, sizeof blue);
#else
        pixels[i] = 254;
        pixels[i + 1] = 2;
        pixels[i + 2] = 3;
#endif
        pixels[i + STUDIO_VIDEO_BYTES_PER_PIXEL - 1] = 255;
    }
#endif
    assert(studio_video_frame(target.token, pixels, sizeof pixels - 1) == STUDIO_INVALID);
    assert(studio_video_frame(target.token, pixels, sizeof pixels) == STUDIO_OK);
    memset(pixels, 0, sizeof pixels); /* decoded buffer immediately reused */
    expect_color(0x001f);
}

static void test_formats(lv_obj_t *host, studio_video_t target) {
    lv_obj_t *object = lv_obj_get_child(lv_obj_get_child(host, 0), 1);
#if LVGL_VERSION_MAJOR == 8
    const lv_img_dsc_t *image = lv_img_get_src(object);
#else
    const lv_image_dsc_t *image = lv_image_get_src(object);
#endif
    const uint8_t *poster = image->data;
#ifdef TEST_STUDIO_NATIVE
    const uint32_t storage = 32 * STUDIO_VIDEO_BYTES_PER_PIXEL;
#if LVGL_VERSION_MAJOR == 9
    assert(poster[0] == 3 && poster[1] == 2 && poster[2] == 253 && poster[3] == 255);
#endif
#elif defined(TEST_STUDIO_RGB888)
    /* Opaque posters and frames keep 8-bit channels, three bytes a pixel. */
    const uint32_t storage = 96;
    assert(image->header.cf == LV_COLOR_FORMAT_RGB888 && poster[0] == 3 && poster[1] == 2 && poster[2] == 253);
#else
    const uint32_t storage = 64;
#endif
    assert(image->data_size == storage);
    show_blue(target);
#ifdef TEST_STUDIO_RGB888
    assert(image->header.cf == LV_COLOR_FORMAT_RGB888 && image->data[0] == 254 && image->data[1] == 2 &&
           image->data[2] == 3 && image->data[3] == 254);
#elif defined(TEST_STUDIO_PLANAR)
    assert(image->header.cf == LV_COLOR_FORMAT_RGB565 && image->data[0] == 31 && image->data[1] == 0);
#endif
#ifdef TEST_STUDIO_READ
    /* A frame that fits is stored where the poster was read to. */
    const unsigned before = reads;
    assert(image->data == poster && image->data_size == storage);
#else
    assert(image->data != poster && image->data_size == storage);
#endif
#if defined(TEST_STUDIO_NATIVE) && LVGL_VERSION_MAJOR == 9
    assert(image->data[0] == 254 && image->data[1] == 2 && image->data[2] == 3);
#endif
    const uint8_t *first_buffer = image->data;
    show_blue(target);
    assert(image->data == first_buffer);

    uint8_t transparent[32 * STUDIO_VIDEO_BYTES_PER_PIXEL] = {0};
    transparent[sizeof transparent - 1] = 127;
    assert(studio_video_frame(target.token, transparent, sizeof transparent) == STUDIO_OK);
    assert(image->data_size == sizeof transparent);
    assert(image->data[sizeof transparent - 1] == 127);
#ifdef TEST_STUDIO_PLANAR
    assert(image->header.cf == LV_COLOR_FORMAT_RGB565A8 && image->header.stride == 16);
#elif LVGL_VERSION_MAJOR == 9
    assert(image->header.cf == LV_COLOR_FORMAT_ARGB8888 && image->header.stride == 32);
#endif
#ifndef TEST_STUDIO_NATIVE
    assert(image->data != poster); /* larger than the RGB565 poster */
#endif
    expect_color(0xffff);
    studio_video_t reported;
    assert(studio_video_get(&reported) == STUDIO_OK && reported.token == target.token &&
           reported.frame_bytes == sizeof transparent);

    uint8_t green[64];
    for (unsigned i = 0; i < sizeof green; i += 2) {
        green[i] = 0xe0;
        green[i + 1] = 0x07;
    }
    assert(studio_video_frame_rgb565(target.token, green, sizeof green - 1) == STUDIO_INVALID);
    assert(studio_video_frame_rgb565(target.token, green, sizeof green) == STUDIO_OK);
    memset(green, 0, sizeof green);
    expect_color(0x07e0);
    assert(image->data_size == 64);
    const uint16_t expected_green = screen_color(0x07e0);
    for (unsigned i = 0; i < sizeof green; i += 2)
        assert(!memcmp(image->data + i, &expected_green, sizeof expected_green));
#ifdef TEST_STUDIO_READ
    assert(image->data == poster);
#endif
    assert(studio_video_get(&reported) == STUDIO_OK && reported.token == target.token &&
           reported.frame_bytes == sizeof transparent);
    assert(studio_video_frame(target.token, transparent, sizeof transparent) == STUDIO_OK);
    expect_color(0xffff);
#ifdef TEST_STUDIO_READ
    /* The larger frame has its own buffer. The unused inline area can
       receive an incomplete poster without changing this frame. */
    partial_failure = true;
    failing = 1;
    assert(studio_video_frame_rgb565(target.token, NULL, 0) == STUDIO_BUILD_FAILED);
    assert(studio_video_get(&reported) == STUDIO_OK && reported.token == target.token);
    assert(image->data_size == sizeof transparent && !memcmp(image->data, transparent, sizeof transparent));
#endif
    assert(studio_video_frame_rgb565(target.token, NULL, 0) == STUDIO_OK);
    assert(studio_video_frame_rgb565(target.token, NULL, 0) == STUDIO_STALE);
    assert(image->data == poster && image->data_size == storage);
    expect_color(0xf800);
#ifdef TEST_STUDIO_READ
    assert(reads == before + 2); /* the retry loaded the poster */
    assert(studio_video_get(&reported) == STUDIO_OK);
    show_blue(reported);
    /* A compact frame shares the poster's storage. A failure after zero or
       half the bytes leaves every pixel and the caller's token intact. */
    uint8_t saved[64];
    assert(image->data == poster && image->data_size == sizeof saved);
    memcpy(saved, image->data, sizeof saved);
    for (unsigned part = 0; part < 2; ++part) {
        partial_failure = part != 0;
        failing = 1;
        assert(studio_video_frame(reported.token, NULL, 0) == STUDIO_BUILD_FAILED);
        studio_video_t unchanged;
        assert(studio_video_get(&unchanged) == STUDIO_OK && unchanged.token == reported.token);
#ifdef STUDIO_IMAGE_INPLACE
        /* Read in place, half a poster is already over the frame. */
        assert(part ? memcmp(image->data, saved, 32) && !memcmp(image->data + 32, saved + 32, 32)
                    : !memcmp(image->data, saved, sizeof saved));
#else
        assert(!memcmp(image->data, saved, sizeof saved));
        lv_obj_invalidate(object);
        expect_color(0x001f);
#endif
    }
    assert(studio_video_frame(reported.token, NULL, 0) == STUDIO_OK);
    assert(studio_video_frame(reported.token, NULL, 0) == STUDIO_STALE);
    assert(reads == before + 5 && image->data == poster && image->data_size == storage);
    expect_color(0xf800);
#endif
}

int main(void) {
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_t buffer;
    lv_disp_drv_t driver;
    lv_disp_draw_buf_init(&buffer, screen, NULL, STUDIO_WIDTH * STUDIO_HEIGHT);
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
    lv_display_set_buffers(display, screen, NULL, sizeof screen, LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *host = lv_display_get_screen_active(display);
#endif
    const studio_port_t hooks = {
        .lock = noop,
        .unlock = noop,
        .is_ui_thread = is_owner,
#ifdef TEST_STUDIO_READ
        .read_asset = read_asset,
#endif
    };
    assert(studio_start(host, &hooks) == STUDIO_OK);
    studio_video_t a = current("clip1", 0xf800), other;
    assert(studio_video_get(NULL) == STUDIO_INVALID);
    owner = false;
    assert(studio_video_get(&other) == STUDIO_WRONG_THREAD);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_WRONG_THREAD);
    assert(studio_video_frame_rgb565(a.token, NULL, 0) == STUDIO_WRONG_THREAD);
    owner = true;
    assert(studio_video_frame(a.token, NULL, 1) == STUDIO_INVALID);
    test_formats(host, a);
    a = current("clip1", 0xf800);
    show_blue(a);
    assert(screen[1] == 0xffff && screen[17] == 0xffff);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_OK);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
#ifdef TEST_STUDIO_READ
    /* Hiding ends this presentation even if the poster cannot be read. It
       is read again when the control is shown again. While that fails too,
       the last frame stays, or with STUDIO_IMAGE_INPLACE what was read of
       the poster over it. */
    partial_failure = true;
    failing = 2;
    unsigned mark = reads;
    apply(STUDIO_DOOR, 0);
    apply(STUDIO_DOOR, 1);
    assert(reads == mark + 2 && studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
#ifdef STUDIO_IMAGE_INPLACE
    a = current("clip1", 0xf800);
    assert(screen[3 * STUDIO_WIDTH + 9] == screen_color(0x001f));
#else
    a = current("clip1", 0x001f);
#endif
    /* Shown again without having been hidden: nothing to read. */
    apply(STUDIO_DOOR, 1);
    assert(reads == mark + 2);
    failing = 1;
    apply(STUDIO_DOOR, 0);
    apply(STUDIO_DOOR, 1);
    assert(reads == mark + 4 && !failing);
    a = current("clip1", 0xf800);
    assert(screen[3 * STUDIO_WIDTH + 9] == screen_color(0xf800));
    show_blue(a);

    /* A push reads the poster back before it builds the next page, so the
       two never need their memory at the same time. If the build fails,
       this page stays, with its video at the poster and a new token. */
    partial_failure = false;
    mark = reads;
    passing = 1;
    failing = 1;
    assert(studio_post(STUDIO_PUSH, studio_page_index("detail")) == STUDIO_OK);
    assert(studio_process() == STUDIO_BUILD_FAILED && reads == mark + 2);
    assert(studio_current_page() == studio_page_index("home") && studio_stack_size() == 1);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
    /* The poster cannot be read when the page is left: it is read when the
       page comes back, before anyone sees the last frame again. */
    failing = 1;
    apply(STUDIO_PUSH, studio_page_index("detail"));
    mark = reads;
    apply(STUDIO_BACK, 0);
    assert(reads == mark + 1 && studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
    /* Read back at the push, nothing is read on the way back. */
    apply(STUDIO_PUSH, studio_page_index("detail"));
    mark = reads;
    apply(STUDIO_BACK, 0);
    assert(reads == mark);
    a = current("clip1", 0xf800);
    show_blue(a);
#endif
    apply(STUDIO_DOOR, 0);
    assert(studio_video_get(&other) == STUDIO_INVALID && !other.id && !other.token);
    apply(STUDIO_DOOR, 1);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
    apply(STUDIO_PUSH, studio_page_index("detail"));
    studio_video_t b = current("clip2", 0x07e0);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    show_blue(b);
    apply(STUDIO_BACK, 0);
    assert(studio_video_frame(b.token, NULL, 0) == STUDIO_STALE);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
    apply(STUDIO_PUSH, studio_page_index("detail"));
    apply(STUDIO_PUSH, studio_page_index("empty"));
    assert(studio_video_get(&other) == STUDIO_INVALID);
    apply(STUDIO_ROOT, 0); /* rebuild evicted root page */
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
    apply(STUDIO_REPLACE, studio_page_index("home"));
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    a = current("clip1", 0xf800);
    show_blue(a);
    /* The next sibling is also an image. It must not take over this binding. */
    lv_obj_t *image = lv_obj_get_child(lv_obj_get_child(host, 0), 1);
#if LVGL_VERSION_MAJOR == 8
    lv_obj_del(image);
#else
    lv_obj_delete(image);
#endif
    assert(studio_video_get(&other) == STUDIO_INVALID);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    apply(STUDIO_DOOR, 0);
    lv_obj_t *sibling = lv_obj_get_child(lv_obj_get_child(host, 0), 1);
    assert(sibling && !lv_obj_has_flag(sibling, LV_OBJ_FLAG_HIDDEN));
    assert(studio_stop() == STUDIO_OK);
    assert(studio_video_get(&other) == STUDIO_INVALID);
    assert(studio_start(host, PLAIN_PORT) == STUDIO_OK);
    assert(studio_video_frame(a.token, NULL, 0) == STUDIO_STALE);
    show_blue(current("clip1", 0xf800));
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
