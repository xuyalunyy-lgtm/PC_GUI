#include "studio_ui.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Runs against the video fixture that reads its images from storage,
   compiled with -DSTUDIO_DIAGNOSTICS=1: what the UI says about the video
   functions. The working directory is the fixture's firmware. */
#if !defined(STUDIO_DIAGNOSTICS) || !STUDIO_DIAGNOSTICS
#error "This check needs -DSTUDIO_DIAGNOSTICS=1"
#endif
/* The numbers in the expected lines are the IDs of the fixture. */
typedef char fixture_ids[STUDIO_PAGE_HOME == 0 && STUDIO_PAGE_COUNT == 3 ? 1 : -1];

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

static int token;
static bool ui = true; /* false: the caller is the decoder task */
static bool locked;
static unsigned failing;              /* so many of the next reads fail */
static uint32_t bad_offset, bad_size; /* the last read that failed */

static bool read_asset(void *context, uint32_t offset, void *buffer, uint32_t size) {
    static FILE *file;
    assert(context == &token && !locked);
    if (failing) {
        --failing;
        bad_offset = offset;
        bad_size = size;
        return false;
    }
    if (!file)
        file = fopen("assets/studio_assets.bin", "rb");
    return file && !fseek(file, (long)offset, SEEK_SET) && fread(buffer, 1, size, file) == size;
}
static void lock(void *context) {
    assert(context == &token && !locked);
    locked = true;
}
static void unlock(void *context) {
    assert(context == &token && locked);
    locked = false;
}
static bool in_ui(void *context) {
    assert(context == &token);
    return ui;
}

enum { LINES = 16 };
static struct {
    studio_log_level_t level;
    char text[120];
} lines[LINES];
static unsigned said, heard;

static void log_line(void *context, studio_log_level_t level, const char *message) {
    /* Only in the UI thread, and never inside the critical section. */
    assert(context == &token && ui && !locked && said < LINES && strlen(message) < sizeof lines[0].text);
    lines[said].level = level;
    strcpy(lines[said].text, message);
    ++said;
}
static void expect(studio_log_level_t level, const char *text) {
    if (heard >= said || lines[heard].level != level || strcmp(lines[heard].text, text)) {
        fprintf(stderr, "expected %d '%s'\n", (int)level, text);
        if (heard < said)
            fprintf(stderr, "     got %d '%s'\n", (int)lines[heard].level, lines[heard].text);
        else
            fprintf(stderr, "     got nothing\n");
        abort();
    }
    ++heard;
}
static void quiet(void) {
    if (heard != said) {
        fprintf(stderr, "unexpected %d '%s'\n", (int)lines[heard].level, lines[heard].text);
        abort();
    }
    heard = said = 0;
}

