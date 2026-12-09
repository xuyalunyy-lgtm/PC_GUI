/* Generated project hooks aggregation (v3) */
#pragma once
#include "ui_page_main.h"
#include "ui_page_detail.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct ui_project_hooks_t {
    ui_page_main_hooks_t main;
    ui_page_detail_hooks_t detail;
} ui_project_hooks_t;

void ui_user_hooks_configure(ui_project_hooks_t *hooks);

#ifdef __cplusplus
}
#endif
