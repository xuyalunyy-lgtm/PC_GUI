/* Generated page source v2: detail */
#include "ui_lvgl8.h"
#include "ui_page_detail.h"
#include "ui_router.h"
#include <string.h>
#include <stdbool.h>
#include "ui_project_font.h"

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
#include "ui_styles.h"
/* LVGL opens a dropdown's list on the screen, where it inherits nothing from the dropdown:
   give it the dropdown's font, in the state it opens in, each time it opens. */
static void ui_dropdown_list_font(lv_event_t *e)
{
    lv_obj_t *dropdown = (lv_obj_t *)lv_event_get_current_target(e);
    lv_obj_t *list = lv_dropdown_get_list(dropdown);
    if (list) lv_obj_set_style_text_font(list, lv_obj_get_style_text_font(dropdown, LV_PART_MAIN), LV_PART_MAIN);
}


static void back_btn_clicked_event_cb(lv_event_t *e) {
    ui_page_detail_t *page = (ui_page_detail_t *)lv_event_get_user_data(e);
    if (!page || page->restoring_runtime_state) return;
    ui_router_back(page->router);
}

bool ui_page_detail_init(ui_page_detail_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_detail_hooks_t *hooks, void *user_data) {
    if (!page || !parent) return false;
    memset(page, 0, sizeof(*page));
    page->identity = UI_PAGE_DETAIL_IDENTITY;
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
    /* @ui-source {"dsl_path":"/pages/1/widgets/back_btn","entity":"widget","object_id":"back_btn"} */
    page->back_btn = lv_btn_create(page->root);
    if (!page->back_btn) goto fail;
    lv_obj_set_pos(page->back_btn, 16, 16);
    lv_obj_set_size(page->back_btn, 90, 32);
    {
        page->back_btn_label = lv_label_create(page->back_btn);
        if (!page->back_btn_label) goto fail;
        lv_label_set_text_static(page->back_btn_label, "Back");
        lv_obj_add_style(page->back_btn_label, (lv_style_t *)&ui_style_center, LV_PART_MAIN);
    }
    lv_obj_add_event_cb(page->back_btn, back_btn_clicked_event_cb, LV_EVENT_CLICKED, page);
    /* @ui-source {"dsl_path":"/pages/1/widgets/mode_dd","entity":"widget","object_id":"mode_dd"} */
    page->mode_dd = lv_dropdown_create(page->root);
    if (!page->mode_dd) goto fail;
    lv_obj_set_pos(page->mode_dd, 16, 64);
    lv_obj_set_size(page->mode_dd, 140, 34);
    lv_dropdown_set_selected(page->mode_dd, 1);
    lv_obj_add_event_cb(page->mode_dd, ui_dropdown_list_font, LV_EVENT_READY, NULL);
    page->initialized = true;
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_CREATE, page->user_data);
    if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_SHOW, page->user_data);
    return true;
fail:
    ui_page_detail_deinit(page);
    return false;
}

void ui_page_detail_deinit(ui_page_detail_t *page) {
    if (!page || page->identity != UI_PAGE_DETAIL_IDENTITY) return;
    if (page->initialized) {
        if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_HIDE, page->user_data);
        if (page->hooks && page->hooks->on_lifecycle) page->hooks->on_lifecycle(page, UI_PAGE_LIFECYCLE_DESTROY, page->user_data);
    }
    if (page->root) lv_obj_delete(page->root);
    memset(page, 0, sizeof(*page));
}

lv_obj_t *ui_page_detail_root(ui_page_detail_t *page) {
    return (page && page->initialized && page->identity == UI_PAGE_DETAIL_IDENTITY) ? page->root : NULL;
}

void ui_page_detail_register_group(ui_page_detail_t *page, lv_group_t *group) {
    if (!page || !page->initialized || page->identity != UI_PAGE_DETAIL_IDENTITY || !group) return;
    if (page->back_btn) lv_group_add_obj(group, page->back_btn);
    if (page->mode_dd) lv_group_add_obj(group, page->mode_dd);
}
/* --- GUI GENERATED CODE END --- */
