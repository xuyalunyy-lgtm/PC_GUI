/* Generated page API v4: detail */
#pragma once
#include "lvgl.h"
#include "ui_common.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct ui_page_detail_t ui_page_detail_t;
typedef struct ui_page_detail_hooks_t ui_page_detail_hooks_t;

typedef enum {
    UI_PAGE_DETAIL_TEXT_NONE = 0,
} ui_page_detail_text_key_t;

typedef enum {
    UI_PAGE_DETAIL_VALUE_NONE = 0,
} ui_page_detail_value_key_t;

typedef enum {
    UI_PAGE_DETAIL_CHECKED_NONE = 0,
} ui_page_detail_checked_key_t;

typedef enum {
    UI_PAGE_DETAIL_VISIBLE_NONE = 0,
} ui_page_detail_visible_key_t;

typedef enum {
    UI_PAGE_DETAIL_ENABLED_NONE = 0,
} ui_page_detail_enabled_key_t;

typedef enum {
    UI_PAGE_DETAIL_ASSET_NONE = 0,
} ui_page_detail_asset_key_t;

typedef enum {
    UI_PAGE_DETAIL_BG_COLOR_NONE = 0,
} ui_page_detail_bg_color_key_t;

typedef enum {
    UI_PAGE_DETAIL_TEXT_COLOR_NONE = 0,
} ui_page_detail_text_color_key_t;

struct ui_page_detail_hooks_t {
    void (*on_lifecycle)(ui_page_detail_t *page, ui_page_lifecycle_t phase, void *user_data);
};

struct ui_page_detail_t {
    lv_obj_t *root;
    struct {
        lv_obj_t *back_btn;
        lv_obj_t *mode_dd;
    } widgets;
    struct {
        lv_obj_t *back_btn_label;
    } internal;
    struct {
        uint8_t _unused;
    } components;
    ui_router_t *router;
    const ui_page_detail_hooks_t *hooks;
    void *user_data;
    bool initialized;
    bool visible;
    bool restoring_runtime_state;
};

#ifndef UI_PAGE_RUNTIME_TEXT_CAPACITY
#define UI_PAGE_RUNTIME_TEXT_CAPACITY 256
#endif
typedef struct {
    bool captured;
    bool back_btn_visible;
    char back_btn_text[UI_PAGE_RUNTIME_TEXT_CAPACITY];
    bool back_btn_text_truncated;
    bool mode_dd_visible;
    int32_t mode_dd_value;
} ui_page_detail_runtime_state_t;

bool ui_page_detail_init(ui_page_detail_t *page, lv_obj_t *parent, ui_router_t *router, const ui_page_detail_hooks_t *hooks, void *user_data);
void ui_page_detail_show(ui_page_detail_t *page);
void ui_page_detail_hide(ui_page_detail_t *page);
void ui_page_detail_deinit(ui_page_detail_t *page);
lv_obj_t *ui_page_detail_root(ui_page_detail_t *page);
bool ui_page_detail_set_text(ui_page_detail_t *page, ui_page_detail_text_key_t key, const char *value);
bool ui_page_detail_set_value(ui_page_detail_t *page, ui_page_detail_value_key_t key, int32_t value);
bool ui_page_detail_set_checked(ui_page_detail_t *page, ui_page_detail_checked_key_t key, bool checked);
bool ui_page_detail_set_visible(ui_page_detail_t *page, ui_page_detail_visible_key_t key, bool visible);
bool ui_page_detail_set_enabled(ui_page_detail_t *page, ui_page_detail_enabled_key_t key, bool enabled);
bool ui_page_detail_set_asset(ui_page_detail_t *page, ui_page_detail_asset_key_t key, const void *asset);
bool ui_page_detail_set_bg_color(ui_page_detail_t *page, ui_page_detail_bg_color_key_t key, uint32_t color);
bool ui_page_detail_set_text_color(ui_page_detail_t *page, ui_page_detail_text_color_key_t key, uint32_t color);
void ui_page_detail_register_group(ui_page_detail_t *page, lv_group_t *group);
void ui_page_detail_capture_runtime_state(ui_page_detail_t *page, ui_page_detail_runtime_state_t *state);
void ui_page_detail_restore_runtime_state(ui_page_detail_t *page, const ui_page_detail_runtime_state_t *state);

#ifdef __cplusplus
}
#endif
