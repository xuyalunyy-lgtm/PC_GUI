#include "studio_ui.h"
/* Beside the firmware directory: what the firmware at the other end includes. */
#include "../studio_dictionary.h"

#undef NDEBUG
#include <assert.h>
#include <string.h>

/* Runs against the dictionary variant of the project of data_tests.cpp: the
   lookups by name and by code, values that arrive as text, and both bridge
   examples exactly as the export wrote them. */
#include "examples/bridge_text.c"
#include "examples/bridge_binary.c"
/* The options of the export. With diagnostics, as in the export that has
   every option on, the last part below runs as well. */
#include "core/studio_features.h"

static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
#define fire(obj, code) lv_event_send(obj, code, NULL)
#define clear_state lv_obj_clear_state
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
#define fire(obj, code) lv_obj_send_event(obj, code, NULL)
#define clear_state lv_obj_remove_state
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    lv_display_flush_ready(display);
}
#endif

/* Widgets of the page "home", in the order of the project. */
enum {
    READING,
    NAME,
    GAUGE,
    VOLUME,
    TOGGLE,
    CHOICE,
    GO,
    PANEL,
    INPUT,
    MENU,
    TEMP,
    DIAL,
    WHEEL,
    LAMP,
    AMOUNT,
    CHECK,
    PING
};

static lv_obj_t *page;
static lv_obj_t *at(int widget) {
    return lv_obj_get_child(page, widget);
}
static const char *label_of(int widget) {
    return lv_label_get_text(lv_obj_get_child(at(widget), 0));
}
static bool checked(int widget) {
    return lv_obj_has_state(at(widget), LV_STATE_CHECKED);
}
static void process(void) {
    assert(studio_process() == STUDIO_OK);
}
static uint32_t child_count(lv_obj_t *obj) {
#if LVGL_VERSION_MAJOR == 8
    return lv_obj_get_child_cnt(obj);
#else
    return lv_obj_get_child_count(obj);
#endif
}
static const char *row_text(lv_obj_t *list, int row) {
#if LVGL_VERSION_MAJOR == 8
    return lv_list_get_btn_text(list, lv_obj_get_child(list, row));
#else
    return lv_list_get_button_text(list, lv_obj_get_child(list, row));
#endif
}

/* The link: what the bridges send, and in how many pieces. */
static uint8_t sent[1024];
static size_t sent_bytes, longest_piece;
static unsigned pieces;
static int link_token;
static void collect(void *context, const uint8_t *bytes, size_t size) {
    assert(context == &link_token && size && sent_bytes + size < sizeof sent);
    memcpy(sent + sent_bytes, bytes, size);
    sent_bytes += size;
    sent[sent_bytes] = 0;
    if (size > longest_piece)
        longest_piece = size;
    ++pieces;
}
static void forget(void) {
    sent_bytes = longest_piece = 0;
    pieces = 0;
    sent[0] = 0;
}
static bool sent_text(const char *expected) {
    return sent_bytes == strlen(expected) && !memcmp(sent, expected, sent_bytes);
}
static unsigned feed(const char *lines) {
    return bridge_text_feed((const uint8_t *)lines, strlen(lines));
}
static studio_status_t set(studio_data_t id, const char *text) {
    return studio_data_set_from_text(id, text);
}

/* A frame of bridge_binary.c, written as the firmware at the other end would. */
static const uint8_t *frame(unsigned id, int32_t value) {
    static uint8_t bytes[8];
    const uint32_t bits = (uint32_t)value;
    unsigned sum = 0;
    bytes[0] = 0xA5;
    bytes[1] = (uint8_t)(id & 0xFFu);
    bytes[2] = (uint8_t)(id >> 8 & 0xFFu);
    for (int i = 0; i < 4; ++i)
        bytes[3 + i] = (uint8_t)(bits >> (8 * i) & 0xFFu);
    for (int i = 0; i < 7; ++i)
        sum += bytes[i];
    bytes[7] = (uint8_t)(sum & 0xFFu);
    return bytes;
}

#if defined(STUDIO_DIAGNOSTICS) && STUDIO_DIAGNOSTICS
/* ---- With the log and the counters ----
   What the dictionary refuses is said and counted the way studio_data_set
   does it, and nothing that a link sends is a fault of the application. */
#include <stdio.h>
#include <stdlib.h>

enum { LINES = 16 };
static struct {
    studio_log_level_t level;
    char text[100];
} lines[LINES];
static unsigned said, heard; /* written by the UI, and compared below */

