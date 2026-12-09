/* Generated page API v2: main */
#pragma once
#include "lvgl.h"
#include "ui_common.h"
#include <stdbool.h>
#include <stdint.h>
typedef struct ui_page_main_t ui_page_main_t;
typedef struct ui_page_main_hooks_t ui_page_main_hooks_t;
#define UI_PAGE_MAIN_IDENTITY 0x79406E0Du

typedef enum {
    UI_PAGE_MAIN_TEXT_NONE = 0,
    UI_PAGE_MAIN_TEXT_TITLE,
} ui_page_main_text_key_t;

typedef enum {
    UI_PAGE_MAIN_VALUE_NONE = 0,
    UI_PAGE_MAIN_VALUE_MOTOR_SPEED,
} ui_page_main_value_key_t;

struct ui_page_main_hooks_t {
    void (*on_lifecycle)(ui_page_main_t *page, ui_page_lifecycle_t phase, void *user_data);
};

struct ui_page_main_t {
    lv_obj_t *root;
    lv_obj_t *card_bg;
    lv_obj_t *parent_box;
    lv_obj_t *title;
    lv_obj_t *power_btn;
    lv_obj_t *power_btn_label;
    lv_obj_t *speed_slider;
    ui_router_t *router;
    const ui_page_main_hooks_t *hooks;
    void *user_data;
    uint32_t identity;
    bool initialized;
    bool restoring_runtime_state;
};

#ifndef UI_PAGE_RUNTIME_TEXT_CAPACITY
#define UI_PAGE_RUNTIME_TEXT_CAPACITY 256
#endif
typedef struct {
    bool captured;
    bool card_bg_visible;
    bool parent_box_visible;
    bool title_visible;
    char title_text[UI_PAGE_RUNTIME_TEXT_CAPACITY];
    bool title_text_truncated;
    bool power_btn_visible;
    char power_btn_text[UI_PAGE_RUNTIME_TEXT_CAPACITY];
    bool power_btn_text_truncated;
    bool speed_slider_visible;
    int32_t speed_slider_value;
} ui_page_main_runtime_state_t;

bool ui_page_main_init(ui_page_main_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_main_hooks_t *hooks, void *user_data);
void ui_page_main_deinit(ui_page_main_t *page);
lv_obj_t *ui_page_main_root(ui_page_main_t *page);
bool ui_page_main_set_text(ui_page_main_t *page, ui_page_main_text_key_t key, const char *value);
bool ui_page_main_set_value(ui_page_main_t *page, ui_page_main_value_key_t key, int32_t value);
void ui_page_main_register_group(ui_page_main_t *page, lv_group_t *group);
void ui_page_main_capture_runtime_state(ui_page_main_t *page, ui_page_main_runtime_state_t *state);
void ui_page_main_restore_runtime_state(ui_page_main_t *page, const ui_page_main_runtime_state_t *state);
