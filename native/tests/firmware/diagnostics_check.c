#include "studio_ui.h"
#include "core/studio_features.h" /* where the option of the export is */

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Runs against the project of data_tests.cpp, exported with diagnostics or
   compiled with -DSTUDIO_DIAGNOSTICS=1 as an integrator would switch them
   on: what the UI says when something goes wrong, at which level, and what
   it counts. */
#if !defined(STUDIO_DIAGNOSTICS) || !STUDIO_DIAGNOSTICS
#error "This check needs an export with diagnostics, or -DSTUDIO_DIAGNOSTICS=1"
#endif

static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
#define send_click(obj) lv_event_send(obj, LV_EVENT_CLICKED, NULL)
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
#define send_click(obj) lv_obj_send_event(obj, LV_EVENT_CLICKED, NULL)
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    lv_display_flush_ready(display);
}
#endif

/* The numbers in the expected lines are the IDs of the fixture. */
typedef char fixture_ids[STUDIO_DATA_SPEED == 3 && STUDIO_DATA_LEVEL == 4 && STUDIO_DATA_TITLE == 6 &&
                                 STUDIO_DATA_SERIES == 10 && STUDIO_DATA_OFFSET == 13 &&
                                 STUDIO_DATA_COUNT == 14 && STUDIO_EVENT_COUNT == 10 &&
                                 STUDIO_PAGE_COUNT == 3 && STUDIO_PAGE_LIVE == 2
                             ? 1
                             : -1];

static bool locked;
static bool ui = true; /* false: the caller is another task */
static int token;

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

/* Every line the UI writes, in order. */
enum { LINES = 80 };
static struct {
    studio_log_level_t level;
    char text[120];
} lines[LINES];
static unsigned said, heard; /* written by the UI, and compared below */
static bool nested;          /* the log function calls the UI once more */
/* The log function starts the UI, once. */
static lv_obj_t *restart_host;
static const studio_port_t *restart_port;

