/* Generated page source v4: main */
#include "ui_page_main.h"
#include "ui_router.h"
#include "ui_styles.h"
#include <string.h>
#include <stdbool.h>
#include "ui_project_font.h"

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */

static void power_btn_clicked_event_cb(lv_event_t *e) {
    ui_page_main_t *page = (ui_page_main_t *)lv_event_get_user_data(e);
    if (!page || !page->initialized || page->restoring_runtime_state) return;
    ui_router_navigate(page->router, UI_PAGE_ID_DETAIL);
}

bool ui_page_main_init(ui_page_main_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_main_hooks_t *hooks, void *user_data) {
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
    /* @ui-source {"dsl_path":"/pages/0/widgets/card_bg","entity":"widget","object_id":"card_bg"} */
    page->widgets.card_bg = lv_obj_create(page->root);
    if (!page->widgets.card_bg) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.card_bg, 8, 8);
    lv_obj_set_size(page->widgets.card_bg, 304, 90);
    lv_obj_remove_flag(page->widgets.card_bg, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_style(page->widgets.card_bg, &ui_style_c7af636ffb07b728, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/parent_box","entity":"widget","object_id":"parent_box"} */
    page->widgets.parent_box = lv_obj_create(page->root);
    if (!page->widgets.parent_box) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.parent_box, 8, 106);
    lv_obj_set_size(page->widgets.parent_box, 304, 124);
    lv_obj_remove_flag(page->widgets.parent_box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_style(page->widgets.parent_box, &ui_style_1786f8f16f65ece3, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/title","entity":"widget","object_id":"title"} */
    page->widgets.title = lv_label_create(page->widgets.parent_box);
    if (!page->widgets.title) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.title, 12, 8);
    lv_obj_set_size(page->widgets.title, 160, 24);
    lv_label_set_text_static(page->widgets.title, "Status");
    lv_obj_add_style(page->widgets.title, &ui_style_b549add6ae057605, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/power_btn","entity":"widget","object_id":"power_btn"} */
    page->widgets.power_btn = lv_button_create(page->widgets.parent_box);
    if (!page->widgets.power_btn) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.power_btn, 12, 44);
    lv_obj_set_size(page->widgets.power_btn, 110, 36);
    page->internal.power_btn_label = lv_label_create(page->widgets.power_btn);
    if (!page->internal.power_btn_label) { ui_page_main_deinit(page); return false; }
    lv_label_set_text_static(page->internal.power_btn_label, "Start");
    lv_obj_add_style(page->internal.power_btn_label, (lv_style_t *)&ui_style_center, LV_PART_MAIN);
    lv_obj_add_style(page->widgets.power_btn, &ui_style_fc990c74ce908c85, LV_PART_MAIN);
    lv_obj_add_style(page->widgets.power_btn, &ui_style_0bb44b3e88e4995b, LV_PART_MAIN | LV_STATE_PRESSED);
    lv_obj_add_style(page->widgets.power_btn, &ui_style_04bee14a61a232aa, LV_PART_MAIN | LV_STATE_DISABLED);
    /* @ui-source {"dsl_path":"/pages/0/widgets/speed_slider","entity":"widget","object_id":"speed_slider"} */
    page->widgets.speed_slider = lv_slider_create(page->widgets.parent_box);
    if (!page->widgets.speed_slider) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.speed_slider, 140, 54);
    lv_obj_set_size(page->widgets.speed_slider, 140, 18);
    lv_slider_set_range(page->widgets.speed_slider, 0, 100);
    lv_slider_set_value(page->widgets.speed_slider, 45, LV_ANIM_OFF);
    /* @ui-source {"dsl_path":"/pages/0/widgets/temp_badge","entity":"widget","object_id":"temp_badge"} */
    ui_component_metric_badge_props_t temp_badge_props = { .caption = "24 C" };
    if (!ui_component_metric_badge_init(&page->components.temp_badge, page->router, page->root, 120, 48, &temp_badge_props)) {
        ui_page_main_deinit(page);
        return false;
    }
    page->widgets.temp_badge = ui_component_metric_badge_root(&page->components.temp_badge);
    if (!page->widgets.temp_badge) { ui_page_main_deinit(page); return false; }
    lv_obj_set_pos(page->widgets.temp_badge, 180, 12);
    lv_obj_add_event_cb(page->widgets.power_btn, power_btn_clicked_event_cb, LV_EVENT_CLICKED, page);
    page->initialized = true;
    page->visible = false;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);
    return true;
}

