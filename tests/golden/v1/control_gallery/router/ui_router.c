#include "ui_router.h"
#include <string.h>
#include "page_basic.h"
#include "page_input.h"
#include "page_data.h"
#include "page_extra.h"

struct ui_router_t {
    lv_obj_t *parent;
    lv_obj_t *current;
    const char *current_name;
    const char *history[16];
    uint8_t history_count;
};

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */

static void ui_router_notify_page(ui_router_t *router, lv_obj_t *page, const char *name, uint8_t phase) {
    if (!router || !page || !name) return;
    if (strcmp(name, "basic") == 0) { page_basic_lifecycle(page, router, phase); return; }
    if (strcmp(name, "input") == 0) { page_input_lifecycle(page, router, phase); return; }
    if (strcmp(name, "data") == 0) { page_data_lifecycle(page, router, phase); return; }
    if (strcmp(name, "extra") == 0) { page_extra_lifecycle(page, router, phase); return; }
}

static lv_obj_t *ui_router_create_page(ui_router_t *router, const char *page) {
    lv_obj_t *created = NULL;
    if (strcmp(page, "basic") == 0) created = page_basic_create(router->parent, router);
    if (strcmp(page, "input") == 0) created = page_input_create(router->parent, router);
    if (strcmp(page, "data") == 0) created = page_data_create(router->parent, router);
    if (strcmp(page, "extra") == 0) created = page_extra_create(router->parent, router);
    if (created) ui_router_notify_page(router, created, page, UI_PAGE_LIFECYCLE_CREATE);
    return created;
}

UI_EXPORT ui_router_t *ui_router_create(lv_obj_t *parent) {
    ui_router_t *router = (ui_router_t *)lv_malloc(sizeof(ui_router_t));
    if (!router) return NULL;
    router->parent = parent;
    router->history_count = 0;
    router->current = ui_router_create_page(router, "basic");
    if (!router->current) {
        lv_free(router);
        return NULL;
    }
    router->current_name = "basic";
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
    return router;
}

UI_EXPORT void ui_router_navigate(ui_router_t *router, const char *page) {
    if (!router || !page || router->current == NULL) return;
    if (router->current_name && strcmp(router->current_name, page) == 0) return;
    lv_obj_t *next = ui_router_create_page(router, page);
    if (!next) return;
    if (router->history_count == 16) {
        memmove(router->history, router->history + 1, sizeof(router->history[0]) * 15);
        router->history_count--;
    }
    router->history[router->history_count++] = router->current_name;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
    lv_obj_delete(router->current);
    router->current = next;
    router->current_name = page;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
}

UI_EXPORT void ui_router_back(ui_router_t *router) {
    if (!router || router->history_count == 0) return;
    const char *page = router->history[router->history_count - 1];
    lv_obj_t *previous = ui_router_create_page(router, page);
    if (!previous) return;
    router->history_count--;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
    lv_obj_delete(router->current);
    router->current = previous;
    router->current_name = page;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
}

UI_EXPORT void ui_router_replace(ui_router_t *router, const char *page) {
    if (!router || !page) return;
    if (router->current_name && strcmp(router->current_name, page) == 0) return;
    lv_obj_t *next = ui_router_create_page(router, page);
    if (!next) return;
    if (router->current) {
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
        lv_obj_delete(router->current);
    }
    router->current = next;
    router->current_name = page;
    ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_SHOW);
}

UI_EXPORT lv_obj_t *ui_router_current(ui_router_t *router) {
    return router ? router->current : NULL;
}

UI_EXPORT void ui_router_destroy(ui_router_t *router) {
    if (!router) return;
    if (router->current) {
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_HIDE);
        ui_router_notify_page(router, router->current, router->current_name, UI_PAGE_LIFECYCLE_DESTROY);
        lv_obj_delete(router->current);
    }
    lv_free(router);
}
/* --- GUI GENERATED CODE END --- */
