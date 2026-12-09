/* Generated page source v2: main */
#include "ui_page_main.h"
#include "ui_router.h"
#include <string.h>
#include <stdbool.h>
#include "ui_project_font.h"

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
#if LVGL_VERSION_MAJOR == 8 || LV_VERSION_CHECK(9, 2, 0)
#define UI_STYLE_PROPERTY(id) (id)
#else
/* LVGL 9.0/9.1 store pointers to property IDs in const styles. */
#define UI_STYLE_PROPERTY(id) (&(const lv_style_prop_t){ (id) })
#endif
static const lv_style_const_prop_t ui_style_1f380ffd3655_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x1E, 0x29, 0x3B) } },
    { UI_STYLE_PROPERTY(LV_STYLE_BORDER_COLOR), { .color = LV_COLOR_MAKE(0x33, 0x41, 0x55) } },
    { UI_STYLE_PROPERTY(LV_STYLE_BORDER_WIDTH), { .num = 1 } },
    { UI_STYLE_PROPERTY(LV_STYLE_RADIUS), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_LEFT), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_RIGHT), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_TOP), { .num = 8 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_BOTTOM), { .num = 8 } },
    LV_STYLE_CONST_PROPS_END
};
static LV_STYLE_CONST_INIT(ui_style_1f380ffd3655, (void *)ui_style_1f380ffd3655_props);
static const lv_style_const_prop_t ui_style_db6a433395f7_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x0F, 0x17, 0x2A) } },
    { UI_STYLE_PROPERTY(LV_STYLE_BORDER_WIDTH), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_LEFT), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_RIGHT), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_TOP), { .num = 0 } },
    { UI_STYLE_PROPERTY(LV_STYLE_PAD_BOTTOM), { .num = 0 } },
    LV_STYLE_CONST_PROPS_END
};
static LV_STYLE_CONST_INIT(ui_style_db6a433395f7, (void *)ui_style_db6a433395f7_props);
static const lv_style_const_prop_t ui_style_543c6e8d89eb_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_TEXT_COLOR), { .color = LV_COLOR_MAKE(0xF8, 0xFA, 0xFC) } },
    LV_STYLE_CONST_PROPS_END
};
static LV_STYLE_CONST_INIT(ui_style_543c6e8d89eb, (void *)ui_style_543c6e8d89eb_props);
static const lv_style_const_prop_t ui_style_4cc353fd65f7_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x25, 0x63, 0xEB) } },
    { UI_STYLE_PROPERTY(LV_STYLE_TEXT_COLOR), { .color = LV_COLOR_MAKE(0xFF, 0xFF, 0xFF) } },
    { UI_STYLE_PROPERTY(LV_STYLE_RADIUS), { .num = 6 } },
    LV_STYLE_CONST_PROPS_END
};
static LV_STYLE_CONST_INIT(ui_style_4cc353fd65f7, (void *)ui_style_4cc353fd65f7_props);
static const lv_style_const_prop_t ui_style_7ea8dd10fa56_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x1D, 0x4E, 0xD8) } },
    { UI_STYLE_PROPERTY(LV_STYLE_RADIUS), { .num = 6 } },
    LV_STYLE_CONST_PROPS_END
};
static LV_STYLE_CONST_INIT(ui_style_7ea8dd10fa56, (void *)ui_style_7ea8dd10fa56_props);
static const lv_style_const_prop_t ui_style_bf4f3c2017cc_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0x47, 0x55, 0x69) } },
    { UI_STYLE_PROPERTY(LV_STYLE_OPA), { .num = 160 } },
    LV_STYLE_CONST_PROPS_END
};
static LV_STYLE_CONST_INIT(ui_style_bf4f3c2017cc, (void *)ui_style_bf4f3c2017cc_props);
#undef UI_STYLE_PROPERTY

static void power_btn_clicked_event_cb(lv_event_t *e) {
    ui_page_main_t *page = (ui_page_main_t *)lv_event_get_user_data(e);
    if (!page || page->restoring_runtime_state) return;
    ui_router_navigate(page->router, UI_PAGE_ID_DETAIL);
}

