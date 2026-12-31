#include "studio_ui.h"
#include "assets/studio_assets.h"
#include "examples/app_example.h"
#include "stubs/ff.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <string.h>

/* Runs against the sequence fixture exported with frames read ahead. The
 * working directory is the fixture's firmware. One thread plays both parts:
 * the reader task runs whenever the test calls studio_asset_service(), and
 * the UI thread can interrupt a read through the hook in read_asset(). */
static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
typedef lv_img_dsc_t image_t;
#define image_source lv_img_get_src
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
typedef lv_image_dsc_t image_t;
#define image_source lv_image_get_src
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    lv_display_flush_ready(display);
}
#endif

static FILE *file;
/* examples/storage_fatfs.c is linked against this in-memory card state and
   the fixture's real asset bytes. No FatFs installation is needed. */
static enum { CARD_OK, CARD_WRONG_FILE, CARD_REMOVED } card;
static bool file_open;
FRESULT f_open(FIL *fp, const TCHAR *path, BYTE mode) {
    assert(!file_open && !strcmp(path, "studio_assets.bin") && mode == FA_READ);
    fp->fptr = 0;
    file_open = true;
    return FR_OK;
}
FRESULT f_close(FIL *fp) {
    (void)fp;
    assert(file_open);
    file_open = false;
    return FR_OK;
}
FRESULT f_lseek(FIL *fp, FSIZE_t ofs) {
    assert(file_open);
    fp->fptr = ofs;
    return FR_OK;
}
FRESULT f_read(FIL *fp, void *buff, UINT size, UINT *done) {
    assert(file_open && size > 0 && size <= 7);
    *done = 0;
    if (card == CARD_REMOVED) {
        card = CARD_WRONG_FILE; /* a different card will answer the retry */
        return FR_DISK_ERR;
    }
    assert(card != CARD_WRONG_FILE || fp->fptr + size <= 16);
    assert(!fseek(file, (long)fp->fptr, SEEK_SET) && fread(buff, 1, size, file) == size);
    if (card == CARD_WRONG_FILE && !fp->fptr)
        ((uint8_t *)buff)[0] ^= 1;
    fp->fptr += size;
    *done = size;
    return FR_OK;
}

static int context;
static bool locked, ui_busy, serving;
static unsigned reads, pending, failing, fail_after;
static void (*during_read)(void);

static void lock(void *user) {
    assert(user == &context && !locked);
    locked = true;
}
static void unlock(void *user) {
    assert(user == &context && locked);
    locked = false;
}
static bool is_ui(void *user) {
    (void)user;
    return true;
}
static void asset_pending(void *user) {
    assert(user == &context && !locked && !serving);
    assert(studio_stack_size() > 0); /* no work before the first page commits */
    ++pending;
}

/* Storage is never read under the queue lock. Once the UI runs, it is only
   read by the reader task. */
static bool read_asset(void *user, uint32_t offset, void *buffer, uint32_t size) {
    assert(user == &context && !locked && !ui_busy);
    assert(size && offset <= STUDIO_ASSET_BYTES && size <= STUDIO_ASSET_BYTES - offset);
    ++reads;
    if (during_read) {
        void (*hook)(void) = during_read;
        during_read = NULL;
        serving = false;
        hook();
        serving = true;
    }
    if (failing && failing--)
        return false;
    if (fail_after && !--fail_after) {
        /* A reader polling during startup cannot claim the reserved frame,
           even after its first successful run with the same port. */
        assert(!studio_asset_service());
        return false;
    }
    return !fseek(file, (long)offset, SEEK_SET) && fread(buffer, 1, size, file) == size;
}

static bool serve(void) {
    serving = true;
    const bool done = studio_asset_service();
    serving = false;
    return done;
}

static unsigned drain(void) {
    unsigned count = 0;
    while (serve())
        ++count;
    return count;
}

static lv_obj_t *host;
static unsigned now;
static const uint16_t colors[] = {0xf800, 0x07e0, 0x001f};
enum { FRAME = 41 * 17 * 2, FAST = 80, SLOW = 160 };

/* 10 ms of the UI loop. It must not touch the storage. */
static void step(bool reader) {
    lv_tick_inc(10);
    now += 10;
    ui_busy = true;
    assert(studio_process() == STUDIO_OK);
    lv_timer_handler();
    lv_refr_now(NULL);
    ui_busy = false;
    if (reader)
        drain();
}

