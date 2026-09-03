#include "comp_meter.h"

static const comp_meter_props_t comp_meter_defaults = {

};

lv_obj_t *comp_meter_create_with_props(lv_obj_t *parent, int w, int h, const comp_meter_props_t *props) {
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


    /* === USER CUSTOM CODE VIA AGENT BEGIN === */
    /* === USER CUSTOM CODE VIA AGENT END === */
/* --- GUI GENERATED CODE END --- */
    return root;
}

lv_obj_t *comp_meter_create(lv_obj_t *parent, int w, int h) {
    return comp_meter_create_with_props(parent, w, h, &comp_meter_defaults);
}