bool ui_page_main_init(ui_page_main_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_main_hooks_t *hooks, void *user_data) {
    if (!page || !parent) return false;
    memset(page, 0, sizeof(*page));
    page->identity = UI_PAGE_MAIN_IDENTITY;
    page->router = router;
    page->hooks = hooks;
    page->user_data = user_data;
    page->root = lv_obj_create(parent);
    if (!page->root) return false;
    lv_obj_remove_style_all(page->root);
    lv_obj_set_size(page->root, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page->root, 0, 0);
    lv_obj_remove_flag(page->root, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_text_font(page->root, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/card_bg","entity":"widget","object_id":"card_bg"} */
    page->card_bg = lv_obj_create(page->root);
    if (!page->card_bg) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->card_bg, 8, 8);
    lv_obj_set_size(page->card_bg, 304, 90);
    lv_obj_remove_flag(page->card_bg, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_style(page->card_bg, &ui_style_1f380ffd3655, LV_PART_MAIN);
    lv_obj_set_style_text_font(page->card_bg, &ui_project_font, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/parent_box","entity":"widget","object_id":"parent_box"} */
    page->parent_box = lv_obj_create(page->root);
    if (!page->parent_box) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->parent_box, 8, 106);
    lv_obj_set_size(page->parent_box, 304, 124);
    lv_obj_remove_flag(page->parent_box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_style(page->parent_box, &ui_style_db6a433395f7, LV_PART_MAIN);
    lv_obj_set_style_text_font(page->parent_box, &ui_project_font, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/title","entity":"widget","object_id":"title"} */
    page->title = lv_label_create(page->parent_box);
    if (!page->title) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->title, 12, 8);
    lv_obj_set_size(page->title, 160, 24);
    lv_label_set_text(page->title, "Status");
    lv_obj_add_style(page->title, &ui_style_543c6e8d89eb, LV_PART_MAIN);
    lv_obj_set_style_text_font(page->title, &ui_project_font, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/power_btn","entity":"widget","object_id":"power_btn"} */
    page->power_btn = lv_button_create(page->parent_box);
    if (!page->power_btn) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->power_btn, 12, 44);
    lv_obj_set_size(page->power_btn, 110, 36);
    {
        page->power_btn_label = lv_label_create(page->power_btn);
        if (!page->power_btn_label) { ui_page_main_deinit(page); return false; }
        lv_label_set_text(page->power_btn_label, "Start");
        lv_obj_center(page->power_btn_label);
    }
    lv_obj_add_style(page->power_btn, &ui_style_4cc353fd65f7, LV_PART_MAIN);
    lv_obj_set_style_text_font(page->power_btn, &ui_project_font, LV_PART_MAIN);
    lv_obj_add_style(page->power_btn, &ui_style_7ea8dd10fa56, LV_PART_MAIN | LV_STATE_PRESSED);
    lv_obj_add_style(page->power_btn, &ui_style_bf4f3c2017cc, LV_PART_MAIN | LV_STATE_DISABLED);
    lv_obj_add_event_cb(page->power_btn, power_btn_clicked_event_cb, LV_EVENT_CLICKED, page);
    /* @ui-source {"dsl_path":"/pages/0/widgets/speed_slider","entity":"widget","object_id":"speed_slider"} */
    page->speed_slider = lv_slider_create(page->parent_box);
    if (!page->speed_slider) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->speed_slider, 140, 54);
    lv_obj_set_size(page->speed_slider, 140, 18);
    lv_slider_set_range(page->speed_slider, 0, 100);
    lv_slider_set_value(page->speed_slider, 45, LV_ANIM_OFF);
    lv_obj_set_style_text_font(page->speed_slider, &ui_project_font, LV_PART_MAIN);
    page->initialized = true;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);
    return true;
}

void ui_page_main_deinit(ui_page_main_t *page) {
    if (!page || page->identity != UI_PAGE_MAIN_IDENTITY) return;
    if (page->initialized) {
        if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);
        if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);
    }
    if (page->root) lv_obj_delete(page->root);
    memset(page, 0, sizeof(*page));
}

lv_obj_t *ui_page_main_root(ui_page_main_t *page) {
    return (page && page->initialized && page->identity == UI_PAGE_MAIN_IDENTITY) ? page->root : NULL;
}

