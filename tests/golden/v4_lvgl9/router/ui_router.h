/* Generated project/router API v4 */
#pragma once
#include "lvgl.h"
#include "ui_common.h"
#include "ui_hooks.h"
#include "data/ui_data_bindings.h"
#include <stdbool.h>
#include <stddef.h>
#include "ui_page_main.h"
#include "ui_page_detail.h"

#ifdef __cplusplus
extern "C" {
#endif

#ifndef UI_ROUTER_HISTORY_CAPACITY
#define UI_ROUTER_HISTORY_CAPACITY 16
#endif
/* 0: a page change deletes the current page, then builds the next one, so only one page is in */
/*    memory; if the next page cannot be built, the previous one is rebuilt with its state. */
/* 1: the next page is built first and the current one stays intact if that fails, at the */
/*    cost of both pages in memory during the change (the order of generator API 3 and 4 before). */
#ifndef UI_ROUTER_KEEP_PAGE_DURING_SWITCH
#define UI_ROUTER_KEEP_PAGE_DURING_SWITCH 0
#endif
#if UI_ROUTER_KEEP_PAGE_DURING_SWITCH
#define UI_ROUTER_PAGE_SLOTS 2
#else
#define UI_ROUTER_PAGE_SLOTS 1
#endif

typedef struct ui_project_t ui_project_t;

typedef enum {
    UI_PAGE_ID_MAIN,
    UI_PAGE_ID_DETAIL,
} ui_page_id_t;

struct ui_router_t {
    lv_obj_t *parent;
    const ui_project_hooks_t *hooks;
    void *user_data;
    ui_data_bindings_t *data_bindings;
    ui_page_id_t current;
    ui_page_id_t history[UI_ROUTER_HISTORY_CAPACITY];
    int history_len;
    union {
        ui_page_main_t main;
        ui_page_detail_t detail;
    } slots[UI_ROUTER_PAGE_SLOTS];
    struct {
        ui_page_main_runtime_state_t main;
        ui_page_detail_runtime_state_t detail;
    } runtime;
    uint8_t active_slot;
    bool has_page;
};

struct ui_project_t {
    ui_router_t router;
    ui_project_hooks_t hooks_storage;
    const ui_project_hooks_t *hooks;
    ui_data_bindings_t data_bindings;
    lv_timer_t *data_timer;
    bool initialized;
};

UI_API void ui_project_hooks_init(ui_project_hooks_t *hooks);
UI_API bool ui_project_init(ui_project_t *project, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data);
UI_API bool ui_project_init_with_data(ui_project_t *project, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data, const ui_data_port_t *data_port);
UI_API void ui_project_deinit(ui_project_t *project);
UI_API void ui_project_set_data_port(ui_project_t *project, const ui_data_port_t *data_port);
UI_API void ui_project_process_data(ui_project_t *project, uint32_t now_ms);
UI_API bool ui_project_navigate(ui_project_t *project, ui_page_id_t page);
UI_API bool ui_project_back(ui_project_t *project);
UI_API bool ui_project_replace(ui_project_t *project, ui_page_id_t page);
UI_API lv_obj_t *ui_project_current_root(ui_project_t *project);
UI_API ui_page_id_t ui_project_current_page(const ui_project_t *project);

UI_API bool ui_router_navigate(ui_router_t *router, ui_page_id_t page);
UI_API bool ui_router_back(ui_router_t *router);
UI_API bool ui_router_replace(ui_router_t *router, ui_page_id_t page);
UI_API lv_obj_t *ui_router_current_root(ui_router_t *router);
UI_API ui_page_id_t ui_router_current_page(const ui_router_t *router);
UI_API bool ui_router_has_page(const ui_router_t *router);
UI_API ui_data_bindings_t *ui_router_data_bindings(ui_router_t *router);
UI_API ui_page_main_t *ui_router_page_main(ui_router_t *router);
UI_API ui_page_detail_t *ui_router_page_detail(ui_router_t *router);

#ifdef __cplusplus
}
#endif