static void log_line(void *context, studio_log_level_t level, const char *message) {
    /* Only in the UI thread, and never inside the critical section. */
    assert(context == &token && ui && !locked);
    assert(said < LINES && strlen(message) < sizeof lines[0].text && !strchr(message, '\n'));
    lines[said].level = level;
    strcpy(lines[said].text, message);
    ++said;
    if (nested) {
        nested = false;
        assert(!studio_stats(NULL)); /* reported by the next pass, not from in here */
    }
    if (restart_host) {
        lv_obj_t *host = restart_host;
        restart_host = NULL;
        assert(studio_start(host, restart_port) == STUDIO_OK);
    }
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
/* Nothing else was said. */
static void quiet(void) {
    if (heard != said) {
        fprintf(stderr, "unexpected %d '%s'\n", (int)lines[heard].level, lines[heard].text);
        abort();
    }
    heard = said = 0;
}

static unsigned events;
static bool reenter;                   /* a handler runs the UI, which is not allowed */
static unsigned slow_pass, slow_build; /* milliseconds that pass meanwhile */
static void on_event(void *context, const studio_event_t *event) {
    assert(context == &token && event->id < STUDIO_EVENT_COUNT);
    ++events;
    if (reenter && event->id == STUDIO_EVENT_PAGE_LEAVE)
        assert(studio_process() == STUDIO_BUSY && studio_stop() == STUDIO_BUSY);
    lv_tick_inc(slow_pass);
    slow_pass = 0;
}
static const lv_font_t *font(void *context, uint16_t size) {
    (void)size;
    assert(context == &token);
    lv_tick_inc(slow_build);
    slow_build = 0;
    return NULL;
}
static void process(void) {
    assert(studio_process() == STUDIO_OK && !locked);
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
    const studio_port_t port = {.context = &token,
                                .lock = lock,
                                .unlock = unlock,
                                .is_ui_thread = in_ui,
                                .font = font,
                                .log = log_line};
    studio_port_t half = port, silent = port, loop = port;
    half.unlock = NULL;
    silent.log = NULL;
    loop.lock = NULL;
    loop.unlock = NULL;
    studio_stats_t stats;
    char text[120];

    /* While the UI is stopped there is nobody to tell. What is called then
       is said by the next start, in the thread of the log function. */
    memset(&stats, 255, sizeof stats);
    assert(studio_stats(&stats) && !stats.events && !stats.page_builds && !stats.data_rejected);
    assert(studio_data_set(STUDIO_DATA_SPEED, 1) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_SPEED, 2) == STUDIO_INVALID);
    assert(studio_process() == STUDIO_INVALID && !studio_stats(NULL));
    ui = false;
    assert(studio_start(host, &port) == STUDIO_WRONG_THREAD && !said);
    ui = true;
    /* Every reason why a start is refused has its line. */
    assert(studio_start(NULL, &port) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_data_set: called while stopped (2 times)");
    expect(STUDIO_LOG_FAULT, "studio_process: called while stopped");
    expect(STUDIO_LOG_FAULT, "studio_stats: out is NULL");
    expect(STUDIO_LOG_FAULT, "studio_start: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_start: host is NULL");
    quiet();
    assert(studio_start(host, &half) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_start: the port needs lock and unlock together");
    quiet();
    assert(studio_on_any(on_event, &token) == STUDIO_OK);
    slow_build = 5;
    assert(studio_start(host, &port) == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    assert(studio_start(host, &port) == STUDIO_BUSY && !said);
    process();
    expect(STUDIO_LOG_FAULT, "studio_start: already started");
    quiet();
    /* The counters start with the session. */
    assert(studio_stats(&stats) && stats.page_builds == 1 && stats.events == 1 && events == 1);
    assert(!stats.data_accepted && !stats.data_rejected && !stats.page_build_failures && !stats.queue_peak);
    assert(!stats.requests_dropped && !stats.asset_reads && !stats.asset_retries && !stats.asset_failures);
    assert(stats.longest_build_ms == 5 && !stats.longest_process_ms);
#if (LVGL_VERSION_MAJOR == 8 && !LV_MEM_CUSTOM) ||                                                           \
    (LVGL_VERSION_MAJOR == 9 && LV_USE_STDLIB_MALLOC == LV_STDLIB_BUILTIN)
    assert(stats.heap_peak > 0);
#else
    assert(!stats.heap_peak); /* only LVGL's own allocator can tell */
#endif

    /* A value outside its range is refused where it comes in, and reported
       by the next pass. Repeats cost one line, with the latest value. */
    assert(studio_data_set(STUDIO_DATA_SPEED, 2001) == STUDIO_INVALID && !said);
    process();
    expect(STUDIO_LOG_WARN, "data 3: value 2001 outside 0..2000");
    quiet();
    for (int i = 0; i < 3; ++i)
        assert(studio_data_set(STUDIO_DATA_OFFSET, 11 + i) == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "thirteen byte") == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_SPEED, 7) == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "twelve bytes") == STUDIO_OK && !said);
    process();
    expect(STUDIO_LOG_WARN, "data 13: value 13 outside -200..10 (3 times)");
    expect(STUDIO_LOG_WARN, "data 6: text longer than 12 bytes");
    quiet();
    assert(studio_stats(&stats) && stats.data_accepted == 2 && stats.data_rejected == 5);

    /* A call against the rules is a fault that names the function and the
       argument. The call returns what it always returned. */
    assert(studio_data_set(STUDIO_DATA_COUNT, 0) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_TITLE, 1) == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_SPEED, "1") == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, NULL) == STUDIO_INVALID);
    assert(studio_post((studio_operation_t)99, 0) == STUDIO_INVALID);
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_COUNT) == STUDIO_INVALID);
    assert(studio_page_index(NULL) == STUDIO_PAGE_INVALID && !said);
    process();
    expect(STUDIO_LOG_FAULT, "studio_data_set: id 14 out of range");
    expect(STUDIO_LOG_FAULT, "studio_data_set: data 6 is text");
    expect(STUDIO_LOG_FAULT, "studio_data_set_text: data 3 is not text");
    expect(STUDIO_LOG_FAULT, "studio_data_set_text: text is NULL");
    expect(STUDIO_LOG_FAULT, "studio_post: operation 99 out of range");
    expect(STUDIO_LOG_FAULT, "studio_post: page 3 out of range");
    expect(STUDIO_LOG_FAULT, "studio_page_index: id is NULL");
    quiet();
    assert(studio_stats(&stats) && stats.data_accepted == 2 && stats.data_rejected == 9);
    /* The functions of the UI thread say it at once, where a debugger shows
       the caller. */
    assert(studio_on(STUDIO_EVENT_COUNT, on_event, NULL) == STUDIO_INVALID);
    expect(STUDIO_LOG_FAULT, "studio_on: id 10 out of range");
    assert(!studio_stats(NULL));
    expect(STUDIO_LOG_FAULT, "studio_stats: out is NULL");
    quiet();
    /* Called by another thread, they return their error, and the UI thread
       reports it. */
    ui = false;
    assert(studio_process() == STUDIO_WRONG_THREAD && studio_stop() == STUDIO_WRONG_THREAD);
    assert(studio_current_page() == STUDIO_PAGE_HOME && studio_stack_size() == 1);
    assert(studio_on_any(on_event, &token) == STUDIO_WRONG_THREAD && !studio_stats(&stats) && !said);
    ui = true;
    process();
    expect(STUDIO_LOG_FAULT, "studio_process: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_stop: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_current_page: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_stack_size: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_on_any: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_stats: called from the wrong thread");
    quiet();

    /* Another task writes a value that is refused and more requests than
       the queue holds. Nothing is said in its context, nor inside the lock:
       log_line checks both. The next pass of the UI thread reports it. */
    ui = false;
    assert(studio_data_set(STUDIO_DATA_LEVEL, 101) == STUDIO_INVALID);
    for (int i = 0; i < STUDIO_QUEUE_CAPACITY; ++i)
        assert(studio_post(STUDIO_REPLACE, STUDIO_PAGE_HOME) == STUDIO_OK);
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_CHILD) == STUDIO_QUEUE_FULL);
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_QUEUE_FULL && !said && !locked);
    ui = true;
    slow_pass = 7;
    process();
    expect(STUDIO_LOG_WARN, "data 4: value 101 outside 0..100");
    expect(STUDIO_LOG_WARN, "request queue full: 2 dropped");
    for (int i = 0; i < STUDIO_QUEUE_CAPACITY; ++i)
        expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    assert(studio_stats(&stats) && stats.queue_peak == STUDIO_QUEUE_CAPACITY && stats.requests_dropped == 2);
    assert(stats.page_builds == 1 + STUDIO_QUEUE_CAPACITY && stats.data_rejected == 10);
    assert(stats.events == events && events == 1 + 2 * STUDIO_QUEUE_CAPACITY);
    assert(stats.longest_process_ms == 7 && stats.longest_build_ms == 5);
    /* Each drop is reported once. */
    process();
    quiet();

    /* More reports than the UI keeps between two passes: the first ones are
       said, the rest is counted. */
    for (int i = 0; i < 10; ++i)
        assert(studio_data_set((studio_data_t)(STUDIO_DATA_COUNT + i), 0) == STUDIO_INVALID);
    process();
    for (int i = 0; i < 8; ++i) {
        snprintf(text, sizeof text, "studio_data_set: id %d out of range", STUDIO_DATA_COUNT + i);
        expect(STUDIO_LOG_FAULT, text);
    }
    expect(STUDIO_LOG_WARN, "2 more reports were lost");
    quiet();

    /* A handler may not run or stop the UI. */
    reenter = true;
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_LIVE) == STUDIO_OK);
    process();
    reenter = false;
    expect(STUDIO_LOG_FAULT, "studio_process: not allowed inside a handler or a callback");
    expect(STUDIO_LOG_FAULT, "studio_stop: not allowed inside a handler or a callback");
    expect(STUDIO_LOG_INFO, "page 2 shown");
    quiet();
    /* Text that a chart cannot show leaves it as it was, and is reported
       with the data point, the widget and the page. */
    assert(studio_data_set_text(STUDIO_DATA_SERIES, "1,x") == STUDIO_OK);
    process();
    expect(STUDIO_LOG_WARN, "data 10: content rejected by widget 2 of page 2");
    quiet();
    assert(studio_data_set_text(STUDIO_DATA_SERIES, "1,2") == STUDIO_OK);
    process();
    quiet();

    /* Why a request from the queue was not carried out. */
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK);
    process();
    expect(STUDIO_LOG_INFO, "page 0 shown");
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK && studio_process() == STUDIO_AT_ROOT);
    expect(STUDIO_LOG_INFO, "page request ignored: already at the first page");
    quiet();
    for (int i = 1; i < STUDIO_STACK_CAPACITY; ++i) {
        assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_CHILD) == STUDIO_OK);
        process();
        expect(STUDIO_LOG_INFO, "page 1 shown");
        quiet();
    }
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_CHILD) == STUDIO_OK && studio_process() == STUDIO_STACK_FULL);
    snprintf(text, sizeof text, "page request refused: the stack holds %d pages", STUDIO_STACK_CAPACITY);
    expect(STUDIO_LOG_WARN, text);
    quiet();
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK);
    process();
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    /* The button "go" is clicked twice before the UI runs: the second
       request comes from a page that the first one has left. */
    lv_obj_t *go = lv_obj_get_child(lv_obj_get_child(host, 0), 6);
    send_click(go);
    send_click(go);
    assert(studio_process() == STUDIO_STALE && studio_current_page() == STUDIO_PAGE_CHILD);
    expect(STUDIO_LOG_INFO, "page 1 shown");
    expect(STUDIO_LOG_INFO, "request of an earlier page dropped");
    quiet();
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_OK);
    process();
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();

    /* A report that repeats is counted as far as the counter goes. */
    for (long i = 0; i < 70000; ++i)
        assert(studio_data_set(STUDIO_DATA_LEVEL, 101) == STUDIO_INVALID);
    process();
    expect(STUDIO_LOG_WARN, "data 4: value 101 outside 0..100 (65535 times or more)");
    quiet();

    /* A log function that calls the UI again is not called from inside
       itself: that report waits for the next pass. */
    nested = true;
    assert(studio_on(STUDIO_EVENT_COUNT, NULL, NULL) == STUDIO_INVALID && !nested);
    expect(STUDIO_LOG_FAULT, "studio_on: id 10 out of range");
    quiet();
    process();
    expect(STUDIO_LOG_FAULT, "studio_stats: out is NULL");
    quiet();

    /* The counters stay readable after the stop. From then on nothing is
       said, and the next session begins at zero. */
    assert(studio_stats(&stats));
    const uint32_t builds = stats.page_builds;
    assert(builds && studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();
    memset(&stats, 0, sizeof stats);
    assert(studio_stats(&stats) && stats.page_builds == builds && stats.events == events);
    assert(studio_data_set(STUDIO_DATA_SPEED, 1) == STUDIO_INVALID && !said);
    /* A port without a log function: everything is counted, nothing is said. */
    assert(studio_start(host, &silent) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_SPEED, 2001) == STUDIO_INVALID);
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_COUNT) == STUDIO_INVALID && !studio_stats(NULL));
    process();
    assert(studio_stats(&stats) && stats.page_builds == 1 && stats.data_rejected == 1 &&
           !stats.data_accepted);
    assert(studio_stop() == STUDIO_OK && !said);

    /* A port without a lock promises that every call comes from one loop.
       The call of another thread goes through as it always did, and is
       reported. */
    assert(studio_start(host, &loop) == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "page 0 shown");
    ui = false;
    assert(studio_data_set(STUDIO_DATA_SPEED, 5) == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "x") == STUDIO_OK);
    assert(studio_post(STUDIO_REPLACE, STUDIO_PAGE_CHILD) == STUDIO_OK && said == 1);
    ui = true;
    process();
    expect(STUDIO_LOG_FAULT, "studio_data_set: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_data_set_text: called from the wrong thread");
    expect(STUDIO_LOG_FAULT, "studio_post: called from the wrong thread");
    expect(STUDIO_LOG_INFO, "page 1 shown");
    quiet();
    assert(studio_stats(&stats) && stats.data_accepted == 2 && !stats.data_rejected && stats.queue_peak == 1);
    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();

    /* A log function that starts the UI when it hears that a start was
       refused: the start that was refused must not take the log and the
       counters of the session that now runs. */
    restart_host = host;
    restart_port = &port;
    assert(studio_start(NULL, &port) == STUDIO_BUSY && !restart_host);
    expect(STUDIO_LOG_FAULT, "studio_start: host is NULL");
    quiet();
    assert(studio_current_page() == STUDIO_PAGE_HOME);
    assert(studio_data_set(STUDIO_DATA_SPEED, 2001) == STUDIO_INVALID);
    process();
    expect(STUDIO_LOG_INFO, "page 0 shown");
    expect(STUDIO_LOG_WARN, "data 3: value 2001 outside 0..2000");
    quiet();
    assert(studio_stats(&stats) && stats.page_builds == 1 && stats.data_rejected == 1 && stats.events == 1);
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
