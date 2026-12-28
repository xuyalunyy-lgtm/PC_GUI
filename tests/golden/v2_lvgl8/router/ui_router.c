#include "lv_conf_ui_requirements.h"
#include "ui_router.h"
#include "ui_lvgl8.h"
#include "ui_controls.h"
#include "ui_hooks.h"
#include <stdlib.h>
#include <string.h>
#include "ui_page_main.h"
#include "ui_page_detail.h"

#ifndef UI_PAGE_RUNTIME_TEXT_CAPACITY
#define UI_PAGE_RUNTIME_TEXT_CAPACITY 96
#endif
/* Offsets use the target ABI. Keep size_t on unknown or larger targets. */
#if UINTPTR_MAX == UINT32_MAX || UINTPTR_MAX == UINT64_MAX
typedef uint8_t ui_route_offset_t;
#else
typedef size_t ui_route_offset_t;
#endif
enum {
    UI_ROUTE_DROPDOWN,
    UI_ROUTE_LABEL,
    UI_ROUTE_SLIDER,
};
typedef struct {
    ui_route_offset_t object_offset;
    uint8_t kind;
} ui_route_widget_t;
typedef struct {
    const ui_route_widget_t *widgets;
    size_t count;
    size_t value_count;
    size_t restoring_offset;
} ui_route_layout_t;
typedef struct {
    size_t capacity;
    /* Aligned values, then one byte of visibility/checked flags per widget, then NUL-terminated text. */
    int32_t values[];
} ui_route_snapshot_t;
enum { UI_ROUTE_VISIBLE = 1u, UI_ROUTE_IS_CHECKED = 2u };

typedef char ui_route_offsets_fit_main[(offsetof(ui_page_main_t, router) - 1u <= (ui_route_offset_t)-1) ? 1 : -1];
static const ui_route_widget_t ui_route_widgets_main[] = {
    {offsetof(ui_page_main_t, title), UI_ROUTE_LABEL},
    {offsetof(ui_page_main_t, speed_slider), UI_ROUTE_SLIDER},
};

typedef char ui_route_offsets_fit_detail[(offsetof(ui_page_detail_t, router) - 1u <= (ui_route_offset_t)-1) ? 1 : -1];
static const ui_route_widget_t ui_route_widgets_detail[] = {
    {offsetof(ui_page_detail_t, mode_dd), UI_ROUTE_DROPDOWN},
};

static const ui_route_layout_t ui_route_layouts[2] = {
    [UI_PAGE_ID_MAIN] = {ui_route_widgets_main, 2u, 1u, offsetof(ui_page_main_t, restoring_runtime_state)},
    [UI_PAGE_ID_DETAIL] = {ui_route_widgets_detail, 1u, 1u, offsetof(ui_page_detail_t, restoring_runtime_state)},
};

static lv_obj_t *ui_route_object(const void *page, size_t offset) {
    return *(lv_obj_t *const *)((const unsigned char *)page + offset);
}

static size_t ui_snapshot_text_length(const char *value, size_t capacity) {
    if (!value) return 0u;
    size_t length = 0u;
    while (length < capacity - 1u && value[length] != '\0') length++;
    while (length > 0u && (((unsigned char)value[length] & 0xC0u) == 0x80u)) length--;
    return length;
}

static const char *ui_route_text(lv_obj_t *obj) {
    if (!obj) return NULL;
    return lv_label_get_text(obj);
}

