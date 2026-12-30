#include "studio_ui.h"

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
static void on_event(void *context, const studio_event_t *event) {
    (void)context;
    assert(!locked && event->id < STUDIO_EVENT_COUNT);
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
    const studio_port_t port = {
        .lock = lock, .unlock = unlock, .is_ui_thread = in_ui, .wake = wake, .on_event = on_event};
    /* Nothing is accepted before start. */
    assert(studio_data_set(STUDIO_DATA_SPEED, 1) == STUDIO_INVALID);
    assert(studio_data_set_text(STUDIO_DATA_TITLE, "x") == STUDIO_INVALID);
    assert(studio_start(host, &port) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);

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
    assert(events == 12 && last.id == STUDIO_EVENT_PING && last.value == 0);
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
    /* A new page starts with what the data center knows. */
    lv_obj_t *child = lv_obj_get_child(host, -1); /* the popup of the dropdown is a child of the screen too */
    assert(!strcmp(lv_label_get_text(lv_obj_get_child(lv_obj_get_child(child, 0), 0)), "77"));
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

    /* Stop forgets the values. The next start shows the design again. */
    assert(studio_stop() == STUDIO_OK);
    assert(studio_data_set(STUDIO_DATA_SPEED, 1) == STUDIO_INVALID);
    assert(studio_start(host, &port) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    assert(!strcmp(text_of(READING), "design") && lv_bar_get_value(at(GAUGE)) == 5 && !checked(TOGGLE));
    /* Without the callback the controls still work. */
    assert(studio_stop() == STUDIO_OK);
    assert(studio_start(host, NULL) == STUDIO_OK);
    page = lv_obj_get_child(host, 0);
    events = 0;
    send(at(VOLUME), LV_EVENT_VALUE_CHANGED);
    send(at(PING), LV_EVENT_CLICKED);
    assert(!events && studio_data_set(STUDIO_DATA_LEVEL, 9) == STUDIO_OK && studio_process() == STUDIO_OK);
    assert(lv_bar_get_value(at(VOLUME)) == 9);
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
