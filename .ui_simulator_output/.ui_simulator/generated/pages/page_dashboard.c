#include "page_dashboard.h"
 #include <string.h>
#include "../dependencies/fonts/ui_project_font.h"

#include "comp_meter.h"
#include "ui_router.h"

void ui_live_register(const char *id, lv_obj_t *obj);
#define UI_ASSET_ui_img_gif "gif.gif"
LV_IMAGE_DECLARE(ui_img_gif);



UI_EXPORT void page_dashboard_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_dashboard_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_dashboard_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    /* === USER PAGE LIFECYCLE BEGIN === */
    /* === USER PAGE LIFECYCLE END === */
}




lv_obj_t *page_dashboard_create_view(lv_obj_t *parent, ui_router_t *router, page_dashboard_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_dashboard_event_cb, LV_EVENT_CLICKED, NULL);
    lv_obj_t *title = NULL;
    lv_obj_t *save_button = NULL;
    lv_obj_t *volume = NULL;
    lv_obj_t *hero_image = NULL;
    lv_obj_t *content_panel = NULL;
    lv_obj_t *custom_zone = NULL;
    lv_obj_t *meter_view = NULL;
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(page, LV_OPA_COVER, LV_PART_MAIN);
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 240, 28);
    lv_label_set_text(title, "Dashboard");
    ui_live_register("title", title);
    save_button = lv_button_create(page);
    lv_obj_set_pos(save_button, 16, 52);
    lv_obj_set_size(save_button, 120, 36);
    {
        lv_obj_t *save_button_label = lv_label_create(save_button);
        lv_label_set_text(save_button_label, "Save");
        lv_obj_center(save_button_label);
    }
    ui_live_register("save_button", save_button);
    volume = lv_slider_create(page);
    lv_obj_set_pos(volume, 16, 98);
    lv_obj_set_size(volume, 180, 24);
    lv_slider_set_range(volume, 0, 100);
    lv_slider_set_value(volume, 0, LV_ANIM_OFF);
    ui_live_register("volume", volume);
    hero_image = lv_gif_create(page);
    lv_obj_set_pos(hero_image, 216, 52);
    lv_obj_set_size(hero_image, 88, 70);
    lv_gif_set_color_format(hero_image, LV_COLOR_FORMAT_ARGB8888);
    lv_gif_set_src(hero_image, &ui_img_gif);
    lv_image_set_inner_align(hero_image, LV_IMAGE_ALIGN_CONTAIN);
    ui_live_register("hero_image", hero_image);
    lv_obj_t *content_panel__visual = lv_obj_create(page);
    lv_obj_set_pos(content_panel__visual, 16, 132);
    lv_obj_set_size(content_panel__visual, 288, 38);
    lv_obj_remove_flag(content_panel__visual, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(content_panel__visual, LV_SCROLLBAR_MODE_OFF);
    content_panel = lv_obj_create(page);
    lv_obj_remove_style_all(content_panel);
    lv_obj_set_pos(content_panel, 16, 132);
    lv_obj_set_size(content_panel, 288, 38);
    lv_obj_set_style_pad_all(content_panel, 0, LV_PART_MAIN);
    lv_obj_remove_flag(content_panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(content_panel, LV_SCROLLBAR_MODE_OFF);
    ui_live_register("content_panel", content_panel);
    ui_live_register("content_panel__visual", content_panel__visual);
    custom_zone = lv_obj_create(page);
    lv_obj_set_pos(custom_zone, 16, 184);
    lv_obj_set_size(custom_zone, 130, 40);
    lv_obj_set_style_pad_all(custom_zone, 0, LV_PART_MAIN);
    lv_obj_remove_flag(custom_zone, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(custom_zone, LV_SCROLLBAR_MODE_OFF);
    ui_live_register("custom_zone", custom_zone);
    /* === USER CUSTOM CODE VIA AGENT BEGIN === */
    /* === USER CUSTOM CODE VIA AGENT END === */
    meter_view = comp_meter_create(page, 130, 40);
    lv_obj_set_pos(meter_view, 166, 184);
    lv_obj_set_size(meter_view, 130, 40);
    ui_live_register("meter_view", meter_view);
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->save_button = save_button;
    if (view) view->volume = volume;
    if (view) view->hero_image = hero_image;
    if (view) view->content_panel = content_panel;
    if (view) view->custom_zone = custom_zone;
    if (view) view->meter_view = meter_view;
    }
    return page;
}

lv_obj_t *page_dashboard_create(lv_obj_t *parent, ui_router_t *router) {
    return page_dashboard_create_view(parent, router, NULL);
}

void page_dashboard_apply_text(page_dashboard_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_dashboard_apply_value(page_dashboard_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;

}

void page_dashboard_register_group(page_dashboard_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->save_button) lv_group_add_obj(group, view->save_button);
    if (view->volume) lv_group_add_obj(group, view->volume);
}
