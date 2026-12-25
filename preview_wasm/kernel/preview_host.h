#pragma once
/* LVGL WASM 预览内核的稳定 C ABI。JSON 只停留在 JavaScript 边界。 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifndef PREVIEW_MAX_OBJECTS
/* A 2,000-widget page plus its screen and reserved handles. */
#define PREVIEW_MAX_OBJECTS 2048
#endif

typedef struct preview_host_t preview_host_t;

typedef enum {
    PREVIEW_WIDGET_LABEL = 0,
    PREVIEW_WIDGET_BUTTON,
    PREVIEW_WIDGET_SLIDER,
    PREVIEW_WIDGET_IMAGE,
    PREVIEW_WIDGET_CONTAINER,
    PREVIEW_WIDGET_CUSTOM_CONTAINER,
    PREVIEW_WIDGET_COMPONENT,
    PREVIEW_WIDGET_SWITCH,
    PREVIEW_WIDGET_CHECKBOX,
    PREVIEW_WIDGET_BAR,
    PREVIEW_WIDGET_ARC,
    PREVIEW_WIDGET_DROPDOWN,
    PREVIEW_WIDGET_ROLLER,
    PREVIEW_WIDGET_TEXTAREA,
    PREVIEW_WIDGET_KEYBOARD,
    PREVIEW_WIDGET_LIST,
    PREVIEW_WIDGET_TABLE,
    PREVIEW_WIDGET_TABVIEW,
    PREVIEW_WIDGET_TILEVIEW,
    PREVIEW_WIDGET_CHART,
    PREVIEW_WIDGET_SCALE,
    PREVIEW_WIDGET_METER,
    PREVIEW_WIDGET_SPINNER,
    PREVIEW_WIDGET_LED,
    PREVIEW_WIDGET_SPINBOX,
    PREVIEW_WIDGET_LINE,
    PREVIEW_WIDGET_SPANGROUP,
} preview_widget_kind_t;

typedef enum {
    PREVIEW_SIZE_PX = 0,
    PREVIEW_SIZE_PERCENT = 1,
    PREVIEW_SIZE_CONTENT = 2,
    PREVIEW_SIZE_AUTO = 3,
} preview_size_kind_t;

typedef enum {
    PREVIEW_STYLE_BG_COLOR = 0,
    PREVIEW_STYLE_TEXT_COLOR,
    PREVIEW_STYLE_BORDER_COLOR,
    PREVIEW_STYLE_BORDER_WIDTH,
    PREVIEW_STYLE_RADIUS,
    PREVIEW_STYLE_OPA,
    PREVIEW_STYLE_PAD_ALL,
    PREVIEW_STYLE_PAD_TOP,
    PREVIEW_STYLE_PAD_BOTTOM,
    PREVIEW_STYLE_PAD_LEFT,
    PREVIEW_STYLE_PAD_RIGHT,
    PREVIEW_STYLE_TEXT_ALIGN,
    PREVIEW_STYLE_TEXT_LETTER_SPACE,
    PREVIEW_STYLE_TEXT_LINE_SPACE,
    PREVIEW_STYLE_SHADOW_WIDTH,
    PREVIEW_STYLE_SHADOW_OPA,
    PREVIEW_STYLE_OUTLINE_WIDTH,
    PREVIEW_STYLE_OUTLINE_OPA,
    PREVIEW_STYLE_TRANSFORM_ROTATION,
    PREVIEW_STYLE_TRANSFORM_SCALE_X,
    PREVIEW_STYLE_TRANSFORM_SCALE_Y,
    PREVIEW_STYLE_FONT_SIZE,
    PREVIEW_STYLE_FONT_FAMILY,
    PREVIEW_STYLE_INDICATOR_COLOR,
    PREVIEW_STYLE_KNOB_COLOR,
    PREVIEW_STYLE_TRANSFORM_SCALE,
    PREVIEW_STYLE_OUTLINE_COLOR,
    PREVIEW_STYLE_SHADOW_COLOR,
    PREVIEW_STYLE_BG_GRAD_COLOR,
    PREVIEW_STYLE_BG_GRAD_DIR,
    PREVIEW_STYLE_LINE_COLOR,
    PREVIEW_STYLE_LINE_WIDTH,
} preview_style_id_t;