static size_t ui_snapshot_text_length(const char *value, size_t capacity) {
    if (!value) return 0u;
    size_t length = 0u;
    while (length < capacity - 1u && value[length] != '\0') length++;
    while (length > 0u && (((unsigned char)value[length] & 0xC0u) == 0x80u)) length--;
    return length;
}

static bool ui_capture_text(char *dest, size_t capacity, const char *value) {
    size_t length = ui_snapshot_text_length(value, capacity);
    if (length) memcpy(dest, value, length);
    dest[length] = '\0';
    return value && value[length] != '\0';
}

void ui_page_main_capture_runtime_state(ui_page_main_t *page, ui_page_main_runtime_state_t *state) {
    if (!page || !(page->initialized && page->identity == UI_PAGE_MAIN_IDENTITY) || !state) return;
    if (page->card_bg) state->card_bg_visible = !lv_obj_has_flag(page->card_bg, LV_OBJ_FLAG_HIDDEN);
    if (page->parent_box) state->parent_box_visible = !lv_obj_has_flag(page->parent_box, LV_OBJ_FLAG_HIDDEN);
    if (page->title) state->title_visible = !lv_obj_has_flag(page->title, LV_OBJ_FLAG_HIDDEN);
    if (page->title) state->title_text_truncated = ui_capture_text(state->title_text, sizeof(state->title_text), lv_label_get_text(page->title));
    if (page->power_btn) state->power_btn_visible = !lv_obj_has_flag(page->power_btn, LV_OBJ_FLAG_HIDDEN);
    if (page->power_btn_label) state->power_btn_text_truncated = ui_capture_text(state->power_btn_text, sizeof(state->power_btn_text), lv_label_get_text(page->power_btn_label));
    if (page->speed_slider) state->speed_slider_visible = !lv_obj_has_flag(page->speed_slider, LV_OBJ_FLAG_HIDDEN);
    if (page->speed_slider) state->speed_slider_value = lv_slider_get_value(page->speed_slider);
    state->captured = true;
}

static void ui_restore_visible(lv_obj_t *obj, bool visible) {
    if (!obj) return;
    if (visible) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
}
void ui_page_main_restore_runtime_state(ui_page_main_t *page, const ui_page_main_runtime_state_t *state) {
    if (!page || !(page->initialized && page->identity == UI_PAGE_MAIN_IDENTITY) || !state || !state->captured) return;
    page->restoring_runtime_state = true;
    ui_restore_visible(page->card_bg, state->card_bg_visible);
    ui_restore_visible(page->parent_box, state->parent_box_visible);
    ui_restore_visible(page->title, state->title_visible);
    if (page->title) lv_label_set_text(page->title, state->title_text);
    ui_restore_visible(page->power_btn, state->power_btn_visible);
    if (page->power_btn_label) lv_label_set_text(page->power_btn_label, state->power_btn_text);
    ui_restore_visible(page->speed_slider, state->speed_slider_visible);
    if (page->speed_slider) lv_slider_set_value(page->speed_slider, state->speed_slider_value, LV_ANIM_OFF);
    page->restoring_runtime_state = false;
}

bool ui_page_main_set_text(ui_page_main_t *page, ui_page_main_text_key_t key, const char * value) {
    if (!page || !page->initialized || page->identity != UI_PAGE_MAIN_IDENTITY || !value) return false;
    switch (key) {
        case UI_PAGE_MAIN_TEXT_TITLE:
            if (page->title) lv_label_set_text(page->title, value);
            return true;
        default: return false;
    }
}

bool ui_page_main_set_value(ui_page_main_t *page, ui_page_main_value_key_t key, int32_t value) {
    if (!page || !page->initialized || page->identity != UI_PAGE_MAIN_IDENTITY) return false;
    switch (key) {
        case UI_PAGE_MAIN_VALUE_MOTOR_SPEED:
            if (page->speed_slider) lv_slider_set_value(page->speed_slider, value, LV_ANIM_OFF);
            return true;
        default: return false;
    }
}

void ui_page_main_register_group(ui_page_main_t *page, lv_group_t *group) {
    if (!page || !page->initialized || page->identity != UI_PAGE_MAIN_IDENTITY || !group) return;
    if (page->power_btn) lv_group_add_obj(group, page->power_btn);
    if (page->speed_slider) lv_group_add_obj(group, page->speed_slider);
}
/* --- GUI GENERATED CODE END --- */
