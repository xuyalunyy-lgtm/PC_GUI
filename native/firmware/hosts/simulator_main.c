/* Interactive desktop host. Compile alongside the C files in ui_sources.txt and
   its matching LVGL library. stdin and stdout carry exactly one command and
   one frame at a time, with no unsolicited frame on startup. */
#include "studio_ui.h"
#include "core/studio_features.h"
#include "list_scroll.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#if LV_COLOR_DEPTH != 16 || LVGL_VERSION_PATCH != 0
#error "Simulator requires the same RGB565 LVGL build as the preview"
#endif

#ifdef STUDIO_IMAGE_READ
/* The asset file is linked into this program. A board reads it from flash. */
extern const uint8_t studio_sim_pixels[];
static bool read_asset(void *context, uint32_t offset, void *buffer, uint32_t size) {
    (void)context;
    memcpy(buffer, studio_sim_pixels + offset, size);
    return true;
}
#endif

#if LVGL_VERSION_MAJOR == 8
typedef lv_disp_t display_t;
typedef lv_indev_drv_t pointer_t;
static lv_disp_drv_t driver;
static lv_disp_draw_buf_t draw_buffer;
static lv_indev_drv_t input_driver;
#else
typedef lv_display_t display_t;
typedef lv_indev_t pointer_t;
#endif
static display_t *display;
static lv_indev_t *pointer;
static uint8_t *pixels, *rgba;
static size_t stride;
static lv_point_t position;
static bool pressed;
static lv_obj_t *pressed_button;
static uint16_t initial_page;

static lv_obj_t *active_screen(void) {
#if LVGL_VERSION_MAJOR == 8
    return lv_disp_get_scr_act(display);
#else
    return lv_display_get_screen_active(display);
#endif
}

static lv_obj_t *button_at_pointer(void) {
    lv_obj_t *obj = lv_indev_search_obj(active_screen(), &position);
#if LVGL_VERSION_MAJOR == 8
    return obj && lv_obj_check_type(obj, &lv_btn_class) ? obj : NULL;
#else
    return obj && lv_obj_check_type(obj, &lv_button_class) ? obj : NULL;
#endif
}

static void read_pointer(pointer_t *device, lv_indev_data_t *data) {
    (void)device;
    data->point = position;
    data->state = pressed ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
}

#if LVGL_VERSION_MAJOR == 8
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(drv);
}
#else
static void flush(display_t *screen, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    lv_display_flush_ready(screen);
}
#endif

#ifdef STUDIO_HAS_EVENTS
/* The last thing the user did, sent to the editor with the next frame. */
static int event_id = -1, event_held;
static long event_value;
static void on_event(void *context, const studio_event_t *event) {
    (void)context;
    /* The editor shows what the user did, not which page is on top. */
    if (event->id == STUDIO_EVENT_PAGE_ENTER || event->id == STUDIO_EVENT_PAGE_LEAVE)
        return;
    event_id = (int)event->id;
    event_value = (long)event->value;
    event_held = event->held;
}
#else
enum { event_id = -1, event_held = 0, event_value = 0 };
#endif

static bool confirm(void *context, const char *page, const char *widget) {
    (void)context;
    (void)page;
    (void)widget;
    /* Simulate an acknowledgement via the same FIFO used by firmware. */
    return studio_post(STUDIO_ALARM, 0) == STUDIO_OK;
}

/* What the UI of a project with diagnostics reports. Frames and answers go
   to stdout, so stderr does not disturb them. The editor reads stderr only
   when this process ends unexpectedly, and shows its first 500 bytes: lines
   written as they come would push the reason out of that message. So the
   newest lines wait here, and main writes them after the reason. A line
   takes up to two bytes more than it has here: its end on Windows. */
enum { LOG_BYTES = 384 };
static char log_tail[LOG_BYTES];
static size_t log_used;

