/* Generated component source v4: metric_badge */
#include "ui_component_metric_badge.h"
#include "ui_styles.h"
#include "ui_project_font.h"
#include "ui_router.h"
#include <string.h>

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
UI_API bool ui_component_metric_badge_init(ui_component_metric_badge_t *comp, ui_router_t *router, lv_obj_t *parent, int w, int h, const ui_component_metric_badge_props_t *props) {
    if (!comp || !parent) return false;
    if (comp->initialized) return false;
    memset(comp, 0, sizeof(*comp));
    comp->router = router;
    comp->root = lv_obj_create(parent);
    if (!comp->root) return false;
    lv_obj_set_size(comp->root, w, h);
    lv_obj_remove_flag(comp->root, LV_OBJ_FLAG_SCROLLABLE);
    /* @ui-source {"dsl_path":"/components/0/widgets/lbl","entity":"component_widget","object_id":"lbl"} */
    comp->widgets.lbl = lv_label_create(comp->root);
    if (!comp->widgets.lbl) { ui_component_metric_badge_deinit(comp); return false; }
    lv_obj_set_pos(comp->widgets.lbl, 6, 10);
    lv_obj_set_size(comp->widgets.lbl, 108, 24);
    lv_label_set_text(comp->widgets.lbl, "{caption}");
    lv_obj_add_style(comp->widgets.lbl, &ui_style_d152860ec5abfb58, LV_PART_MAIN);
    lv_obj_set_style_text_font(comp->widgets.lbl, &ui_project_font, LV_PART_MAIN);
    if (!ui_component_metric_badge_apply_props(comp, props)) { ui_component_metric_badge_deinit(comp); return false; }
    comp->initialized = true;
    return true;
}

UI_API void ui_component_metric_badge_deinit(ui_component_metric_badge_t *comp) {
    if (!comp) return;
    if (comp->root) lv_obj_delete(comp->root);
    memset(comp, 0, sizeof(*comp));
}

UI_API bool ui_component_metric_badge_apply_props(ui_component_metric_badge_t *comp, const ui_component_metric_badge_props_t *props) {
    if (!comp) return false;
    (void)props;
    return true;
}

UI_API lv_obj_t *ui_component_metric_badge_root(const ui_component_metric_badge_t *comp) {
    return (comp && comp->initialized) ? comp->root : NULL;
}

bool ui_component_metric_badge_set_text(ui_component_metric_badge_t *comp, ui_component_metric_badge_text_key_t key, const char * value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_value(ui_component_metric_badge_t *comp, ui_component_metric_badge_value_key_t key, int32_t value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_checked(ui_component_metric_badge_t *comp, ui_component_metric_badge_checked_key_t key, bool value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_visible(ui_component_metric_badge_t *comp, ui_component_metric_badge_visible_key_t key, bool value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_enabled(ui_component_metric_badge_t *comp, ui_component_metric_badge_enabled_key_t key, bool value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_asset(ui_component_metric_badge_t *comp, ui_component_metric_badge_asset_key_t key, const void * value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_bg_color(ui_component_metric_badge_t *comp, ui_component_metric_badge_bg_color_key_t key, uint32_t value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}

bool ui_component_metric_badge_set_text_color(ui_component_metric_badge_t *comp, ui_component_metric_badge_text_color_key_t key, uint32_t value) {
    if (!comp || !comp->initialized) return false;
    (void)value;
    switch (key) {
        default: return false;
    }
}
/* --- GUI GENERATED CODE END --- */
