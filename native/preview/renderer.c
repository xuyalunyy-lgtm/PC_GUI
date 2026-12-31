#include "renderer.h"

#include <stdlib.h>
#include <string.h>
#include "../firmware/hosts/list_scroll.h"
#define STUDIO_USE_ALL 1
#include "../firmware/shared/widget_factory.h"
#include "../firmware/shared/widget_image.h"
#include "../firmware/shared/widget_state.h"
#include "../firmware/shared/widget_rows.h"
#include "../firmware/hosts/sample_rows.h"

static bool preview_row(void *context, uint32_t row, char *text, uint16_t capacity) {
    return studio_sample_row(context, row, text, capacity);
}

int preview_kind(const char *name) {
    static const struct {
        const char *name;
        int kind;
    } table[] = {{"button", STUDIO_WIDGET_BASIC},      {"label", STUDIO_WIDGET_BASIC},
                 {"box", STUDIO_WIDGET_BASIC},         {"bar", STUDIO_WIDGET_BAR},
                 {"slider", STUDIO_WIDGET_SLIDER},     {"switch", STUDIO_WIDGET_SWITCH},
                 {"checkbox", STUDIO_WIDGET_CHECKBOX}, {"arc", STUDIO_WIDGET_ARC},
                 {"led", STUDIO_WIDGET_LED},           {"spinbox", STUDIO_WIDGET_SPINBOX},
                 {"textarea", STUDIO_WIDGET_TEXTAREA}, {"dropdown", STUDIO_WIDGET_DROPDOWN},
                 {"roller", STUDIO_WIDGET_ROLLER},     {"spinner", STUDIO_WIDGET_SPINNER},
                 {"line", STUDIO_WIDGET_LINE},         {"list", STUDIO_WIDGET_LIST},
                 {"table", STUDIO_WIDGET_TABLE},       {"chart", STUDIO_WIDGET_CHART},
                 {"keyboard", STUDIO_WIDGET_KEYBOARD}, {"tabview", STUDIO_WIDGET_TABVIEW},
                 {"tileview", STUDIO_WIDGET_TILEVIEW}, {"spangroup", STUDIO_WIDGET_SPANGROUP},
                 {"scale", STUDIO_WIDGET_SCALE},       {"meter", STUDIO_WIDGET_METER},
                 {"image", STUDIO_WIDGET_IMAGE}};
    for (size_t i = 0; i < sizeof(table) / sizeof(table[0]); ++i)
        if (!strcmp(name, table[i].name))
            return table[i].kind;
    return -1;
}

bool preview_can_set_value(int kind) {
    switch (kind) {
    case STUDIO_WIDGET_BAR:
    case STUDIO_WIDGET_SLIDER:
    case STUDIO_WIDGET_ARC:
    case STUDIO_WIDGET_LED:
    case STUDIO_WIDGET_SWITCH:
    case STUDIO_WIDGET_CHECKBOX:
    case STUDIO_WIDGET_SPINBOX:
    case STUDIO_WIDGET_DROPDOWN:
    case STUDIO_WIDGET_ROLLER:
    case STUDIO_WIDGET_METER:
    case STUDIO_WIDGET_SCALE:
        return true;
    default:
        return false;
    }
}

#if LV_COLOR_DEPTH != 16 || LVGL_VERSION_PATCH != 0
#error Unexpected LVGL color depth or patch version
#endif
#ifdef PREVIEW_LVGL8
#if LVGL_VERSION_MAJOR != 8 || LVGL_VERSION_MINOR != 4
#error PREVIEW_RELEASE requires LVGL 8.4.0
#endif
typedef lv_disp_t display_t;
typedef lv_indev_drv_t pointer_t;
#define lv_obj_remove_flag lv_obj_clear_flag
#define lv_button_create lv_btn_create
#define lv_display_enable_invalidation lv_disp_enable_invalidation
#define LV_LABEL_LONG_MODE_CLIP LV_LABEL_LONG_CLIP
#define PREVIEW_FONT (&lv_font_simsun_16_cjk)
#else
#if LVGL_VERSION_MAJOR != 9 || LVGL_VERSION_MINOR != 5
#error PREVIEW_RELEASE requires LVGL 9.5.0
#endif
typedef lv_display_t display_t;
typedef lv_indev_t pointer_t;
#define PREVIEW_FONT (&lv_font_source_han_sans_sc_16_cjk)
#endif

