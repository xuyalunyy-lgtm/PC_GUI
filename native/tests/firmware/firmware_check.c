#include "studio_ui.h"

#undef NDEBUG
#include <assert.h>
#include <string.h>

/* Runs against studio_export_test's real, independently compiled output. */
#if LVGL_VERSION_MAJOR == 8
#define send_click(obj) lv_event_send(obj, LV_EVENT_CLICKED, NULL)
#define child_count lv_obj_get_child_cnt
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels) {
    (void)area;
    (void)pixels;
    lv_disp_flush_ready(drv);
}
#else
#define send_click(obj) lv_obj_send_event(obj, LV_EVENT_CLICKED, NULL)
#define child_count lv_obj_get_child_count
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels) {
    (void)area;
    (void)pixels;
    lv_display_flush_ready(display);
}
#endif

static bool ui_thread = true, locked;
static unsigned confirms, wakeups;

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
    return ui_thread;
}
static void wake(void *context) {
    (void)context;
    assert(!locked);
    ++wakeups;
}
static bool confirm(void *context, const char *page, const char *widget) {
    (void)context;
    assert(ui_thread && !locked);
    assert((!strcmp(page, "detail") && !strcmp(widget, "ack")) ||
           (!strcmp(page, "sample_component") && !strcmp(widget, "status/ack")));
    assert(studio_process() == STUDIO_BUSY);
    ++confirms;
    return true;
}

static void apply(studio_operation_t op, int32_t value) {
    assert(studio_post(op, value) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK);
}

static int check_glyph(lv_obj_t *widget, uint32_t codepoint) {
    const lv_font_t *font = lv_obj_get_style_text_font(lv_obj_get_child(widget, 0), LV_PART_MAIN);
    lv_font_glyph_dsc_t dsc = {0};
    assert(font != LV_FONT_DEFAULT);
    assert(!font->get_glyph_dsc(font, &dsc, 0x732B, 0)); /* simulator only */
    assert(lv_font_get_glyph_dsc(font, &dsc, codepoint, 0));
    assert(dsc.box_w && dsc.box_h);
#if LVGL_VERSION_MAJOR == 8
    const uint8_t *mask = font->get_glyph_bitmap(font, codepoint);
#elif STUDIO_LVGL_BEFORE(9, 3)
    /* Before 9.3 a font hands out its rows as a copy in a draw buffer only. */
    lv_draw_buf_t *copy = lv_draw_buf_create(dsc.box_w, dsc.box_h, LV_COLOR_FORMAT_A8, 0);
    assert(copy);
#if STUDIO_GLYPH_CALLBACK_HAS_CODE
    assert(font->get_glyph_bitmap(&dsc, codepoint, copy) == copy);
#else
    assert(font->get_glyph_bitmap(&dsc, copy) == copy);
#endif
    unsigned copied = 0;
    for (int y = 0; y < dsc.box_h; ++y)
        for (int x = 0; x < dsc.box_w; ++x)
            copied += copy->data[(size_t)y * copy->header.stride + x];
    assert(copied > 0);
    lv_draw_buf_destroy(copy);
    return font->line_height;
#else
    dsc.req_raw_bitmap = 1;
    const uint8_t *mask = font->get_glyph_bitmap(&dsc, NULL);
#endif
#if LVGL_VERSION_MAJOR == 8 || !STUDIO_LVGL_BEFORE(9, 3)
    assert(mask);
    unsigned ink = 0;
    for (int i = 0; i < dsc.box_w * dsc.box_h; ++i)
        ink += mask[i];
    assert(ink > 0);
    return font->line_height;
#endif
}

