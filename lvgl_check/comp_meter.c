#include "comp_meter.h"

lv_obj_t *comp_meter_create(lv_obj_t *parent, int w, int h) {
    lv_obj_t *root = lv_obj_create(parent);
    lv_obj_set_size(root, w, h);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    // Child geometry is relative to the host dimensions.
    lv_obj_t *content = lv_obj_create(root);
    lv_obj_set_size(content, LV_PCT(100), LV_PCT(100));
    /* === USER CUSTOM CODE VIA AGENT BEGIN === */
    /* === USER CUSTOM CODE VIA AGENT END === */
/* --- GUI GENERATED CODE END --- */
    return root;
}