preview_host_t *preview_host_create(uint32_t width, uint32_t height);
void preview_host_destroy(preview_host_t *host);
int preview_host_reset(preview_host_t *host, uint32_t generation);
/** 增量更新时只抬 generation，不清空控件树 / 字库。 */
int preview_host_adopt_generation(preview_host_t *host, uint32_t generation);
int preview_host_create_object(preview_host_t *host, uint32_t generation, uint32_t handle, int kind);
int preview_host_attach(preview_host_t *host, uint32_t generation, uint32_t handle, uint32_t parent);
int preview_host_set_geometry(preview_host_t *host, uint32_t generation, uint32_t handle,
                              int x_kind, float x, int y_kind, float y,
                              int w_kind, float w, int h_kind, float h);
int preview_host_set_text(preview_host_t *host, uint32_t generation, uint32_t handle, const char *text, int role);
int preview_host_set_value(preview_host_t *host, uint32_t generation, uint32_t handle, int minimum, int maximum, int value);
int preview_host_set_options(preview_host_t *host, uint32_t generation, uint32_t handle, const char *text);
int preview_host_spinbox(preview_host_t *h, uint32_t g, unsigned id, int digits, int sep, int step, int low, int high);
int preview_host_line(preview_host_t *h, uint32_t g, unsigned id, const int32_t *xy, unsigned count);
int preview_host_span(preview_host_t *h, uint32_t g, unsigned id, const char *text, int color, int size);
int preview_host_scroll_policy(preview_host_t *h, uint32_t g, unsigned id, int x, int y, int mode);
int preview_host_set_chart_series(preview_host_t *host, uint32_t generation, uint32_t handle,
                                  const int32_t *samples, uint32_t count, uint32_t rgb, int32_t minimum, int32_t maximum);
int preview_host_set_tab(preview_host_t *host, uint32_t generation, uint32_t handle, uint32_t index, const char *title);
int preview_host_set_table_size(preview_host_t *host, uint32_t generation, uint32_t handle,
                                uint32_t rows, uint32_t columns, int32_t width);
int preview_host_set_table_cell(preview_host_t *host, uint32_t generation, uint32_t handle,
                                uint32_t row, uint32_t col, const char *text);
int preview_host_set_placeholder(preview_host_t *host, uint32_t generation, uint32_t handle, const char *text);
int preview_host_set_keyboard_target(preview_host_t *host, uint32_t generation, uint32_t handle, uint32_t target);
int preview_host_set_scrollable(preview_host_t *host, uint32_t generation, uint32_t handle, int scrollable);
int preview_host_set_image_rgba(preview_host_t *host, uint32_t generation, uint32_t handle,
                                uint32_t width, uint32_t height, const uint8_t *rgba,
                                uint32_t rgba_bytes, int align);
int preview_host_set_image_gif(preview_host_t *host, uint32_t generation, uint32_t handle,
                               const uint8_t *bytes, uint32_t byte_count, int align);
int preview_host_set_image_png(preview_host_t *host, uint32_t generation, uint32_t handle,
                               const uint8_t *bytes, uint32_t byte_count, int align);
/* The font widgets without one of their own inherit (the project's screen.font_size). */
int preview_host_set_default_font(preview_host_t *host, uint32_t generation, int size, int family);
int preview_host_load_font(preview_host_t *host, uint32_t generation, int size, int family,
                           const uint8_t *bytes, uint32_t byte_count);
int preview_host_set_checked(preview_host_t *host, uint32_t generation, uint32_t handle, int checked);
int preview_host_set_style(preview_host_t *host, uint32_t generation, uint32_t handle,
                           int style_id, int value, uint32_t rgb, int part, int state);
