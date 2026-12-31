#include "studio_ui.h"
#include "assets/studio_assets.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Runs against the sequence fixtures that read their images from storage,
   compiled with -DSTUDIO_DIAGNOSTICS=1: what the UI says and counts when
   the storage fails. The working directory is the fixture's firmware. */
#if !defined(STUDIO_DIAGNOSTICS) || !STUDIO_DIAGNOSTICS
#error "This check needs -DSTUDIO_DIAGNOSTICS=1"
#endif

static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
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

static FILE *file;
static int token;
static bool locked;
static bool ui = true; /* false: the caller is the reader task */
static unsigned reads, opens, closes;
/* Bit n: the n-th read from now on fails. */
static unsigned fail_base;
static uint32_t fail_mask;
static uint32_t bad_offset, bad_size; /* the last read that failed */
static unsigned open_fails;           /* so many calls of asset_open fail */
static bool foreign;                  /* the storage holds the file of another export */

static void arm(uint32_t mask) {
    fail_base = reads;
    fail_mask = mask;
}
static bool read_asset(void *user, uint32_t offset, void *buffer, uint32_t size) {
    assert(user == &token && !locked && size && offset <= STUDIO_ASSET_BYTES &&
           size <= STUDIO_ASSET_BYTES - offset);
    const unsigned index = reads++ - fail_base;
    if (index < 32 && (fail_mask >> index & 1u)) {
        bad_offset = offset;
        bad_size = size;
        return false;
    }
    if (fseek(file, (long)offset, SEEK_SET) || fread(buffer, 1, size, file) != size)
        return false;
    if (foreign && offset == 0)
        ((uint8_t *)buffer)[12] ^= 1;
    return true;
}
static bool open_file(void *user) {
    assert(user == &token);
    if (open_fails) {
        --open_fails;
        return false;
    }
    ++opens;
    return true;
}
static void close_file(void *user) {
    assert(user == &token);
    ++closes;
}
static void lock(void *user) {
    assert(user == &token && !locked);
    locked = true;
}
static void unlock(void *user) {
    assert(user == &token && locked);
    locked = false;
}

enum { LINES = 32 };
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
/* The line of the read that failed last. */
static void expect_read(studio_log_level_t level, bool again) {
    char text[120];
    snprintf(text, sizeof text, "asset read failed at offset %u size %u%s", (unsigned)bad_offset,
             (unsigned)bad_size, again ? ", trying again" : "");
    expect(level, text);
}
/* The fast animation shows its next frame every 80 ms, the slow one every
   160 ms. A frame is read when it is due. */
static void pass(void) {
    lv_tick_inc(80);
    lv_timer_handler();
}

#ifdef STUDIO_FRAME_READAHEAD
static unsigned pending;
static bool in_ui(void *user) {
    assert(user == &token);
    return ui;
}
static void asset_pending(void *user) {
    assert(user == &token && !locked);
    ++pending;
}
#endif