static bool ui_route_capture(const void *page, const ui_route_layout_t *layout, ui_route_snapshot_t **saved) {
    if (!layout->count) return true;
    size_t bytes = sizeof(ui_route_snapshot_t) + layout->value_count * sizeof(int32_t) + layout->count;
    /* Size first so a failed allocation leaves the active page and snapshot untouched. */
    for (size_t i = 0; i < layout->count; ++i) {
        const ui_route_widget_t *widget = &layout->widgets[i];
        if (!(widget->kind == UI_ROUTE_LABEL)) continue;
        const char *value = ui_route_text(ui_route_object(page, widget->object_offset));
        size_t length = ui_snapshot_text_length(value, UI_PAGE_RUNTIME_TEXT_CAPACITY);
        if (length >= SIZE_MAX - bytes) return false;
        bytes += length + 1u;
    }
    ui_route_snapshot_t *state = *saved;
    if (!state || state->capacity < bytes) {
        ui_route_snapshot_t *next = lv_malloc(bytes);
        if (!next) return false;
        lv_free(state);
        *saved = state = next;
        state->capacity = bytes;
    }
    int32_t *value_slot = state->values;
    unsigned char *flags = (unsigned char *)state + offsetof(ui_route_snapshot_t, values) + layout->value_count * sizeof(int32_t);
    char *text = (char *)(flags + layout->count);
    for (size_t i = 0; i < layout->count; ++i) {
        const ui_route_widget_t *widget = &layout->widgets[i];
        lv_obj_t *obj = ui_route_object(page, widget->object_offset);
        unsigned char bits = obj && !lv_obj_has_flag(obj, LV_OBJ_FLAG_HIDDEN) ? UI_ROUTE_VISIBLE : 0u;
        switch (widget->kind) {
            case UI_ROUTE_DROPDOWN:
                *value_slot++ = obj ? (int32_t)lv_dropdown_get_selected(obj) : 0;
                break;
            case UI_ROUTE_SLIDER:
                *value_slot++ = obj ? (int32_t)lv_slider_get_value(obj) : 0;
                break;
            case UI_ROUTE_LABEL: {
                const char *value = ui_route_text(obj);
                size_t length = ui_snapshot_text_length(value, UI_PAGE_RUNTIME_TEXT_CAPACITY);
                if (length) memcpy(text, value, length);
                text[length] = '\0';
                text += length + 1u;
                break;
            }
        }
        flags[i] = bits;
    }
    return true;
}

static void ui_route_restore(void *page, const ui_route_layout_t *layout, const ui_route_snapshot_t *state) {
    if (!state) return;
    bool *restoring = (bool *)((unsigned char *)page + layout->restoring_offset);
    *restoring = true;
    const int32_t *value_slot = state->values;
    const unsigned char *flags = (const unsigned char *)state + offsetof(ui_route_snapshot_t, values) + layout->value_count * sizeof(int32_t);
    const char *text = (const char *)(flags + layout->count);
    for (size_t i = 0; i < layout->count; ++i) {
        const ui_route_widget_t *widget = &layout->widgets[i];
        lv_obj_t *obj = ui_route_object(page, widget->object_offset);
        if (obj) { if (flags[i] & UI_ROUTE_VISIBLE) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN); }
        switch (widget->kind) {
            case UI_ROUTE_DROPDOWN:
                if (obj) lv_dropdown_set_selected(obj, (uint32_t)*value_slot);
                value_slot++;
                break;
            case UI_ROUTE_SLIDER:
                if (obj) lv_slider_set_value(obj, *value_slot, LV_ANIM_OFF);
                value_slot++;
                break;
            case UI_ROUTE_LABEL: {
                if (obj) {
                    #if !LV_USE_TRANSLATION && !LV_USE_ARABIC_PERSIAN_CHARS
                    const char *current = lv_label_get_text(obj);
                    if (!current || strcmp(current, text) != 0 || lv_label_get_long_mode(obj) == LV_LABEL_LONG_DOT)
                    #endif
                        lv_label_set_text(obj, text);
                }
                text += strlen(text) + 1u;
                break;
            }
        }
    }
    *restoring = false;
}

enum { UI_CONTROL_CACHED_BIT = 1u, UI_CONTROL_PENDING_BIT = 2u };
#define UI_ROUTER_HISTORY 16
typedef enum { UI_ROUTE_REPLACE, UI_ROUTE_PUSH, UI_ROUTE_BACK } ui_route_action_t;
struct ui_router_t {
    lv_obj_t *parent;
    const ui_project_hooks_t *hooks;
    void *user_data;
    ui_page_id_t current;
    uint8_t history[UI_ROUTER_HISTORY];
    union {
        ui_page_main_t main;
        ui_page_detail_t detail;
    } active;
    ui_route_snapshot_t *snapshots[2];
    struct {
        uint8_t state_main_title_text;
        char main_title_text[UI_CONTROL_TEXT_CAPACITY];
    } controls;
    uint32_t control_update_depth;
    uint8_t history_len;
    bool control_batch_dirty;
    bool control_batch_deferred;
    bool has_page;
    bool owns_storage;
};