struct preview_display {
    display_t *display;
    lv_obj_t *screen;
    lv_indev_t *pointer;
    lv_obj_t *held;
    /* One pointer. Keep only the latest sample while the user drags it. */
    int pending_kind, pending_value, pending_minimum, pending_maximum;
    int width, height, stride;
    uint8_t *pixels;
    int x, y;
    bool down;
    int clicked;
#ifdef PREVIEW_LVGL8
    lv_disp_drv_t driver;
    lv_disp_draw_buf_t buffer;
    lv_indev_drv_t input_driver;
#endif
};

static void read_pointer(pointer_t *device, lv_indev_data_t *data) {
#ifdef PREVIEW_LVGL8
    preview_display *view = device->user_data;
#else
    preview_display *view = lv_indev_get_user_data(device);
#endif
    data->point.x = view->x;
    data->point.y = view->y;
    data->state = view->down ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
}

/* With a full-frame draw buffer, LVGL writes the final pixels in place. */
#ifdef PREVIEW_LVGL8
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels) {
    (void)area;
    (void)pixels;
    lv_disp_flush_ready(drv);
}
#else
static void flush(display_t *display, const lv_area_t *area, uint8_t *pixels) {
    (void)area;
    (void)pixels;
    lv_display_flush_ready(display);
}
#endif

