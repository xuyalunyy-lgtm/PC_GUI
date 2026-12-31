#include "studio_ui.h"

#include <math.h>
#undef NDEBUG
#include <assert.h>
#include <string.h>

/* Runs against the project of data_tests.cpp: data points of every type,
   every bound property, and every control that reports what the user did. */
static uint16_t pixels[STUDIO_WIDTH * STUDIO_HEIGHT];
#if LVGL_VERSION_MAJOR == 8
#define send(obj, code) lv_event_send(obj, code, NULL)
#define clear_state lv_obj_clear_state
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    lv_disp_flush_ready(driver);
}
#else
#define send(obj, code) lv_obj_send_event(obj, code, NULL)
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

static bool locked;
static bool reject_edit;
static unsigned wakeups, events;
static studio_event_t last;
static char entered[16];

static void lock(void *context) {
    (void)context;
    assert(!locked);
    locked = true;
}
static void unlock(void *context) {
    (void)context;
    assert(locked);
    locked = false;
}
static bool in_ui(void *context) {
    (void)context;
    return true;
}
static void wake(void *context) {
    (void)context;
    assert(!locked);
    ++wakeups;
}
/* Which page is shown: the same handlers, kept apart from what the user did. */
static unsigned entered_pages, left_pages, pings;
static int32_t shown_page = -1, left_page = -1;
static int token;
static void on_ping(void *context, const studio_event_t *event) {
    /* The handler of one event runs before the one for all events. */
    assert(context == &token && event->id == STUDIO_EVENT_PING && last.id != STUDIO_EVENT_PING);
    ++pings;
}
static void on_event(void *context, const studio_event_t *event) {
    assert(!locked && event->id < STUDIO_EVENT_COUNT && context == &token);
    assert(studio_process() == STUDIO_BUSY && studio_stop() == STUDIO_BUSY);
    if (event->id == STUDIO_EVENT_PAGE_LEAVE) {
        ++left_pages;
        left_page = event->value;
        return;
    }
    if (event->id == STUDIO_EVENT_PAGE_ENTER) {
        /* A page is left before the next one is entered. */
        assert(left_pages == entered_pages && !event->text && !event->held);
        ++entered_pages;
        shown_page = event->value;
        assert(studio_current_page() == (uint16_t)shown_page);
        /* Data written here is on the page before it is drawn. */
        if (shown_page == STUDIO_PAGE_CHILD)
            assert(studio_data_set(STUDIO_DATA_SPEED, 78) == STUDIO_OK);
        return;
    }
    last = *event;
    last.text = NULL;
    if (event->text) {
        assert(strlen(event->text) < sizeof entered);
        strcpy(entered, event->text);
    }
    ++events;
    /* The page may not change while LVGL is inside this event. Data and
       page requests are accepted. */
    assert(studio_process() == STUDIO_BUSY && studio_stop() == STUDIO_BUSY);
    if (event->id == STUDIO_EVENT_PING)
        assert(studio_data_set(STUDIO_DATA_SPEED, 77) == STUDIO_OK);
    if (reject_edit && !event->held) {
        if (event->id == STUDIO_EVENT_VOLUME)
            assert(studio_data_set(STUDIO_DATA_LEVEL, 40) == STUDIO_OK);
        if (event->id == STUDIO_EVENT_POWER)
            assert(studio_data_set(STUDIO_DATA_POWER, 1) == STUDIO_OK);
    }
}

