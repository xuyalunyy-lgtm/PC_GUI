#pragma once
// Target LVGL version: 9
#ifndef UI_EXPORT
#if defined(_WIN32)
#define UI_EXPORT __declspec(dllexport)
#else
#define UI_EXPORT
#endif
#endif
#include "lvgl.h"

typedef struct ui_router_t ui_router_t;
typedef enum {
    UI_PAGE_LIFECYCLE_CREATE = 0,
    UI_PAGE_LIFECYCLE_SHOW,
    UI_PAGE_LIFECYCLE_HIDE,
    UI_PAGE_LIFECYCLE_DESTROY,
} ui_page_lifecycle_t;
UI_EXPORT ui_router_t *ui_router_create(lv_obj_t *parent);
UI_EXPORT void ui_router_navigate(ui_router_t *router, const char *page);
UI_EXPORT void ui_router_back(ui_router_t *router);
UI_EXPORT void ui_router_replace(ui_router_t *router, const char *page);
UI_EXPORT lv_obj_t *ui_router_current(ui_router_t *router);
UI_EXPORT void ui_router_destroy(ui_router_t *router);