static void log_line(void *context, studio_log_level_t level, const char *message) {
    assert(context == &link_token && said < LINES && strlen(message) < sizeof lines[0].text);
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
/* Nothing else was said. */
static void quiet(void) {
    if (heard != said) {
        fprintf(stderr, "unexpected %d '%s'\n", (int)lines[heard].level, lines[heard].text);
        abort();
    }
    heard = said = 0;
}
/* The frame as LVGL drew it into the buffer of the display. */
static uint32_t drawn(lv_obj_t *host) {
    uint32_t sum = 0;
    lv_obj_invalidate(host);
    lv_refr_now(NULL);
    for (size_t i = 0; i < sizeof pixels / sizeof pixels[0]; ++i)
        sum = sum * 31u + pixels[i];
    return sum;
}

static void with_diagnostics(lv_obj_t *host) {
    const studio_port_t port = {.context = &link_token, .log = log_line};
    studio_stats_t stats;
    char text[100];
    /* What was called up to here waited for a log function: let it go. */
    assert(studio_start(host, NULL) == STUDIO_OK && studio_stop() == STUDIO_OK && !said);

    /* While the UI is stopped, the next start says it. A write that gets as
       far as studio_data_set is reported there, under its name. */
    assert(set(STUDIO_DATA_SPEED, "1") == STUDIO_INVALID && set(STUDIO_DATA_SPEED, "x") == STUDIO_INVALID);
    assert(studio_data_find(NULL) == STUDIO_DATA_COUNT && !said);
    assert(studio_start(host, &port) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    expect(STUDIO_LOG_FAULT, "studio_data_set: called while stopped");
    expect(STUDIO_LOG_WARN, "data 3: text is not a number");
    expect(STUDIO_LOG_FAULT, "studio_data_find: name is NULL");
    expect(STUDIO_LOG_INFO, "page 0 shown");
    quiet();
    assert(studio_stats(&stats) && !stats.data_accepted && !stats.data_rejected);

    /* A text that is no number, a number that 32 bits do not hold, a data
       point that does not exist: warnings, like a value outside its range,
       said by the next pass. Repeats cost one line. */
    assert(set(STUDIO_DATA_SPEED, "fast") == STUDIO_INVALID && set(STUDIO_DATA_SPEED, "") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "-") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_POWER, "maybe") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "99999999999") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TEMPERATURE, "2147483648") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_COUNT, "1") == STUDIO_INVALID && !said);
    process();
    expect(STUDIO_LOG_WARN, "data 3: text is not a number (3 times)");
    expect(STUDIO_LOG_WARN, "data 5: text is not a number");
    expect(STUDIO_LOG_WARN, "data 3: number outside 32 bits");
    expect(STUDIO_LOG_WARN, "data 0: number outside 32 bits");
    snprintf(text, sizeof text, "data %d: no such data point", (int)STUDIO_DATA_COUNT);
    expect(STUDIO_LOG_WARN, text);
    quiet();
    assert(studio_stats(&stats) && !stats.data_accepted && stats.data_rejected == 7);
    /* What the data point refuses is said once, by the function that
       refuses it. A NULL text is the only call against the rules here. */
    assert(set(STUDIO_DATA_SPEED, "2001") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TITLE, "thirteen byte") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, NULL) == STUDIO_INVALID && set(STUDIO_DATA_TITLE, NULL) == STUDIO_INVALID);
    assert(set(STUDIO_DATA_COUNT, NULL) == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "7") == STUDIO_OK && set(STUDIO_DATA_TITLE, "seven") == STUDIO_OK);
    assert(set(STUDIO_DATA_POWER, "on") == STUDIO_OK && !said);
    process();
    expect(STUDIO_LOG_WARN, "data 3: value 2001 outside 0..2000");
    expect(STUDIO_LOG_WARN, "data 6: text longer than 12 bytes");
    expect(STUDIO_LOG_FAULT, "studio_data_set_from_text: text is NULL (3 times)");
    quiet();
    assert(studio_stats(&stats) && stats.data_accepted == 3 && stats.data_rejected == 12);
    assert(!strcmp(label_of(READING), "v 0.7 km/h") && !strcmp(label_of(NAME), "seven") && checked(TOGGLE));
    /* A lookup that finds nothing is an answer. */
    assert(studio_data_find("absent") == STUDIO_DATA_COUNT && studio_data_from_code(9) == STUDIO_DATA_COUNT);
    assert(!studio_data_info(STUDIO_DATA_COUNT) && !studio_event_name(STUDIO_EVENT_COUNT));
    process();
    quiet();

    /* The bridges. A name or a code that the design does not have and a
       frame for a text are dropped by the bridge. A value is refused by its
       data point. Whatever the other end sends, there is no fault. */
    assert(feed("absent=1\nspeed=fast\nspeed=2001\nnonsense\n") == 4);
    assert(bridge_binary_feed(frame(9, 1), 8) == 1 && bridge_binary_feed(frame(0, 1), 8) == 1);
    assert(bridge_binary_feed(frame(STUDIO_CODE_TITLE, 1), 8) == 1);
    assert(bridge_binary_feed(frame(STUDIO_CODE_LEVEL, 101), 8) == 1);
    assert(feed("level=41\n") == 0 && bridge_binary_feed(frame(STUDIO_CODE_LEVEL, 42), 8) == 0 && !said);
    process();
    expect(STUDIO_LOG_WARN, "data 3: text is not a number");
    expect(STUDIO_LOG_WARN, "data 3: value 2001 outside 0..2000");
    expect(STUDIO_LOG_WARN, "data 4: value 101 outside 0..100");
    quiet();
    assert(lv_bar_get_value(at(GAUGE)) == 42);
    assert(studio_stats(&stats) && stats.data_accepted == 5 && stats.data_rejected == 15);
    /* An event goes out through the bridge, and is counted. */
    const uint32_t events = stats.events;
    assert(bridge_text_start(collect, &link_token) == STUDIO_OK);
    forget();
    fire(at(PING), LV_EVENT_CLICKED);
    assert(sent_text("event ping=0\n") && studio_stats(&stats) && stats.events == events + 1 && !said);

    /* The page is drawn with the fonts of the export, whatever a pixel of
       their glyphs takes: another colour of the text is another frame. */
    const uint32_t frame_before = drawn(host);
    assert(frame_before == drawn(host));
    unsigned labels = 0;
    for (uint32_t i = 0; i < child_count(page); ++i) {
        lv_obj_t *label = lv_obj_get_child(at((int)i), 0);
        if (!label || !lv_obj_check_type(label, &lv_label_class))
            continue;
        lv_obj_set_style_text_color(label, lv_color_hex(0xff0000), 0);
        ++labels;
    }
    assert(labels && frame_before != drawn(host));

    assert(studio_stop() == STUDIO_OK);
    expect(STUDIO_LOG_INFO, "stopped");
    quiet();
    assert(studio_stats(&stats) && stats.data_accepted == 5 && stats.data_rejected == 15);
    assert(stats.page_builds == 1);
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

    /* ---- Lookups: constant tables, usable before the UI starts. ---- */
    /* Every data point of the project by name, the built-in ones too. */
    static const struct {
        const char *name;
        studio_data_t id;
        unsigned code;
        int type;
    } points[] = {
        {"temperature", STUDIO_DATA_TEMPERATURE, 0, STUDIO_TYPE_INT},
        {"alarm", STUDIO_DATA_ALARM, 0, STUDIO_TYPE_BOOL},
        {"door", STUDIO_DATA_DOOR, 0, STUDIO_TYPE_BOOL},
        {"speed", STUDIO_DATA_SPEED, STUDIO_CODE_SPEED, STUDIO_TYPE_INT},
        {"level", STUDIO_DATA_LEVEL, STUDIO_CODE_LEVEL, STUDIO_TYPE_INT},
        {"power", STUDIO_DATA_POWER, STUDIO_CODE_POWER, STUDIO_TYPE_BOOL},
        {"title", STUDIO_DATA_TITLE, STUDIO_CODE_TITLE, STUDIO_TYPE_TEXT},
        {"mode", STUDIO_DATA_MODE, STUDIO_CODE_MODE, STUDIO_TYPE_INT},
        {"rows", STUDIO_DATA_ROWS, STUDIO_CODE_ROWS, STUDIO_TYPE_TEXT},
        {"cells", STUDIO_DATA_CELLS, 0, STUDIO_TYPE_TEXT},
        {"series", STUDIO_DATA_SERIES, STUDIO_CODE_SERIES, STUDIO_TYPE_TEXT},
        {"text_bytes", STUDIO_DATA_TEXT_BYTES, 0, STUDIO_TYPE_INT},
        {"mask_bytes", STUDIO_DATA_MASK_BYTES, STUDIO_CODE_MASK_BYTES, STUDIO_TYPE_INT},
        {"offset", STUDIO_DATA_OFFSET, STUDIO_CODE_OFFSET, STUDIO_TYPE_INT},
        /* Named after the dictionary itself: nothing of it is in their way. */
        {"info", STUDIO_DATA_INFO, STUDIO_CODE_INFO, STUDIO_TYPE_INT},
        {"find", STUDIO_DATA_FIND, STUDIO_CODE_FIND, STUDIO_TYPE_BOOL},
        {"from_code", STUDIO_DATA_FROM_CODE, STUDIO_CODE_FROM_CODE, STUDIO_TYPE_TEXT},
        {"set_from_text", STUDIO_DATA_SET_FROM_TEXT, STUDIO_CODE_SET_FROM_TEXT, STUDIO_TYPE_INT},
        {"code", STUDIO_DATA_CODE, STUDIO_CODE_CODE, STUDIO_TYPE_INT},
        {"min", STUDIO_DATA_MIN, 0, STUDIO_TYPE_INT},
        {"max", STUDIO_DATA_MAX, 0, STUDIO_TYPE_INT},
        {"bytes", STUDIO_DATA_BYTES, 0, STUDIO_TYPE_TEXT},
        {"type_int", STUDIO_DATA_TYPE_INT, 0, STUDIO_TYPE_BOOL},
    };
    assert(sizeof points / sizeof points[0] == STUDIO_DATA_COUNT);
    for (unsigned i = 0; i < STUDIO_DATA_COUNT; ++i) {
        const studio_data_info_t *info = studio_data_info(points[i].id);
        assert(points[i].id == (studio_data_t)i && info && !strcmp(info->name, points[i].name));
        assert(info->code == points[i].code && info->type == points[i].type);
        assert(studio_data_find(points[i].name) == points[i].id);
        if (points[i].code)
            assert(studio_data_from_code((uint16_t)points[i].code) == points[i].id);
    }
    /* The codes are the ones of the project, wherever the data point stands. */
    assert(STUDIO_CODE_SPEED == 10 && STUDIO_CODE_LEVEL == 11 && STUDIO_CODE_POWER == 12 &&
           STUDIO_CODE_TITLE == 20);
    assert(STUDIO_CODE_MODE == 65535 && STUDIO_CODE_ROWS == 300 && STUDIO_CODE_SERIES == 7);
    assert(STUDIO_CODE_MASK_BYTES == 1 && STUDIO_CODE_OFFSET == 2 && STUDIO_CODE_INFO == 100);
    assert(studio_data_from_code(65535) == STUDIO_DATA_MODE &&
           studio_data_from_code(1) == STUDIO_DATA_MASK_BYTES);
    /* What is not there. A data point without a code is not found by 0. */
    assert(studio_data_find(NULL) == STUDIO_DATA_COUNT && studio_data_find("") == STUDIO_DATA_COUNT);
    assert(studio_data_find("Speed") == STUDIO_DATA_COUNT && studio_data_find("spee") == STUDIO_DATA_COUNT);
    assert(studio_data_find("speed ") == STUDIO_DATA_COUNT &&
           studio_data_find("speedy") == STUDIO_DATA_COUNT);
    assert(studio_data_find("count") == STUDIO_DATA_COUNT &&
           studio_data_find("page_enter") == STUDIO_DATA_COUNT);
    assert(studio_data_from_code(0) == STUDIO_DATA_COUNT && studio_data_from_code(3) == STUDIO_DATA_COUNT);
    assert(studio_data_from_code(13) == STUDIO_DATA_COUNT &&
           studio_data_from_code(65534) == STUDIO_DATA_COUNT);
    assert(!studio_data_info(STUDIO_DATA_COUNT) && !studio_data_info((studio_data_t)-1));
    /* Ranges, and the bytes a text holds. The header for the other end agrees. */
    const studio_data_info_t *info = studio_data_info(STUDIO_DATA_SPEED);
    assert(info->minimum == 0 && info->maximum == 2000 && STUDIO_MIN_SPEED == 0 && STUDIO_MAX_SPEED == 2000);
    info = studio_data_info(STUDIO_DATA_MODE);
    assert(info->minimum == -5 && info->maximum == 9 && STUDIO_MIN_MODE == -5 && STUDIO_MAX_MODE == 9);
    info = studio_data_info(STUDIO_DATA_TEMPERATURE);
    assert(info->minimum == INT32_MIN && info->maximum == INT32_MAX);
    assert(STUDIO_MIN_TEMPERATURE == INT32_MIN && STUDIO_MAX_TEMPERATURE == INT32_MAX);
    assert(STUDIO_MIN_SET_FROM_TEXT == INT32_MIN && STUDIO_MIN_OFFSET == -200 && STUDIO_MAX_OFFSET == 10);
    info = studio_data_info(STUDIO_DATA_POWER);
    assert(info->minimum == 0 && info->maximum == 1);
    info = studio_data_info(STUDIO_DATA_TITLE);
    assert(info->minimum == 0 && info->maximum == 12 && STUDIO_BYTES_TITLE == 12 && STUDIO_BYTES_ROWS == 64);
    assert(STUDIO_BYTES_CELLS == 64 && STUDIO_BYTES_FROM_CODE == 8);
    /* Events by name, and their numbers for the other end. */
    static const struct {
        const char *name;
        studio_event_id_t id;
        int number;
    } events[] = {
        {"amount", STUDIO_EVENT_AMOUNT, STUDIO_EVENTID_AMOUNT},
        {"entered", STUDIO_EVENT_ENTERED, STUDIO_EVENTID_ENTERED},
        {"go", STUDIO_EVENT_GO, STUDIO_EVENTID_GO},
        {"mode", STUDIO_EVENT_MODE, STUDIO_EVENTID_MODE},
        {"picked", STUDIO_EVENT_PICKED, STUDIO_EVENTID_PICKED},
        {"ping", STUDIO_EVENT_PING, STUDIO_EVENTID_PING},
        {"power", STUDIO_EVENT_POWER, STUDIO_EVENTID_POWER},
        {"volume", STUDIO_EVENT_VOLUME, STUDIO_EVENTID_VOLUME},
        {"page_enter", STUDIO_EVENT_PAGE_ENTER, STUDIO_EVENTID_PAGE_ENTER},
        {"page_leave", STUDIO_EVENT_PAGE_LEAVE, STUDIO_EVENTID_PAGE_LEAVE},
    };
    assert(sizeof events / sizeof events[0] == STUDIO_EVENT_COUNT);
    for (unsigned i = 0; i < STUDIO_EVENT_COUNT; ++i)
        assert(events[i].id == (studio_event_id_t)i && events[i].number == (int)i &&
               !strcmp(studio_event_name(events[i].id), events[i].name));
    assert(!studio_event_name(STUDIO_EVENT_COUNT) && !studio_event_name((studio_event_id_t)-1));

    /* Nothing is written before start, as with studio_data_set. */
    assert(set(STUDIO_DATA_SPEED, "1") == STUDIO_INVALID && set(STUDIO_DATA_TITLE, "x") == STUDIO_INVALID);
    assert(feed("speed=1\n") == 1);
    /* The bridge listens from the start: the first page is reported. */
    assert(bridge_text_start(collect, &link_token) == STUDIO_OK);
    assert(studio_start(host, NULL) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    assert(sent_text("event page_enter=0\n") && pieces == 1);
    forget();
    process();
    assert(!strcmp(label_of(READING), "design"));

    /* ---- Values that arrive as text ---- */
    /* A whole number: digits, and a minus sign in front. */
    assert(set(STUDIO_DATA_SPEED, "0") == STUDIO_OK && set(STUDIO_DATA_SPEED, "2000") == STUDIO_OK);
    assert(set(STUDIO_DATA_SPEED, "-0") == STUDIO_OK && set(STUDIO_DATA_SPEED, "007") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(READING), "v 0.7 km/h"));
    static const char *const refused[] = {"",     "-",   "+5",   "--1", " 5",  "5 ",  "5\n",
                                          "\t5",  "5.0", "5,0",  "1-",  "5a",  "1e3", "0x10",
                                          "true", "on",  "five", "-1",  "2001"};
    for (unsigned i = 0; i < sizeof refused / sizeof refused[0]; ++i)
        assert(set(STUDIO_DATA_SPEED, refused[i]) == STUDIO_INVALID);
    /* More than 32 bits hold, more than 64, more than 128. A full-width 5. */
    assert(set(STUDIO_DATA_SPEED, "99999999999") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "4294967297") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "-4294967295") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "18446744073709551617") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "340282366920938463463374607431768211457") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, "\357\274\225") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_SPEED, NULL) == STUDIO_INVALID);
    assert(set(STUDIO_DATA_COUNT, "1") == STUDIO_INVALID && set((studio_data_t)-1, "1") == STUDIO_INVALID);
    process();
    assert(!strcmp(label_of(READING), "v 0.7 km/h"));
    /* The whole range of 32 bits, and one step outside. */
    assert(set(STUDIO_DATA_TEMPERATURE, "2147483647") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(TEMP), "2147483647 \302\260C"));
    assert(set(STUDIO_DATA_TEMPERATURE, "-2147483648") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(TEMP), "-2147483648 \302\260C"));
    assert(set(STUDIO_DATA_TEMPERATURE, "-0000000000000000000000002147483647") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(TEMP), "-2147483647 \302\260C"));
    assert(set(STUDIO_DATA_TEMPERATURE, "2147483648") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TEMPERATURE, "-2147483649") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TEMPERATURE, "21474836470") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TEMPERATURE, "-21474836480") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TEMPERATURE, "-9223372036854775808") == STUDIO_INVALID);
    process();
    assert(!strcmp(label_of(TEMP), "-2147483647 \302\260C"));
    /* The limits of the data point, both ends included. */
    assert(set(STUDIO_DATA_MODE, "-5") == STUDIO_OK && set(STUDIO_DATA_MODE, "9") == STUDIO_OK);
    assert(set(STUDIO_DATA_MODE, "-6") == STUDIO_INVALID && set(STUDIO_DATA_MODE, "10") == STUDIO_INVALID);
    assert(set(STUDIO_DATA_MODE, "2") == STUDIO_OK);
    process();
    assert(lv_dropdown_get_selected(at(CHOICE)) == 2);
    /* A switch: 0 and 1, and four words in small or capital letters. */
    static const char *const on[] = {"1", "01", "true", "TRUE", "True", "tRuE", "on", "ON", "On"};
    static const char *const off[] = {"0", "-0", "false", "FALSE", "False", "off", "OFF", "oFf"};
    for (unsigned i = 0; i < sizeof on / sizeof on[0]; ++i) {
        assert(set(STUDIO_DATA_POWER, on[i]) == STUDIO_OK);
        process();
        assert(checked(TOGGLE) && checked(CHECK));
        assert(set(STUDIO_DATA_POWER, off[i % (sizeof off / sizeof off[0])]) == STUDIO_OK);
        process();
        assert(!checked(TOGGLE) && !checked(CHECK));
    }
    static const char *const neither[] = {"",  "2",   "-1",    "yes",   "no",  "y",
                                          "t", "tru", "truee", "true ", " on", "onn",
                                          "o", "of",  "offf",  "fals",  "1.0", "enabled"};
    for (unsigned i = 0; i < sizeof neither / sizeof neither[0]; ++i)
        assert(set(STUDIO_DATA_POWER, neither[i]) == STUDIO_INVALID);
    process();
    assert(!checked(TOGGLE));
    /* A text is taken as it is: an empty one, a word of a switch, a number. */
    assert(set(STUDIO_DATA_TITLE, "twelve bytes") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(NAME), "twelve bytes"));
    assert(set(STUDIO_DATA_TITLE, "thirteen byte") == STUDIO_INVALID &&
           set(STUDIO_DATA_TITLE, NULL) == STUDIO_INVALID);
    assert(set(STUDIO_DATA_TITLE, "true") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(NAME), "true"));
    assert(set(STUDIO_DATA_TITLE, " -5 ") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(NAME), " -5 "));
    assert(set(STUDIO_DATA_TITLE, "") == STUDIO_OK);
    process();
    assert(!strcmp(label_of(NAME), ""));

    /* ---- The text bridge: data in ---- */
    assert(feed("speed=123\n") == 0);
    process();
    assert(!strcmp(label_of(READING), "v 12.3 km/h"));
    /* CR LF, several lines at once, a built-in data point by its name. */
    assert(feed("level=40\r\npower=on\r\ntemperature=-7\r\n") == 0);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 40 && checked(TOGGLE) && !strcmp(label_of(TEMP), "-7 \302\260C"));
    /* A line arrives in pieces of any size. */
    assert(feed("tit") == 0 && feed("le=Kit") == 0 && feed("") == 0 && feed("chen") == 0);
    process();
    assert(!strcmp(label_of(NAME), ""));
    assert(feed("\n") == 0);
    process();
    assert(!strcmp(label_of(NAME), "Kitchen"));
    /* A value may contain '=', and a backslash keeps the character after it. */
    assert(feed("title=a=b\\\\c\\=\n") == 0);
    process();
    assert(!strcmp(label_of(NAME), "a=b\\c="));
    /* Empty lines are nothing. */
    assert(feed("\n\r\n\n") == 0);
    /* A malformed line is counted and dropped. The lines around it are applied. */
    assert(feed("speed=1\nnonsense\nlevel=2\n") == 1);
    process();
    assert(!strcmp(label_of(READING), "v 0.1 km/h") && lv_bar_get_value(at(GAUGE)) == 2);
    assert(feed("absent=1\n") == 1 && feed("=5\n") == 1 && feed("speed\n") == 1 && feed(" speed=5\n") == 1);
    assert(feed("Speed=5\n") == 1 && feed("speed =5\n") == 1 && feed("speed= 5\n") == 1);
    assert(feed("speed=fast\n") == 1 && feed("speed=2001\n") == 1 && feed("power=maybe\n") == 1);
    assert(feed("title=thirteen byte\n") == 1 && feed("title=dangling\\\n") == 1);
    assert(feed("speed=5\nspeed=x\nspeed=\nmode=99\n") == 3);
    assert(bridge_text_feed((const uint8_t *)"speed=6\0007\n", 10) == 1); /* a zero byte inside a line */
    process();
    assert(!strcmp(label_of(READING), "v 0.5 km/h") && !strcmp(label_of(NAME), "a=b\\c="));
    /* The longest line the design can need fits: "cells=" and 64 bytes, in
       two columns as the table was designed. */
    char line[BRIDGE_LINE_BYTES + 16];
    assert(BRIDGE_LINE_BYTES == 70);
    memset(line, 'x', sizeof line);
    memcpy(line, "cells=a\tb", 9);
    line[BRIDGE_LINE_BYTES] = '\n';
    assert(bridge_text_feed((const uint8_t *)line, BRIDGE_LINE_BYTES + 1) == 0);
    /* ...and one byte more does not: the line is dropped as a whole, even if
       its start would be a value, and the next line is read as usual. */
    memset(line, '0', sizeof line);
    memcpy(line, "speed=", 6);
    line[BRIDGE_LINE_BYTES] = '7';
    line[BRIDGE_LINE_BYTES + 1] = '\n';
    assert(set(STUDIO_DATA_SPEED, "0000000000000000000000000000000000000000000000000000000000000000000007") ==
           STUDIO_OK);
    assert(set(STUDIO_DATA_SPEED, "5") == STUDIO_OK);
    assert(bridge_text_feed((const uint8_t *)line, BRIDGE_LINE_BYTES + 2) == 1);
    /* A stream that never ends a line costs no memory. */
    memset(line, 'y', sizeof line);
    for (int i = 0; i < 1000; ++i)
        assert(bridge_text_feed((const uint8_t *)line, sizeof line) == 0);
    assert(feed("\nlevel=41\n") == 1);
    process();
    assert(!strcmp(label_of(READING), "v 0.5 km/h") && lv_bar_get_value(at(GAUGE)) == 41);

    /* ---- The text bridge: events out ---- */
    forget();
    fire(at(PING), LV_EVENT_CLICKED);
    assert(sent_text("event ping=0\n") && pieces == 1);
    forget();
    /* A slider that is held reports when it is let go. */
    lv_obj_add_state(at(VOLUME), LV_STATE_PRESSED);
    lv_bar_set_value(at(VOLUME), 55, LV_ANIM_OFF);
    fire(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    lv_bar_set_value(at(VOLUME), 60, LV_ANIM_OFF);
    fire(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    assert(!sent_bytes);
    clear_state(at(VOLUME), LV_STATE_PRESSED);
    fire(at(VOLUME), LV_EVENT_RELEASED);
    assert(sent_text("event volume=60\n") && pieces == 1);
    forget();
    lv_obj_add_state(at(CHECK), LV_STATE_CHECKED);
    fire(at(CHECK), LV_EVENT_VALUE_CHANGED);
    lv_dropdown_set_selected(at(CHOICE), 1);
    fire(at(CHOICE), LV_EVENT_VALUE_CHANGED);
    assert(sent_text("event power=1\nevent mode=1\n") && pieces == 2);
    forget();
    /* An entered text is written as a text value is read. */
    lv_textarea_set_text(at(INPUT), "a\\b\nc\td");
    fire(at(INPUT), LV_EVENT_READY);
    assert(sent_text("event entered=a\\\\b\\nc\\td\n") && pieces == 1);
    forget();
    /* A long one goes out in pieces of up to 64 bytes. */
    lv_textarea_set_text(at(INPUT), "0123456789012345678901234567890123456789012345678901234567890123456789");
    fire(at(INPUT), LV_EVENT_READY);
    assert(
        sent_text("event entered=0123456789012345678901234567890123456789012345678901234567890123456789\n"));
    assert(pieces == 2 && longest_piece == 64);
    forget();
    /* The sign of a value, down to the number that has no positive twin. */
    studio_event_t made = {STUDIO_EVENT_AMOUNT, INT32_MIN, NULL, false};
    text_event(NULL, &made);
    made.value = -15;
    text_event(NULL, &made);
    made.value = INT32_MAX;
    text_event(NULL, &made);
    assert(sent_text("event amount=-2147483648\nevent amount=-15\nevent amount=2147483647\n"));
    forget();

    /* A page change is reported too, and the rows of a list travel on one line. */
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_LIVE) == STUDIO_OK);
    process();
    assert(sent_text("event page_leave=0\nevent page_enter=2\n"));
    forget();
    lv_obj_t *live = lv_obj_get_child(host, -1);
    lv_obj_t *list = lv_obj_get_child(live, 0), *grid = lv_obj_get_child(live, 1);
    assert(child_count(list) == 2 && !strcmp(lv_table_get_cell_value(grid, 0, 0), "a"));
    assert(strlen(lv_table_get_cell_value(grid, 0, 1)) == 62); /* the longest line arrived whole */
    assert(feed("rows=A\\nB\\nC\ncells=one\\ttwo\\nthree\n") == 0);
    process();
    assert(child_count(list) == 3 && !strcmp(row_text(list, 2), "C"));
    assert(!strcmp(lv_table_get_cell_value(grid, 0, 1), "two") &&
           !strcmp(lv_table_get_cell_value(grid, 1, 0), "three"));
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK);
    process();
    assert(studio_stack_size() == 1 && page == lv_obj_get_child(host, 0));
    assert(sent_text("event page_leave=2\nevent page_enter=0\n"));
    forget();

    /* ---- The binary bridge ---- */
    /* Data in works without a start. The text bridge still has the events. */
    assert(bridge_binary_feed(frame(STUDIO_CODE_LEVEL, 33), 8) == 0);
    assert(bridge_binary_feed(frame(STUDIO_CODE_POWER, 0), 8) == 0);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 33 && !checked(TOGGLE));
    /* A code above 255, a negative value, a frame in two pieces. */
    const uint8_t *bytes = frame(STUDIO_CODE_MODE, -5);
    assert(bytes[1] == 0xFF && bytes[2] == 0xFF && bytes[3] == 0xFB && bytes[6] == 0xFF);
    assert(bridge_binary_feed(bytes, 3) == 0 && bridge_binary_feed(bytes + 3, 5) == 0);
    process();
    assert(lv_dropdown_get_selected(at(CHOICE)) == 0);
    assert(bridge_binary_feed(frame(STUDIO_CODE_MODE, 2), 8) == 0);
    process();
    assert(lv_dropdown_get_selected(at(CHOICE)) == 2);
    /* Two frames at once. */
    uint8_t two[24];
    memcpy(two, frame(STUDIO_CODE_LEVEL, 34), 8);
    memcpy(two + 8, frame(STUDIO_CODE_SPEED, 2000), 8);
    assert(bridge_binary_feed(two, 16) == 0);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 34 && !strcmp(label_of(READING), "v 200.0 km/h"));
    /* Refused: no such code, no code at all, outside the range, a text. */
    assert(bridge_binary_feed(frame(9, 1), 8) == 1 && bridge_binary_feed(frame(0, 1), 8) == 1);
    assert(bridge_binary_feed(frame(STUDIO_CODE_LEVEL, 101), 8) == 1);
    assert(bridge_binary_feed(frame(STUDIO_CODE_LEVEL, -1), 8) == 1);
    assert(bridge_binary_feed(frame(STUDIO_CODE_POWER, 2), 8) == 1);
    assert(bridge_binary_feed(frame(STUDIO_CODE_TITLE, 1), 8) == 1);
    /* Noise before a frame is skipped. A damaged frame is counted, and the
       reader finds the next one: here it starts inside the damaged one. */
    memcpy(two, "\x01\x02\x03", 3);
    memcpy(two + 3, frame(STUDIO_CODE_LEVEL, 35), 8);
    assert(bridge_binary_feed(two, 11) == 0);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 35);
    memcpy(two, frame(STUDIO_CODE_LEVEL, 36), 8);
    two[7] ^= 0x10;
    assert(bridge_binary_feed(two, 8) == 1);
    memcpy(two, "\xA5\x0B\x00", 3); /* the start of a frame that never ends */
    memcpy(two + 3, frame(STUDIO_CODE_LEVEL, 37), 8);
    assert(bridge_binary_feed(two, 11) == 1);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 37);
    assert(bridge_binary_feed(frame(STUDIO_CODE_LEVEL, 38), 8) == 0);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 38);
    /* A damaged frame is counted once, however many of its bytes look like
       the start of a frame: here the four bytes of the value are 0xA5 each.
       The frame behind it is applied. */
    uint8_t three[24];
    memcpy(three, frame(STUDIO_CODE_SET_FROM_TEXT, -1515870811), 8);
    assert(three[3] == 0xA5 && three[4] == 0xA5 && three[5] == 0xA5 && three[6] == 0xA5);
    assert(bridge_binary_feed(three, 8) == 0); /* whole, it is a frame like any other */
    three[7] ^= 0x10;
    memcpy(three + 8, frame(STUDIO_CODE_LEVEL, 39), 8);
    assert(bridge_binary_feed(three, 16) == 1);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 39);
    /* Two damaged frames, one behind the other, are two. Byte by byte too. */
    memcpy(three + 8, three, 8);
    memcpy(three + 16, frame(STUDIO_CODE_LEVEL, 40), 8);
    assert(bridge_binary_feed(three, 24) == 2);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 40);
    memcpy(three + 16, frame(STUDIO_CODE_LEVEL, 41), 8);
    unsigned dropped = 0;
    for (int i = 0; i < 24; ++i)
        dropped += bridge_binary_feed(three + i, 1);
    process();
    assert(dropped == 2 && lv_bar_get_value(at(GAUGE)) == 41);
    /* Events out: the number of the event and its value, low byte first. */
    assert(!sent_bytes);
    assert(bridge_binary_start(collect, &link_token) == STUDIO_OK);
    fire(at(PING), LV_EVENT_CLICKED);
    assert(sent_bytes == 8 && pieces == 1 && !memcmp(sent, frame(STUDIO_EVENTID_PING, 0), 8));
    forget();
    lv_obj_add_state(at(VOLUME), LV_STATE_PRESSED);
    lv_bar_set_value(at(VOLUME), 70, LV_ANIM_OFF);
    fire(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    assert(!sent_bytes);
    clear_state(at(VOLUME), LV_STATE_PRESSED);
    fire(at(VOLUME), LV_EVENT_RELEASED);
    assert(sent_bytes == 8 && !memcmp(sent, frame(STUDIO_EVENTID_VOLUME, 70), 8));
    forget();
    made.id = STUDIO_EVENT_PAGE_LEAVE;
    made.value = INT32_MIN;
    binary_event(NULL, &made);
    assert(sent_bytes == 8 && !memcmp(sent, frame(STUDIO_EVENTID_PAGE_LEAVE, INT32_MIN), 8));
    assert(sent[1] == STUDIO_EVENT_PAGE_LEAVE && sent[2] == 0 && sent[3] == 0 && sent[6] == 0x80);
    forget();
    /* Without a function to send with, nothing goes out. */
    assert(bridge_binary_start(NULL, NULL) == STUDIO_OK);
    fire(at(PING), LV_EVENT_CLICKED);
    assert(!sent_bytes);

    assert(studio_stop() == STUDIO_OK);
    assert(set(STUDIO_DATA_SPEED, "1") == STUDIO_INVALID && studio_data_find("speed") == STUDIO_DATA_SPEED);
#if defined(STUDIO_DIAGNOSTICS) && STUDIO_DIAGNOSTICS
    with_diagnostics(host);
#endif
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    return 0;
}