/* What the widgets of the page "live" show. */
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
static unsigned table_rows(lv_obj_t *table) {
#if LVGL_VERSION_MAJOR == 8
    return lv_table_get_row_cnt(table);
#else
    return lv_table_get_row_count(table);
#endif
}
static unsigned table_columns(lv_obj_t *table) {
#if LVGL_VERSION_MAJOR == 8
    return lv_table_get_col_cnt(table);
#else
    return lv_table_get_column_count(table);
#endif
}
/* The value a meter or a scale points at, in its range of 0 to 100. */
static int gauge_value(lv_obj_t *gauge) {
#if LVGL_VERSION_MAJOR == 8
    const lv_meter_indicator_t *indicator = _lv_ll_get_head(&((lv_meter_t *)gauge)->indicator_ll);
    return indicator->end_value;
#else
    lv_obj_t *part = lv_obj_get_child(gauge, 0);
    if (lv_obj_check_type(part, &lv_arc_class))
        return (int)lv_arc_get_angle_end(part) * 100 / 270;
    /* The needle is a line from the centre: its length does not change, its
       direction does. 135 degrees is 0, and 270 more are 100. */
#if STUDIO_LVGL_BEFORE(9, 2)
    const lv_point_precise_t *ends = ((lv_line_t *)part)->point_array; /* no getter yet */
#else
    const lv_point_precise_t *ends = lv_line_get_points(part);
#endif
    const double dx = (double)(ends[1].x - ends[0].x), dy = (double)(ends[1].y - ends[0].y);
    const double turn = atan2(dy, dx) * 180.0 / 3.14159265358979 - 135.0;
    return (int)((turn < -1.0 ? turn + 360.0 : turn) * 100.0 / 270.0 + 0.5);
#endif
}
/* A needle ends on a whole pixel. */
static bool about(int value, int expected) {
    return value - expected <= 3 && expected - value <= 3;
}

static void enter_child(void *context, const studio_event_t *event) {
    (void)context;
    if (event->value == STUDIO_PAGE_HOME)
        assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_CHILD) == STUDIO_OK);
}