static bool ui_router_apply_controls(ui_router_t *router, ui_page_id_t page, bool pending_only) {
    if (!router || !router->has_page || router->current != page) return false;
    uint8_t mask = pending_only ? UI_CONTROL_PENDING_BIT : UI_CONTROL_CACHED_BIT;
    if (page == UI_PAGE_ID_MAIN) {
        bool ok = true;
        if (router->controls.state_main_title_text & mask) {
            router->controls.state_main_title_text = UI_CONTROL_CACHED_BIT;
            ok = ui_page_main_set_text(&router->active.main, UI_PAGE_MAIN_TEXT_TITLE, router->controls.main_title_text) && ok;
        }
        return ok;
    }
    return true;
}

const char *ui_control_result_name(ui_control_result_t result) {
    switch (result) {
        case UI_CONTROL_OK: return "ok";
        case UI_CONTROL_QUEUED: return "queued";
        case UI_CONTROL_DEFERRED: return "deferred";
        case UI_CONTROL_INVALID_ARGUMENT: return "invalid_argument";
        case UI_CONTROL_APPLY_FAILED: return "apply_failed";
        default: return "unknown";
    }
}

ui_control_result_t ui_controls_begin_update(ui_router_t *router) {
    if (!router || router->control_update_depth == UINT32_MAX) return UI_CONTROL_INVALID_ARGUMENT;
    router->control_update_depth++;
    return UI_CONTROL_QUEUED;
}

ui_control_result_t ui_controls_end_update(ui_router_t *router) {
    if (!router || router->control_update_depth == 0u) return UI_CONTROL_INVALID_ARGUMENT;
    router->control_update_depth--;
    if (router->control_update_depth > 0u) return UI_CONTROL_QUEUED;
    bool dirty = router->control_batch_dirty;
    bool deferred = router->control_batch_deferred;
    router->control_batch_dirty = false;
    router->control_batch_deferred = false;
    if (!dirty) return UI_CONTROL_OK;
    if (!router->has_page) return UI_CONTROL_DEFERRED;
    if (!ui_router_apply_controls(router, router->current, true)) return UI_CONTROL_APPLY_FAILED;
    return deferred ? UI_CONTROL_DEFERRED : UI_CONTROL_OK;
}

static void ui_router_deinit_active(ui_router_t *router) {
    if (!router->has_page) return;
    switch (router->current) {
        case UI_PAGE_ID_MAIN:
            ui_page_main_deinit(&router->active.main);
            break;
        case UI_PAGE_ID_DETAIL:
            ui_page_detail_deinit(&router->active.detail);
            break;
        default: break;
    }
    router->has_page = false;
}

static bool ui_router_init_page(ui_router_t *router, ui_page_id_t page) {
    if (!router) return false;
    switch (page) {
        case UI_PAGE_ID_MAIN:
            return ui_page_main_init(&router->active.main, router->parent, router, router->hooks ? &router->hooks->main : NULL, router->user_data);
        case UI_PAGE_ID_DETAIL:
            return ui_page_detail_init(&router->active.detail, router->parent, router, router->hooks ? &router->hooks->detail : NULL, router->user_data);
        default: return false;
    }
}

static bool ui_router_load(ui_router_t *router, ui_page_id_t page, ui_route_action_t action) {
    if (!router || (unsigned)page >= 2u) return false;
    ui_page_id_t previous = router->current;
    bool had_page = router->has_page;
    if (had_page && !ui_route_capture(&router->active, &ui_route_layouts[previous], &router->snapshots[previous])) return false;
    ui_router_deinit_active(router);
    if (!ui_router_init_page(router, page)) {
        if (had_page && ui_router_init_page(router, previous)) {
            ui_route_restore(&router->active, &ui_route_layouts[previous], router->snapshots[previous]);
            router->current = previous;
            router->has_page = true;
            ui_router_apply_controls(router, previous, false);
        }
        return false;
    }
    ui_route_restore(&router->active, &ui_route_layouts[page], router->snapshots[page]);
    if (action == UI_ROUTE_BACK) router->history_len--;
    else if (action == UI_ROUTE_PUSH && had_page) {
        if (router->history_len == UI_ROUTER_HISTORY) { memmove(router->history, router->history + 1, (UI_ROUTER_HISTORY - 1) * sizeof(router->history[0])); router->history_len--; }
        router->history[router->history_len++] = (uint8_t)previous;
    }
    router->current = page;
    router->has_page = true;
    ui_router_apply_controls(router, page, false);
    return true;
}

size_t ui_router_storage_size(void) {
    return sizeof(ui_router_t);
}

size_t ui_router_storage_alignment(void) {
    return sizeof(void *);
}

