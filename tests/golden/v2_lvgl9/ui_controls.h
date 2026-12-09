/* Generated UI control facade; contains no device or data-point identifiers */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "ui_common.h"

#ifdef __cplusplus
extern "C" {
#endif

#ifndef UI_CONTROL_TEXT_CAPACITY
#define UI_CONTROL_TEXT_CAPACITY 96
#endif

typedef enum {
    UI_CONTROL_OK = 0,
    UI_CONTROL_QUEUED,
    UI_CONTROL_DEFERRED,
    UI_CONTROL_INVALID_ARGUMENT,
    UI_CONTROL_APPLY_FAILED
} ui_control_result_t;
const char *ui_control_result_name(ui_control_result_t result);
ui_control_result_t ui_controls_begin_update(ui_router_t *router);
ui_control_result_t ui_controls_end_update(ui_router_t *router);
ui_control_result_t ui_control_main_title_set_text(ui_router_t *router, const char * value);

#ifdef __cplusplus
}
#endif
