#include "lv_dashboard.h"
#include "comp_meter.h"



typedef struct {
    lv_obj_t *title;
    lv_obj_t *meter_view;
} lv_dashboard_state_t;

static void lv_dashboard_event_cb(lv_event_t *e) {
    if (lv_event_get_code(e) == LV_EVENT_CLICKED) {
        /* === USER SLOTS BEGIN === */
        /* === USER SLOTS END === */
    }
}

lv_obj_t *lv_dashboard_create(lv_obj_t *parent) {
    lv_obj_t *page = lv_obj_create(parent);
/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */
    title = lv_label_create(page);
    lv_obj_set_pos(title, 12, 12);
    lv_obj_set_size(title, 220, 28);
    lv_label_set_text(title, "LVGL Dashboard");
    meter_view = comp_meter_create(page, 160, 48);
    lv_obj_set_pos(meter_view, 12, 52);
    lv_obj_set_size(meter_view, 160, 48);
/* --- GUI GENERATED CODE END --- */
    return page;
}
