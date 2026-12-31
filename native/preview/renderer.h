#pragma once

#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct preview_display preview_display;

typedef struct {
    bool button;
    bool visible;
    bool disabled;
    int frame_index;
    bool virtual_rows;
    int32_t row_count;
    uint16_t row_bytes;
    int kind, value, minimum, maximum;
    int input_index; /* A keyboard's target textarea, or -1 for unbound. */
    int x, y, width, height;
    unsigned background, foreground;
    int radius, opacity;
    const char *text;
    const uint8_t *pixels;
    uint16_t frame_count, frame_ms; /* 0/1 for a static RGBA image. */
    const lv_font_t *font;
    /* Images: draw from RGB565 + A8, as a project that stores them so does,
       instead of ARGB8888. LVGL 8 has no other layout and ignores it. */
    bool alpha565;
    const char *content_sample; /* List, table or chart. NULL until the first sample. */
} preview_widget;

/* 0 for the basic label/button/box path, -1 for an unknown type. */
int preview_kind(const char *name);
/* True for controls whose live values can use the firmware binding setter. */
bool preview_can_set_value(int kind);

/* A worker owns one display. Fonts must outlive the objects created with them. */
preview_display *preview_create(int width, int height);
void preview_destroy(preview_display *view);
bool preview_render(preview_display *view, unsigned background, const preview_widget *items, int count);
/* Same scene, same objects. Update labels, visibility and bindable values. */
void preview_update(preview_display *view, const preview_widget *before, const preview_widget *after,
                    int count);
/* Replace one static image's owned pixels without advancing time or input.
   Defer refresh only when restoring posters before preview_update. */
bool preview_video(preview_display *view, int index, const uint8_t *rgba, size_t bytes, bool refresh);
/* Returns a zero-based widget index, or -1 if LVGL emitted no click. */
int preview_pointer(preview_display *view, int x, int y, bool pressed);
void preview_wheel(preview_display *view, int x, int y, int dy);
bool preview_animating(preview_display *view);
void preview_cancel_pointer(preview_display *view);
void preview_tick(preview_display *view, unsigned milliseconds);
void preview_read_rows(preview_display *view, int first, int rows, uint8_t *destination);

#ifdef __cplusplus
}
#endif
