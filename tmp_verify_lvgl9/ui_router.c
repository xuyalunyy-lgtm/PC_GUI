#include "ui_router.h"
#include <string.h>
#include "page_home.h"
#include "page_settings.h"

struct ui_router_t {
    lv_obj_t *parent;
    lv_obj_t *current;
    const char *current_name;
    const char *history[16];
    uint8_t history_count;
};

/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */

static lv_obj_t *ui_router_create_page(ui_router_t *router, const char *page) {
    if (strcmp(page, "home") == 0) return page_home_create(router->parent, router);
    if (strcmp(page, "settings") == 0) return page_settings_create(router->parent, router);
    return NULL;
}

UI_EXPORT ui_router_t *ui_router_create(lv_obj_t *parent) {
    ui_router_t *router = (ui_router_t *)lv_malloc(sizeof(ui_router_t));
    if (!router) return NULL;
    router->parent = parent;
    router->history_count = 0;
    router->current = ui_router_create_page(router, "home");
    router->current_name = "home";
    return router;
}

UI_EXPORT void ui_router_navigate(ui_router_t *router, const char *page) {
    if (!router || !page || router->current == NULL) return;
    lv_obj_t *next = ui_router_create_page(router, page);
    if (!next) return;
    if (router->history_count < 16) router->history[router->history_count++] = router->current_name;
    lv_obj_del(router->current);
    router->current = next;
    router->current_name = page;
}

UI_EXPORT void ui_router_back(ui_router_t *router) {
    if (!router || router->history_count == 0) return;
    const char *page = router->history[--router->history_count];
    lv_obj_t *previous = ui_router_create_page(router, page);
    if (previous) { lv_obj_del(router->current); router->current = previous; router->current_name = page; }
}

UI_EXPORT void ui_router_replace(ui_router_t *router, const char *page) {
    if (!router || !page) return;
    lv_obj_t *next = ui_router_create_page(router, page);
    if (next) { if (router->current) lv_obj_del(router->current); router->current = next; router->current_name = page; }
}

UI_EXPORT lv_obj_t *ui_router_current(ui_router_t *router) {
    return router ? router->current : NULL;
}

UI_EXPORT void ui_router_destroy(ui_router_t *router) {
    if (!router) return;
    if (router->current) lv_obj_del(router->current);
    lv_free(router);
}
/* --- GUI GENERATED CODE END --- */