preview_display *preview_create(int width, int height) {
    static bool initialized;
    if (width < 1 || width > 4096 || height < 1 || height > 4096)
        return NULL;
    if (!initialized) {
        lv_init();
        initialized = true;
    }
    preview_display *view = calloc(1, sizeof(*view));
    if (!view)
        return NULL;
    view->width = width;
    view->height = height;
#ifdef PREVIEW_LVGL8
    view->stride = width * 2;
#else
    view->stride = lv_draw_buf_width_to_stride(width, LV_COLOR_FORMAT_RGB565);
#endif
    view->pixels = calloc(height, view->stride);
    if (!view->pixels)
        goto fail;
#ifdef PREVIEW_LVGL8
    lv_disp_draw_buf_init(&view->buffer, view->pixels, NULL, width * height);
    lv_disp_drv_init(&view->driver);
    view->driver.hor_res = width;
    view->driver.ver_res = height;
    view->driver.full_refresh = true;
    view->driver.draw_buf = &view->buffer;
    view->driver.flush_cb = flush;
    view->display = lv_disp_drv_register(&view->driver);
    if (!view->display)
        goto fail;
    view->screen = lv_disp_get_scr_act(view->display);
    lv_indev_drv_init(&view->input_driver);
    view->input_driver.type = LV_INDEV_TYPE_POINTER;
    view->input_driver.disp = view->display;
    view->input_driver.read_cb = read_pointer;
    view->input_driver.user_data = view;
    view->pointer = lv_indev_drv_register(&view->input_driver);
    if (!view->pointer)
        goto fail;
#else
    view->display = lv_display_create(width, height);
    if (!view->display)
        goto fail;
    lv_display_set_color_format(view->display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(view->display, view->pixels, NULL, view->stride * height,
                           LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(view->display, flush);
    view->screen = lv_display_get_screen_active(view->display);
    view->pointer = lv_indev_create();
    if (!view->pointer)
        goto fail;
    lv_indev_set_type(view->pointer, LV_INDEV_TYPE_POINTER);
    lv_indev_set_display(view->pointer, view->display);
    lv_indev_set_read_cb(view->pointer, read_pointer);
    lv_indev_set_user_data(view->pointer, view);
#endif
    /* A dropdown creates its popup on the real screen. Keep it outside the
       indexed page so its creation and removal cannot shift widget IDs. */
    lv_obj_remove_flag(view->screen, LV_OBJ_FLAG_SCROLLABLE);
    view->screen = lv_obj_create(view->screen);
    lv_obj_remove_style_all(view->screen);
    lv_obj_set_size(view->screen, width, height);
    lv_obj_remove_flag(view->screen, LV_OBJ_FLAG_SCROLLABLE);
    /* A fixed canvas never needs a scrollbar. Its layout would otherwise
       rescan every sibling whenever any child changes position. */
    lv_obj_set_scrollbar_mode(view->screen, LV_SCROLLBAR_MODE_OFF);
    lv_obj_set_style_bg_opa(view->screen, LV_OPA_COVER, 0);
    return view;
fail:
    preview_destroy(view);
    return NULL;
}

void preview_destroy(preview_display *view) {
    if (!view)
        return;
    if (view->pointer)
        lv_indev_delete(view->pointer);
#ifdef PREVIEW_LVGL8
    if (view->display)
        lv_disp_remove(view->display);
    /* 8.4's lv_disp_remove doesn't free this driver-owned allocation. */
    if (view->driver.draw_ctx)
        lv_mem_free(view->driver.draw_ctx);
#else
    if (view->display)
        lv_display_delete(view->display);
#endif
    free(view->pixels);
    free(view);
}

static void button_event(lv_event_t *event) {
    preview_display *view = lv_event_get_user_data(event);
    if (lv_event_get_code(event) == LV_EVENT_PRESSED) {
        view->held = lv_event_get_current_target(event);
    } else if (lv_event_get_code(event) == LV_EVENT_CLICKED) {
        /* Exactly one top-level object per item, including hidden ones. */
        view->clicked = lv_obj_get_index(lv_event_get_target(event));
    }
}

static void set_text(lv_obj_t *obj, const preview_widget *item) {
    lv_obj_t *text = lv_obj_get_child(obj, 0);
    if (!text) {
        text = lv_label_create(obj);
        lv_obj_remove_style_all(text);
        lv_obj_remove_flag(text, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_width(text, item->width);
        lv_label_set_long_mode(text, LV_LABEL_LONG_MODE_CLIP);
        lv_obj_set_style_text_align(text, LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_style_text_color(text, lv_color_hex(item->foreground), 0);
        lv_obj_set_style_text_font(text, item->font ? item->font : PREVIEW_FONT, 0);
        lv_obj_center(text);
    }
    lv_label_set_text(text, item->text);
}

static bool add_widget(preview_display *view, const preview_widget *item) {
    if (item->kind != STUDIO_WIDGET_BASIC) {
        lv_obj_t *control;
        if (item->kind == STUDIO_WIDGET_IMAGE) {
#ifdef PREVIEW_LVGL8
            const studio_pixels_t format = STUDIO_PIXELS_RGB565A8;
#else
            const studio_pixels_t format = item->alpha565 ? STUDIO_PIXELS_RGB565A8 : STUDIO_PIXELS_ARGB8888;
#endif
            control = item->frame_count > 1
                          ? studio_create_sequence(view->screen, item->x, item->y, item->width, item->height,
                                                   item->opacity, item->pixels, item->frame_count,
                                                   item->frame_ms, format)
                          : studio_create_image(view->screen, item->x, item->y, item->width, item->height,
                                                item->opacity, item->pixels, format);
        } else if (item->virtual_rows) {
            control = studio_rows_create(view->screen, item->x, item->y, item->width, item->height,
                                         item->background, item->foreground, item->radius, item->opacity,
                                         item->font ? item->font : PREVIEW_FONT, item->row_bytes, preview_row, NULL,
                                         (uint32_t)item->row_count, item->value);
        } else {
            control = studio_create_control(view->screen, item->kind, item->x, item->y, item->width,
                                            item->height, item->background, item->foreground, item->radius,
                                            item->opacity, item->font ? item->font : PREVIEW_FONT, item->text,
                                            item->value, item->minimum, item->maximum);
        }
        if (!control)
            return false;
        if (item->content_sample)
            studio_advanced_content(control, item->kind, item->content_sample, item->width, item->foreground);
        if (!item->visible)
            lv_obj_add_flag(control, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_event_cb(control, button_event, LV_EVENT_PRESSED, view);
        return true;
    }
    lv_obj_t *obj = item->button ? lv_button_create(view->screen) : lv_obj_create(view->screen);
    lv_obj_remove_style_all(obj);
    lv_obj_remove_flag(obj, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_size(obj, item->width, item->height);
    lv_obj_set_pos(obj, item->x, item->y);
    lv_obj_set_style_bg_color(obj, lv_color_hex(item->background), 0);
    lv_obj_set_style_bg_opa(obj, item->opacity, 0);
    lv_obj_set_style_radius(obj, item->radius, 0);
    if (!item->visible)
        lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
    if (item->button) {
        unsigned rgb = item->background;
        lv_color_t pressed =
            lv_color_make((rgb >> 16) * 3 / 4, ((rgb >> 8) & 255) * 3 / 4, (rgb & 255) * 3 / 4);
        lv_obj_set_style_bg_color(obj, pressed, LV_STATE_PRESSED);
        lv_obj_add_event_cb(obj, button_event, LV_EVENT_PRESSED, view);
        lv_obj_add_event_cb(obj, button_event, LV_EVENT_CLICKED, view);
    } else {
        lv_obj_remove_flag(obj, LV_OBJ_FLAG_CLICKABLE);
    }
    if (item->text && item->text[0])
        set_text(obj, item);
    return true;
}

bool preview_render(preview_display *view, unsigned background, const preview_widget *items, int count) {
    /* A scene replacement must never turn a held press into a click on a new object. */
    lv_indev_reset(view->pointer, NULL);
    view->down = false;
    view->held = NULL;
    view->pending_kind = 0;
    lv_display_enable_invalidation(view->display, false);
    lv_obj_clean(view->screen);
    lv_obj_set_style_bg_color(view->screen, lv_color_hex(background), 0);
    for (int i = 0; i < count; ++i) {
        if (!add_widget(view, &items[i])) {
            lv_display_enable_invalidation(view->display, true);
            return false;
        }
#ifndef PREVIEW_LVGL8
        /* 9.5 queues a display event listener per changed label until layout.
           Drain in small batches during construction to bound listener scans.
           Invalidation remains off, so no intermediate frame is presented. */
        if ((i + 1) % 64 == 0)
            lv_obj_update_layout(view->screen);
#endif
    }
    /* Resolve references only after all siblings exist. The target may follow
       its keyboard in layer order, and dropdown popups are outside this root. */
    for (int i = 0; i < count; ++i) {
        lv_obj_t *obj = lv_obj_get_child(view->screen, i);
        if (items[i].disabled) studio_set_enabled(obj, false);
        if (items[i].kind == STUDIO_WIDGET_IMAGE && items[i].frame_count > 1 && !items[i].frame_ms)
            studio_select_frame(obj, items[i].frame_index);
        int target = items[i].input_index;
        if (items[i].kind != STUDIO_WIDGET_KEYBOARD || target == -1)
            continue;
        if (target < 0 || target >= count || items[target].kind != STUDIO_WIDGET_TEXTAREA) {
            lv_display_enable_invalidation(view->display, true);
            return false;
        }
        lv_keyboard_set_textarea(obj, items[target].disabled ? NULL : lv_obj_get_child(view->screen, target));
    }
    lv_obj_update_layout(view->screen);
    lv_display_enable_invalidation(view->display, true);
    lv_obj_invalidate(view->screen);
    lv_refr_now(view->display);
    return true;
}

void preview_update(preview_display *view, const preview_widget *before, const preview_widget *after,
                    int count) {
#ifndef PREVIEW_LVGL8
    int pending_labels = 0;
#endif
    for (int i = 0; i < count; ++i) {
        bool new_text = strcmp(before[i].text, after[i].text) != 0;
        bool new_value = after[i].value != before[i].value;
        const char *old_sample = before[i].content_sample;
        const char *sample = after[i].content_sample;
        bool new_content = old_sample && sample ? strcmp(old_sample, sample) != 0 : old_sample != sample;
        bool colors = after[i].background != before[i].background || after[i].foreground != before[i].foreground;
        bool disabled = after[i].disabled != before[i].disabled;
        bool frame = after[i].frame_index != before[i].frame_index;
        if (after[i].virtual_rows && after[i].row_count != before[i].row_count)
            studio_rows_changed(lv_obj_get_child(view->screen, i), (uint32_t)after[i].row_count);
        if (!colors && !disabled && !frame && !new_text && !new_value && !new_content &&
            after[i].visible == before[i].visible)
            continue;
        lv_obj_t *obj = lv_obj_get_child(view->screen, i);
        if (disabled) {
            if (view->held == obj && after[i].disabled)
                preview_cancel_pointer(view);
            studio_set_enabled(obj, !after[i].disabled);
            if (after[i].kind == STUDIO_WIDGET_TEXTAREA) {
                for (int k = 0; k < count; ++k)
                    if (after[k].kind == STUDIO_WIDGET_KEYBOARD && after[k].input_index == i)
                        lv_keyboard_set_textarea(lv_obj_get_child(view->screen, k), after[i].disabled ? NULL : obj);
            }
        }
        if (frame && after[i].kind == STUDIO_WIDGET_IMAGE && after[i].frame_count > 1 && !after[i].frame_ms)
            studio_select_frame(obj, after[i].frame_index);
        if (colors)
            studio_set_colors(obj, after[i].button, after[i].background, after[i].foreground);
        if (new_content)
            studio_advanced_content(obj, after[i].kind, sample ? sample : after[i].text, after[i].width,
                                    after[i].foreground);
        if (new_value) {
            const preview_widget *item = &after[i];
            if (view->held == obj && view->down) {
                view->pending_kind = item->kind;
                view->pending_value = item->value;
                view->pending_minimum = item->minimum;
                view->pending_maximum = item->maximum;
            } else {
                studio_control_set(obj, item->kind, item->value, item->minimum, item->maximum);
            }
        }
        if (new_text && after[i].kind == STUDIO_WIDGET_BASIC) {
            set_text(obj, &after[i]);
#ifndef PREVIEW_LVGL8
            if (++pending_labels % 64 == 0)
                lv_obj_update_layout(view->screen);
#endif
        }
        if (after[i].visible != before[i].visible) {
            if (after[i].visible)
                lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
            else {
                if (view->held == obj)
                    preview_cancel_pointer(view);
                if (after[i].kind == STUDIO_WIDGET_DROPDOWN)
                    lv_dropdown_close(obj);
                lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
            }
        }
    }
    lv_refr_now(view->display);
}

bool preview_video(preview_display *view, int index, const uint8_t *rgba, size_t bytes, bool refresh) {
    if (!view || !rgba || index < 0)
        return false;
#ifdef PREVIEW_LVGL8
    if ((uint32_t)index >= lv_obj_get_child_cnt(view->screen))
        return false;
    lv_obj_t *obj = lv_obj_get_child(view->screen, index);
    if (!lv_obj_check_type(obj, &lv_img_class))
        return false;
    studio_image_t *img = (studio_image_t *)lv_img_get_src(obj);
#else
    if ((uint32_t)index >= lv_obj_get_child_count(view->screen))
        return false;
    lv_obj_t *obj = lv_obj_get_child(view->screen, index);
    if (!lv_obj_check_type(obj, &lv_image_class))
        return false;
    studio_image_t *img = (studio_image_t *)lv_image_get_src(obj);
#endif
    /* Only a static image owns writable storage immediately after its
       descriptor. Sequences have a larger header and a timer-owned source. */
    if (!img || img->data != (const uint8_t *)(img + 1))
        return false;
    const uint32_t count = (uint32_t)img->header.w * img->header.h;
    const studio_pixels_t format = studio_image_pixels(img);
    if (bytes != (size_t)count * 4 || img->data_size != count * studio_pixel_bytes(format))
        return false;
    studio_uncache_image(img);
    studio_copy_rgba((uint8_t *)(img + 1), rgba, count, format);
    lv_obj_invalidate(obj);
    if (refresh)
        lv_refr_now(view->display);
    return true;
}

int preview_pointer(preview_display *view, int x, int y, bool pressed) {
    view->clicked = -1;
    if (!pressed && view->held) {
        lv_area_t area;
        lv_obj_get_coords(view->held, &area);
        if (x < 0 || y < 0 || x >= view->width || y >= view->height || x < area.x1 || x > area.x2 ||
            y < area.y1 || y > area.y2)
            lv_indev_wait_release(view->pointer);
    }
    view->x = x;
    view->y = y;
    view->down = pressed;
    /* Read this exact edge; do not advance time, or collapse a press/release pair. */
#ifdef PREVIEW_LVGL8
    lv_indev_read_timer_cb(view->input_driver.read_timer);
#else
    lv_indev_read(view->pointer);
#endif
    if (!pressed) {
        if (view->held && view->pending_kind)
            studio_control_set(view->held, view->pending_kind, view->pending_value, view->pending_minimum,
                               view->pending_maximum);
        view->pending_kind = 0;
        view->held = NULL;
    }
    lv_refr_now(view->display);
    return view->clicked;
}

void preview_wheel(preview_display *view, int x, int y, int dy) {
    if (view->down)
        return;
    studio_wheel_list(view->pointer, lv_obj_get_parent(view->screen), x, y, dy);
    lv_refr_now(view->display);
}

bool preview_animating(preview_display *view) {
    return studio_input_animating(view->pointer);
}

void preview_cancel_pointer(preview_display *view) {
    if (!view->down)
        return;
    if (view->held)
        lv_indev_wait_release(view->pointer);
    preview_pointer(view, view->x, view->y, false);
}

void preview_tick(preview_display *view, unsigned milliseconds) {
    lv_tick_inc(milliseconds);
    lv_timer_handler();
    lv_refr_now(view->display);
}

void preview_read_rows(preview_display *view, int first, int rows, uint8_t *destination) {
    if (first < 0 || rows < 1 || first > view->height - rows)
        return;
    for (int y = first; y < first + rows; ++y) {
        const uint16_t *src = (const uint16_t *)(view->pixels + y * view->stride);
        for (int x = 0; x < view->width; ++x) {
            unsigned pixel = src[x];
            unsigned r = pixel >> 11, g = (pixel >> 5) & 63, b = pixel & 31;
            *destination++ = (r << 3) | (r >> 2);
            *destination++ = (g << 2) | (g >> 4);
            *destination++ = (b << 3) | (b >> 2);
            *destination++ = 255;
        }
    }
}
