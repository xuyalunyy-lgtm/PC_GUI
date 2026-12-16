/* Generated page source v2: main */
#include "ui_lvgl8.h"
#include "ui_page_main.h"
#include "ui_router.h"
#include <string.h>
#include <stdbool.h>
#include "ui_project_font.h"

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
#include "ui_styles.h"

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
    if (!page->card_bg) goto fail;
    lv_obj_set_pos(page->card_bg, 8, 8);
    lv_obj_set_size(page->card_bg, 304, 90);
    lv_obj_remove_flag(page->card_bg, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_style(page->card_bg, (lv_style_t *)&ui_style_1f380ffd3655, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/parent_box","entity":"widget","object_id":"parent_box"} */
    page->parent_box = lv_obj_create(page->root);
    if (!page->parent_box) goto fail;
    lv_obj_set_pos(page->parent_box, 8, 106);
    lv_obj_set_size(page->parent_box, 304, 124);
    lv_obj_remove_flag(page->parent_box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_style(page->parent_box, (lv_style_t *)&ui_style_db6a433395f7, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/title","entity":"widget","object_id":"title"} */
    page->title = lv_label_create(page->parent_box);
    if (!page->title) goto fail;
    lv_obj_set_pos(page->title, 12, 8);
    lv_obj_set_size(page->title, 160, 24);
    lv_label_set_text_static(page->title, "Status");
    lv_obj_add_style(page->title, (lv_style_t *)&ui_style_543c6e8d89eb, LV_PART_MAIN);
    /* @ui-source {"dsl_path":"/pages/0/widgets/power_btn","entity":"widget","object_id":"power_btn"} */
    page->power_btn = lv_btn_create(page->parent_box);
    if (!page->power_btn) goto fail;
    lv_obj_set_pos(page->power_btn, 12, 44);
    lv_obj_set_size(page->power_btn, 110, 36);
    {
        page->power_btn_label = lv_label_create(page->power_btn);
        if (!page->power_btn_label) goto fail;
        lv_label_set_text_static(page->power_btn_label, "Start");
        lv_obj_add_style(page->power_btn_label, (lv_style_t *)&ui_style_center, LV_PART_MAIN);
    }
    lv_obj_add_style(page->power_btn, (lv_style_t *)&ui_style_4cc353fd65f7, LV_PART_MAIN);
    lv_obj_add_style(page->power_btn, (lv_style_t *)&ui_style_7ea8dd10fa56, LV_PART_MAIN | LV_STATE_PRESSED);
    lv_obj_add_style(page->power_btn, (lv_style_t *)&ui_style_bf4f3c2017cc, LV_PART_MAIN | LV_STATE_DISABLED);
    lv_obj_add_event_cb(page->power_btn, power_btn_clicked_event_cb, LV_EVENT_CLICKED, page);
    /* @ui-source {"dsl_path":"/pages/0/widgets/speed_slider","entity":"widget","object_id":"speed_slider"} */
    page->speed_slider = lv_slider_create(page->parent_box);
    if (!page->speed_slider) goto fail;
    lv_obj_set_pos(page->speed_slider, 140, 54);
    lv_obj_set_size(page->speed_slider, 140, 18);
    lv_slider_set_range(page->speed_slider, 0, 100);
    lv_slider_set_value(page->speed_slider, 45, LV_ANIM_OFF);
    page->initialized = true;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);
    return true;
fail:
    ui_page_main_deinit(page);
    return false;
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
