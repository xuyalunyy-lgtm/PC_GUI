/* Generated page API v4: main */
#pragma once
#include "lvgl.h"
#include "ui_common.h"
#include <stdbool.h>
#include <stdint.h>
#include "ui_component_metric_badge.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct ui_page_main_t ui_page_main_t;
typedef struct ui_page_main_hooks_t ui_page_main_hooks_t;

typedef enum {
    UI_PAGE_MAIN_TEXT_NONE = 0,
    UI_PAGE_MAIN_TEXT_TITLE,
} ui_page_main_text_key_t;

typedef enum {
    UI_PAGE_MAIN_VALUE_NONE = 0,
    UI_PAGE_MAIN_VALUE_SPEED_SLIDER_VALUE,
} ui_page_main_value_key_t;

typedef enum {
    UI_PAGE_MAIN_CHECKED_NONE = 0,
} ui_page_main_checked_key_t;

typedef enum {
    UI_PAGE_MAIN_VISIBLE_NONE = 0,
} ui_page_main_visible_key_t;

typedef enum {
    UI_PAGE_MAIN_ENABLED_NONE = 0,
} ui_page_main_enabled_key_t;

typedef enum {
    UI_PAGE_MAIN_ASSET_NONE = 0,
} ui_page_main_asset_key_t;

typedef enum {
    UI_PAGE_MAIN_BG_COLOR_NONE = 0,
} ui_page_main_bg_color_key_t;

typedef enum {
    UI_PAGE_MAIN_TEXT_COLOR_NONE = 0,
} ui_page_main_text_color_key_t;

struct ui_page_main_hooks_t {
    void (*on_lifecycle)(ui_page_main_t *page, ui_page_lifecycle_t phase, void *user_data);
};

struct ui_page_main_t {
    lv_obj_t *root;
    struct {
        lv_obj_t *card_bg;
        lv_obj_t *parent_box;
        lv_obj_t *title;
        lv_obj_t *power_btn;
        lv_obj_t *speed_slider;
        lv_obj_t *temp_badge;
    } widgets;
    struct {
        lv_obj_t *power_btn_label;
    } internal;
    struct {
        ui_component_metric_badge_t temp_badge;
    } components;
    ui_router_t *router;
    const ui_page_main_hooks_t *hooks;
    void *user_data;
    bool initialized;
    bool visible;
    bool restoring_runtime_state;
};

#ifndef UI_PAGE_RUNTIME_TEXT_CAPACITY
#define UI_PAGE_RUNTIME_TEXT_CAPACITY 96
#endif
typedef struct {
    #if UI_PAGE_RUNTIME_TEXT_CAPACITY < 1
    #error "UI_PAGE_RUNTIME_TEXT_CAPACITY must include space for NUL"
    #endif
    /* Only owned capture uses overflow storage. Never shallow-copy an owning snapshot. */
    char *text_overflow;
    bool captured;
    bool card_bg_visible;
    bool parent_box_visible;
    bool title_visible;
    char title_text[UI_PAGE_RUNTIME_TEXT_CAPACITY];
    bool title_text_truncated;
    bool power_btn_visible;
    bool speed_slider_visible;
    bool temp_badge_visible;
    int32_t speed_slider_value;
} ui_page_main_runtime_state_t;

bool ui_page_main_init(ui_page_main_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_main_hooks_t *hooks, void *user_data);
void ui_page_main_show(ui_page_main_t *page);
void ui_page_main_hide(ui_page_main_t *page);
void ui_page_main_deinit(ui_page_main_t *page);
lv_obj_t *ui_page_main_root(ui_page_main_t *page);
bool ui_page_main_set_text(ui_page_main_t *page, ui_page_main_text_key_t key, const char *value);
bool ui_page_main_set_value(ui_page_main_t *page, ui_page_main_value_key_t key, int32_t value);
bool ui_page_main_set_checked(ui_page_main_t *page, ui_page_main_checked_key_t key, bool checked);
bool ui_page_main_set_visible(ui_page_main_t *page, ui_page_main_visible_key_t key, bool visible);
bool ui_page_main_set_enabled(ui_page_main_t *page, ui_page_main_enabled_key_t key, bool enabled);
bool ui_page_main_set_asset(ui_page_main_t *page, ui_page_main_asset_key_t key, const void *asset);
bool ui_page_main_set_bg_color(ui_page_main_t *page, ui_page_main_bg_color_key_t key, uint32_t color);
bool ui_page_main_set_text_color(ui_page_main_t *page, ui_page_main_text_color_key_t key, uint32_t color);
bool ui_page_main_title_set_text(ui_page_main_t *page, const char * value);
void ui_page_main_register_group(ui_page_main_t *page, lv_group_t *group);
/* Inline capture is write-only. On overflow it returns false and clears captured. */
bool ui_page_main_capture_runtime_state(ui_page_main_t *page, ui_page_main_runtime_state_t *state);
/* Owned capture: zero-initialize once, reuse on this path only, then release. */
bool ui_page_main_capture_owned_runtime_state(ui_page_main_t *page, ui_page_main_runtime_state_t *state);
void ui_page_main_release_runtime_state(ui_page_main_runtime_state_t *state);
void ui_page_main_restore_runtime_state(ui_page_main_t *page, const ui_page_main_runtime_state_t *state);

#ifdef __cplusplus
}
#endif
