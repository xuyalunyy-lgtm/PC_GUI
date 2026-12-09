/* Generated component API v4: metric_badge */
#pragma once
#include "lvgl.h"
#include "ui_common.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const char *caption;
} ui_component_metric_badge_props_t;

typedef struct ui_component_metric_badge_t {
    lv_obj_t *root;
    ui_router_t *router;
    struct {
        lv_obj_t *lbl;
    } widgets;
    struct {
        uint8_t _unused;
    } internal;
    bool initialized;
} ui_component_metric_badge_t;

UI_API bool ui_component_metric_badge_init(ui_component_metric_badge_t *comp, ui_router_t *router, lv_obj_t *parent, int w, int h, const ui_component_metric_badge_props_t *props);
UI_API void ui_component_metric_badge_deinit(ui_component_metric_badge_t *comp);
UI_API bool ui_component_metric_badge_apply_props(ui_component_metric_badge_t *comp, const ui_component_metric_badge_props_t *props);
UI_API lv_obj_t *ui_component_metric_badge_root(const ui_component_metric_badge_t *comp);

/* Public component data ports; device point wiring lives in the Binding Runtime. */
typedef enum {
    UI_COMPONENT_METRIC_BADGE_PORT_NONE = 0,
} ui_component_metric_badge_port_key_t;
#define UI_COMPONENT_METRIC_BADGE_PORT_COUNT 0u

typedef enum {
    UI_COMPONENT_METRIC_BADGE_TEXT_NONE = 0,
} ui_component_metric_badge_text_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_VALUE_NONE = 0,
} ui_component_metric_badge_value_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_CHECKED_NONE = 0,
} ui_component_metric_badge_checked_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_VISIBLE_NONE = 0,
} ui_component_metric_badge_visible_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_ENABLED_NONE = 0,
} ui_component_metric_badge_enabled_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_ASSET_NONE = 0,
} ui_component_metric_badge_asset_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_BG_COLOR_NONE = 0,
} ui_component_metric_badge_bg_color_key_t;

typedef enum {
    UI_COMPONENT_METRIC_BADGE_TEXT_COLOR_NONE = 0,
} ui_component_metric_badge_text_color_key_t;

bool ui_component_metric_badge_set_text(ui_component_metric_badge_t *comp, ui_component_metric_badge_text_key_t key, const char *value);
bool ui_component_metric_badge_set_value(ui_component_metric_badge_t *comp, ui_component_metric_badge_value_key_t key, int32_t value);
bool ui_component_metric_badge_set_checked(ui_component_metric_badge_t *comp, ui_component_metric_badge_checked_key_t key, bool checked);
bool ui_component_metric_badge_set_visible(ui_component_metric_badge_t *comp, ui_component_metric_badge_visible_key_t key, bool visible);
bool ui_component_metric_badge_set_enabled(ui_component_metric_badge_t *comp, ui_component_metric_badge_enabled_key_t key, bool enabled);
bool ui_component_metric_badge_set_asset(ui_component_metric_badge_t *comp, ui_component_metric_badge_asset_key_t key, const void *asset);
bool ui_component_metric_badge_set_bg_color(ui_component_metric_badge_t *comp, ui_component_metric_badge_bg_color_key_t key, uint32_t color);
bool ui_component_metric_badge_set_text_color(ui_component_metric_badge_t *comp, ui_component_metric_badge_text_color_key_t key, uint32_t color);

#ifdef __cplusplus
}
#endif