static lv_obj_t *page;
static lv_obj_t *at(int widget) {
    return lv_obj_get_child(page, widget);
}
static const char *text_of(int widget) {
    return lv_label_get_text(lv_obj_get_child(at(widget), 0));
}
static bool hidden(int widget) {
    return lv_obj_has_flag(at(widget), LV_OBJ_FLAG_HIDDEN);
}
static bool checked(int widget) {
    return lv_obj_has_state(at(widget), LV_STATE_CHECKED);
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
    /* A critical section alone is a complete port. */
    const studio_port_t port = {.lock = lock, .unlock = unlock, .is_ui_thread = in_ui, .wake = wake};
    const studio_port_t half = {.lock = lock};
    assert(studio_start(host, &half) == STUDIO_INVALID);
    /* Nothing is accepted before start, except who listens. */
    assert(studio_data_set(STUDIO_DATA_SPEED, 1) == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "x") == STUDIO_INVALID);
    assert(studio_on(STUDIO_EVENT_COUNT, on_ping, NULL) == STUDIO_INVALID);
    assert(studio_on(STUDIO_EVENT_PING, on_ping, &token) == STUDIO_OK);
    assert(studio_on_any(on_event, &token) == STUDIO_OK);
    assert(studio_start(host, &port) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    assert(entered_pages == 1 && !left_pages && shown_page == STUDIO_PAGE_HOME && !events);

    /* Until a data point is set, every widget shows what was designed. */
    process();
    assert(!strcmp(text_of(READING), "design") && !strcmp(text_of(NAME), "") && !strcmp(text_of(TEMP), "--"));
    assert(lv_bar_get_value(at(GAUGE)) == 5 && lv_bar_get_value(at(VOLUME)) == 6 &&
           lv_arc_get_value(at(DIAL)) == 7);
    assert(lv_spinbox_get_value(at(AMOUNT)) == 8 && !checked(TOGGLE) && !checked(CHECK) && !hidden(PANEL));
    assert(lv_dropdown_get_selected(at(CHOICE)) == 0 && lv_roller_get_selected(at(WHEEL)) == 0);

    /* Type and range are checked where the value comes in. */
    assert(studio_data_set(STUDIO_DATA_COUNT, 0) == STUDIO_INVALID);
    assert(studio_data_set((studio_data_t)-1, 0) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_SPEED, -1) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_SPEED, 2001) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_POWER, 2) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_MODE, -6) == STUDIO_INVALID);
    assert(studio_data_set(STUDIO_DATA_TITLE, 1) == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_SPEED, "1") == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, NULL) == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "thirteen byte") == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_COUNT, "") == STUDIO_INVALID);
    assert(studio_post(STUDIO_ALARM, 2) == STUDIO_INVALID);
    process();
    assert(!wakeups && !strcmp(text_of(READING), "design") && !strcmp(text_of(NAME), ""));

    /* A thousand writes between two passes cost one refresh, and never a
       queue slot. The last value is the one that is shown. */
    for (int i = 0; i <= 1000; ++i)
        assert(studio_data_set(STUDIO_DATA_SPEED, i) == STUDIO_OK);
    assert(wakeups == 1001 && !strcmp(text_of(READING), "design"));
    process();
    assert(!strcmp(text_of(READING), "v 100.0 km/h") && !hidden(PANEL));
    /* The value it already has: nothing to do, nobody is woken. */
    wakeups = 0;
    assert(studio_data_set(STUDIO_DATA_SPEED, 1000) == STUDIO_OK && !wakeups);
    lv_label_set_text(lv_obj_get_child(at(READING), 0), "untouched");
    process();
    assert(!strcmp(text_of(READING), "untouched"));
    assert(studio_data_set(STUDIO_DATA_SPEED, 5) == STUDIO_OK && wakeups == 1);
    process();
    assert(!strcmp(text_of(READING), "v 0.5 km/h") && !hidden(PANEL));
    assert(studio_data_set(STUDIO_DATA_SPEED, 0) == STUDIO_OK);
    process();
    assert(!strcmp(text_of(READING), "v 0.0 km/h") && hidden(PANEL));
    assert(studio_data_set(STUDIO_DATA_SPEED, 2000) == STUDIO_OK);

    /* Text, and the whole range of a number. */
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "twelve bytes") == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_TEMPERATURE, INT32_MIN) == STUDIO_OK);
    process();
    assert(!strcmp(text_of(NAME), "twelve bytes") && !strcmp(text_of(TEMP), "-2147483648 \302\260C"));
    assert(!strcmp(text_of(READING), "v 200.0 km/h") && !hidden(PANEL));
    wakeups = 0;
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "twelve bytes") == STUDIO_OK && !wakeups);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "") == STUDIO_OK && wakeups == 1);
    assert(studio_post(STUDIO_TEMPERATURE, -7) == STUDIO_OK);
    process();
    assert(!strcmp(text_of(NAME), "") && !strcmp(text_of(TEMP), "-7 \302\260C"));

    /* One data point writes every control that is bound to it, and that is
       not something the user did: no event. */
    assert(studio_data_set(STUDIO_DATA_LEVEL, 40) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_POWER, 1) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_MODE, 2) == STUDIO_OK);
    process();
    assert(lv_bar_get_value(at(GAUGE)) == 40 && lv_bar_get_value(at(VOLUME)) == 40);
    assert(lv_arc_get_value(at(DIAL)) == 40 && lv_spinbox_get_value(at(AMOUNT)) == 40);
    assert(lv_led_get_brightness(at(LAMP)) ==
           LV_LED_BRIGHT_MIN + 40 * (LV_LED_BRIGHT_MAX - LV_LED_BRIGHT_MIN) / 100);
    assert(checked(TOGGLE) && checked(CHECK));
    assert(lv_dropdown_get_selected(at(CHOICE)) == 2 && lv_roller_get_selected(at(WHEEL)) == 2);
    /* A row that does not exist: the nearest one. */
    assert(studio_data_set(STUDIO_DATA_MODE, 9) == STUDIO_OK);
    process();
    assert(lv_dropdown_get_selected(at(CHOICE)) == 2 && lv_roller_get_selected(at(WHEEL)) == 2);
    assert(studio_data_set(STUDIO_DATA_MODE, -5) == STUDIO_OK);
    process();
    assert(lv_dropdown_get_selected(at(CHOICE)) == 0 && lv_roller_get_selected(at(WHEEL)) == 0);
    assert(!events);

    /* The user drags the slider: every step is reported with held set, and
       letting go reports the result once. */
    lv_obj_add_state(at(VOLUME), LV_STATE_PRESSED);
    lv_bar_set_value(at(VOLUME), 55, LV_ANIM_OFF);
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    assert(events == 1 && last.id == STUDIO_EVENT_VOLUME && last.value == 55 && last.held);
    /* A value that arrives meanwhile does not pull the knob away. The other
       widgets of the same data point follow at once. */
    assert(studio_data_set(STUDIO_DATA_LEVEL, 70) == STUDIO_OK);
    process();
    assert(lv_bar_get_value(at(VOLUME)) == 55 && lv_bar_get_value(at(GAUGE)) == 70 && events == 1);
    lv_bar_set_value(at(VOLUME), 60, LV_ANIM_OFF);
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    assert(events == 2 && last.value == 60 && last.held);
    clear_state(at(VOLUME), LV_STATE_PRESSED);
    send(at(VOLUME), LV_EVENT_RELEASED);
    /* The result is reported, then the value that waited is written. */
    assert(events == 3 && last.id == STUDIO_EVENT_VOLUME && last.value == 60 && !last.held);
    assert(lv_bar_get_value(at(VOLUME)) == 70);
    /* Letting go without a change reports nothing. */
    send(at(VOLUME), LV_EVENT_RELEASED);
    send(at(VOLUME), LV_EVENT_PRESS_LOST);
    assert(events == 3);

    /* A change made without holding, as by a key: one report. */
    lv_bar_set_value(at(VOLUME), 20, LV_ANIM_OFF);
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    assert(events == 4 && last.value == 20 && !last.held);
    /* The control keeps what the user set, the other widgets keep the data. */
    process();
    assert(lv_bar_get_value(at(VOLUME)) == 20 && lv_bar_get_value(at(GAUGE)) == 70);
    /* The application says no by writing the value it still has. Without
       the user's change that would be nothing to do. Now it puts the
       control back. */
    wakeups = 0;
    assert(studio_data_set(STUDIO_DATA_LEVEL, 70) == STUDIO_OK && wakeups == 1);
    process();
    assert(lv_bar_get_value(at(VOLUME)) == 70 && events == 4);
    assert(studio_data_set(STUDIO_DATA_LEVEL, 70) == STUDIO_OK && wakeups == 1);

    /* The arc shares the event of the slider. */
    lv_arc_set_value(at(DIAL), 33);
    send(at(DIAL), LV_EVENT_VALUE_CHANGED);
    assert(events == 5 && last.id == STUDIO_EVENT_VOLUME && last.value == 33);
    /* Switch and checkbox. */
    clear_state(at(TOGGLE), LV_STATE_CHECKED);
    send(at(TOGGLE), LV_EVENT_VALUE_CHANGED);
    assert(events == 6 && last.id == STUDIO_EVENT_POWER && last.value == 0 && !last.held);
    assert(checked(CHECK)); /* shows the data, not the other control */
    assert(studio_data_set(STUDIO_DATA_POWER, 0) == STUDIO_OK);
    process();
    assert(!checked(CHECK) && !checked(TOGGLE));
    lv_obj_add_state(at(CHECK), LV_STATE_CHECKED);
    send(at(CHECK), LV_EVENT_VALUE_CHANGED);
    assert(events == 7 && last.id == STUDIO_EVENT_POWER && last.value == 1);
    /* Number input, dropdown. */
    /* LVGL announces a step of the number input twice. It is one report. */
    lv_spinbox_set_value(at(AMOUNT), 98);
    lv_spinbox_increment(at(AMOUNT));
    assert(lv_spinbox_get_value(at(AMOUNT)) == 99);
    assert(events == 9 && last.id == STUDIO_EVENT_AMOUNT && last.value == 99);
    process();
    lv_spinbox_decrement(at(AMOUNT));
    lv_spinbox_increment(at(AMOUNT));
    assert(events == 11 && last.value == 99);
    events = 8;
    lv_dropdown_set_selected(at(CHOICE), 1);
    send(at(CHOICE), LV_EVENT_VALUE_CHANGED);
    assert(events == 9 && last.id == STUDIO_EVENT_MODE && last.value == 1);
    /* Opening a dropdown is not a choice. */
    send(at(CHOICE), LV_EVENT_READY);
    assert(events == 9);
    /* A list reports the row. */
    send(lv_obj_get_child(at(MENU), 1), LV_EVENT_CLICKED);
    assert(events == 10 && last.id == STUDIO_EVENT_PICKED && last.value == 1);
    send(lv_obj_get_child(at(MENU), 1), LV_EVENT_CLICKED); /* already chosen */
    assert(events == 10);
    /* A text input reports when it is submitted, not at every key. */
    lv_textarea_set_text(at(INPUT), "42 dB");
    send(at(INPUT), LV_EVENT_VALUE_CHANGED);
    assert(events == 10);
    send(at(INPUT), LV_EVENT_READY);
    assert(events == 11 && last.id == STUDIO_EVENT_ENTERED && last.value == 5 && !strcmp(entered, "42 dB"));
    /* A plain button, and data written from inside the callback. */
    send(at(PING), LV_EVENT_CLICKED);
    assert(events == 12 && last.id == STUDIO_EVENT_PING && last.value == 0 && pings == 1);
    process();
    assert(!strcmp(text_of(READING), "v 7.7 km/h"));
    /* A hidden control reports nothing. */
    lv_obj_add_flag(at(VOLUME), LV_OBJ_FLAG_HIDDEN);
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    lv_obj_clear_flag(at(VOLUME), LV_OBJ_FLAG_HIDDEN);
    assert(events == 12);

    /* A button reports, then its page request waits for the next pass. */
    send(at(GO), LV_EVENT_CLICKED);
    assert(events == 13 && last.id == STUDIO_EVENT_GO && studio_stack_size() == 1);
    assert(studio_data_set(STUDIO_DATA_POWER, 1) == STUDIO_OK);
    process();
    assert(studio_stack_size() == 2 && studio_current_page() == studio_page_index("child"));
    assert(studio_page_index("child") == STUDIO_PAGE_CHILD && studio_page_index("home") == STUDIO_PAGE_HOME);
    assert(entered_pages == 2 && left_pages == 1 && left_page == STUDIO_PAGE_HOME && shown_page == STUDIO_PAGE_CHILD);
    /* A new page starts with what the data center knows, and with what the
       handler of its PAGE_ENTER wrote: no pass in between shows the old 77. */
    lv_obj_t *child = lv_obj_get_child(host, -1); /* the popup of the dropdown is a child of the screen too */
    assert(!strcmp(lv_label_get_text(lv_obj_get_child(lv_obj_get_child(child, 0), 0)), "78"));
    assert(!lv_obj_has_flag(lv_obj_get_child(child, 2), LV_OBJ_FLAG_HIDDEN));
    /* The page below is left alone while it is not shown... */
    assert(studio_data_set(STUDIO_DATA_SPEED, 123) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_LEVEL, 15) == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "later") == STUDIO_OK);
    process();
    assert(!strcmp(lv_label_get_text(lv_obj_get_child(lv_obj_get_child(child, 0), 0)), "123"));
    assert(!strcmp(text_of(READING), "v 7.7 km/h") && lv_bar_get_value(at(GAUGE)) == 70);
    /* ...and its controls do not report. */
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    assert(events == 13);
    /* ...and catches up when it comes back. */
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK);
    process();
    assert(studio_stack_size() == 1 && page == lv_obj_get_child(host, 0));
    assert(entered_pages == 3 && left_pages == 2 && left_page == STUDIO_PAGE_CHILD && shown_page == STUDIO_PAGE_HOME);
    assert(!strcmp(text_of(READING), "v 12.3 km/h") && !strcmp(text_of(NAME), "later"));
    assert(lv_bar_get_value(at(GAUGE)) == 15 && lv_bar_get_value(at(VOLUME)) == 15 && checked(TOGGLE));
    assert(events == 13);

    /* Reject inside on_event itself, including the first edit after the
       device has supplied a value. A duplicate sample must restore it. */
    assert(studio_data_set(STUDIO_DATA_LEVEL, 40) == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_POWER, 1) == STUDIO_OK);
    process();
    reject_edit = true;
    events = 0;
    lv_bar_set_value(at(VOLUME), 55, LV_ANIM_OFF);
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    clear_state(at(TOGGLE), LV_STATE_CHECKED);
    send(at(TOGGLE), LV_EVENT_VALUE_CHANGED);
    process();
    assert(events == 2 && checked(TOGGLE) && checked(CHECK));
    assert(lv_bar_get_value(at(VOLUME)) == 40 && lv_bar_get_value(at(GAUGE)) == 40);
    lv_obj_add_state(at(VOLUME), LV_STATE_PRESSED);
    lv_bar_set_value(at(VOLUME), 60, LV_ANIM_OFF);
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    process();
    assert(events == 3 && last.held && lv_bar_get_value(at(VOLUME)) == 60);
    clear_state(at(VOLUME), LV_STATE_PRESSED);
    send(at(VOLUME), LV_EVENT_RELEASED);
    process();
    assert(events == 4 && !last.held && last.value == 60 && lv_bar_get_value(at(VOLUME)) == 40);
    reject_edit = false;

    /* The rows of a list and a table, the values of a chart and the needle
       of a meter come from data points too. */
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_LIVE) == STUDIO_OK);
    process();
    lv_obj_t *live = lv_obj_get_child(host, -1);
    lv_obj_t *feed = lv_obj_get_child(live, 0), *grid = lv_obj_get_child(live, 1);
    lv_obj_t *trend = lv_obj_get_child(live, 2), *needle = lv_obj_get_child(live, 3);
    lv_obj_t *ring = lv_obj_get_child(live, 4);
    assert(studio_current_page() == STUDIO_PAGE_LIVE && child_count(feed) == 2);
    assert(lv_chart_get_point_count(trend) == 3 && about(gauge_value(needle), 40) && gauge_value(ring) == 40);
    /* Removing a row while adding columns must not discard an uninitialized
       cell in LVGL 8. A shorter row must also clear any old trailing text. */
    assert(studio_data_set_text(STUDIO_DATA_CELLS, "one\ttwo\tthree") == STUDIO_OK);
    process();
    assert(table_rows(grid) == 1 && table_columns(grid) == 3);
    assert(!strcmp(lv_table_get_cell_value(grid, 0, 2), "three"));
    assert(studio_data_set_text(STUDIO_DATA_CELLS, "a\tb\tc\nd\te\tf") == STUDIO_OK);
    process();
    assert(!strcmp(lv_table_get_cell_value(grid, 1, 2), "f"));
    assert(studio_data_set(STUDIO_DATA_LEVEL, 80) == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "A\nB\nC") == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_CELLS, "x\ty\tz\nq") == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_SERIES, "5, 6,7,8") == STUDIO_OK);
    process();
    assert(about(gauge_value(needle), 80) && gauge_value(ring) == 80);
    assert(child_count(feed) == 3 && !strcmp(row_text(feed, 2), "C"));
    assert(table_columns(grid) == 3 && table_rows(grid) == 2 && !strcmp(lv_table_get_cell_value(grid, 0, 2), "z"));
    assert(!strcmp(lv_table_get_cell_value(grid, 1, 0), "q") &&
           !strcmp(lv_table_get_cell_value(grid, 1, 1), "") &&
           !strcmp(lv_table_get_cell_value(grid, 1, 2), ""));
    assert(lv_chart_get_point_count(trend) == 4);
    /* The row the user chose stays chosen when the rows change. */
    events = 0;
    send(lv_obj_get_child(feed, 1), LV_EVENT_CLICKED);
    assert(events == 1 && last.id == STUDIO_EVENT_PICKED && last.value == 1);
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "A\nB2\nC\nD") == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_CELLS, "only") == STUDIO_OK);
    process();
    assert(child_count(feed) == 4 && !strcmp(row_text(feed, 1), "B2"));
    assert(lv_obj_has_state(lv_obj_get_child(feed, 1), LV_STATE_CHECKED) &&
           !lv_obj_has_state(lv_obj_get_child(feed, 0), LV_STATE_CHECKED));
    send(lv_obj_get_child(feed, 3), LV_EVENT_CLICKED);
    assert(events == 2 && last.value == 3);
    assert(table_columns(grid) == 1 && table_rows(grid) == 1 && !strcmp(lv_table_get_cell_value(grid, 0, 0), "only"));
    /* Text that a chart cannot show leaves it as it was. */
    assert(studio_data_set_text(STUDIO_DATA_SERIES, "1,x") == STUDIO_OK);
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "") == STUDIO_OK);
    process();
    assert(lv_chart_get_point_count(trend) == 4 && child_count(feed) == 1);
    assert(events == 2 && !lv_obj_has_state(lv_obj_get_child(feed, 0), LV_STATE_CHECKED));
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "A\nB\nC\nD") == STUDIO_OK);
    process();
    assert(events == 2 && !lv_obj_has_state(lv_obj_get_child(feed, 3), LV_STATE_CHECKED));
    send(lv_obj_get_child(feed, 3), LV_EVENT_CLICKED);
    assert(events == 3 && last.id == STUDIO_EVENT_PICKED && last.value == 3);
    /* A live data refresh keeps the viewport and never emits a user selection. */
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "A\nB\nC\nD\nE\nF\nG\nH\nI\nJ\nK\nL") == STUDIO_OK);
    process();
    assert(lv_obj_get_scroll_dir(feed) == LV_DIR_VER);
    lv_obj_scroll_to_y(feed, 64, LV_ANIM_OFF);
    assert(lv_obj_get_scroll_y(feed) == 64);
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "A\nB\nC\nD\nE\nF\nG\nH\nI\nJ\nK\nNew") == STUDIO_OK);
    process();
    assert(lv_obj_get_scroll_y(feed) == 64 && lv_obj_has_state(lv_obj_get_child(feed, 3), LV_STATE_CHECKED));
    assert(studio_data_set_text(STUDIO_DATA_ROWS, "Short") == STUDIO_OK);
    process();
    assert(lv_obj_get_scroll_y(feed) == 0 && events == 3);
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK);
    process();
    assert(studio_stack_size() == 1 && page == lv_obj_get_child(host, 0));
    entered_pages -= 2;
    left_pages -= 2;

    /* Stop forgets the values, not who listens. The next start shows the
       design again. */
    assert(studio_stop() == STUDIO_OK);
    assert(entered_pages == 3 && left_pages == 3 && left_page == STUDIO_PAGE_HOME);
    assert(studio_data_set(STUDIO_DATA_SPEED, 1) == STUDIO_INVALID);
    assert(studio_start(host, &port) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    assert(entered_pages == 4 && left_pages == 3);
    assert(!strcmp(text_of(READING), "design") && lv_bar_get_value(at(GAUGE)) == 5 && !checked(TOGGLE));
    events = pings = 0;
    send(at(PING), LV_EVENT_CLICKED);
    assert(events == 1 && pings == 1);
    /* One handler per event: the last one registered, or none. */
    assert(studio_on(STUDIO_EVENT_PING, NULL, NULL) == STUDIO_OK);
    send(at(PING), LV_EVENT_CLICKED);
    assert(events == 2 && pings == 1);
    /* A request made by a handler while the UI starts is kept. */
    assert(studio_stop() == STUDIO_OK);
    assert(studio_on(STUDIO_EVENT_PAGE_ENTER, enter_child, NULL) == STUDIO_OK);
    assert(studio_start(host, &port) == STUDIO_OK && studio_stack_size() == 1);
    assert(studio_on(STUDIO_EVENT_PAGE_ENTER, NULL, NULL) == STUDIO_OK);
    process();
    assert(studio_stack_size() == 2 && shown_page == STUDIO_PAGE_CHILD);
    /* The value written when the child was entered is on it at once. */
    child = lv_obj_get_child(host, -1);
    assert(!strcmp(lv_label_get_text(lv_obj_get_child(lv_obj_get_child(child, 0), 0)), "78"));
    /* Without any handler the controls still work. */
    assert(studio_stop() == STUDIO_OK);
    assert(studio_on_any(NULL, NULL) == STUDIO_OK);
    assert(studio_start(host, NULL) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    events = 0;
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    send(at(PING), LV_EVENT_CLICKED);
    assert(!events && studio_data_set(STUDIO_DATA_LEVEL, 9) == STUDIO_OK && studio_process() == STUDIO_OK);
    assert(lv_bar_get_value(at(VOLUME)) == 9);
    /* A table that still shows its design, whose second row is short, gets
       fewer columns. LVGL 9.1 and 9.2 read every cell they remove. */
    assert(studio_post(STUDIO_PUSH, STUDIO_PAGE_LIVE) == STUDIO_OK);
    process();
    grid = lv_obj_get_child(lv_obj_get_child(host, -1), 1);
    assert(table_rows(grid) == 2 && table_columns(grid) == 2);
    assert(studio_data_set_text(STUDIO_DATA_CELLS, "x") == STUDIO_OK);
    process();
    assert(table_rows(grid) == 1 && table_columns(grid) == 1 && !strcmp(lv_table_get_cell_value(grid, 0, 0), "x"));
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