/* A handler asks for the video and delivers a frame, which is not allowed. */
static uint32_t playing;
static void on_event(void *context, const studio_event_t *event) {
    static const uint8_t pixels[1] = {0};
    studio_video_t video;
    (void)context;
    if (event->id == STUDIO_EVENT_PAGE_LEAVE && playing) {
        assert(studio_video_get(&video) == STUDIO_BUSY && !video.token);
        assert(studio_video_frame(playing, pixels, sizeof pixels) == STUDIO_BUSY);
        playing = 0;
    }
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
    const studio_port_t port = {.context = &token,
                                .lock = lock,
                                .unlock = unlock,
                                .is_ui_thread = in_ui,
                                .read_asset = read_asset,
                                .log = log_line};
    studio_video_t video, other;
    studio_stats_t stats;
    char text[120];
    /* An opaque frame: it is stored where the poster was read to. */
    uint8_t pixels[32 * STUDIO_VIDEO_BYTES_PER_PIXEL] = {0};
    for (size_t i = STUDIO_VIDEO_BYTES_PER_PIXEL - 1; i < sizeof pixels; i += STUDIO_VIDEO_BYTES_PER_PIXEL)
        pixels[i] = 255;

    assert(studio_on_any(on_event, NULL) == STUDIO_OK);
    assert(studio_start(host, &port) == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    assert(studio_video_get(&video) == STUDIO_OK && video.token && video.frame_bytes == sizeof pixels);

    /* A call against the rules is a fault with the name of the function,
       said at once in the UI thread. The call returns what it always did. */
    assert(studio_video_get(NULL) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_video_get: out is NULL");
    assert(studio_video_frame(video.token, pixels, sizeof pixels - 1) == STUDIO_INVALID);
    snprintf(text, sizeof text, "studio_video_frame: %u bytes given, the frame has %u",
             (unsigned)sizeof pixels - 1, (unsigned)sizeof pixels);
    expect(STUDIO_LOG_FAULT, text);
    assert(studio_video_frame_rgb565(video.token, pixels, 63) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_video_frame_rgb565: 63 bytes given, the frame has 64");
    assert(studio_video_frame(video.token, NULL, 1) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_video_frame: pixels is NULL but bytes is 1");
    quiet();
    /* The decoder task may not call them. The UI thread reports it. */
    ui = false;
    assert(studio_video_get(&other) == STUDIO_WRONG_THREAD);
    assert(studio_video_frame(video.token, pixels, sizeof pixels) == STUDIO_WRONG_THREAD);
    assert(studio_video_frame_rgb565(video.token, NULL, 0) == STUDIO_WRONG_THREAD && !said);
    ui = true;
    assert(studio_process() == STUDIO_OK);
    expect(STUDIO_LOG_FAULT, "studio_video_get: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_video_frame: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_video_frame_rgb565: called from the wrong thread");
    quiet();
    /* A frame for a video that is no longer on screen is no mistake. */
    assert(studio_video_frame(video.token + 1, pixels, sizeof pixels) == STUDIO_STALE);
    snprintf(text, sizeof text, "studio_video_frame: token %u is not the video on screen",
             (unsigned)video.token + 1);
    expect(STUDIO_LOG_INFO, text);
    quiet();

    /* The poster cannot be read back at the end of the video: first the
       read that failed, then what it was for. The frame stays. */
    assert(studio_video_frame(video.token, pixels, sizeof pixels) == STUDIO_OK && !said);
    failing = 1;
    assert(studio_video_frame(video.token, NULL, 0) == STUDIO_BUILD_FAILED);
    snprintf(text, sizeof text, "asset read failed at offset %u size %u", (unsigned)bad_offset,
             (unsigned)bad_size);
    expect(STUDIO_LOG_ERROR, text);
    expect(STUDIO_LOG_ERROR, "video poster could not be read back");
    quiet();
    assert(studio_stats(&stats) && stats.asset_failures == 1 && !stats.page_build_failures);
    assert(studio_video_get(&other) == STUDIO_OK && other.token == video.token && !said);

    /* Not from a handler either. */
    playing = video.token;
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_EMPTY) == STUDIO_OK && studio_process() == STUDIO_OK);
    assert(!playing);
    expect(STUDIO_LOG_FAULT, "studio_video_get: not allowed inside a handler or a callback");
    expect(STUDIO_LOG_FAULT, "studio_video_frame: not allowed inside a handler or a callback");
    snprintf(text, sizeof text, "page %d shown", (int)STUDIO_PAGE_EMPTY);
    expect(STUDIO_LOG_INFO, text);
    quiet();
    /* Nor while the UI is stopped: the next start says so. */
    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();
    assert(studio_video_get(&other) == STUDIO_INVALID);
    assert(studio_video_frame(video.token, pixels, sizeof pixels) == STUDIO_INVALID && !said);
    assert(studio_start(host, &port) == STUDIO_OK);
    expect(STUDIO_LOG_FAULT, "studio_video_get: called while stopped");
    expect(STUDIO_LOG_FAULT, "studio_video_frame: called while stopped");
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    return 0;
}
