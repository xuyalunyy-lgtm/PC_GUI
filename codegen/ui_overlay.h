#pragma once
/* The same LVGL top-layer objects are used by the device router and WASM host. */
#include "lvgl.h"
#include <stdbool.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#if LVGL_VERSION_MAJOR == 8
#define ui_overlay_delete lv_obj_del
#define ui_overlay_clear lv_obj_clear_flag
#define ui_overlay_front lv_obj_move_foreground
#define ui_overlay_button_create lv_btn_create
#define ui_overlay_alloc lv_mem_alloc
#define ui_overlay_free lv_mem_free
#define ui_overlay_timer_delete lv_timer_del
#define ui_overlay_group_delete lv_group_del
#define ui_overlay_indev_group(i) ((i)->group)
#define ui_overlay_on_display(i, obj) ((i)->driver->disp == lv_obj_get_disp(obj))
#define ui_overlay_layer(obj) (lv_obj_get_disp(obj) == lv_disp_get_default() ? lv_layer_top() : lv_disp_get_layer_top(lv_obj_get_disp(obj)))
#else
#define ui_overlay_delete lv_obj_delete
#define ui_overlay_clear lv_obj_remove_flag
#define ui_overlay_front lv_obj_move_foreground
#define ui_overlay_button_create lv_button_create
#define ui_overlay_alloc lv_malloc
#define ui_overlay_free lv_free
#define ui_overlay_timer_delete lv_timer_delete
#define ui_overlay_group_delete lv_group_delete
#define ui_overlay_indev_group(i) lv_indev_get_group(i)
#define ui_overlay_on_display(i, obj) (lv_indev_get_display(i) == lv_obj_get_display(obj))
#define ui_overlay_layer(obj) (lv_obj_get_display(obj) == lv_display_get_default() ? lv_layer_top() : lv_display_get_layer_top(lv_obj_get_display(obj)))
#endif

typedef struct ui_overlay_focus_t {
    lv_indev_t *device;
    lv_group_t *group;
    lv_obj_t *focused;
    struct ui_overlay_focus_t *next;
} ui_overlay_focus_t;

typedef struct ui_overlay_t {
    lv_obj_t *root, *panel;
    lv_group_t *group;
    lv_timer_t *timer;
    uint32_t timeout;
    struct ui_overlay_t *below, **top;
    ui_overlay_focus_t *saved;
    bool visible;
} ui_overlay_t;