void ui_page_main_show(ui_page_main_t *page) {
    if (!page || !page->initialized || page->visible) return;
    if (page->root) lv_obj_remove_flag(page->root, LV_OBJ_FLAG_HIDDEN);
    page->visible = true;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);
}

void ui_page_main_hide(ui_page_main_t *page) {
    if (!page || !page->initialized || !page->visible) return;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);
    if (page->root) lv_obj_add_flag(page->root, LV_OBJ_FLAG_HIDDEN);
    page->visible = false;
}

void ui_page_main_deinit(ui_page_main_t *page) {
    if (!page) return;
    if (page->initialized) {
        if (page->visible) ui_page_main_hide(page);
        if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);
    }
    if (page->root) lv_obj_delete(page->root);
    memset(page, 0, sizeof(*page));
}

lv_obj_t *ui_page_main_root(ui_page_main_t *page) {
    return (page && page->initialized) ? page->root : NULL;
}

static size_t ui_snapshot_text_length(const char *value, size_t capacity) {
    if (!value) return 0u;
    size_t length = 0u;
    while (length < capacity - 1u && value[length] != '\0') length++;
    while (length > 0u && (((unsigned char)value[length] & 0xC0u) == 0x80u)) length--;
    return length;
}

static bool ui_measure_overflow(const char *value, size_t *bytes) {
    size_t n = value ? strlen(value) : 0;
    if (n < UI_PAGE_RUNTIME_TEXT_CAPACITY) return true;
    if (n >= SIZE_MAX - *bytes) return false;
    *bytes += n + 1u;
    return true;
}

static bool ui_capture_text(char *dest, size_t capacity, const char *value, char **overflow) {
    size_t length = ui_snapshot_text_length(value, capacity);
    if (length) memcpy(dest, value, length);
    dest[length] = '\0';
    if (!value || !value[length]) return false;
    size_t bytes = strlen(value) + 1u;
    memcpy(*overflow, value, bytes);
    *overflow += bytes;
    return true;
}

void ui_page_main_release_runtime_state(ui_page_main_runtime_state_t *state) {
    if (!state) return;
    if (state->text_overflow) lv_free(state->text_overflow);
    state->text_overflow = NULL;
    state->captured = false;
}

static bool ui_capture_snapshot(ui_page_main_t *page, ui_page_main_runtime_state_t *state, bool owned) {
    if (!page || !(page->initialized) || !state) return false;
    /* One allocation for all oversized fields. Failure leaves the previous snapshot intact. */
    size_t bytes = 0;
    if (page->widgets.title && !ui_measure_overflow(lv_label_get_text(page->widgets.title), &bytes)) return false;
    if (bytes && !owned) return false;
    char *overflow = bytes ? lv_malloc(bytes) : NULL;
    if (bytes && !overflow) return false;
    if (owned) ui_page_main_release_runtime_state(state);
    state->text_overflow = overflow;
    if (page->widgets.card_bg) state->card_bg_visible = !lv_obj_has_flag(page->widgets.card_bg, LV_OBJ_FLAG_HIDDEN);
    if (page->widgets.parent_box) state->parent_box_visible = !lv_obj_has_flag(page->widgets.parent_box, LV_OBJ_FLAG_HIDDEN);
    if (page->widgets.title) state->title_visible = !lv_obj_has_flag(page->widgets.title, LV_OBJ_FLAG_HIDDEN);
    state->title_text_truncated = ui_capture_text(state->title_text, sizeof(state->title_text), page->widgets.title ? lv_label_get_text(page->widgets.title) : NULL, &overflow);
    if (page->widgets.power_btn) state->power_btn_visible = !lv_obj_has_flag(page->widgets.power_btn, LV_OBJ_FLAG_HIDDEN);
    if (page->widgets.speed_slider) state->speed_slider_visible = !lv_obj_has_flag(page->widgets.speed_slider, LV_OBJ_FLAG_HIDDEN);
    if (page->widgets.speed_slider) state->speed_slider_value = lv_slider_get_value(page->widgets.speed_slider);
    if (page->widgets.temp_badge) state->temp_badge_visible = !lv_obj_has_flag(page->widgets.temp_badge, LV_OBJ_FLAG_HIDDEN);
    state->captured = true;
    return true;
}

