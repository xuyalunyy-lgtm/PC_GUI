#include "page_extra.h"
 #include <string.h>

#include "comp_status_card.h"
#include "ui_router.h"

#define UI_ASSET_ui_img_placeholder "placeholder.png"
LV_IMAGE_DECLARE(ui_img_placeholder);
#define UI_ASSET_ui_img_demo "demo.gif"
LV_IMAGE_DECLARE(ui_img_demo);

static lv_obj_t *title;
static lv_obj_t *back;
static lv_obj_t *hero;
static lv_obj_t *hero_caption;
static lv_obj_t *box;
static lv_obj_t *box_title;
static lv_obj_t *box_slider;
static lv_obj_t *box_btn;
static lv_obj_t *box_check;
static lv_obj_t *card;
static lv_obj_t *inner;
static lv_obj_t *inner_arc;
static lv_obj_t *inner_bar;
static lv_obj_t *inner_drop;
static lv_obj_t *anim;
static lv_obj_t *anim_caption;

static void back_clicked_event_cb(lv_event_t *e) {
    ui_router_t *router = (ui_router_t *)lv_event_get_user_data(e);
    (void)router;
    ui_router_back(router);
}

UI_EXPORT void page_extra_user_event(const char *widget_id, const char *event_name, lv_event_t *event) {
    (void)widget_id; (void)event_name; (void)event;
    /* === USER SLOTS BEGIN === */
    /* === USER SLOTS END === */
}

static void page_extra_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

UI_EXPORT void page_extra_lifecycle(lv_obj_t *page, ui_router_t *router, uint8_t phase) {
    (void)page;
    (void)router;
    /* phase: UI_PAGE_LIFECYCLE_CREATE / SHOW / HIDE / DESTROY */
    /* === USER PAGE LIFECYCLE BEGIN === */
    /* === USER PAGE LIFECYCLE END === */
}

static lv_style_t ui_style_0;
static lv_style_t ui_style_1;

static uint8_t ui_styles_ready = 0;
static void ui_init_shared_styles(void) {
    if (ui_styles_ready) return;
    lv_style_init(&ui_style_0);
    lv_style_set_bg_color(&ui_style_0, lv_color_hex(0xEEF3F8));
    lv_style_set_border_color(&ui_style_0, lv_color_hex(0x3478C9));
    lv_style_set_border_width(&ui_style_0, 1);
    lv_style_set_radius(&ui_style_0, 8);
    lv_style_init(&ui_style_1);
    lv_style_set_bg_color(&ui_style_1, lv_color_hex(0xF3F5F7));
    lv_style_set_radius(&ui_style_1, 8);
    lv_style_set_pad_all(&ui_style_1, 8);
    ui_styles_ready = 1;
}