static inline bool ui_overlay_mount(ui_overlay_t *o, ui_overlay_t **top, lv_obj_t *parent,
                                    bool blocking, lv_align_t align, int width, int height,
                                    uint32_t timeout, const char *text, const lv_font_t *font)
{
    o->top = top;
    o->timeout = timeout;
    lv_obj_t *layer = ui_overlay_layer(parent);
    o->root = lv_obj_create(layer);
    if (!o->root) return false;
    lv_obj_remove_style_all(o->root);
    lv_obj_add_flag(o->root, LV_OBJ_FLAG_HIDDEN);
    ui_overlay_clear(o->root, LV_OBJ_FLAG_SCROLLABLE);
    o->panel = o->root;
    if (blocking) {
        lv_obj_set_size(o->root, LV_PCT(100), LV_PCT(100));
        lv_obj_set_style_bg_color(o->root, lv_color_black(), 0);
        lv_obj_set_style_bg_opa(o->root, LV_OPA_50, 0);
        lv_obj_add_flag(o->root, LV_OBJ_FLAG_CLICKABLE);
        o->panel = lv_obj_create(o->root);
        o->group = lv_group_create();
        if (!o->panel || !o->group) return false;
        lv_obj_remove_style_all(o->panel);
    }
    lv_obj_set_size(o->panel, width, height);
    lv_obj_align(o->panel, align, 0, 0);
    ui_overlay_clear(o->panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_opa(o->panel, LV_OPA_COVER, 0);
    if (font) lv_obj_set_style_text_font(o->panel, font, 0);
    if (text && *text) {
        lv_obj_t *label = lv_label_create(o->panel);
        if (!label) return false;
        lv_label_set_text(label, text);
        lv_obj_align(label, LV_ALIGN_TOP_MID, 0, 2);
    }
    return true;
}

static inline bool ui_overlay_button(ui_overlay_t *o, unsigned index, unsigned count,
                                     const char *text, lv_event_cb_t callback, void *context)
{
    lv_obj_t *button = ui_overlay_button_create(o->panel);
    if (!button) return false;
    lv_obj_set_size(button, LV_PCT(100 / (int)count), LV_PCT(55));
    lv_obj_align(button, LV_ALIGN_BOTTOM_LEFT, LV_PCT((int)(100 * index / count)), 0);
    lv_obj_t *label = lv_label_create(button);
    if (!label) return false;
    lv_label_set_text(label, text);
    lv_obj_center(label);
    if (o->group) lv_group_add_obj(o->group, button);
    lv_obj_add_event_cb(button, callback, LV_EVENT_CLICKED, context);
    return true;
}

static inline void ui_overlay_hide(ui_overlay_t *o)
{
    if (!o || !o->visible) return;
    if (o->timer) { ui_overlay_timer_delete(o->timer); o->timer = NULL; }
    lv_obj_add_flag(o->root, LV_OBJ_FLAG_HIDDEN);
    o->visible = false;
    if (!o->group) return;
    /* Splice a timed-out toast out of the middle of a nested modal stack. */
    ui_overlay_t **link = o->top;
    while (*link && *link != o) {
        for (ui_overlay_focus_t *s = (*link)->saved; s; s = s->next) {
            if (s->group != o->group) continue;
            for (ui_overlay_focus_t *p = o->saved; p; p = p->next) {
                if (p->device == s->device) { s->group = p->group; s->focused = p->focused; break; }
            }
        }
        link = &(*link)->below;
    }
    if (*link) *link = o->below;
    while (o->saved) {
        ui_overlay_focus_t *p = o->saved;
        o->saved = p->next;
        for (lv_indev_t *i = lv_indev_get_next(NULL); i; i = lv_indev_get_next(i)) {
            if (i != p->device || ui_overlay_indev_group(i) != o->group) continue;
            lv_indev_set_group(i, p->group);
            if (p->focused && lv_obj_is_valid(p->focused) && lv_obj_get_group(p->focused) == p->group)
                lv_group_focus_obj(p->focused);
            break;
        }
        ui_overlay_free(p);
    }
    o->below = NULL;
}

static inline void ui_overlay_expire(lv_timer_t *timer)
{
#if LVGL_VERSION_MAJOR == 8
    ui_overlay_hide((ui_overlay_t *)timer->user_data);
#else
    ui_overlay_hide((ui_overlay_t *)lv_timer_get_user_data(timer));
#endif
}

static inline bool ui_overlay_show(ui_overlay_t *o)
{
    if (!o || !o->root) return false;
    if (o->visible) { if (o->timer) lv_timer_reset(o->timer); return true; }
    o->visible = true;
    ui_overlay_clear(o->root, LV_OBJ_FLAG_HIDDEN);
    if (o->group) {
        o->below = *o->top;
        *o->top = o;
        ui_overlay_front(o->root);
        for (lv_indev_t *i = lv_indev_get_next(NULL); i; i = lv_indev_get_next(i)) {
            if (!ui_overlay_on_display(i, o->root)) continue;
            if (lv_indev_get_type(i) != LV_INDEV_TYPE_KEYPAD && lv_indev_get_type(i) != LV_INDEV_TYPE_ENCODER) continue;
            ui_overlay_focus_t *p = (ui_overlay_focus_t *)ui_overlay_alloc(sizeof(*p));
            if (!p) { ui_overlay_hide(o); return false; }
            p->device = i;
            p->group = ui_overlay_indev_group(i);
            p->focused = p->group ? lv_group_get_focused(p->group) : NULL;
            p->next = o->saved;
            o->saved = p;
            lv_indev_set_group(i, o->group);
        }
        /* Buttons are registered while their parent is hidden; neither SDK
         * will automatically focus a hidden descendant during registration. */
        if (!lv_group_get_focused(o->group)) lv_group_focus_next(o->group);
    }
    if (o->timeout) {
        o->timer = lv_timer_create(ui_overlay_expire, o->timeout, o);
        if (!o->timer) { ui_overlay_hide(o); return false; }
    }
    return true;
}

static inline void ui_overlay_show_event(lv_event_t *event) { ui_overlay_show((ui_overlay_t *)lv_event_get_user_data(event)); }
static inline void ui_overlay_close_event(lv_event_t *event) { ui_overlay_hide((ui_overlay_t *)lv_event_get_user_data(event)); }

static inline void ui_overlay_dispose(ui_overlay_t *o)
{
    ui_overlay_hide(o);
    if (o->root) ui_overlay_delete(o->root);
    if (o->group) ui_overlay_group_delete(o->group);
    memset(o, 0, sizeof(*o));
}

#ifdef __cplusplus
}
#endif
