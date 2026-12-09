/* Generated page API v2: detail */
#pragma once
#include "lvgl.h"
#include "ui_common.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct ui_page_detail_t ui_page_detail_t;
typedef struct ui_page_detail_hooks_t ui_page_detail_hooks_t;
#define UI_PAGE_DETAIL_IDENTITY 0xC511029Cu

struct ui_page_detail_hooks_t {
    void (*on_lifecycle)(ui_page_detail_t *page, ui_page_lifecycle_t phase, void *user_data);
};

struct ui_page_detail_t {
    lv_obj_t *root;
    lv_obj_t *back_btn;
    lv_obj_t *back_btn_label;
    lv_obj_t *mode_dd;
    ui_router_t *router;
    const ui_page_detail_hooks_t *hooks;
    void *user_data;
    uint32_t identity;
    bool initialized;
    bool restoring_runtime_state;
};

bool ui_page_detail_init(ui_page_detail_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_detail_hooks_t *hooks, void *user_data);
void ui_page_detail_deinit(ui_page_detail_t *page);
lv_obj_t *ui_page_detail_root(ui_page_detail_t *page);
void ui_page_detail_register_group(ui_page_detail_t *page, lv_group_t *group);

#ifdef __cplusplus
}
#endif
