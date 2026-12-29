#include "page_input.h"
 #include <string.h>


#include "ui_router.h"



static lv_obj_t *title;
static lv_obj_t *back;
static lv_obj_t *next;
static lv_obj_t *mode;
static lv_obj_t *time;
static lv_obj_t *name_input;
static lv_obj_t *keyboard;
static lv_obj_t *state_led;
static lv_obj_t *loading;

static void ui_keyboard_bind_event(lv_event_t *e) {
    lv_obj_t *kb = lv_event_get_user_data(e);
    lv_event_code_t code = lv_event_get_code(e);
    lv_obj_t *ta = lv_event_get_current_target(e);
    if (code != LV_EVENT_FOCUSED && code != LV_EVENT_DEFOCUSED && code != LV_EVENT_READY && code != LV_EVENT_CANCEL) return;
    if (!kb || !ta || !lv_obj_is_valid(kb)) return;
    if (code == LV_EVENT_FOCUSED) {
        lv_keyboard_set_textarea(kb, ta);
        lv_obj_remove_flag(kb, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(kb);
    } else if (code == LV_EVENT_DEFOCUSED || code == LV_EVENT_READY || code == LV_EVENT_CANCEL) {
        if (lv_keyboard_get_textarea(kb) == ta)
            lv_obj_add_flag(kb, LV_OBJ_FLAG_HIDDEN);
    }
}

static void back_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_back(router);
}
static void next_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_navigate(router, "data");
}

UI_EXPORT void page_input_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_input_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_input_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    /* === USER PAGE LIFECYCLE BEGIN === */
    /* === USER PAGE LIFECYCLE END === */
}




lv_obj_t *page_input_create_view(lv_obj_t *parent, ui_router_t *router, page_input_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_input_event_cb, LV_EVENT_CLICKED, NULL);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 220, 28);
    lv_label_set_text(title, "\xE8\xBE\x93\xE5\x85\xA5\xE4\xB8\x8E\xE9\x80\x89\xE6\x8B\xA9\xE6\x8E\xA7\xE4\xBB\xB6");
    lv_obj_set_style_text_font(title, &ui_project_font_18, LV_PART_MAIN);
    back = lv_button_create(page);
    lv_obj_set_pos(back, 300, 10);
    lv_obj_set_size(back, 76, 34);
    {
        lv_obj_t *back_label = lv_label_create(back);
        lv_label_set_text(back_label, "\xE2\x86\x90 \xE5\x9F\xBA\xE7\xA1\x80");
        lv_obj_center(back_label);
    }
    lv_obj_add_event_cb(back, back_clicked_event_cb, LV_EVENT_CLICKED, router);
    next = lv_button_create(page);
    lv_obj_set_pos(next, 384, 10);
    lv_obj_set_size(next, 80, 34);
    {
        lv_obj_t *next_label = lv_label_create(next);
        lv_label_set_text(next_label, "\xE6\x95\xB0\xE6\x8D\xAE\xE5\xB8\x83\xE5\xB1\x80 \xE2\x86\x92");
        lv_obj_center(next_label);
    }
    lv_obj_add_event_cb(next, next_clicked_event_cb, LV_EVENT_CLICKED, router);
    mode = lv_dropdown_create(page);
    lv_obj_set_pos(mode, 16, 60);
    lv_obj_set_size(mode, 130, 36);
    lv_dropdown_set_options(mode, "\xE8\x8A\x82\xE8\x83\xBD\n\xE6\xA0\x87\xE5\x87\x86\n\xE6\x80\xA7\xE8\x83\xBD");
    time = lv_roller_create(page);
    lv_obj_set_pos(time, 170, 58);
    lv_obj_set_size(time, 100, 86);
    lv_roller_set_options(time, "08:00\n09:00\n10:00\n11:00", LV_ROLLER_MODE_NORMAL);
    name_input = lv_textarea_create(page);
    lv_obj_set_pos(name_input, 16, 166);
    lv_obj_set_size(name_input, 254, 42);
    lv_textarea_set_text(name_input, "\xE5\x9C\xA8\xE6\xAD\xA4\xE8\xBE\x93\xE5\x85\xA5");
    lv_textarea_set_one_line(name_input, true);
    keyboard = lv_keyboard_create(page);
    lv_obj_set_pos(keyboard, 0, 180);
    lv_obj_set_size(keyboard, 480, 140);
    lv_obj_set_size(keyboard, LV_PCT(100), 140);
    lv_obj_align(keyboard, LV_ALIGN_BOTTOM_MID, 0, 0);
    lv_obj_add_flag(keyboard, LV_OBJ_FLAG_FLOATING);
    lv_obj_add_flag(keyboard, LV_OBJ_FLAG_HIDDEN);
    lv_obj_set_style_pad_all(keyboard, 6, LV_PART_MAIN);
    lv_obj_set_style_pad_row(keyboard, 4, LV_PART_MAIN);
    lv_obj_set_style_pad_column(keyboard, 4, LV_PART_MAIN);
#if LV_FONT_MONTSERRAT_14
    lv_obj_set_style_text_font(keyboard, &lv_font_montserrat_14, LV_PART_MAIN);
    lv_obj_set_style_text_font(keyboard, &lv_font_montserrat_14, LV_PART_ITEMS);
#endif
    state_led = lv_led_create(page);
    lv_obj_set_pos(state_led, 320, 76);
    lv_obj_set_size(state_led, 24, 24);
    loading = lv_spinner_create(page);
    lv_obj_set_pos(loading, 376, 66);
    lv_obj_set_size(loading, 44, 44);
    lv_obj_add_event_cb(name_input, ui_keyboard_bind_event, LV_EVENT_ALL, keyboard);
    lv_keyboard_set_textarea(keyboard, name_input);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->back = back;
    if (view) view->next = next;
    if (view) view->mode = mode;
    if (view) view->time = time;
    if (view) view->name_input = name_input;
    if (view) view->keyboard = keyboard;
    if (view) view->state_led = state_led;
    if (view) view->loading = loading;
    }
    return page;
}

lv_obj_t *page_input_create(lv_obj_t *parent, ui_router_t *router) {
    return page_input_create_view(parent, router, NULL);
}

void page_input_apply_text(page_input_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_input_apply_value(page_input_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;
    (void)value;
}

void page_input_register_group(page_input_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->mode) lv_group_add_obj(group, view->mode);
    if (view->time) lv_group_add_obj(group, view->time);
    if (view->name_input) lv_group_add_obj(group, view->name_input);
    if (view->back) lv_group_add_obj(group, view->back);
    if (view->next) lv_group_add_obj(group, view->next);
    if (view->keyboard) lv_group_add_obj(group, view->keyboard);
}
