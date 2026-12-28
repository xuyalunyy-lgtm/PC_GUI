#include "comp_status_card.h"

static const comp_status_card_props_t comp_status_card_defaults = {
    .title = "\xE7\x8A\xB6\xE6\x80\x81",
};

lv_obj_t *comp_status_card_create_with_props(lv_obj_t *parent, int w, int h, const comp_status_card_props_t *props) {
    (void)props;
    lv_obj_t *root = lv_obj_create(parent);
    lv_obj_set_size(root, w, h);
    lv_obj_remove_flag(root, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(root, LV_SCROLLBAR_MODE_OFF);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    // Child geometry is relative to the host dimensions.
    lv_obj_t *content = lv_obj_create(root);
    lv_obj_remove_style_all(content);
    lv_obj_set_size(content, LV_PCT(100), LV_PCT(100));
    lv_obj_remove_flag(content, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(content, LV_SCROLLBAR_MODE_OFF);
    lv_obj_t *caption = NULL;
    lv_obj_t *detail = NULL;
caption = lv_label_create(content);
    lv_obj_set_pos(caption, 8, 8);
    lv_obj_set_size(caption, 92, 18);
    lv_label_set_text(caption, (props && props->title ? props->title : "\xE7\x8A\xB6\xE6\x80\x81"));
    detail = lv_label_create(content);
    lv_obj_set_pos(detail, 8, 30);
    lv_obj_set_size(detail, 92, 18);
    lv_label_set_text(detail, "\xE7\xBB\x84\xE4\xBB\xB6\xE5\xAE\x9E\xE4\xBE\x8B");
    /* === USER CUSTOM CODE VIA AGENT BEGIN === */
    /* === USER CUSTOM CODE VIA AGENT END === */
/* --- GUI GENERATED CODE END --- */
    return root;
}

lv_obj_t *comp_status_card_create(lv_obj_t *parent, int w, int h) {
    return comp_status_card_create_with_props(parent, w, h, &comp_status_card_defaults);
}