static void log_line(void *context, studio_log_level_t level, const char *message) {
    static const char prefix[] = "studio: ";
    const size_t length = strlen(message), need = sizeof prefix + length; /* with the line end */
    (void)context;
    (void)level;
    if (need > LOG_BYTES)
        return;
    /* The oldest lines make room. */
    while (log_used + need > LOG_BYTES) {
        const char *end = memchr(log_tail, '\n', log_used);
        const size_t drop = (size_t)(end - log_tail) + 1;
        memmove(log_tail, log_tail + drop, log_used - drop);
        log_used -= drop;
    }
    memcpy(log_tail + log_used, prefix, sizeof prefix - 1);
    memcpy(log_tail + log_used + sizeof prefix - 1, message, length);
    log_used += need;
    log_tail[log_used - 1] = '\n';
}

#ifdef STUDIO_HAS_ROWS
#include "sample_rows.h"
#endif

static bool start(void) {
    lv_init();
#if LVGL_VERSION_MAJOR == 8
    stride = STUDIO_WIDTH * sizeof(lv_color_t);
#else
    stride = lv_draw_buf_width_to_stride(STUDIO_WIDTH, LV_COLOR_FORMAT_RGB565);
#endif
    pixels = calloc(STUDIO_HEIGHT, stride);
    rgba = malloc((size_t)STUDIO_WIDTH * STUDIO_HEIGHT * 4);
    if (!pixels || !rgba)
        return false;
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_init(&draw_buffer, pixels, NULL, STUDIO_WIDTH * STUDIO_HEIGHT);
    lv_disp_drv_init(&driver);
    driver.hor_res = STUDIO_WIDTH;
    driver.ver_res = STUDIO_HEIGHT;
    driver.draw_buf = &draw_buffer;
    driver.full_refresh = true;
    driver.flush_cb = flush;
    display = lv_disp_drv_register(&driver);
    if (!display)
        return false;
    lv_obj_t *host = lv_disp_get_scr_act(display);
    lv_indev_drv_init(&input_driver);
    input_driver.type = LV_INDEV_TYPE_POINTER;
    input_driver.disp = display;
    input_driver.read_cb = read_pointer;
    pointer = lv_indev_drv_register(&input_driver);
    if (!pointer)
        return false;
#else
    display = lv_display_create(STUDIO_WIDTH, STUDIO_HEIGHT);
    if (!display)
        return false;
    lv_display_set_color_format(display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(display, pixels, NULL, STUDIO_HEIGHT * stride, LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *host = lv_display_get_screen_active(display);
    pointer = lv_indev_create();
    if (!pointer)
        return false;
    lv_indev_set_type(pointer, LV_INDEV_TYPE_POINTER);
    lv_indev_set_display(pointer, display);
    lv_indev_set_read_cb(pointer, read_pointer);
#endif
    lv_obj_remove_style_all(host);
    lv_obj_clear_flag(host, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(host, LV_SCROLLBAR_MODE_OFF);
    const studio_port_t port = {
        .on_confirm = confirm,
#ifdef STUDIO_IMAGE_READ
        .read_asset = read_asset,
#endif
        .log = log_line,
    };
#ifdef STUDIO_HAS_EVENTS
    studio_on_any(on_event, NULL);
#endif
    if (studio_start(host, &port) != STUDIO_OK)
        return false;
#ifdef STUDIO_HAS_ROWS
    for (unsigned i = 0; i < STUDIO_DATA_COUNT; ++i)
        (void)studio_rows_source((studio_data_t)i, studio_sample_row, NULL);
#endif
    initial_page = studio_current_page();
    return true;
}

static void stop(void) {
    if (pointer)
        lv_indev_delete(pointer);
    if (studio_current_page() != STUDIO_PAGE_INVALID)
        studio_stop();
#if LVGL_VERSION_MAJOR == 8
    if (display)
        lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    if (display)
        lv_display_delete(display);
#endif
    free(pixels);
    free(rgba);
}

static bool send_frame(void) {
    lv_refr_now(display);
    uint8_t *out = rgba;
    for (int y = 0; y < STUDIO_HEIGHT; ++y) {
        const uint16_t *src = (const uint16_t *)(pixels + y * stride);
        for (int x = 0; x < STUDIO_WIDTH; ++x) {
            const unsigned pixel = src[x];
            const unsigned r = pixel >> 11, g = (pixel >> 5) & 63, b = pixel & 31;
            *out++ = (uint8_t)((r << 3) | (r >> 2));
            *out++ = (uint8_t)((g << 2) | (g >> 4));
            *out++ = (uint8_t)((b << 3) | (b >> 2));
            *out++ = 255;
        }
    }
    const char *id = "-";
    unsigned token = 0, width = 0, height = 0;
#ifdef STUDIO_HAS_VIDEO
    studio_video_t video;
    if (studio_video_get(&video) == STUDIO_OK) {
        id = video.id;
        token = video.token;
        width = video.width;
        height = video.height;
    }
#endif
    const unsigned bytes = (unsigned)STUDIO_WIDTH * STUDIO_HEIGHT * 4u;
    const int reported = event_id;
#ifdef STUDIO_HAS_EVENTS
    event_id = -1;
#endif
    /* Only an active LVGL animation or scroll needs additional idle ticks. */
    return printf("FRAME %u %u %u %u %s %u %u %d %ld %d%s\n", bytes, (unsigned)studio_current_page(),
                  (unsigned)studio_stack_size(), token, id, width, height, reported, (long)event_value,
                  (int)event_held, studio_input_animating(pointer) ? " 1" : "") > 0 &&
           fwrite(rgba, 1, bytes, stdout) == bytes && fflush(stdout) == 0;
}

#ifdef STUDIO_HAS_VIDEO
static uint8_t *frame;
static size_t capacity;

static bool receive_video(uint32_t token, uint32_t bytes) {
    if (!bytes || bytes > 2047u * 2047u * 4u || bytes % 4u)
        return false;
    if (bytes > capacity) {
        uint8_t *next = realloc(frame, bytes);
        if (!next)
            return false;
        capacity = bytes;
        frame = next;
    }
    if (fread(frame, 1, bytes, stdin) != bytes)
        return false;
    /* Drain stale frames, including the last frame of a closed page. */
    studio_video_t video;
    if (studio_video_get(&video) != STUDIO_OK || video.token != token)
        return true;
    if (bytes != (uint32_t)video.width * video.height * 4u)
        return false;
    uint8_t *dest = frame;
#if STUDIO_COMPACT_VIDEO
    /* Decoders deliver RGBA. For opaque frames, pack directly into the
       transfer buffer instead of first building a 3/4-byte intermediate. */
    uint8_t alpha = 255;
    for (uint32_t at = 3; at < bytes; at += 4)
        alpha &= frame[at];
    if (alpha == 255) {
        for (uint32_t at = 0; at < bytes; at += 4) {
            const unsigned r = frame[at], g = frame[at + 1], b = frame[at + 2];
            *dest++ = (uint8_t)(((g & 28u) << 3) | (b >> 3));
            *dest++ = (uint8_t)((r & 248u) | (g >> 5));
        }
        return studio_video_frame_rgb565(token, frame, bytes / 2) == STUDIO_OK;
    }
#endif
#if LVGL_VERSION_MAJOR == 9 && STUDIO_VIDEO_BYTES_PER_PIXEL == 3
    /* RGB565A8 keeps the alpha of the frame behind its colours. That part of
       the buffer is still unread RGBA while the colours are packed. */
    const uint32_t count = bytes / 4u;
    uint8_t *plane = malloc(count);
    if (!plane)
        return false;
    for (uint32_t i = 0; i < count; ++i) {
        const unsigned r = frame[i * 4u], g = frame[i * 4u + 1], b = frame[i * 4u + 2];
        plane[i] = frame[i * 4u + 3];
        *dest++ = (uint8_t)(((g & 28u) << 3) | (b >> 3));
        *dest++ = (uint8_t)((r & 248u) | (g >> 5));
    }
    memcpy(dest, plane, count);
    free(plane);
    return studio_video_frame(token, frame, count * 3u) == STUDIO_OK;
#else
    for (uint32_t at = 0; at < bytes; at += 4) {
        const unsigned r = frame[at], g = frame[at + 1], b = frame[at + 2], a = frame[at + 3];
#if STUDIO_VIDEO_BYTES_PER_PIXEL == 3
        *dest++ = (uint8_t)(((g & 28u) << 3) | (b >> 3));
        *dest++ = (uint8_t)((r & 248u) | (g >> 5));
#else
        *dest++ = (uint8_t)b;
        *dest++ = (uint8_t)g;
        *dest++ = (uint8_t)r;
#endif
        *dest++ = (uint8_t)a;
    }
    return studio_video_frame(token, frame, (uint32_t)(dest - frame)) == STUDIO_OK;
#endif
}
#endif

static bool process(void) {
    studio_status_t s = studio_process();
    /* A click on Back at the root or a push onto a full stack is a no-op. */
    if (s == STUDIO_OK || s == STUDIO_AT_ROOT || s == STUDIO_STACK_FULL || s == STUDIO_STALE)
        return true;
    fprintf(stderr, "studio_process failed (%d)\n", (int)s);
    return false;
}

static bool execute(const char *op, const int64_t *arg, int count) {
    if (!strcmp(op, "tick") && count == 1 && arg[0] >= 0 && arg[0] <= 3600000) {
        lv_tick_inc((uint32_t)arg[0]);
        lv_timer_handler();
    } else if (!strcmp(op, "wheel") && count == 3 && arg[0] >= 0 && arg[0] < STUDIO_WIDTH && arg[1] >= 0 &&
               arg[1] < STUDIO_HEIGHT && arg[2] >= -4096 && arg[2] <= 4096) {
        if (!pressed)
            studio_wheel_list(pointer, active_screen(), (int)arg[0], (int)arg[1], (int)arg[2]);
    } else if (!strcmp(op, "pointer") && count == 3 && arg[0] >= INT16_MIN && arg[0] <= INT16_MAX &&
               arg[1] >= INT16_MIN && arg[1] <= INT16_MAX && (arg[2] == 0 || arg[2] == 1)) {
        position.x = (int)arg[0];
        position.y = (int)arg[1];
        /* The host may coalesce movement or deliver only press/release. A
           button released elsewhere must not navigate. Leave sliders, key
           matrices and all other drag handling to LVGL. */
        if (!pressed && arg[2])
            pressed_button = button_at_pointer();
        if (pressed && !arg[2] &&
            (position.x < 0 || position.x >= STUDIO_WIDTH || position.y < 0 || position.y >= STUDIO_HEIGHT ||
             (pressed_button && button_at_pointer() != pressed_button)))
            lv_indev_wait_release(pointer);
        pressed = arg[2] != 0;
        if (!pressed)
            pressed_button = NULL;
        /* Process every press, drag and release before the next timer tick. */
#if LVGL_VERSION_MAJOR == 8
        lv_indev_read_timer_cb(input_driver.read_timer);
#else
        lv_indev_read(pointer);
#endif
    } else if (!strcmp(op, "sample") && count == 3 && arg[0] >= INT32_MIN && arg[0] <= INT32_MAX &&
               arg[1] >= -1 && arg[1] <= 1 && arg[2] >= -1 && arg[2] <= 1) {
        if (studio_post(STUDIO_TEMPERATURE, (int32_t)arg[0]) != STUDIO_OK ||
            (arg[1] != -1 && studio_post(STUDIO_ALARM, (int32_t)arg[1]) != STUDIO_OK) ||
            (arg[2] != -1 && studio_post(STUDIO_DOOR, (int32_t)arg[2]) != STUDIO_OK))
            return false;
    } else if (!strcmp(op, "data") && count == 2 && arg[0] >= 0 && arg[0] < STUDIO_DATA_COUNT &&
               arg[1] >= INT32_MIN && arg[1] <= INT32_MAX) {
        if (studio_data_set((studio_data_t)arg[0], (int32_t)arg[1]) != STUDIO_OK)
            return false;
#ifdef STUDIO_HAS_VIDEO
    } else if (!strcmp(op, "video") && count == 2 && arg[0] > 0 && arg[0] <= UINT32_MAX && arg[1] > 0 &&
               arg[1] <= UINT32_MAX) {
        if (!receive_video((uint32_t)arg[0], (uint32_t)arg[1]))
            return false;
#endif
    } else {
        studio_operation_t nav;
        if (!strcmp(op, "back") && count == 0)
            nav = STUDIO_BACK;
        else if (!strcmp(op, "root") && count == 0)
            nav = STUDIO_ROOT;
        else if (!strcmp(op, "page") && count == 1 && arg[0] >= 0 && arg[0] < STUDIO_PAGE_COUNT)
            nav = STUDIO_REPLACE;
        else
            return false;
        pressed = false;
        pressed_button = NULL;
        lv_indev_reset(pointer, NULL);
        if (studio_post(nav, nav == STUDIO_REPLACE ? (int32_t)arg[0] : 0) != STUDIO_OK)
            return false;
        if (nav == STUDIO_ROOT) {
            /* page may have replaced the bottom entry. Restore the initial
               page too, without throwing away the current device samples. */
            if (!process())
                return false;
            if (studio_current_page() != initial_page &&
                studio_post(STUDIO_REPLACE, initial_page) != STUDIO_OK)
                return false;
        }
    }
    return process();
}

enum { TEXT_BYTES = 1024 };

#ifdef STUDIO_TEXT_STORAGE_BYTES
/* "text <data point> <bytes in hexadecimal, or - for none>" */
static bool set_text(const char *point, const char *hex) {
    char text[TEXT_BYTES + 1], *end;
    if (!point || !hex)
        return false;
    errno = 0;
    const long id = strtol(point, &end, 10);
    size_t length = 0;
    if (errno || *end || id < 0 || id >= STUDIO_DATA_COUNT)
        return false;
    for (; strcmp(hex, "-") && hex[2 * length]; ++length) {
        unsigned byte;
        if (length + 1 == sizeof text || sscanf(hex + 2 * length, "%2x", &byte) != 1 || !hex[2 * length + 1])
            return false;
        text[length] = (char)byte;
    }
    text[length] = 0;
    return studio_data_set_text((studio_data_t)id, text) == STUDIO_OK;
}
#endif

static int run(void) {
    char line[2 * TEXT_BYTES + 32]; /* hex bytes plus command, ID, newline and NUL */
    const char *space = " \t\r\n";
    while (fgets(line, sizeof line, stdin)) {
        if (!strchr(line, '\n'))
            return 2;
        const char *op = strtok(line, space);
        if (!op)
            return 2;
#ifdef STUDIO_TEXT_STORAGE_BYTES
        if (!strcmp(op, "text")) {
            const char *point = strtok(NULL, space), *hex = strtok(NULL, space);
            if (strtok(NULL, space) || !set_text(point, hex) || !process())
                return 2;
            if (!send_frame())
                return 3;
            continue;
        }
#endif
        int64_t args[3];
        int count = 0;
        for (char *part = strtok(NULL, space); part; part = strtok(NULL, space)) {
            if (count == 3)
                return 2;
            char *end;
            errno = 0;
            args[count++] = strtoll(part, &end, 10);
            if (errno || *end)
                return 2;
        }
        if (!strcmp(op, "quit") && !count)
            return 0;
        if (!execute(op, args, count))
            return 2;
        if (!send_frame())
            return 3;
    }
    return ferror(stdin) ? 2 : 0;
}

int main(void) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    int status = start() ? run() : 1;
    if (status)
        fprintf(stderr, "Simulator %s failed\n",
                status == 1   ? "startup"
                : status == 2 ? "command"
                              : "output");
    stop();
    /* What the UI said last, with what it said while it stopped. */
    fwrite(log_tail, 1, log_used, stderr);
#ifdef STUDIO_HAS_VIDEO
    free(frame);
#endif
    return status;
}