static void check_catalog(lv_obj_t *host) {
    const char *reserved[] = {"index", "index_2", "INDEX", "stack", "count", "invalid"};
    const char *shared = NULL;
    for (size_t i = 0; i < sizeof reserved / sizeof reserved[0]; ++i) {
        uint16_t page = studio_page_index(reserved[i]);
        assert(page < STUDIO_PAGE_COUNT);
        for (size_t j = 0; j < i; ++j)
            assert(page != studio_page_index(reserved[j]));
        apply(STUDIO_PUSH, page);
        assert(studio_current_page() == page);
        if (i < 4) {
            lv_obj_t *caption = lv_obj_get_child(lv_obj_get_child(host, 1), 0);
            assert(caption && lv_obj_has_flag(caption, LV_OBJ_FLAG_HIDDEN));
            const char *text = lv_label_get_text(lv_obj_get_child(caption, 0));
            const size_t length = (i == 1 || i == 2) ? 4095u : 4200u;
            assert(strlen(text) == length + (i == 2 ? 1u : 0u));
            for (size_t j = 0; j < length; j += 3)
                assert(!memcmp(text + j, "\xe6\xb8\xa9", 3)); /* U+6E29 */
            if (i == 2)
                assert(text[length] == 'A');
            if (i == 0)
                shared = text;
            if (i == 3)
                assert(text == shared);
        }
        apply(STUDIO_BACK, 0);
    }
    static const struct {
        const char *page;
        const lv_obj_class_t *type;
    } cases[] = {
        {"sample_bar", &lv_bar_class},
        {"sample_slider", &lv_slider_class},
        {"sample_switch", &lv_switch_class},
        {"sample_checkbox", &lv_checkbox_class},
        {"sample_arc", &lv_arc_class},
        {"sample_led", &lv_led_class},
        {"sample_spinbox", &lv_spinbox_class},
        {"sample_textarea", &lv_textarea_class},
        {"sample_dropdown", &lv_dropdown_class},
        {"sample_roller", &lv_roller_class},
        {"sample_spinner", &lv_spinner_class},
        {"sample_line", &lv_line_class},
        {"sample_list", &lv_list_class},
        {"sample_table", &lv_table_class},
        {"sample_chart", &lv_chart_class},
        {"sample_keyboard", &lv_keyboard_class},
        {"sample_tabview", &lv_tabview_class},
        {"sample_tileview", &lv_tileview_class},
        {"sample_spangroup", &lv_spangroup_class},
#if LVGL_VERSION_MAJOR == 8
        {"sample_scale", &lv_meter_class},
        {"sample_meter", &lv_meter_class},
#else
        {"sample_scale", &lv_scale_class},
        {"sample_meter", &lv_scale_class},
#endif
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        apply(STUDIO_PUSH, studio_page_index(cases[i].page));
        lv_refr_now(NULL);
        lv_obj_t *widget = lv_obj_get_child(lv_obj_get_child(host, 1), 0);
        assert(widget && lv_obj_check_type(widget, cases[i].type));
        if (cases[i].type == &lv_slider_class)
            assert(lv_slider_get_value(widget) == 38);
        if (cases[i].type == &lv_switch_class)
            assert(lv_obj_has_state(widget, LV_STATE_CHECKED));
        if (cases[i].type == &lv_textarea_class)
            assert(!strcmp(lv_textarea_get_text(widget), "Active"));
        if (cases[i].type == &lv_table_class)
            assert(!strcmp(lv_table_get_cell_value(widget, 1, 1), "2"));
        if (cases[i].type == &lv_chart_class)
            assert(lv_chart_get_point_count(widget) == 4);
        if (cases[i].type == &lv_keyboard_class) {
            lv_obj_t *page = lv_obj_get_parent(widget);
            lv_obj_t *input = lv_obj_get_child(page, 1);
            assert(lv_keyboard_get_textarea(widget) == input);
            assert(!lv_keyboard_get_textarea(lv_obj_get_child(page, 2)));
            const lv_font_t *face = lv_obj_get_style_text_font(input, LV_PART_MAIN);
            assert(face != LV_FONT_DEFAULT);
            for (int cp = 32; cp <= 126; ++cp) {
                lv_font_glyph_dsc_t glyph = {0};
                assert(face->get_glyph_dsc(face, &glyph, cp, 0));
            }
            lv_textarea_add_text(input, "aZ09 +@~");
            assert(!strcmp(lv_textarea_get_text(input), "aZ09 +@~"));
            lv_refr_now(NULL);
        }
        if (cases[i].type == &lv_dropdown_class) {
            assert(lv_dropdown_get_selected(widget) == 1);
            lv_dropdown_open(widget);
            assert(lv_dropdown_is_open(widget));
            apply(STUDIO_DOOR, 0);
            assert(!lv_dropdown_is_open(widget) && lv_obj_has_flag(widget, LV_OBJ_FLAG_HIDDEN));
            apply(STUDIO_DOOR, 1);
            lv_dropdown_open(widget);
            assert(lv_dropdown_is_open(widget));
            apply(STUDIO_PUSH, studio_page_index("more"));
            assert(!lv_dropdown_is_open(widget));
            apply(STUDIO_BACK, 0);
        }
        apply(STUDIO_BACK, 0);
        assert(child_count(host) == 1 && studio_current_page() == studio_page_index("home"));
    }
    apply(STUDIO_PUSH, studio_page_index("sample_image"));
    lv_refr_now(NULL);
    lv_obj_t *page = lv_obj_get_child(host, 1);
#if LVGL_VERSION_MAJOR == 8
    const lv_img_dsc_t *a = lv_img_get_src(lv_obj_get_child(page, 0));
    const lv_img_dsc_t *b = lv_img_get_src(lv_obj_get_child(page, 1));
    assert(a->data_size == 6);
#else
    const lv_image_dsc_t *a = lv_image_get_src(lv_obj_get_child(page, 0));
    const lv_image_dsc_t *b = lv_image_get_src(lv_obj_get_child(page, 1));
    assert(a->data_size == 8);
#endif
    assert(a != b && a->data == b->data);
    apply(STUDIO_BACK, 0);
    apply(STUDIO_PUSH, studio_page_index("sample_component"));
    lv_refr_now(NULL);
    page = lv_obj_get_child(host, 1);
    assert(child_count(page) == 3);
    assert(lv_bar_get_value(lv_obj_get_child(page, 1)) == 30);
    assert(lv_obj_get_x(lv_obj_get_child(page, 2)) == 70);
    send_click(lv_obj_get_child(page, 2));
    assert(studio_process() == STUDIO_OK && confirms == 2);
    apply(STUDIO_BACK, 0);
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
    assert(host && studio_current_page() == STUDIO_PAGE_INVALID);
    const studio_port_t hooks = {NULL, lock, unlock, in_ui, wake, confirm, NULL, NULL};
    studio_port_t broken = hooks;
    broken.unlock = NULL;
    assert(studio_start(host, &broken) == STUDIO_INVALID);
    ui_thread = false;
    assert(studio_start(host, &hooks) == STUDIO_WRONG_THREAD);
    ui_thread = true;
    assert(studio_start(host, &hooks) == STUDIO_OK);
    assert(studio_start(host, &hooks) == STUDIO_BUSY);
    assert(studio_stack_size() == 1 && studio_current_page() == studio_page_index("home"));
    lv_obj_t *home = lv_obj_get_child(host, 0);
    lv_obj_t *badge = lv_obj_get_child(home, 1);
    const int height16 = check_glyph(lv_obj_get_child(home, 0), 0x6E29);
    assert(!lv_obj_has_flag(badge, LV_OBJ_FLAG_HIDDEN));
    assert(studio_post(STUDIO_ALARM, 2) == STUDIO_INVALID);
    ui_thread = false;
    assert(studio_post(STUDIO_ALARM, 0) == STUDIO_OK);
    assert(studio_process() == STUDIO_WRONG_THREAD);
    assert(studio_stop() == STUDIO_WRONG_THREAD);
    assert(!lv_obj_has_flag(badge, LV_OBJ_FLAG_HIDDEN));
    ui_thread = true;
    assert(studio_process() == STUDIO_OK && lv_obj_has_flag(badge, LV_OBJ_FLAG_HIDDEN));
    apply(STUDIO_ALARM, 1);
    lv_refr_now(display);
    assert(!lv_obj_has_flag(badge, LV_OBJ_FLAG_HIDDEN));
    send_click(lv_obj_get_child(home, 2));
    assert(studio_process() == STUDIO_OK);
    assert(studio_current_page() == studio_page_index("detail") && child_count(host) == 2);
    lv_obj_t *detail = lv_obj_get_child(host, 1);
    assert(check_glyph(lv_obj_get_child(detail, 1), 0x786E) > height16);
    assert(!lv_obj_has_flag(lv_obj_get_child(detail, 0), LV_OBJ_FLAG_HIDDEN));
    assert(lv_obj_has_flag(lv_obj_get_child(detail, 3), LV_OBJ_FLAG_HIDDEN));
    apply(STUDIO_DOOR, 1);
    assert(!lv_obj_has_flag(lv_obj_get_child(detail, 3), LV_OBJ_FLAG_HIDDEN));
    send_click(lv_obj_get_child(detail, 1));
    assert(studio_process() == STUDIO_OK && confirms == 1);
    assert(!lv_obj_has_flag(lv_obj_get_child(detail, 0), LV_OBJ_FLAG_HIDDEN));
    apply(STUDIO_TEMPERATURE, 88);
    apply(STUDIO_ALARM, 0);
    send_click(lv_obj_get_child(detail, 2));
    send_click(lv_obj_get_child(detail, 1));
    assert(studio_process() == STUDIO_STALE && confirms == 1);
    assert(lv_obj_get_child(host, 0) == home && child_count(host) == 1);
    assert(lv_obj_has_flag(badge, LV_OBJ_FLAG_HIDDEN));
    assert(!strcmp(lv_label_get_text(lv_obj_get_child(lv_obj_get_child(home, 0), 0)), "88 \302\260C"));
    apply(STUDIO_TEMPERATURE, INT32_MIN);
    assert(
        !strcmp(lv_label_get_text(lv_obj_get_child(lv_obj_get_child(home, 0), 0)), "-2147483648 \302\260C"));
    assert(studio_post(STUDIO_BACK, 0) == STUDIO_OK && studio_process() == STUDIO_AT_ROOT);
    apply(STUDIO_PUSH, studio_page_index("detail"));
    apply(STUDIO_PUSH, studio_page_index("more"));
    assert(child_count(host) == 2 && studio_stack_size() == 3);
    apply(STUDIO_REPLACE, studio_page_index("home"));
    apply(STUDIO_ROOT, 0);
    assert(child_count(host) == 1 && studio_stack_size() == 1);
    check_catalog(host);
    for (int i = 1; i < STUDIO_STACK_CAPACITY; ++i)
        apply(STUDIO_PUSH, 0);
    assert(studio_post(STUDIO_PUSH, 0) == STUDIO_OK && studio_process() == STUDIO_STACK_FULL);
    /* Data never fills the queue: only the latest value of each is kept. */
    for (int i = 0; i < 4 * STUDIO_QUEUE_CAPACITY; ++i)
        assert(studio_post(STUDIO_DOOR, i & 1) == STUDIO_OK &&
               studio_data_set(STUDIO_DATA_TEMPERATURE, i) == STUDIO_OK);
    assert(studio_post(STUDIO_ALARM, 1) == STUDIO_OK);
    /* Page requests still wait in order, and a full queue is reported. */
    for (int i = 0; i < STUDIO_QUEUE_CAPACITY; ++i)
        assert(studio_post(STUDIO_REPLACE, 0) == STUDIO_OK);
    assert(studio_post(STUDIO_ROOT, 0) == STUDIO_QUEUE_FULL);
    assert(studio_data_set(STUDIO_DATA_DOOR, 1) == STUDIO_OK);
    assert(studio_process() == STUDIO_OK && !locked && wakeups > 0);
    assert(studio_stack_size() == STUDIO_STACK_CAPACITY);
    assert(studio_stop() == STUDIO_OK && !child_count(host));
    assert(studio_post(STUDIO_DOOR, 0) == STUDIO_INVALID);
    assert(studio_start(host, NULL) == STUDIO_OK);
    apply(STUDIO_PUSH, studio_page_index("detail"));
    detail = lv_obj_get_child(host, 1);
    assert(lv_obj_has_flag(lv_obj_get_child(detail, 0), LV_OBJ_FLAG_HIDDEN));
    assert(lv_obj_has_flag(lv_obj_get_child(detail, 3), LV_OBJ_FLAG_HIDDEN));
    send_click(lv_obj_get_child(detail, 1));
    assert(studio_process() == STUDIO_EVENT_REJECTED);
    lv_refr_now(display);
    assert(studio_stop() == STUDIO_OK && !child_count(host));
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    return 0;
}