ui_router_t *ui_router_init_in_place(void *storage, size_t storage_size, lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data) {
    if (!storage || storage_size < sizeof(ui_router_t) || !parent) return NULL;
    if (((uintptr_t)storage % ui_router_storage_alignment()) != 0u) return NULL;
    ui_router_t *router = (ui_router_t *)storage;
    memset(router, 0, sizeof(*router));
    router->parent = parent;
    router->hooks = hooks;
    router->user_data = user_data;
    if (!ui_router_load(router, UI_PAGE_ID_MAIN, UI_ROUTE_REPLACE)) { return NULL; }
    return router;
}

ui_router_t *ui_router_create(lv_obj_t *parent, const ui_project_hooks_t *hooks, void *user_data) {
    ui_router_t *router = lv_malloc(sizeof(*router));
    if (!router) return NULL;
    if (!ui_router_init_in_place(router, sizeof(*router), parent, hooks, user_data)) { lv_free(router); return NULL; }
    router->owns_storage = true;
    return router;
}

bool ui_router_navigate(ui_router_t *router, ui_page_id_t page) {
    return ui_router_load(router, page, UI_ROUTE_PUSH);
}

bool ui_router_replace(ui_router_t *router, ui_page_id_t page) {
    return ui_router_load(router, page, UI_ROUTE_REPLACE);
}

bool ui_router_back(ui_router_t *router) {
    if (!router || router->history_len <= 0) return false;
    ui_page_id_t page = (ui_page_id_t)router->history[router->history_len - 1];
    return ui_router_load(router, page, UI_ROUTE_BACK);
}

lv_obj_t *ui_router_current_root(ui_router_t *router) {
    if (!router || !router->has_page) return NULL;
    if (router->current == UI_PAGE_ID_MAIN) return ui_page_main_root(&router->active.main);
    if (router->current == UI_PAGE_ID_DETAIL) return ui_page_detail_root(&router->active.detail);
    return NULL;
}

ui_page_id_t ui_router_current_page(const ui_router_t *router) {
    return router ? router->current : UI_PAGE_ID_MAIN;
}

ui_page_main_t *ui_router_page_main(ui_router_t *router) {
    if (!router || !router->has_page || router->current != UI_PAGE_ID_MAIN) return NULL;
    return &router->active.main;
}

ui_page_detail_t *ui_router_page_detail(ui_router_t *router) {
    if (!router || !router->has_page || router->current != UI_PAGE_ID_DETAIL) return NULL;
    return &router->active.detail;
}

/* Publish the cached value immediately only for an active page outside a batch. */
static ui_control_result_t ui_control_record(ui_router_t *router, ui_page_id_t page, uint8_t *state) {
    bool active = router->has_page && router->current == page;
    *state = UI_CONTROL_CACHED_BIT;
    if (!router->control_update_depth) return active ? UI_CONTROL_OK : UI_CONTROL_DEFERRED;
    router->control_batch_dirty = true;
    if (active) *state |= UI_CONTROL_PENDING_BIT;
    else router->control_batch_deferred = true;
    return UI_CONTROL_QUEUED;
}

ui_control_result_t ui_control_main_title_set_text(ui_router_t *router, const char * value) {
    if (!router || !value) return UI_CONTROL_INVALID_ARGUMENT;
    size_t length = strlen(value);
    if (length >= sizeof(router->controls.main_title_text)) return UI_CONTROL_INVALID_ARGUMENT;
    memcpy(router->controls.main_title_text, value, length + 1u);
    ui_control_result_t result = ui_control_record(router, UI_PAGE_ID_MAIN, &router->controls.state_main_title_text);
    if (result != UI_CONTROL_OK) return result;
    return ui_page_main_set_text(&router->active.main, UI_PAGE_MAIN_TEXT_TITLE, router->controls.main_title_text) ? UI_CONTROL_OK : UI_CONTROL_APPLY_FAILED;
}

void ui_router_deinit(ui_router_t *router) {
    if (!router) return;
    ui_router_deinit_active(router);
    for (size_t i = 0; i < 2u; ++i) {
        if (router->snapshots[i]) lv_free(router->snapshots[i]);
        router->snapshots[i] = NULL;
    }
}

void ui_router_destroy(ui_router_t *router) {
    if (!router) return;
    bool owns_storage = router->owns_storage;
    ui_router_deinit(router);
    if (owns_storage) lv_free(router);
}
