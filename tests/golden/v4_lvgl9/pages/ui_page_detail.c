/* Generated page source v4: detail */
#include "ui_page_detail.h"
#include "ui_router.h"
#include "ui_styles.h"
#include <string.h>
#include <stdbool.h>
#include "ui_project_font.h"

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */

static void back_btn_clicked_event_cb(lv_event_t *e) {
    ui_page_detail_t *page = (ui_page_detail_t *)lv_event_get_user_data(e);
    if (!page || !page->initialized || page->restoring_runtime_state) return;
    ui_router_back(page->router);
}

bool ui_page_detail_init(ui_page_detail_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_detail_hooks_t *hooks, void *user_data) {
    if (!page || !parent) return false;
    if (page->initialized) return false;
    memset(page, 0, sizeof(*page));
    page->router = router;
    page->hooks = hooks;
    page->user_data = user_data;
    page->root = lv_obj_create(parent);
    if (!page->root) return false;
    lv_obj_remove_style_all(page->root);
    lv_obj_set_size(page->root, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page->root, 0, 0);
    lv_obj_remove_flag(page->root, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(page->root, LV_OBJ_FLAG_HIDDEN);
    lv_obj_set_style_text_font(page->root, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(page->root, LV_OPA_COVER, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/1/widgets/back_btn","entity":"widget","object_id":"back_btn"} */
    page->widgets.back_btn = lv_button_create(page->root);
    if (!page->widgets.back_btn) { ui_page_detail_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.back_btn, 16, 16);
    lv_obj_set_size(page->widgets.back_btn, 90, 32);
    page->internal.back_btn_label = lv_label_create(page->widgets.back_btn);
    lv_label_set_text(page->internal.back_btn_label, "Back");
    lv_obj_center(page->internal.back_btn_label);
    lv_obj_set_style_text_font(page->widgets.back_btn, &ui_project_font, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/1/widgets/mode_dd","entity":"widget","object_id":"mode_dd"} */
    page->widgets.mode_dd = lv_dropdown_create(page->root);
    if (!page->widgets.mode_dd) { ui_page_detail_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.mode_dd, 16, 64);
    lv_obj_set_size(page->widgets.mode_dd, 140, 34);
    lv_dropdown_set_selected(page->widgets.mode_dd, 1);
    lv_obj_set_style_text_font(page->widgets.mode_dd, &ui_project_font, LV_PART_MAIN);
    lv_obj_add_event_cb(page->widgets.back_btn, back_btn_clicked_event_cb, LV_EVENT_CLICKED, page);
    page->initialized = true;
    page->visible = false;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);
    return true;
}

void ui_page_detail_show(ui_page_detail_t *page) {
    if (!page || !page->initialized || page->visible) return;
    if (page->root) lv_obj_remove_flag(page->root, LV_OBJ_FLAG_HIDDEN);
    page->visible = true;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);
}

void ui_page_detail_hide(ui_page_detail_t *page) {
    if (!page || !page->initialized || !page->visible) return;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);
    if (page->root) lv_obj_add_flag(page->root, LV_OBJ_FLAG_HIDDEN);
    page->visible = false;
}

void ui_page_detail_deinit(ui_page_detail_t *page) {
    if (!page) return;
    if (page->initialized) {
        if (page->visible) ui_page_detail_hide(page);
        if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);
    }
    if (page->root) lv_obj_delete(page->root);
    memset(page, 0, sizeof(*page));
}

lv_obj_t *ui_page_detail_root(ui_page_detail_t *page) {
    return (page && page->initialized) ? page->root : NULL;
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

void ui_page_detail_capture_runtime_state(ui_page_detail_t *page, ui_page_detail_runtime_state_t *state) {
    if (!page || !(page->initialized) || !state) return;
    if (page->widgets.back_btn) state->back_btn_visible = !lv_obj_has_flag(page->widgets.back_btn, LV_OBJ_FLAG_HIDDEN);
    if (page->internal.back_btn_label) state->back_btn_text_truncated = ui_capture_text(state->back_btn_text, sizeof(state->back_btn_text), lv_label_get_text(page->internal.back_btn_label));
    if (page->widgets.mode_dd) state->mode_dd_visible = !lv_obj_has_flag(page->widgets.mode_dd, LV_OBJ_FLAG_HIDDEN);
    if (page->widgets.mode_dd) state->mode_dd_value = (int32_t)lv_dropdown_get_selected(page->widgets.mode_dd);
    state->captured = true;
}

static void ui_restore_visible(lv_obj_t *obj, bool visible) {
    if (!obj) return;
    if (visible) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
}
void ui_page_detail_restore_runtime_state(ui_page_detail_t *page, const ui_page_detail_runtime_state_t *state) {
    if (!page || !(page->initialized) || !state || !state->captured) return;
    page->restoring_runtime_state = true;
    ui_restore_visible(page->widgets.back_btn, state->back_btn_visible);
    if (page->internal.back_btn_label) lv_label_set_text(page->internal.back_btn_label, state->back_btn_text);
    ui_restore_visible(page->widgets.mode_dd, state->mode_dd_visible);
    if (page->widgets.mode_dd) lv_dropdown_set_selected(page->widgets.mode_dd, (uint32_t)state->mode_dd_value);
    page->restoring_runtime_state = false;
}

bool ui_page_detail_set_text(ui_page_detail_t *page, ui_page_detail_text_key_t key, const char * value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_value(ui_page_detail_t *page, ui_page_detail_value_key_t key, int32_t value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_checked(ui_page_detail_t *page, ui_page_detail_checked_key_t key, bool value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_visible(ui_page_detail_t *page, ui_page_detail_visible_key_t key, bool value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_enabled(ui_page_detail_t *page, ui_page_detail_enabled_key_t key, bool value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_asset(ui_page_detail_t *page, ui_page_detail_asset_key_t key, const void * value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_bg_color(ui_page_detail_t *page, ui_page_detail_bg_color_key_t key, uint32_t value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_page_detail_set_text_color(ui_page_detail_t *page, ui_page_detail_text_color_key_t key, uint32_t value) {
    if (!page || !page->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

void ui_page_detail_register_group(ui_page_detail_t *page, lv_group_t *group) {
    if (!page || !page->initialized || !group) return;
    if (page->widgets.back_btn) lv_group_add_obj(group, page->widgets.back_btn);
    if (page->widgets.mode_dd) lv_group_add_obj(group, page->widgets.mode_dd);
}
/* --- GUI GENERATED CODE END --- */
