/* Shared generated UI types (Generator API v3) */
#pragma once
typedef struct ui_router_t ui_router_t;
#include <stdint.h>
#include <stdbool.h>

#ifndef UI_API
#if defined(_WIN32)
#define UI_API __declspec(dllexport)
#else
#define UI_API
#endif
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    UI_PAGE_LIFECYCLE_CREATE = 0,
    UI_PAGE_LIFECYCLE_SHOW,
    UI_PAGE_LIFECYCLE_HIDE,
    UI_PAGE_LIFECYCLE_DESTROY
} ui_page_lifecycle_t;

#ifdef __cplusplus
}
#endif