lv_obj_t *page_extra_create_view(lv_obj_t *parent, ui_router_t *router, page_extra_view_t *view) {
    lv_obj_t *page = lv_obj_create(parent);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, LV_PCT(100), LV_PCT(100));
    lv_obj_set_pos(page, 0, 0);
    lv_obj_remove_flag(page, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(page, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(page, page_extra_event_cb, LV_EVENT_CLICKED, NULL);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    ui_init_shared_styles();
    title = lv_label_create(page);
    lv_obj_set_pos(title, 16, 12);
    lv_obj_set_size(title, 260, 28);
    lv_label_set_text(title, "\xE5\x9B\xBE\xE7\x89\x87\xE3\x80\x81\xE5\xAE\xB9\xE5\x99\xA8\xE4\xB8\x8E\xE7\xBB\x84\xE4\xBB\xB6");
    lv_obj_set_style_text_font(title, &ui_project_font_18, LV_PART_MAIN);
    back = lv_button_create(page);
    lv_obj_set_pos(back, 380, 10);
    lv_obj_set_size(back, 84, 34);
    {
        lv_obj_t *back_label = lv_label_create(back);
        lv_label_set_text(back_label, "\xE2\x86\x90 \xE6\x95\xB0\xE6\x8D\xAE");
        lv_obj_center(back_label);
    }
    lv_obj_add_event_cb(back, back_clicked_event_cb, LV_EVENT_CLICKED, router);
    hero = lv_image_create(page);
    lv_obj_set_pos(hero, 16, 56);
    lv_obj_set_size(hero, 120, 88);
    lv_image_set_src(hero, &ui_img_placeholder);
    lv_image_set_inner_align(hero, LV_IMAGE_ALIGN_CONTAIN);
    hero_caption = lv_label_create(page);
    lv_obj_set_pos(hero_caption, 16, 150);
    lv_obj_set_size(hero_caption, 120, 22);
    lv_label_set_text(hero_caption, "\xE9\x9D\x99\xE6\x80\x81 PNG");
    box = lv_obj_create(page);
    lv_obj_set_pos(box, 152, 56);
    lv_obj_set_size(box, 200, 150);
    lv_obj_set_style_pad_all(box, 0, LV_PART_MAIN);
    lv_obj_add_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(box, LV_SCROLLBAR_MODE_AUTO);
    lv_obj_add_style(box, &ui_style_0, LV_PART_MAIN);
    /* === USER CUSTOM CODE VIA AGENT BEGIN === */
    /* === USER CUSTOM CODE VIA AGENT END === */
    box_title = lv_label_create(box);
    lv_obj_set_pos(box_title, 10, 8);
    lv_obj_set_size(box_title, 176, 22);
    lv_label_set_text(box_title, "\xE8\x87\xAA\xE5\xAE\x9A\xE4\xB9\x89\xE5\xAE\xB9\xE5\x99\xA8");
    box_slider = lv_slider_create(box);
    lv_obj_set_pos(box_slider, 10, 40);
    lv_obj_set_size(box_slider, 176, 22);
    lv_slider_set_range(box_slider, 0, 100);
    lv_slider_set_value(box_slider, 40, LV_ANIM_OFF);
    lv_obj_set_style_pad_ver(box_slider, 7, LV_PART_MAIN);
    lv_obj_set_style_bg_color(box_slider, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_bg_color(box_slider, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(box_slider, lv_color_hex(0xFFFFFF), LV_PART_KNOB);
    lv_obj_set_style_border_color(box_slider, lv_color_hex(0x8B96A3), LV_PART_KNOB);
    lv_obj_set_style_border_width(box_slider, 1, LV_PART_KNOB);
    lv_obj_set_style_pad_all(box_slider, 4, LV_PART_KNOB);
    lv_obj_set_style_radius(box_slider, LV_RADIUS_CIRCLE, LV_PART_KNOB);
    box_btn = lv_button_create(box);
    lv_obj_set_pos(box_btn, 10, 78);
    lv_obj_set_size(box_btn, 100, 32);
    {
        lv_obj_t *box_btn_label = lv_label_create(box_btn);
        lv_label_set_text(box_btn_label, "\xE5\xAE\xB9\xE5\x99\xA8\xE6\x8C\x89\xE9\x92\xAE");
        lv_obj_center(box_btn_label);
    }
    box_check = lv_checkbox_create(box);
    lv_obj_set_pos(box_check, 10, 116);
    lv_obj_set_size(box_check, 120, 24);
    lv_checkbox_set_text(box_check, "\xE5\xAD\x90\xE9\x80\x89\xE9\xA1\xB9");
    comp_status_card_props_t card_props = { .title = "\xE8\xBF\x90\xE8\xA1\x8C\xE4\xB8\xAD" };
    card = comp_status_card_create_with_props(page, 96, 56, &card_props);
    lv_obj_set_pos(card, 368, 56);
    lv_obj_set_size(card, 96, 56);
    lv_obj_t *inner__visual = lv_obj_create(page);
    lv_obj_set_pos(inner__visual, 16, 186);
    lv_obj_set_size(inner__visual, 448, 118);
    lv_obj_remove_flag(inner__visual, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(inner__visual, LV_SCROLLBAR_MODE_OFF);
    inner = lv_obj_create(page);
    lv_obj_remove_style_all(inner);
    lv_obj_set_pos(inner, 16, 186);
    lv_obj_set_size(inner, 448, 118);
    lv_obj_set_style_pad_all(inner, 0, LV_PART_MAIN);
    lv_obj_remove_flag(inner, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(inner, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_style(inner__visual, &ui_style_1, LV_PART_MAIN);
    inner_arc = lv_arc_create(inner);
    lv_obj_set_pos(inner_arc, 12, 16);
    lv_obj_set_size(inner_arc, 72, 72);
    lv_arc_set_range(inner_arc, 0, 100);
    lv_arc_set_value(inner_arc, 55);
    lv_obj_set_style_arc_width(inner_arc, 6, LV_PART_MAIN);
    lv_obj_set_style_arc_width(inner_arc, 6, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(inner_arc, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_arc_color(inner_arc, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    lv_obj_remove_style(inner_arc, NULL, LV_PART_KNOB);
    {
        lv_obj_t *inner_arc_label = lv_label_create(inner_arc);
        lv_label_set_text(inner_arc_label, "55");
        lv_obj_center(inner_arc_label);
    }
    inner_bar = lv_bar_create(inner);
    lv_obj_set_pos(inner_bar, 100, 24);
    lv_obj_set_size(inner_bar, 160, 16);
    lv_bar_set_range(inner_bar, 0, 100);
    lv_bar_set_value(inner_bar, 80, LV_ANIM_OFF);
    lv_obj_remove_flag(inner_bar, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(inner_bar, LV_OBJ_FLAG_SCROLL_CHAIN);
    lv_obj_set_style_pad_ver(inner_bar, 5, LV_PART_MAIN);
    lv_obj_set_style_bg_color(inner_bar, lv_color_hex(0xD7DEE9), LV_PART_MAIN);
    lv_obj_set_style_bg_color(inner_bar, lv_color_hex(0x3478C9), LV_PART_INDICATOR);
    inner_drop = lv_dropdown_create(inner);
    lv_obj_set_pos(inner_drop, 100, 52);
    lv_obj_set_size(inner_drop, 120, 32);
    lv_dropdown_set_options(inner_drop, "A\nB\nC");
    anim = lv_gif_create(inner);
    lv_obj_set_pos(anim, 280, 8);
    lv_obj_set_size(anim, 148, 72);
    lv_gif_set_color_format(anim, LV_COLOR_FORMAT_ARGB8888);
    lv_gif_set_src(anim, &ui_img_demo);
    anim_caption = lv_label_create(inner);
    lv_obj_set_pos(anim_caption, 280, 84);
    lv_obj_set_size(anim_caption, 148, 22);
    lv_label_set_text(anim_caption, "GIF \xE5\xB7\xB2\xE5\xB5\x8C\xE5\x85\xA5");
/* --- GUI GENERATED CODE END --- */
    if (view) {
        view->root = page;
    if (view) view->title = title;
    if (view) view->back = back;
    if (view) view->hero = hero;
    if (view) view->hero_caption = hero_caption;
    if (view) view->box = box;
    if (view) view->box_title = box_title;
    if (view) view->box_slider = box_slider;
    if (view) view->box_btn = box_btn;
    if (view) view->box_check = box_check;
    if (view) view->card = card;
    if (view) view->inner = inner;
    if (view) view->inner_arc = inner_arc;
    if (view) view->inner_bar = inner_bar;
    if (view) view->inner_drop = inner_drop;
    if (view) view->anim = anim;
    if (view) view->anim_caption = anim_caption;
    }
    return page;
}

lv_obj_t *page_extra_create(lv_obj_t *parent, ui_router_t *router) {
    return page_extra_create_view(parent, router, NULL);
}

void page_extra_apply_text(page_extra_view_t *view, const char *key, const char *value) {
    if (!view || !key || !value) return;

}

void page_extra_apply_value(page_extra_view_t *view, const char *key, int32_t value) {
    if (!view || !key) return;
    (void)value;
}

void page_extra_register_group(page_extra_view_t *view, lv_group_t *group) {
    if (!view || !group) return;
    if (view->back) lv_group_add_obj(group, view->back);
    if (view->box_slider) lv_group_add_obj(group, view->box_slider);
    if (view->box_btn) lv_group_add_obj(group, view->box_btn);
    if (view->box_check) lv_group_add_obj(group, view->box_check);
    if (view->inner_drop) lv_group_add_obj(group, view->inner_drop);
}