/* Runs the UI until an animation has asked for a frame that nobody reads. */
static void leave_request(void) {
    unsigned before;
    do {
        drain();
        before = pending;
        step(false);
    } while (pending == before);
    assert(pending == before + 1);
}

static const image_t *image(unsigned child) {
    return image_source(lv_obj_get_child(lv_obj_get_child(host, 0), child));
}

static unsigned shown(const image_t *img) {
    assert(img->data_size == FRAME);
    const uint16_t color = (uint16_t)(img->data[0] | (img->data[1] << 8));
    for (unsigned i = 0; i < FRAME; i += 2)
        assert((img->data[i] | (img->data[i + 1] << 8)) == color);
    for (unsigned i = 0; i < 3; ++i)
        if (colors[i] == color)
            return i;
    assert(!"a frame of another image");
    return 0;
}

static void expect_in_step(void) {
    assert(shown(image(0)) == now / FAST % 3 && shown(image(1)) == now / SLOW % 3);
    assert(pixels[0] == colors[now / FAST % 3] && pixels[41] == colors[now / SLOW % 3]);
}

static void apply(studio_operation_t op, const char *page) {
    assert(studio_post(op, page ? studio_page_index(page) : 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
}

static void replace_page(void) {
    apply(STUDIO_REPLACE, "child");
}

static void stop_refused(void) {
    assert(studio_stop() == STUDIO_BUSY);
    replace_page();
    assert(studio_stop() == STUDIO_BUSY);
}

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
    host = lv_disp_get_scr_act(display);
#else
    lv_display_t *display = lv_display_create(STUDIO_WIDTH, STUDIO_HEIGHT);
    lv_display_set_buffers(display, pixels, NULL, sizeof pixels, LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(display, flush);
    host = lv_display_get_screen_active(display);
#endif
    const studio_port_t port = {.context = &context,
                                .lock = lock,
                                .unlock = unlock,
                                .is_ui_thread = is_ui,
                                .read_asset = read_asset,
                                .asset_pending = asset_pending};
    const studio_port_t bare = {
        .context = &context, .read_asset = read_asset, .asset_pending = asset_pending};

    /* The two tasks share the request through the lock. */
    assert(!serve());
    assert(studio_start(host, &bare) == STUDIO_INVALID && reads == 0);
    assert(studio_start(host, &port) == STUDIO_OK);
    /* The header and one frame of each image, as without reading ahead. One
       animation could ask for its next frame, the other waits for its turn. */
    assert(reads == 4 && pending == 1);
    const uint8_t *const first = image(0)->data;
    assert(drain() == 1 && reads == 5);

    /* The storage keeps up: every frame is on screen when it is due, and
       the UI thread has not read a single byte. */
    bool exchanged = false;
    for (unsigned i = 0; i < 200; ++i) {
        step(true);
        expect_in_step();
        exchanged |= image(0)->data != first;
    }
    assert(exchanged && pending == reads - 4 && reads > 4 + 2000 / FAST);

    /* The reader stalls. Both animations keep their frame, and nothing
       piles up: one request is waiting, whatever time passes. */
    const unsigned stalled = reads, a = shown(image(0)), b = shown(image(1));
    for (unsigned i = 0; i < 50; ++i) {
        step(false);
        assert(shown(image(0)) == a || shown(image(0)) == (a + 1) % 3);
        assert(shown(image(1)) == b || shown(image(1)) == (b + 1) % 3);
    }
    assert(reads == stalled && drain() == 1);
    /* It comes back: the late frame is shown, then the animations skip to
       the frame that is due. */
    for (unsigned i = 0; i < 2 * SLOW / 10; ++i)
        step(true);
    for (unsigned i = 0; i < 100; ++i) {
        step(true);
        expect_in_step();
    }

    /* Reads fail for a while. The frame on screen stays whole, each failed
       frame is asked for again, and the animations catch up. */
    failing = 5;
    for (unsigned i = 0; i < 100; ++i) {
        step(true);
        shown(image(0));
        shown(image(1));
    }
    assert(!failing);
    for (unsigned i = 0; i < 100; ++i) {
        step(true);
        expect_in_step();
    }

    /* Both animations are due at once, and only one request fits. A hidden
       parent keeps its frames: the request is served, the other animation
       asks when the page is back, and both continue where they were. */
    while (now % SLOW != SLOW - 10)
        step(true);
    const unsigned both = pending;
    step(false);
    assert(pending == both + 1);
    apply(STUDIO_PUSH, "child");
    assert(drain() == 1);
    const unsigned idle = reads;
    for (unsigned i = 0; i < 40; ++i)
        step(true);
    assert(reads == idle);
    apply(STUDIO_BACK, NULL);
    now -= 400; /* the animations did not advance meanwhile */
    for (unsigned i = 0; i < 100; ++i) {
        step(true);
        expect_in_step();
    }

    /* The page goes away while a request waits: it is withdrawn. */
    leave_request();
    const unsigned before = reads;
    replace_page();
    assert(!serve() && reads == before);
    apply(STUDIO_REPLACE, "home");
    assert(reads == before + 3);
    now = 0;
    drain();

    /* The page goes away in the middle of a read. The reader still owns the
       block and finishes into it. Stopping has to wait for that. */
    leave_request();
    during_read = stop_refused;
    assert(serve() && !during_read);
    assert(!serve());
    assert(studio_process() == STUDIO_OK); /* frees the block */
    apply(STUDIO_REPLACE, "home");
    now = 0;
    drain();
    for (unsigned i = 0; i < 100; ++i) {
        step(true);
        expect_in_step();
    }

    /* Stop with a request waiting, and with a block left behind by a read. */
    leave_request();
    assert(studio_stop() == STUDIO_OK && !serve());
    assert(studio_start(host, &port) == STUDIO_OK);
    during_read = replace_page;
    assert(serve() && !serve());
    assert(studio_stop() == STUDIO_OK && !serve());

    /* Failing on the second image must not expose the first frame request.
       Switch to a synchronous port without locks, then enable prefetch again. */
    reads = pending = 0;
    fail_after = 3;
    assert(studio_start(host, &port) == STUDIO_BUILD_FAILED && reads == 3 && pending == 0);
    assert(!serve() && lv_obj_get_child(host, 0) == NULL);
    const studio_port_t sync_port = {.context = &context, .read_asset = read_asset};
    assert(studio_start(host, &sync_port) == STUDIO_OK && studio_process() == STUDIO_OK);
    lv_tick_inc(FAST);
    lv_timer_handler();
    assert(!pending && shown(image(0)) == 1 && studio_stop() == STUDIO_OK);
    assert(studio_start(host, &port) == STUDIO_OK && pending == 1 && serve() && !serve());
    assert(studio_stop() == STUDIO_OK);

    /* Without the callback the same build reads its frames in the tick. */
    const studio_port_t plain = {
        .context = &context, .lock = lock, .unlock = unlock, .is_ui_thread = is_ui, .read_asset = read_asset};
    reads = pending = 0;
    assert(studio_start(host, &plain) == STUDIO_OK && reads == 4);
    lv_tick_inc(FAST);
    lv_timer_handler();
    assert(reads == 5 && !pending && !serve() && shown(image(0)) == 1);
    assert(studio_stop() == STUDIO_OK);

    /* Wrong file at startup: the card must be released even though the UI
       never started. Retrying in the same process can then open a good file. */
    /* A chunk shorter than the file header: reopening obeys the driver limit. */
    const studio_port_t sd = {
        .read_asset = storage_read, .asset_open = storage_open, .asset_close = storage_close, .asset_chunk = 7};
    card = CARD_WRONG_FILE;
    assert(studio_start(host, &sd) == STUDIO_INVALID && !file_open);
    card = CARD_OK;
    assert(studio_start(host, &sd) == STUDIO_OK && file_open);
    assert(studio_start(host, &sd) == STUDIO_BUSY && file_open);
    /* The next animation read fails. Reopening with another export must
       reject its header before consuming any of its image data. */
    card = CARD_REMOVED;
    lv_tick_inc(FAST);
    lv_timer_handler();
    assert(card == CARD_WRONG_FILE && !file_open && shown(image(0)) == 0);
    card = CARD_OK;
    lv_tick_inc(FAST);
    lv_timer_handler();
    assert(file_open && shown(image(0)) == 2);
    assert(studio_stop() == STUDIO_OK && !file_open);
    /* A reader task shares the open file through a lock of its own. */
    const studio_port_t unguarded = {.context = &context, .lock = lock, .unlock = unlock, .read_asset = storage_read,
                                     .asset_open = storage_open, .asset_pending = asset_pending};
    assert(studio_start(host, &unguarded) == STUDIO_INVALID && !file_open);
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