int main(void) {
    file = fopen("assets/studio_assets.bin", "rb");
    assert(file);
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
    const studio_port_t port = {.context = &token, .read_asset = read_asset, .log = log_line};
    studio_port_t unreadable = port, unguarded = port, card = port;
    unreadable.read_asset = NULL;
    card.asset_open = open_file;
    card.asset_close = close_file;
    studio_stats_t stats;

    /* A start that the port does not allow. */
    assert(studio_start(host, &unreadable) == STUDIO_INVALID && !reads);
    expect(STUDIO_LOG_FAULT, "studio_start: the port has no read_asset");
    unguarded.asset_lock = lock;
    assert(studio_start(host, &unguarded) == STUDIO_INVALID && !reads);
    expect(STUDIO_LOG_FAULT, "studio_start: the port needs asset_lock and asset_unlock together");
    unguarded.asset_lock = NULL;
    unguarded.asset_unlock = unlock;
    assert(studio_start(host, &unguarded) == STUDIO_INVALID && !reads);
    expect(STUDIO_LOG_FAULT, "studio_start: the port needs asset_lock and asset_unlock together");
    quiet();
    /* The file cannot be read, or it is the one of another export. */
    arm(1);
    assert(studio_start(host, &port) == STUDIO_INVALID && reads == 1);
    expect(STUDIO_LOG_ERROR, "asset read failed at offset 0 size 16");
    quiet();
    assert(studio_stats(&stats) && stats.asset_reads == 1 && stats.asset_failures == 1 && !stats.page_builds);
    foreign = true;
    assert(studio_start(host, &port) == STUDIO_INVALID && reads == 2);
    expect(STUDIO_LOG_ERROR, "asset file is from another export");
    quiet();
    assert(studio_stats(&stats) && stats.asset_reads == 1 && stats.asset_failures == 1);
    foreign = false;

    /* A page that cannot be read is not built: first the read that failed,
       then the page and the widget it was for. The header is read 0, the
       three images are reads 1 to 3. */
    arm(1u << 2);
    assert(studio_start(host, &port) == STUDIO_BUILD_FAILED);
    expect_read(STUDIO_LOG_ERROR, false);
    expect(STUDIO_LOG_ERROR, "page 0 build failed: asset read failed at widget 1");
    quiet();
    assert(studio_stats(&stats) && stats.asset_reads == 3 && stats.asset_failures == 1);
    assert(stats.page_build_failures == 1 && !stats.page_builds);

    unsigned base = reads;
    assert(studio_start(host, &port) == STUDIO_OK && reads == base + 4);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    /* A frame that cannot be read while LVGL runs its timers is reported by
       the next pass of the UI, not from inside LVGL. */
    arm(1);
    pass();
    assert(reads == base + 5 && !said);
    assert(studio_process() == STUDIO_OK);
    expect_read(STUDIO_LOG_ERROR, false);
    quiet();
    assert(studio_stats(&stats) && stats.asset_reads == 5 && stats.asset_failures == 1 &&
           !stats.asset_retries);
    /* The same while a request is carried out. Two pages above it, the home
       page is no longer kept and has to be built again. */
    assert(studio_post(STUDIO_PUSH, studio_page_index("child")) == STUDIO_OK);
    assert(studio_post(STUDIO_PUSH, studio_page_index("child")) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "page 1 shown");
    expect(STUDIO_LOG_INFO, "page 1 shown");
    quiet();
    arm(1u << 1);
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK && studio_process() == STUDIO_BUILD_FAILED);
    expect_read(STUDIO_LOG_ERROR, false);
    expect(STUDIO_LOG_ERROR, "page 0 build failed: asset read failed at widget 1");
    quiet();
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK && studio_process() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    assert(studio_stats(&stats) && stats.asset_reads == reads - base && stats.asset_failures == 2);
    assert(stats.page_builds == 4 && stats.page_build_failures == 1);
    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();

    /* With asset_open a read that fails is tried once more, after the file
       was closed and opened again: a warning, and no failure when the
       second attempt works. */
    base = reads;
    assert(studio_start(host, &card) == STUDIO_OK && reads == base + 4 && opens == 1 && !closes);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    arm(1);
    pass(); /* 80 ms: the read, the header of the file opened again, the read */
    assert(reads == base + 7 && opens == 2 && closes == 1 && !said);
    assert(studio_process() == STUDIO_OK);
    expect_read(STUDIO_LOG_WARN, true);
    quiet();
    assert(studio_stats(&stats) && stats.asset_retries == 1 && !stats.asset_failures);
    pass(); /* 160 ms: both animations */
    /* The second attempt fails too: the read has failed. */
    arm(5);
    pass(); /* 240 ms */
    assert(studio_process() == STUDIO_OK);
    expect_read(STUDIO_LOG_WARN, true);
    expect_read(STUDIO_LOG_ERROR, false);
    quiet();
    assert(studio_stats(&stats) && stats.asset_retries == 2 && stats.asset_failures == 1);
    pass(); /* 320 ms */
    /* The card is gone: the file cannot be opened again. */
    arm(1);
    open_fails = 1;
    pass(); /* 400 ms */
    assert(!open_fails && studio_process() == STUDIO_OK);
    expect_read(STUDIO_LOG_WARN, true);
    expect(STUDIO_LOG_ERROR, "asset open failed");
    quiet();
    /* It cannot be opened at all, twice in a row. */
    open_fails = 2;
    pass(); /* 480 ms: the first of the two animations */
    assert(!open_fails && studio_process() == STUDIO_OK);
    expect(STUDIO_LOG_WARN, "asset open failed, trying again");
    expect(STUDIO_LOG_ERROR, "asset open failed");
    quiet();
    /* Another card is put in: its file is the one of another export. */
    arm(1);
    foreign = true;
    pass(); /* 560 ms */
    foreign = false;
    assert(studio_process() == STUDIO_OK);
    expect_read(STUDIO_LOG_WARN, true);
    expect(STUDIO_LOG_ERROR, "asset file is from another export");
    quiet();
    /* It stays in. Every read works, and the file is the wrong one at both
       attempts, for each of the two animations. */
    foreign = true;
    pass(); /* 640 ms: both animations */
    foreign = false;
    assert(studio_process() == STUDIO_OK);
    for (int i = 0; i < 2; ++i) {
        expect(STUDIO_LOG_WARN, "asset file is from another export, trying again");
        expect(STUDIO_LOG_ERROR, "asset file is from another export");
    }
    quiet();
    pass(); /* 720 ms: the right card again */
    assert(studio_process() == STUDIO_OK);
    quiet();
    assert(studio_stats(&stats) && stats.asset_reads == reads - base);
    assert(stats.asset_retries == 7 && stats.asset_failures == 6 && stats.page_builds == 1);
    assert(studio_stop() == STUDIO_OK && opens == closes);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();

#ifdef STUDIO_FRAME_READAHEAD
    /* A reader task reads the frames ahead. A read that fails there is
       counted in its context, and said by the UI thread. */
    const studio_port_t ahead = {.context = &token,
                                 .lock = lock,
                                 .unlock = unlock,
                                 .is_ui_thread = in_ui,
                                 .read_asset = read_asset,
                                 .asset_pending = asset_pending,
                                 .log = log_line};
    /* A reader task needs the lock, and a lock around a file that stays open. */
    studio_port_t lockless = ahead, shared = ahead;
    lockless.lock = NULL;
    lockless.unlock = NULL;
    shared.asset_open = open_file;
    shared.asset_close = close_file;
    base = reads;
    assert(studio_start(host, &lockless) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_start: asset_pending needs lock and unlock");
    assert(studio_start(host, &shared) == STUDIO_INVALID && reads == base && !pending);
    expect(STUDIO_LOG_FAULT, "studio_start: asset_pending with asset_open needs asset_lock and asset_unlock");
    quiet();
    assert(studio_start(host, &ahead) == STUDIO_OK && pending);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    arm(1);
    ui = false;
    assert(studio_asset_service() && !said && !locked);
    ui = true;
    assert(studio_stats(&stats) && stats.asset_failures == 1 && !said);
    assert(studio_process() == STUDIO_OK);
    expect_read(STUDIO_LOG_ERROR, false);
    quiet();
    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();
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