int preview_host_configure_flex(preview_host_t *host, uint32_t generation, uint32_t handle,
                                int flow, int main_place, int cross_place, int track_place,
                                int row_gap, int column_gap);
int preview_host_configure_grid(preview_host_t *host, uint32_t generation, uint32_t handle,
                                const int32_t *columns, uint32_t column_count,
                                const int32_t *rows, uint32_t row_count,
                                int column_gap, int row_gap);
int preview_host_set_grid_cell(preview_host_t *host, uint32_t generation, uint32_t handle,
                               int column, int row, int column_span, int row_span,
                               int x_align, int y_align);
int preview_host_set_visible(preview_host_t *host, uint32_t generation, uint32_t handle, int visible);
int preview_host_delete_object(preview_host_t *host, uint32_t generation, uint32_t handle);
int preview_host_commit(preview_host_t *host, uint32_t generation);
void preview_host_tick(preview_host_t *host, uint32_t elapsed_ms);

/**
 * 设计器临时编辑事务：不改变 generation，不写入正式 DSL。
 * begin 保存当前几何；rollback 恢复；commit 仅丢弃快照。
 */
int preview_host_begin_transient_edit(preview_host_t *host, uint32_t generation, uint32_t handle);
int preview_host_set_transient_geometry(preview_host_t *host, uint32_t generation, uint32_t handle,
                                        int x_kind, float x, int y_kind, float y,
                                        int w_kind, float w, int h_kind, float h);
int preview_host_set_transient_property(preview_host_t *host, uint32_t generation, uint32_t handle,
                                        int style_id, int value, uint32_t rgb, int part, int state);
int preview_host_set_transient_visible(preview_host_t *host, uint32_t generation, uint32_t handle, int visible);
int preview_host_set_transient_checked(preview_host_t *host, uint32_t generation, uint32_t handle, int checked);
int preview_host_commit_transient_edit(preview_host_t *host, uint32_t generation, uint32_t handle);
int preview_host_rollback_transient_edit(preview_host_t *host, uint32_t generation, uint32_t handle);

/** Run 模式：JS 写入逻辑坐标 / 按键，由 LVGL indev read_cb 消费。 */
void preview_host_set_pointer(preview_host_t *host, int32_t x, int32_t y, int pressed);
void preview_host_set_key(preview_host_t *host, uint32_t key, int pressed);
void preview_host_focus_chain(preview_host_t *host, const uint32_t *handles, uint32_t count, uint32_t preferred);
uint32_t preview_host_focused(preview_host_t *host);
void preview_host_add_wheel(preview_host_t *host, int32_t diff);
/** 弹出一条事件；返回 1 有数据，0 为空。旧 generation 由 JS 侧丢弃。 */
int preview_host_poll_event(preview_host_t *host, uint32_t *generation, uint32_t *handle, int32_t *code, int32_t *value);
int preview_host_get_value(preview_host_t *host, uint32_t handle);
/** Return the full text length and copy a NUL-terminated textarea value when output is provided. */
int preview_host_get_text(preview_host_t *host, uint32_t handle, char *output, uint32_t output_capacity);

bool preview_host_take_dirty(preview_host_t *host);
int32_t preview_host_dirty_x(const preview_host_t *host);
int32_t preview_host_dirty_y(const preview_host_t *host);
int32_t preview_host_dirty_width(const preview_host_t *host);
int32_t preview_host_dirty_height(const preview_host_t *host);
uint32_t preview_host_width(const preview_host_t *host);
uint32_t preview_host_height(const preview_host_t *host);
uint32_t preview_host_stride(const preview_host_t *host);
const uint8_t *preview_host_rgba(const preview_host_t *host);
bool preview_host_get_coords(preview_host_t *host, uint32_t handle, int32_t *x, int32_t *y, int32_t *w, int32_t *h);
/** 存活对象数与帧缓冲字节，供堆水位与泄漏诊断。 */
uint32_t preview_host_object_count(const preview_host_t *host);
uint32_t preview_host_buffer_bytes(const preview_host_t *host);

#ifdef __cplusplus
}
#endif
