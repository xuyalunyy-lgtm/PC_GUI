#include "studio_ui.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Runs against the project of exporter_tests.cpp, compiled with
   -DSTUDIO_DIAGNOSTICS=1: what the UI says when a request of a button is
   not carried out. */
#if !defined(STUDIO_DIAGNOSTICS) || !STUDIO_DIAGNOSTICS
#error "This check needs -DSTUDIO_DIAGNOSTICS=1"
#endif

#if LVGL_VERSION_MAJOR == 8
#define send_click(obj) lv_event_send(obj, LV_EVENT_CLICKED, NULL)
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels) {
    (void)area;
    (void)pixels;
    lv_disp_flush_ready(drv);
}
#else
#define send_click(obj) lv_obj_send_event(obj, LV_EVENT_CLICKED, NULL)
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels) {
    (void)area;
    (void)pixels;
    lv_display_flush_ready(display);
}
#endif

enum { LINES = 16 };
static struct {
    studio_log_level_t level;
    char text[120];
} lines[LINES];
static unsigned said, heard;

static void log_line(void *context, studio_log_level_t level, const char *message) {
    (void)context;
    assert(said < LINES && strlen(message) < sizeof lines[0].text);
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
static void shown(const char *page) {
    char text[40];
    snprintf(text, sizeof text, "page %d shown", (int)studio_page_index(page));
    expect(STUDIO_LOG_INFO, text);
}

static unsigned asked;
static bool refuse(void *context, const char *page, const char *widget) {
    (void)context;
    assert(!strcmp(page, "detail") && !strcmp(widget, "ack"));
    ++asked;
    return false;
}

/* The page "detail" and its buttons: 1 confirms, 2 goes back. */
static lv_obj_t *detail(lv_obj_t *host) {
    assert(studio_post(STUDIO_PUSH, studio_page_index("detail")) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK && studio_stack_size() == 2);
    shown("detail");
    quiet();
    return lv_obj_get_child(host, 1);
}

int main(void) {
    lv_init();
    static lv_color_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_t buffer;
    lv_disp_drv_t driver;
    lv_disp_draw_buf_init(&buffer, pixels, NULL, STUDIO_WIDTH * STUDIO_HEIGHT);
    lv_disp_drv_init(&driver);
    driver.hor_res = STUDIO_WIDTH;
    driver.ver_res = STUDIO_HEIGHT;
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
    const studio_port_t port = {.on_confirm = refuse, .log = log_line};
    const studio_port_t deaf = {.log = log_line};

    /* The application refuses what a confirm button asks for. */
    assert(studio_start(host, &port) == STUDIO_OK);
    shown("home");
    quiet();
    lv_obj_t *page = detail(host);
    send_click(lv_obj_get_child(page, 1));
    assert(!said && studio_process() == STUDIO_EVENT_REJECTED && asked == 1);
    expect(STUDIO_LOG_WARN, "confirm request refused by on_confirm");
    quiet();
    /* The page went back before the request of its other button was
       looked at: that request is for a page that is gone. */
    send_click(lv_obj_get_child(page, 2));
    send_click(lv_obj_get_child(page, 1));
    assert(studio_process() == STUDIO_STALE && asked == 1 && studio_stack_size() == 1);
    shown("home");
    expect(STUDIO_LOG_INFO, "request of an earlier page dropped");
    quiet();
    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();

    /* A port without on_confirm: nobody is there to ask. */
    assert(studio_start(host, &deaf) == STUDIO_OK);
    shown("home");
    quiet();
    page = detail(host);
    send_click(lv_obj_get_child(page, 1));
    assert(studio_process() == STUDIO_EVENT_REJECTED && asked == 1);
    expect(STUDIO_LOG_WARN, "confirm request dropped: the port has no on_confirm");
    quiet();
    studio_stats_t stats;
    assert(studio_stats(&stats) && stats.page_builds == 2 && stats.queue_peak == 1 &&
           !stats.requests_dropped);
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
