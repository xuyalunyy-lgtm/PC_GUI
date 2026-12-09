/* Generated router API v2 */
#pragma once
#include "lvgl.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "ui_hooks.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    UI_PAGE_ID_MAIN,
    UI_PAGE_ID_DETAIL,
} ui_page_id_t;

ui_router_t *ui_router_create(lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data);
size_t ui_router_storage_size(void);
size_t ui_router_storage_alignment(void);
ui_router_t *ui_router_init_in_place(void *storage, size_t storage_size, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data);
void ui_router_deinit(ui_router_t *router);
bool ui_router_navigate(ui_router_t *router, ui_page_id_t page);
bool ui_router_back(ui_router_t *router);
bool ui_router_replace(ui_router_t *router, ui_page_id_t page);
lv_obj_t *ui_router_current_root(ui_router_t *router);
ui_page_id_t ui_router_current_page(const ui_router_t *router);
ui_page_main_t *ui_router_page_main(ui_router_t *router);
ui_page_detail_t *ui_router_page_detail(ui_router_t *router);
void ui_router_destroy(ui_router_t *router);

#ifdef __cplusplus
}
#endif