bool ui_page_main_capture_runtime_state(ui_page_main_t *page, ui_page_main_runtime_state_t *state) {
    if (!state) return false;
    memset(state, 0, sizeof(*state));
    return ui_capture_snapshot(page, state, false);
}

bool ui_page_main_capture_owned_runtime_state(ui_page_main_t *page, ui_page_main_runtime_state_t *state) {
    return ui_capture_snapshot(page, state, true);
}

static void ui_restore_visible(lv_obj_t *obj, bool visible) {
    if (!obj) return;
    if (visible) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
}
void ui_page_main_restore_runtime_state(ui_page_main_t *page, const ui_page_main_runtime_state_t *state) {
    if (!page || !(page->initialized) || !state || !state->captured) return;
    page->restoring_runtime_state = true;
    const char *overflow = state->text_overflow;
    ui_restore_visible(page->widgets.card_bg, state->card_bg_visible);
    ui_restore_visible(page->widgets.parent_box, state->parent_box_visible);
    ui_restore_visible(page->widgets.title, state->title_visible);
    if (page->widgets.title) lv_label_set_text(page->widgets.title, state->title_text_truncated ? overflow : state->title_text);
    if (state->title_text_truncated) overflow += strlen(overflow) + 1u;
    ui_restore_visible(page->widgets.power_btn, state->power_btn_visible);
    ui_restore_visible(page->widgets.speed_slider, state->speed_slider_visible);
    if (page->widgets.speed_slider) lv_slider_set_value(page->widgets.speed_slider, state->speed_slider_value, LV_ANIM_OFF);
    ui_restore_visible(page->widgets.temp_badge, state->temp_badge_visible);
    page->restoring_runtime_state = false;
}

bool ui_page_main_set_text(ui_page_main_t *page, ui_page_main_text_key_t key, const char * value) {
    if (!page || !page->initialized || !value) return false;
    switch (key) {
        case UI_PAGE_MAIN_TEXT_TITLE:
            if (page->widgets.title) lv_label_set_text(page->widgets.title, value);
            return true;
        default: return false;
    }
}

bool ui_page_main_set_value(ui_page_main_t *page, ui_page_main_value_key_t key, int32_t value) {
    if (!page || !page->initialized) return false;
    switch (key) {
        case UI_PAGE_MAIN_VALUE_SPEED_SLIDER_VALUE:
            if (page->widgets.speed_slider) lv_slider_set_value(page->widgets.speed_slider, value, LV_ANIM_OFF);
            return true;
        default: return false;
    }
}

bool ui_page_main_set_checked(ui_page_main_t *page, ui_page_main_checked_key_t key, bool value) {
    (void)page;
    (void)key;
    (void)value;
    return false;
}

bool ui_page_main_set_visible(ui_page_main_t *page, ui_page_main_visible_key_t key, bool value) {
    (void)page;
    (void)key;
    (void)value;
    return false;
}

bool ui_page_main_set_enabled(ui_page_main_t *page, ui_page_main_enabled_key_t key, bool value) {
    (void)page;
    (void)key;
    (void)value;
    return false;
}

bool ui_page_main_set_asset(ui_page_main_t *page, ui_page_main_asset_key_t key, const void * value) {
    (void)page;
    (void)key;
    (void)value;
    return false;
}

bool ui_page_main_set_bg_color(ui_page_main_t *page, ui_page_main_bg_color_key_t key, uint32_t value) {
    (void)page;
    (void)key;
    (void)value;
    return false;
}

bool ui_page_main_set_text_color(ui_page_main_t *page, ui_page_main_text_color_key_t key, uint32_t value) {
    (void)page;
    (void)key;
    (void)value;
    return false;
}

bool ui_page_main_title_set_text(ui_page_main_t *page, const char * value) {
    return ui_page_main_set_text(page, UI_PAGE_MAIN_TEXT_TITLE, value);
}

void ui_page_main_register_group(ui_page_main_t *page, lv_group_t *group) {
    if (!page || !page->initialized || !group) return;
    if (page->widgets.power_btn) lv_group_add_obj(group, page->widgets.power_btn);
    if (page->widgets.speed_slider) lv_group_add_obj(group, page->widgets.speed_slider);
}
/* --- GUI GENERATED CODE END --- */
