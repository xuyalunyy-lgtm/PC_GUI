/**
 * 通用 LVGL 8.4 / 9.5 WASM 预览内核。
 *
 * JavaScript 负责解析 PreviewProgram；本文件只接受类型化参数并调用真实
 * LVGL API。这样既避免脆弱的手写 JSON 解析，也让 Native/WASM 共用同一
 * 套控件语义。
 */
#include "preview_host.h"

#include "lvgl.h"
#include "../../codegen/ui_motion.h"
#define UI_TIMELINE_IMPLEMENTATION
#include "../../codegen/ui_timeline.h"
#include "../../codegen/ui_overlay.h"
#include <stdlib.h>
#include <string.h>
#if LVGL_VERSION_MAJOR == 8
#include "lvgl8_compat.h"
#else
typedef lv_indev_t preview_input_t;
#include "misc/cache/instance/lv_image_cache.h"
#if LV_USE_LODEPNG
#include "libs/lodepng/lodepng.h"
#endif
#endif

#define PREVIEW_MAX_GRID_TRACKS 32
#define PREVIEW_MAX_FONTS 48
#define PREVIEW_MAX_EVENTS 64
#define PREVIEW_MAX_TRANSIENT 64

typedef struct {
    uint32_t handle;
    int kind;
    int font_family;
    int font_size;      /* 0: the page font size (set_default_font), resolved when a font op applies. */
    bool explicit_font; /* A default-state main font op arrived; otherwise the object inherits. */
    bool value_label;   /* The arc helper label shows the arc's value, as on the device. */
    bool alive;
    lv_obj_t *obj;
    lv_obj_t *visual;
    lv_obj_t *helper;
    unsigned chart_color_slot; /* One-based; zero denotes a literal series color. */
    lv_point_precise_t *points;
    uint8_t *image_data;
#if LVGL_VERSION_MAJOR >= 9
    lv_draw_buf_t *png_buf;
#endif
    lv_image_dsc_t image_dsc;
    int32_t columns[PREVIEW_MAX_GRID_TRACKS + 1];
    int32_t rows[PREVIEW_MAX_GRID_TRACKS + 1];
} preview_object_t;

typedef struct {
    uint32_t handle;
    bool active;
    int32_t x;
    int32_t y;
    int32_t w;
    int32_t h;
} preview_transient_t;

typedef struct {
    int size;
    int family;
    bool alive;
    lv_font_t *font;
} preview_font_slot_t;

typedef struct {
    uint32_t generation;
    uint32_t handle;
    int32_t code;
    int32_t value;
} preview_event_t;

typedef struct {
    lv_style_t style;
    lv_style_const_prop_t props[2]; /* The terminator is LV_STYLE_PROP_INV (zero). */
} preview_color_slot_t;

typedef struct {
    unsigned refs, count, themes;
    preview_color_slot_t *slots;
    lv_color_t *colors; /* theme-major, immutable after the program is installed */
} preview_palette_t;

struct preview_host_t {
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t generation;
    uint8_t *draw_buffer;
    uint8_t *rgba;
    size_t buffer_bytes;
    bool dirty;
    bool batch_invalidation;
    lv_scrollbar_mode_t rebuild_scrollbar_mode;
    int32_t dirty_x1;
    int32_t dirty_y1;
    int32_t dirty_x2;
    int32_t dirty_y2;
#if LVGL_VERSION_MAJOR == 8
    lv_disp_drv_t display_driver;
    lv_disp_draw_buf_t buffer;
    lv_indev_drv_t input_drivers[3];
    bool explicit_focus_chain;
#endif
    lv_display_t *display;
    lv_obj_t *screen;
    lv_indev_t *pointer_indev;
    lv_indev_t *keypad_indev;
    lv_indev_t *encoder_indev;
    lv_group_t *input_group;
    bool configuring_group;
    ui_overlay_t *overlays, *overlay_top;
    unsigned overlay_count;
    int overlay_font_size;
    int default_font_size;   /* The page font children inherit (screen.font_size). */
    int default_font_family;
    preview_palette_t *palette;
    int32_t pointer_x;
    int32_t pointer_y;
    bool pointer_pressed;
    uint32_t keypad_key;
    bool keypad_pressed;
    int32_t encoder_diff;
    preview_event_t events[PREVIEW_MAX_EVENTS];
    uint32_t event_head;
    uint32_t event_tail;
    preview_object_t objects[PREVIEW_MAX_OBJECTS];
    uint32_t object_count;
    uint32_t highest_handle;
    preview_font_slot_t fonts[PREVIEW_MAX_FONTS];
    uint32_t font_count;
    preview_transient_t transient[PREVIEW_MAX_TRANSIENT];
};

static bool g_lvgl_initialized;

static bool current_generation(const preview_host_t *host, uint32_t generation)
{
    return host && host->generation == generation;
}

static void mark_dirty(preview_host_t *host, int32_t x1, int32_t y1, int32_t x2, int32_t y2)
{
    if(!host) return;
    if(!host->dirty) {
        host->dirty_x1 = x1;
        host->dirty_y1 = y1;
        host->dirty_x2 = x2;
        host->dirty_y2 = y2;
    }
    else {
        if(x1 < host->dirty_x1) host->dirty_x1 = x1;
        if(y1 < host->dirty_y1) host->dirty_y1 = y1;
        if(x2 > host->dirty_x2) host->dirty_x2 = x2;
        if(y2 > host->dirty_y2) host->dirty_y2 = y2;
    }
    host->dirty = true;
}

static preview_object_t *find_object(preview_host_t *host, uint32_t handle)
{
    if(!host || handle == 0) return NULL;
    /* Emitter handles are dense and in creation order. Keep the sparse
     * lookup for external programs and reused handles after deletion. */
    if(handle <= host->object_count) {
        preview_object_t *item = &host->objects[handle - 1u];
        if(item->alive && item->handle == handle) return item;
    }
    for(uint32_t i = 0; i < host->object_count; i++) {
        preview_object_t *item = &host->objects[i];
        if(item->alive && item->handle == handle) return item;
    }
    return NULL;
}

static const lv_font_t *font_for_size(preview_host_t *host, int size, int family);

static void release_loaded_fonts(preview_host_t *host)
{
    if(!host) return;
    for(uint32_t i = 0; i < host->font_count; i++) {
        preview_font_slot_t *slot = &host->fonts[i];
        if(slot->font) {
            lv_binfont_destroy(slot->font);
            slot->font = NULL;
        }
        slot->alive = false;
    }
    host->font_count = 0;
    memset(host->fonts, 0, sizeof(host->fonts));
}

static preview_object_t *allocate_object(preview_host_t *host, uint32_t handle, int kind)
{
    if(!host || handle == 0 || host->object_count >= PREVIEW_MAX_OBJECTS) return NULL;
    /* A new high handle cannot collide. Normal programs create handles in
     * order; sparse programs still get the complete duplicate check. */
    if(handle <= host->highest_handle && find_object(host, handle)) return NULL;
    if(handle > host->highest_handle) host->highest_handle = handle;
    preview_object_t *item = &host->objects[host->object_count++];
    memset(item, 0, sizeof(*item));
    item->handle = handle;
    item->kind = kind;
    item->font_family = 1; /* 默认 CJK，与模拟器 / 编辑器一致 */
    item->alive = true;
    return item;
}

static uint32_t find_handle_by_obj(preview_host_t *host, const lv_obj_t *obj)
{
    if(!host || !obj) return 0;
    for(uint32_t i = 0; i < host->object_count; i++) {
        preview_object_t *item = &host->objects[i];
        if(!item->alive) continue;
        if(item->obj == obj || item->visual == obj || item->helper == obj) return item->handle;
    }
    return 0;
}

static void push_event(preview_host_t *host, uint32_t handle, int32_t code, int32_t value)
{
    if(!host || host->configuring_group || handle == 0) return;
    uint32_t next = (host->event_tail + 1u) % PREVIEW_MAX_EVENTS;
    if(next == host->event_head) {
        /* 队列满：丢弃最旧事件，保证最新交互可送达。 */
        host->event_head = (host->event_head + 1u) % PREVIEW_MAX_EVENTS;
    }
    preview_event_t *slot = &host->events[host->event_tail];
    slot->generation = host->generation;
    slot->handle = handle;
    /* The bridge uses stable protocol values, independent of native enum ordering. */
    switch(code) {
        case LV_EVENT_PRESSED: slot->code = 1; break;
        case LV_EVENT_CLICKED: slot->code = 10; break;
        case LV_EVENT_RELEASED: slot->code = 11; break;
        case LV_EVENT_FOCUSED: slot->code = 19; break;
        case LV_EVENT_DEFOCUSED: slot->code = 20; break;
        case LV_EVENT_VALUE_CHANGED: slot->code = 35; break;
        default: slot->code = code; break;
    }
    slot->value = value;
    host->event_tail = next;
}

static int32_t read_widget_value(preview_object_t *item)
{
    if(!item || !item->obj) return 0;
    switch(item->kind) {
        case PREVIEW_WIDGET_SPINBOX: return lv_spinbox_get_value(item->obj);
        case PREVIEW_WIDGET_SLIDER: return (int32_t)lv_slider_get_value(item->obj);
        case PREVIEW_WIDGET_BAR: return (int32_t)lv_bar_get_value(item->obj);
        case PREVIEW_WIDGET_ARC: return (int32_t)lv_arc_get_value(item->obj);
        case PREVIEW_WIDGET_SWITCH:
        case PREVIEW_WIDGET_CHECKBOX:
            return lv_obj_has_state(item->obj, LV_STATE_CHECKED) ? 1 : 0;
        case PREVIEW_WIDGET_LED: return lv_led_get_brightness(item->obj) > LV_LED_BRIGHT_MIN;
        case PREVIEW_WIDGET_DROPDOWN: return (int32_t)lv_dropdown_get_selected(item->obj);
        case PREVIEW_WIDGET_ROLLER: return (int32_t)lv_roller_get_selected(item->obj);
        case PREVIEW_WIDGET_TABVIEW: return (int32_t)lv_tabview_get_tab_active(item->obj);
        case PREVIEW_WIDGET_TILEVIEW: {
            lv_obj_t *tile = lv_tileview_get_tile_active(item->obj);
            return tile ? lv_obj_get_index(tile) : 0;
        }
        default: return 0;
    }
}

static void object_event_cb(lv_event_t *e)
{
    preview_host_t *host = (preview_host_t *)lv_event_get_user_data(e);
    if(!host) return;
    lv_event_code_t code = lv_event_get_code(e);
    if(code != LV_EVENT_CLICKED
       && code != LV_EVENT_VALUE_CHANGED
       && code != LV_EVENT_FOCUSED
       && code != LV_EVENT_DEFOCUSED
       && code != LV_EVENT_PRESSED
       && code != LV_EVENT_RELEASED) {
        return;
    }
    lv_obj_t *target = (lv_obj_t *)lv_event_get_current_target(e);
    if(!target) target = (lv_obj_t *)lv_event_get_target(e);
    uint32_t handle = find_handle_by_obj(host, target);
    if(!handle && target) {
        lv_obj_t *walk = lv_obj_get_parent(target);
        while(walk && !handle) {
            handle = find_handle_by_obj(host, walk);
            walk = lv_obj_get_parent(walk);
        }
    }
    if(!handle) return;
    preview_object_t *item = find_object(host, handle);
    int32_t value = item ? read_widget_value(item) : 0;
    push_event(host, handle, (int32_t)code, value);
}

static void pointer_read_cb(preview_input_t *indev, lv_indev_data_t *data)
{
    preview_host_t *host = (preview_host_t *)lv_indev_get_user_data(indev);
    if(!host || !data) return;
    data->point.x = host->pointer_x;
    data->point.y = host->pointer_y;
    data->state = host->pointer_pressed ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
}

static void keypad_read_cb(preview_input_t *indev, lv_indev_data_t *data)
{
    preview_host_t *host = (preview_host_t *)lv_indev_get_user_data(indev);
    if(!host || !data) return;
    data->key = host->keypad_key;
    data->state = host->keypad_pressed ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
    if(!host->keypad_pressed) host->keypad_key = 0;
}

static void encoder_read_cb(preview_input_t *indev, lv_indev_data_t *data)
{
    preview_host_t *host = (preview_host_t *)lv_indev_get_user_data(indev);
    if(!host || !data) return;
    data->enc_diff = host->encoder_diff;
    host->encoder_diff = 0;
    data->state = LV_INDEV_STATE_RELEASED;
}

static void setup_input_devices(preview_host_t *host)
{
    if(!host || !host->display) return;
    host->input_group = lv_group_create();
#if LVGL_VERSION_MAJOR == 8
    lv_indev_type_t types[] = {LV_INDEV_TYPE_POINTER, LV_INDEV_TYPE_KEYPAD, LV_INDEV_TYPE_ENCODER};
    void (*readers[])(preview_input_t *, lv_indev_data_t *) = {pointer_read_cb, keypad_read_cb, encoder_read_cb};
    lv_indev_t **targets[] = {&host->pointer_indev, &host->keypad_indev, &host->encoder_indev};
    for(int i = 0; i < 3; ++i) {
        lv_indev_drv_t *drv = &host->input_drivers[i];
        lv_indev_drv_init(drv);
        drv->type = types[i];
        drv->read_cb = readers[i];
        drv->user_data = host;
        drv->disp = host->display;
        *targets[i] = lv_indev_drv_register(drv);
        if(i && *targets[i]) lv_indev_set_group(*targets[i], host->input_group);
    }
#else
    host->pointer_indev = lv_indev_create();
    if(host->pointer_indev) {
        lv_indev_set_type(host->pointer_indev, LV_INDEV_TYPE_POINTER);
        lv_indev_set_read_cb(host->pointer_indev, pointer_read_cb);
        lv_indev_set_display(host->pointer_indev, host->display);
        lv_indev_set_user_data(host->pointer_indev, host);
    }
    host->keypad_indev = lv_indev_create();
    if(host->keypad_indev) {
        lv_indev_set_type(host->keypad_indev, LV_INDEV_TYPE_KEYPAD);
        lv_indev_set_read_cb(host->keypad_indev, keypad_read_cb);
        lv_indev_set_display(host->keypad_indev, host->display);
        lv_indev_set_user_data(host->keypad_indev, host);
        if(host->input_group) lv_indev_set_group(host->keypad_indev, host->input_group);
    }
    host->encoder_indev = lv_indev_create();
    if(host->encoder_indev) {
        lv_indev_set_type(host->encoder_indev, LV_INDEV_TYPE_ENCODER);
        lv_indev_set_read_cb(host->encoder_indev, encoder_read_cb);
        lv_indev_set_display(host->encoder_indev, host->display);
        lv_indev_set_user_data(host->encoder_indev, host);
        if(host->input_group) lv_indev_set_group(host->encoder_indev, host->input_group);
    }
#endif
}

static void add_default_focus_target(preview_host_t *host, preview_object_t *item)
{
    if(host->input_group
       && item->kind != PREVIEW_WIDGET_CONTAINER
       && item->kind != PREVIEW_WIDGET_CUSTOM_CONTAINER
       && item->kind != PREVIEW_WIDGET_COMPONENT
       && item->kind != PREVIEW_WIDGET_IMAGE
       && item->kind != PREVIEW_WIDGET_BAR
       && item->kind != PREVIEW_WIDGET_LABEL) {
        lv_group_add_obj(host->input_group, item->obj);
    }
}

static void bind_object_input(preview_host_t *host, preview_object_t *item)
{
    if(!host || !item || !item->obj) return;
    lv_obj_add_event_cb(item->obj, object_event_cb, LV_EVENT_ALL, host);
    if(item->visual) lv_obj_add_event_cb(item->visual, object_event_cb, LV_EVENT_ALL, host);
#if LVGL_VERSION_MAJOR >= 9
    add_default_focus_target(host, item);
#endif
}

#if LVGL_VERSION_MAJOR == 8
/* Registering the first control focuses it immediately in 8.4. A design
 * frame should match a board with no input group until input actually starts.
 * An explicit encoder chain, including its order, takes precedence. */
static void ensure_default_focus_group(preview_host_t *host)
{
    if(host->explicit_focus_chain || !host->input_group || lv_group_get_obj_count(host->input_group)) return;
    host->configuring_group = true;
    for(uint32_t i = 0; i < host->object_count; ++i) {
        preview_object_t *item = &host->objects[i];
        if(item->alive && item->obj) add_default_focus_target(host, item);
    }
    host->configuring_group = false;
}
#endif

void preview_host_focus_chain(preview_host_t *host, const uint32_t *handles, uint32_t count, uint32_t preferred)
{
    if(!host || !host->input_group) return;
#if LVGL_VERSION_MAJOR == 8
    host->explicit_focus_chain = true;
#endif
    host->configuring_group = true;
    lv_group_remove_all_objs(host->input_group);
    lv_group_set_wrap(host->input_group, true);
    for(uint32_t i = 0; i < count; ++i) {
        preview_object_t *item = find_object(host, handles[i]);
        if(item && item->obj) lv_group_add_obj(host->input_group, item->obj);
    }
    preview_object_t *item = find_object(host, preferred);
    if(item && item->obj && lv_obj_get_group(item->obj) == host->input_group) lv_group_focus_obj(item->obj);
    host->configuring_group = false;
}

uint32_t preview_host_focused(preview_host_t *host)
{
    lv_group_t *group = host && host->keypad_indev ? lv_indev_get_group(host->keypad_indev) : NULL;
    return group ? find_handle_by_obj(host, lv_group_get_focused(group)) : 0;
}

static void release_object_resource(preview_object_t *item)
{
    if(!item) return;
    if(item->points) {
        if(item->obj && lv_obj_is_valid(item->obj)) lv_line_set_points(item->obj, NULL, 0);
        free(item->points);
        item->points = NULL;
    }
    /* GIF helper 会持续读取原始字节，必须先删对象再释放其数据。 */
    if(item->kind == PREVIEW_WIDGET_IMAGE && item->helper) {
        if(lv_obj_is_valid(item->helper)) lv_obj_delete(item->helper);
        item->helper = NULL;
    }
#if LVGL_VERSION_MAJOR >= 9
    if((item->png_buf || item->image_data) && item->obj && lv_obj_is_valid(item->obj)) {
        lv_image_set_src(item->obj, NULL);
    }
    /* LVGL indexes decoded images and headers by descriptor address. A new
     * host/object may reuse this allocation for a different project's image. */
    if(item->png_buf) {
        lv_image_cache_drop(item->png_buf);
        lv_draw_buf_destroy(item->png_buf);
        item->png_buf = NULL;
    }
#endif
    if(item->image_data) lv_image_cache_drop(&item->image_dsc);
    free(item->image_data);
    item->image_data = NULL;
    memset(&item->image_dsc, 0, sizeof(item->image_dsc));
}

/* Main-part styles of a framed container (codegen.framed): text and per-side
 * padding reach the children through the content object, opacity and
 * transforms act on both, everything else draws the frame. */
enum { FRAME_STYLE_FRAME, FRAME_STYLE_CONTENT, FRAME_STYLE_BOTH };

static int frame_style_role(int style_id)
{
    switch(style_id) {
        case PREVIEW_STYLE_TEXT_COLOR:
        case PREVIEW_STYLE_TEXT_ALIGN:
        case PREVIEW_STYLE_TEXT_LETTER_SPACE:
        case PREVIEW_STYLE_TEXT_LINE_SPACE:
        case PREVIEW_STYLE_FONT_SIZE:
        case PREVIEW_STYLE_FONT_FAMILY:
        case PREVIEW_STYLE_PAD_TOP:
        case PREVIEW_STYLE_PAD_BOTTOM:
        case PREVIEW_STYLE_PAD_LEFT:
        case PREVIEW_STYLE_PAD_RIGHT:
            return FRAME_STYLE_CONTENT;
        case PREVIEW_STYLE_OPA:
        case PREVIEW_STYLE_TRANSFORM_ROTATION:
        case PREVIEW_STYLE_TRANSFORM_SCALE:
        case PREVIEW_STYLE_TRANSFORM_SCALE_X:
        case PREVIEW_STYLE_TRANSFORM_SCALE_Y:
            return FRAME_STYLE_BOTH;
        default:
            return FRAME_STYLE_FRAME;
    }
}

/* A design-token colour on a framed container: text colour reaches the children, the rest draws the frame. */
static lv_obj_t *token_target(preview_object_t *item, int part, lv_style_prop_t prop)
{
    if(!item) return NULL;
    if(item->visual && part == 0 && prop != LV_STYLE_TEXT_COLOR) return item->visual;
    return item->obj;
}

/* The content object takes input and state changes; its frame draws the state styles. */
static void frame_follow_state_cb(lv_event_t *e)
{
#if LVGL_VERSION_MAJOR == 8
    lv_event_code_t code = lv_event_get_code(e);
    if(code != LV_EVENT_PRESSED && code != LV_EVENT_RELEASED && code != LV_EVENT_PRESS_LOST
       && code != LV_EVENT_FOCUSED && code != LV_EVENT_DEFOCUSED) return;
#endif
    lv_obj_t *content = (lv_obj_t *)lv_event_get_current_target(e);
    lv_obj_t *frame = (lv_obj_t *)lv_event_get_user_data(e);
    const lv_state_t mask = LV_STATE_CHECKED | LV_STATE_FOCUSED | LV_STATE_FOCUS_KEY | LV_STATE_EDITED
                            | LV_STATE_PRESSED | LV_STATE_DISABLED;
    lv_state_t state = lv_obj_get_state(content) & mask;
    lv_obj_add_state(frame, state);
    lv_obj_remove_state(frame, (lv_state_t)(mask & ~state));
}

static void set_font_if_changed(lv_obj_t *obj, const lv_font_t *font, lv_style_selector_t selector);

/* Tabviews, tileviews and keyboards get LV_FONT_DEFAULT from the LVGL 9 theme;
 * like ui_font_follow_parent on the device they keep their parent's font. */
static void follow_parent_font(preview_object_t *item)
{
    if(!item || !item->obj || item->explicit_font) return;
    lv_obj_t *parent = lv_obj_get_parent(item->obj);
    if(parent) set_font_if_changed(item->obj, lv_obj_get_style_text_font(parent, LV_PART_MAIN), LV_PART_MAIN);
}

static void follow_parent_font_cb(lv_event_t *e)
{
    follow_parent_font((preview_object_t *)lv_event_get_user_data(e));
}

/* LVGL opens a dropdown's list on the screen: give it the dropdown's font, as the device does. */
static void dropdown_list_font_cb(lv_event_t *e)
{
    lv_obj_t *dropdown = (lv_obj_t *)lv_event_get_current_target(e);
    lv_obj_t *list = lv_dropdown_get_list(dropdown);
    if(list) lv_obj_set_style_text_font(list, lv_obj_get_style_text_font(dropdown, LV_PART_MAIN), LV_PART_MAIN);
}

static void set_label_text_if_changed(lv_obj_t *label, const char *text);

static void refresh_arc_value_label(preview_object_t *item)
{
    if(!item || !item->value_label || !item->helper || item->kind != PREVIEW_WIDGET_ARC) return;
    char text[16];
    lv_snprintf(text, sizeof(text), "%d", (int)lv_arc_get_value(item->obj));
    set_label_text_if_changed(item->helper, text);
}

static void arc_value_label_cb(lv_event_t *e)
{
    refresh_arc_value_label((preview_object_t *)lv_event_get_user_data(e));
}

#if LV_COLOR_DEPTH != 16
#error "The preview display requires an RGB565 LVGL build"
#endif

/* Rendering and blending happen in LVGL, in the target display format.
 * Expand the final pixels only at the browser's ImageData boundary. */
static inline void rgb565_to_rgba(uint8_t *dst, uint16_t pixel)
{
    const uint32_t r = pixel >> 11, g = (pixel >> 5) & 63u, b = pixel & 31u;
    dst[0] = (uint8_t)((r << 3) | (r >> 2));
    dst[1] = (uint8_t)((g << 2) | (g >> 4));
    dst[2] = (uint8_t)((b << 3) | (b >> 2));
    dst[3] = 255;
}

#if LVGL_VERSION_MAJOR == 8
static void flush_cb(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels)
{
    preview_host_t *host = drv->user_data;
    /* 8.4 supplies a tightly packed dirty rectangle, with no screen offset. */
    for(int y = area->y1; y <= area->y2; ++y) {
        for(int x = area->x1; x <= area->x2; ++x, ++pixels) {
            if((unsigned)x >= host->width || (unsigned)y >= host->height) continue;
            uint8_t *dst = host->rgba + y * host->stride + x * 4;
            rgb565_to_rgba(dst, pixels->full);
        }
    }
    mark_dirty(host, area->x1, area->y1, area->x2, area->y2);
    lv_disp_flush_ready(drv);
}

#else
static void flush_cb(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    preview_host_t *host = (preview_host_t *)lv_display_get_user_data(display);
    if(!host || !pixels || !area) {
        lv_display_flush_ready(display);
        return;
    }
    int32_t x1 = area->x1 < 0 ? 0 : area->x1;
    int32_t y1 = area->y1 < 0 ? 0 : area->y1;
    int32_t x2 = area->x2 >= (int32_t)host->width ? (int32_t)host->width - 1 : area->x2;
    int32_t y2 = area->y2 >= (int32_t)host->height ? (int32_t)host->height - 1 : area->y2;
    uint32_t source_stride = lv_display_get_buf_active(display)->header.stride;
    for(int32_t y = y1; y <= y2; y++) {
        for(int32_t x = x1; x <= x2; x++) {
            /* Direct mode flushes a dirty area but passes the whole draw buffer. */
            size_t source_index = (size_t)y * source_stride + (size_t)x * 2u;
            size_t target_index = (size_t)y * host->stride + (size_t)x * 4u;
            uint16_t pixel;
            memcpy(&pixel, pixels + source_index, sizeof(pixel));
            rgb565_to_rgba(host->rgba + target_index, pixel);
        }
    }
    mark_dirty(host, x1, y1, x2, y2);
    lv_display_flush_ready(display);
}

#endif
static lv_obj_t *create_widget(int kind, lv_obj_t *parent)
{
    switch(kind) {
        case PREVIEW_WIDGET_LABEL: return lv_label_create(parent);
        case PREVIEW_WIDGET_BUTTON: return lv_button_create(parent);
        case PREVIEW_WIDGET_SPINBOX: return lv_spinbox_create(parent);
        case PREVIEW_WIDGET_LINE: return lv_line_create(parent);
        case PREVIEW_WIDGET_SPANGROUP: return lv_spangroup_create(parent);
        case PREVIEW_WIDGET_SLIDER: return lv_slider_create(parent);
#if LVGL_VERSION_MAJOR == 8
        case PREVIEW_WIDGET_IMAGE: {
            lv_obj_t *box = lv_obj_create(parent);
            lv_obj_remove_style_all(box);
            lv_obj_clear_flag(box, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
            return box;
        }
#else
        case PREVIEW_WIDGET_IMAGE: return lv_image_create(parent);
#endif
        case PREVIEW_WIDGET_CONTAINER:
        case PREVIEW_WIDGET_CUSTOM_CONTAINER:
        case PREVIEW_WIDGET_COMPONENT: return lv_obj_create(parent);
        case PREVIEW_WIDGET_SWITCH: return lv_switch_create(parent);
        case PREVIEW_WIDGET_CHECKBOX: return lv_checkbox_create(parent);
        case PREVIEW_WIDGET_BAR: return lv_bar_create(parent);
        case PREVIEW_WIDGET_ARC: return lv_arc_create(parent);
        case PREVIEW_WIDGET_DROPDOWN: return lv_dropdown_create(parent);
        case PREVIEW_WIDGET_ROLLER: return lv_roller_create(parent);
        case PREVIEW_WIDGET_TEXTAREA: return lv_textarea_create(parent);
        case PREVIEW_WIDGET_KEYBOARD: return lv_keyboard_create(parent);
        case PREVIEW_WIDGET_LIST: return lv_list_create(parent);
        case PREVIEW_WIDGET_TABLE: return lv_table_create(parent);
#if LVGL_VERSION_MAJOR == 8
        case PREVIEW_WIDGET_TABVIEW: return lv_tabview_create(parent, LV_DIR_TOP, 40);
#else
        case PREVIEW_WIDGET_TABVIEW: return lv_tabview_create(parent);
#endif
        case PREVIEW_WIDGET_TILEVIEW: return lv_tileview_create(parent);
        case PREVIEW_WIDGET_CHART: return lv_chart_create(parent);
#if LVGL_VERSION_MAJOR == 8
        case PREVIEW_WIDGET_METER: {
            lv_obj_t *meter = lv_meter_create(parent);
            if(meter) lv_meter_add_scale(meter);
            return meter;
        }
        case PREVIEW_WIDGET_SPINNER: return lv_spinner_create(parent, 1000, 60);
#else
        case PREVIEW_WIDGET_SCALE:
        case PREVIEW_WIDGET_METER: return lv_scale_create(parent);
        case PREVIEW_WIDGET_SPINNER: return lv_spinner_create(parent);
#endif
        case PREVIEW_WIDGET_LED: return lv_led_create(parent);
        default: return NULL;
    }
}

preview_host_t *preview_host_create(uint32_t width, uint32_t height)
{
    if(width == 0 || height == 0 || width > 4096 || height > 4096) return NULL;
    if(!g_lvgl_initialized) {
        lv_init();
        g_lvgl_initialized = true;
    }
    preview_host_t *host = (preview_host_t *)calloc(1, sizeof(*host));
    if(!host) return NULL;
    host->width = width;
    host->height = height;
    host->default_font_size = 14;
    host->default_font_family = 1;
    host->stride = width * 4u;
    host->buffer_bytes = (size_t)host->stride * height;
#if LVGL_VERSION_MAJOR == 8
    size_t draw_bytes = (size_t)width * height * sizeof(lv_color_t);
#else
    size_t draw_bytes = (size_t)lv_draw_buf_width_to_stride(width, LV_COLOR_FORMAT_RGB565) * height;
#endif
    host->draw_buffer = (uint8_t *)malloc(draw_bytes);
    host->rgba = (uint8_t *)calloc(1, host->buffer_bytes);
    if(!host->draw_buffer || !host->rgba) {
        preview_host_destroy(host);
        return NULL;
    }
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_init(&host->buffer, host->draw_buffer, NULL, width * height);
    lv_disp_drv_t *drv = &host->display_driver;
    lv_disp_drv_init(drv);
    drv->hor_res = width;
    drv->ver_res = height;
    drv->draw_buf = &host->buffer;
    drv->flush_cb = flush_cb;
    drv->user_data = host;
    host->display = lv_disp_drv_register(drv);
    if(!host->display) {
        preview_host_destroy(host);
        return NULL;
    }
    lv_disp_set_default(host->display);
#else
    host->display = lv_display_create((int32_t)width, (int32_t)height);
    if(!host->display) {
        preview_host_destroy(host);
        return NULL;
    }
    lv_display_set_default(host->display);
    lv_display_set_user_data(host->display, host);
    lv_display_set_color_format(host->display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(host->display, host->draw_buffer, NULL, (uint32_t)draw_bytes, LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(host->display, flush_cb);
#endif
    host->screen = lv_display_get_screen_active(host->display);
    if(host->screen) {
        lv_obj_set_style_text_font(host->screen, &lv_font_source_han_sans_sc_14_cjk, LV_PART_MAIN);
    }
    setup_input_devices(host);
    mark_dirty(host, 0, 0, (int32_t)width - 1, (int32_t)height - 1);
    return host;
}

void preview_host_destroy(preview_host_t *host)
{
    if(!host) return;
    for(unsigned i = 0; i < host->overlay_count; ++i) ui_overlay_dispose(&host->overlays[i]);
    free(host->overlays);
    for(uint32_t i = 0; i < host->object_count; i++) release_object_resource(&host->objects[i]);
    if(host->pointer_indev) lv_indev_delete(host->pointer_indev);
    if(host->keypad_indev) lv_indev_delete(host->keypad_indev);
    if(host->encoder_indev) lv_indev_delete(host->encoder_indev);
    if(host->input_group) lv_group_delete(host->input_group);
    if(host->display) lv_display_delete(host->display);
#if LVGL_VERSION_MAJOR == 8
    /* lv_disp_drv_register allocates this separately. In 8.4 removing the
     * display does not release the driver's software drawing context. */
    if(host->display_driver.draw_ctx) lv_mem_free(host->display_driver.draw_ctx);
#endif
    if(host->palette && --host->palette->refs == 0) {
        free(host->palette->colors);
        free(host->palette->slots);
        free(host->palette);
    }
    /* Defocus/style and object deletion callbacks can still measure text. */
    release_loaded_fonts(host);
    free(host->draw_buffer);
    free(host->rgba);
    free(host);
}

int preview_host_reset(preview_host_t *host, uint32_t generation)
{
    if(!host) return -1;
    host->generation = generation;
    for(uint32_t i = 0; i < host->object_count; i++) release_object_resource(&host->objects[i]);
    if(host->screen) lv_obj_clean(host->screen);
    memset(host->objects, 0, sizeof(host->objects));
    host->object_count = 0;
    host->highest_handle = 0;
    memset(host->transient, 0, sizeof(host->transient));
    host->event_head = 0;
    host->event_tail = 0;
#if LVGL_VERSION_MAJOR == 8
    host->explicit_focus_chain = false;
#endif
    host->pointer_pressed = false;
    host->keypad_pressed = false;
    host->keypad_key = 0;
    host->encoder_diff = 0;
    if(host->input_group) lv_group_remove_all_objs(host->input_group);
    memset(host->rgba, 0, host->buffer_bytes);
    host->default_font_size = 14;
    host->default_font_family = 1;
    if(host->screen) {
        lv_obj_set_style_text_font(host->screen, &lv_font_source_han_sans_sc_14_cjk, LV_PART_MAIN);
    }
    /* The surviving screen must release its inherited font reference too. */
    release_loaded_fonts(host);
    mark_dirty(host, 0, 0, (int32_t)host->width - 1, (int32_t)host->height - 1);
    return 0;
}

int preview_host_adopt_generation(preview_host_t *host, uint32_t generation)
{
    if(!host) return -1;
    host->generation = generation;
    return 0;
}

int preview_host_create_object(preview_host_t *host, uint32_t generation, uint32_t handle, int kind)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = allocate_object(host, handle, kind);
    if(!item) return -3;
    if(kind == PREVIEW_WIDGET_CONTAINER) {
        item->visual = lv_obj_create(host->screen);
        item->obj = lv_obj_create(host->screen);
        if(item->obj) {
            lv_obj_remove_style_all(item->obj);
            lv_obj_set_style_pad_all(item->obj, 0, LV_PART_MAIN);
            lv_obj_remove_flag(item->obj, LV_OBJ_FLAG_SCROLLABLE);
        }
    }
    else {
        item->obj = create_widget(kind, host->screen);
    }
    if(!item->obj || (kind == PREVIEW_WIDGET_CONTAINER && !item->visual)) {
        item->alive = false;
        return -4;
    }
#if LVGL_VERSION_MAJOR == 8
    if(kind == PREVIEW_WIDGET_CONTAINER) lv_obj_add_event_cb(item->obj, frame_follow_state_cb, LV_EVENT_ALL, item->visual);
#else
    if(kind == PREVIEW_WIDGET_CONTAINER) lv_obj_add_event_cb(item->obj, frame_follow_state_cb, LV_EVENT_STATE_CHANGED, item->visual);
#endif
    if(kind == PREVIEW_WIDGET_TABVIEW || kind == PREVIEW_WIDGET_TILEVIEW || kind == PREVIEW_WIDGET_KEYBOARD) {
        lv_obj_add_event_cb(item->obj, follow_parent_font_cb, LV_EVENT_STYLE_CHANGED, item);
    }
    if(kind == PREVIEW_WIDGET_DROPDOWN) lv_obj_add_event_cb(item->obj, dropdown_list_font_cb, LV_EVENT_READY, NULL);
    if(kind == PREVIEW_WIDGET_ARC) lv_obj_add_event_cb(item->obj, arc_value_label_cb, LV_EVENT_VALUE_CHANGED, item);
    if(kind == PREVIEW_WIDGET_COMPONENT) lv_obj_remove_flag(item->obj, LV_OBJ_FLAG_SCROLLABLE);
    if(kind == PREVIEW_WIDGET_BAR) lv_obj_remove_flag(item->obj, LV_OBJ_FLAG_CLICKABLE);
    if(kind == PREVIEW_WIDGET_LED) lv_led_off(item->obj);
    if(kind == PREVIEW_WIDGET_KEYBOARD) {
        lv_obj_add_flag(item->obj, LV_OBJ_FLAG_FLOATING);
        lv_obj_add_flag(item->obj, LV_OBJ_FLAG_HIDDEN);
    }
    bind_object_input(host, item);
    return 0;
}

int preview_host_attach(preview_host_t *host, uint32_t generation, uint32_t handle, uint32_t parent)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    preview_object_t *owner = parent ? find_object(host, parent) : NULL;
    if(!item || (parent && !owner)) return -5;
    lv_obj_t *parent_obj = owner ? owner->obj : host->screen;
    /* Tabview/tileview 的子控件应挂到内容页，而不是外壳本身。 */
    if(owner && owner->kind == PREVIEW_WIDGET_TABVIEW) {
        if(!owner->helper) owner->helper = lv_tabview_add_tab(owner->obj, "");
        if(!owner->helper) return -4;
        parent_obj = owner->helper;
    } else if(owner && owner->kind == PREVIEW_WIDGET_TILEVIEW) {
        if(!owner->helper) {
            owner->helper = lv_tileview_add_tile(
                owner->obj, 0, 0, (lv_dir_t)(LV_DIR_LEFT | LV_DIR_RIGHT | LV_DIR_TOP | LV_DIR_BOTTOM));
        }
        if(!owner->helper) return -4;
        parent_obj = owner->helper;
    }
    /* Reparent in the same stacking order as the exported C. LVGL 8 moves
     * even a same-parent attachment to the top, obscuring children if the
     * opaque frame is attached after its transparent content. */
    if(item->visual) lv_obj_set_parent(item->visual, parent_obj);
    lv_obj_set_parent(item->obj, parent_obj);
    if(item->kind == PREVIEW_WIDGET_TABVIEW || item->kind == PREVIEW_WIDGET_TILEVIEW || item->kind == PREVIEW_WIDGET_KEYBOARD) {
        follow_parent_font(item);
    }
    return 0;
}

static int32_t coordinate(int kind, float value, bool is_size)
{
    if(kind == PREVIEW_SIZE_PERCENT) return lv_pct((int32_t)value);
    if(kind == PREVIEW_SIZE_CONTENT || (kind == PREVIEW_SIZE_AUTO && is_size)) return LV_SIZE_CONTENT;
    if(kind == PREVIEW_SIZE_AUTO) return 0;
    return (int32_t)value;
}

int preview_host_set_geometry(preview_host_t *host, uint32_t generation, uint32_t handle,
                              int x_kind, float x, int y_kind, float y,
                              int w_kind, float w, int h_kind, float h)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    int32_t px = coordinate(x_kind, x, false);
    int32_t py = coordinate(y_kind, y, false);
    int32_t pw = coordinate(w_kind, w, true);
    int32_t ph = coordinate(h_kind, h, true);
    lv_obj_set_pos(item->obj, px, py);
    lv_obj_set_size(item->obj, pw, ph);
    if(item->visual) {
        lv_obj_set_pos(item->visual, px, py);
        lv_obj_set_size(item->visual, pw, ph);
    }
    if(item->kind == PREVIEW_WIDGET_KEYBOARD) {
        lv_obj_set_size(item->obj, LV_PCT(100), ph < 120 ? 120 : ph);
        lv_obj_align(item->obj, LV_ALIGN_BOTTOM_MID, 0, 0);
    }
    return 0;
}

static void set_font_if_changed(lv_obj_t *obj, const lv_font_t *font, lv_style_selector_t selector)
{
    lv_style_value_t previous;
    if(lv_obj_get_local_style_prop(obj, LV_STYLE_TEXT_FONT, &previous, selector) != LV_STYLE_RES_FOUND
       || previous.ptr != font) {
        lv_obj_set_style_text_font(obj, font, selector);
    }
}

static void set_label_text_if_changed(lv_obj_t *label, const char *text)
{
    const char *previous = lv_label_get_text(label);
    if(!previous || strcmp(previous, text) != 0) lv_label_set_text(label, text);
}

int preview_host_set_text(preview_host_t *host, uint32_t generation, uint32_t handle, const char *text, int role)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || !text) return -5;
    switch(item->kind) {
        case PREVIEW_WIDGET_LABEL: set_label_text_if_changed(item->obj, text); break;
        case PREVIEW_WIDGET_BUTTON:
        case PREVIEW_WIDGET_ARC:
            if(!item->helper) {
                item->helper = lv_label_create(item->obj);
                if(!item->helper) return -4;
                lv_obj_center(item->helper);
            }
            /* The label inherits the widget's font, as on the device. Role 3:
             * an arc without text shows its value and follows it. */
            item->value_label = item->kind == PREVIEW_WIDGET_ARC && role == 3;
            set_label_text_if_changed(item->helper, text);
            refresh_arc_value_label(item);
            break;
        case PREVIEW_WIDGET_CHECKBOX: lv_checkbox_set_text(item->obj, text); break;
        case PREVIEW_WIDGET_DROPDOWN: lv_dropdown_set_options(item->obj, text); break;
        case PREVIEW_WIDGET_ROLLER: lv_roller_set_options(item->obj, text, LV_ROLLER_MODE_NORMAL); break;
        case PREVIEW_WIDGET_TEXTAREA: lv_textarea_set_text(item->obj, text); break;
        case PREVIEW_WIDGET_LIST:
            /* DSL 偶发给 list 本体写 text：落入列表文本行。 */
            lv_list_add_text(item->obj, text);
            break;
        case PREVIEW_WIDGET_TABVIEW: {
            /* 已有默认空 tab 时改名；否则新建。内容页始终记在 helper。 */
            if(item->helper && lv_tabview_get_tab_count(item->obj) > 0) {
                lv_tabview_set_tab_text(item->obj, 0, text);
            } else {
                lv_obj_t *page = lv_tabview_add_tab(item->obj, text);
                if(!page) return -4;
                item->helper = page;
            }
            break;
        }
        case PREVIEW_WIDGET_TABLE:
            /* 简易预览：把整段文字放进 (0,0)。 */
            lv_table_set_cell_value(item->obj, 0, 0, text);
            break;
        default:
            return -6;
    }
    return 0;
}

int preview_host_set_value(preview_host_t *host, uint32_t generation, uint32_t handle, int minimum, int maximum, int value)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    switch(item->kind) {
        case PREVIEW_WIDGET_SPINBOX: lv_spinbox_set_value(item->obj, value); break;
        case PREVIEW_WIDGET_SLIDER:
            lv_slider_set_range(item->obj, minimum, maximum);
            lv_slider_set_value(item->obj, value, LV_ANIM_OFF);
            break;
        case PREVIEW_WIDGET_BAR:
            lv_bar_set_range(item->obj, minimum, maximum);
            lv_bar_set_value(item->obj, value, LV_ANIM_OFF);
            break;
        case PREVIEW_WIDGET_ARC:
            lv_arc_set_range(item->obj, minimum, maximum);
            lv_arc_set_value(item->obj, value);
            refresh_arc_value_label(item);
            break;
        case PREVIEW_WIDGET_DROPDOWN:
            if(lv_dropdown_get_option_count(item->obj)) lv_dropdown_set_selected(item->obj, LV_MAX(value, 0));
            break;
        case PREVIEW_WIDGET_ROLLER:
            if(lv_roller_get_option_count(item->obj)) lv_roller_set_selected(item->obj, LV_MAX(value, 0), LV_ANIM_OFF);
            break;
        case PREVIEW_WIDGET_TABVIEW:
            if(value >= 0 && (uint32_t)value < lv_tabview_get_tab_count(item->obj))
                lv_tabview_set_active(item->obj, (uint32_t)value, LV_ANIM_OFF);
            break;
        case PREVIEW_WIDGET_TILEVIEW: {
            lv_obj_t *tile = value >= 0 ? lv_obj_get_child(item->obj, value) : NULL;
            if(tile && lv_obj_check_type(tile, &lv_tileview_tile_class))
                lv_tileview_set_tile(item->obj, tile, LV_ANIM_OFF);
            break;
        }
        case PREVIEW_WIDGET_LED:
            /* Preview programs written before LEDs used set_state. */
            return preview_host_set_checked(host, generation, handle, value != 0);
        default: return -6;
    }
    return 0;
}

int preview_host_set_options(preview_host_t *host, uint32_t generation, uint32_t handle, const char *text)
{
    return preview_host_set_text(host, generation, handle, text, 0);
}

int preview_host_set_placeholder(preview_host_t *host, uint32_t generation, uint32_t handle, const char *text)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_TEXTAREA || !text) return -5;
    lv_textarea_set_placeholder_text(item->obj, text);
    return 0;
}

int preview_host_set_keyboard_target(preview_host_t *host, uint32_t generation, uint32_t handle, uint32_t target)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *keyboard = find_object(host, handle);
    preview_object_t *textarea = find_object(host, target);
    if(!keyboard || !textarea || keyboard->kind != PREVIEW_WIDGET_KEYBOARD || textarea->kind != PREVIEW_WIDGET_TEXTAREA) return -5;
    lv_keyboard_set_textarea(keyboard->obj, textarea->obj);
    return 0;
}

int preview_host_set_scrollable(preview_host_t *host, uint32_t generation, uint32_t handle, int scrollable)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    if(scrollable) lv_obj_add_flag(item->obj, LV_OBJ_FLAG_SCROLLABLE);
    else lv_obj_remove_flag(item->obj, LV_OBJ_FLAG_SCROLLABLE);
    return 0;
}

#if LVGL_VERSION_MAJOR == 8
static void resize_image(lv_event_t *e)
{
    lv_obj_t *box = lv_event_get_target(e);
    lv_obj_t *image = lv_obj_get_child(box, 0);
    if(!image) return;
    const lv_img_dsc_t *src = lv_img_get_src(image);
    if(!src || !src->header.w || !src->header.h) return;
    int32_t zx = lv_obj_get_content_width(box) * 256 / src->header.w;
    int32_t zy = lv_obj_get_content_height(box) * 256 / src->header.h;
    if(zx <= 0 || zy <= 0) return;
    int32_t zoom = lv_event_get_user_data(e) ? LV_MAX(zx, zy) : LV_MIN(zx, zy);
    lv_img_set_zoom(image, LV_CLAMP(1, zoom, UINT16_MAX));
}

static void set_image_align(lv_obj_t *obj, int align)
{
    lv_obj_t *box = lv_obj_get_parent(obj);
    lv_obj_center(obj);
    while(lv_obj_remove_event_cb(box, resize_image)) {}
    if(align == 0 || align == 2) {
        lv_obj_add_event_cb(box, resize_image, LV_EVENT_SIZE_CHANGED, (void *)(uintptr_t)(align == 2));
        lv_obj_add_event_cb(box, resize_image, LV_EVENT_REFRESH, (void *)(uintptr_t)(align == 2));
        lv_event_send(box, LV_EVENT_REFRESH, NULL);
    }
}

#else
static void set_image_align(lv_obj_t *obj, int align)
{
    static const lv_image_align_t aligns[] = {
        LV_IMAGE_ALIGN_CONTAIN, LV_IMAGE_ALIGN_STRETCH, LV_IMAGE_ALIGN_COVER, LV_IMAGE_ALIGN_CENTER
    };
    lv_image_set_inner_align(obj, (align >= 0 && align < 4) ? aligns[align] : LV_IMAGE_ALIGN_CONTAIN);
    if(align == 3) lv_image_set_scale(obj, LV_SCALE_NONE);
}

#endif
typedef enum {
    IMAGE_ARGB8888 = 0, IMAGE_AUTO = 1, IMAGE_RGB565 = 2, IMAGE_RGB565A8 = 3
} preview_image_format_t;

static int adopt_native_image(preview_object_t *item, uint32_t width, uint32_t height,
                             uint8_t *data, int align, preview_image_format_t format)
{
    release_object_resource(item);
    item->image_data = data;
#if LVGL_VERSION_MAJOR == 8
    (void)format;
    if(width > 2047 || height > 2047) { release_object_resource(item); return -5; }
    item->image_dsc.header.cf = LV_IMG_CF_TRUE_COLOR_ALPHA;
    item->image_dsc.header.w = width;
    item->image_dsc.header.h = height;
    item->image_dsc.data_size = width * height * 3u;
#else
    item->image_dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
    item->image_dsc.header.cf = format == IMAGE_RGB565A8 ? LV_COLOR_FORMAT_RGB565A8 :
                                format == IMAGE_RGB565 ? LV_COLOR_FORMAT_RGB565 : LV_COLOR_FORMAT_ARGB8888;
    item->image_dsc.header.w = width;
    item->image_dsc.header.h = height;
    item->image_dsc.header.stride = width * (format == IMAGE_ARGB8888 ? 4u : 2u);
    item->image_dsc.data_size = height * (item->image_dsc.header.stride +
                                         (format == IMAGE_RGB565A8 ? width : 0u));
#endif
    item->image_dsc.data = data;
#if LVGL_VERSION_MAJOR == 8
    item->helper = lv_img_create(item->obj);
    if(!item->helper) { release_object_resource(item); return -8; }
    lv_img_set_src(item->helper, &item->image_dsc);
    set_image_align(item->helper, align);
#else
    lv_image_set_src(item->obj, &item->image_dsc);
    set_image_align(item->obj, align);
#endif
    return 0;
}

static int set_image_rgba_format(preview_host_t *host, uint32_t generation, uint32_t handle,
                                 uint32_t width, uint32_t height, const uint8_t *rgba,
                                 uint32_t rgba_bytes, int align, preview_image_format_t format)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_IMAGE || !rgba || !width || !height
       || width > rgba_bytes / 4u / height) return -5;
#if LVGL_VERSION_MAJOR == 8
    /* v8 true-color alpha is a packed color followed by alpha, per pixel. */
    if(width > 2047 || height > 2047) return -5;
    const size_t required = (size_t)width * height * 3u;
    uint8_t *data = malloc(required);
    if(!data) return -8;
    for(size_t i = 0, src = 0; i < required; i += 3u, src += 4u) {
        lv_color_t color = lv_color_make(rgba[src], rgba[src + 1], rgba[src + 2]);
        memcpy(data + i, &color.full, sizeof(color.full));
        data[i + 2] = rgba[src + 3];
    }
#else
    const size_t count = (size_t)width * height;
    if(format == IMAGE_AUTO) {
        format = IMAGE_RGB565;
        for(size_t i = 0; i < count; ++i) {
            if(rgba[4u * i + 3u] != 255) { format = IMAGE_RGB565A8; break; }
        }
    }
    if(format > IMAGE_RGB565A8 || width > UINT16_MAX / (format == IMAGE_ARGB8888 ? 4u : 2u)
       || height > UINT16_MAX) return -5;
    if(format == IMAGE_RGB565 || format == IMAGE_RGB565A8) {
        /* Same layout as infrastructure/image_pixels.py. The alpha plane starts
         * after all color rows, including when the image has an odd width. */
        uint8_t *pixels = malloc(count * (format == IMAGE_RGB565A8 ? 3u : 2u));
        if(!pixels) return -8;
        for(size_t i = 0; i < count; ++i) {
            const uint8_t *p = rgba + 4u * i;
            pixels[2u * i] = (uint8_t)(((p[1] & 28u) << 3) | (p[2] >> 3));
            pixels[2u * i + 1u] = (uint8_t)((p[0] & 248u) | (p[1] >> 5));
            if(format == IMAGE_RGB565A8) pixels[2u * count + i] = p[3];
        }
        return adopt_native_image(item, width, height, pixels, align, format);
    }
    size_t required = count * 4u;
    uint8_t *data = malloc(required);
    if(!data) return -8;
    for(size_t i = 0; i < required; i += 4u) {
        data[i] = rgba[i + 2];
        data[i + 1] = rgba[i + 1];
        data[i + 2] = rgba[i];
        data[i + 3] = rgba[i + 3];
    }
#endif
    return adopt_native_image(item, width, height, data, align, format);
}

int preview_host_set_image_rgba(preview_host_t *host, uint32_t generation, uint32_t handle,
                                uint32_t width, uint32_t height, const uint8_t *rgba,
                                uint32_t rgba_bytes, int align)
{
    return set_image_rgba_format(host, generation, handle, width, height, rgba, rgba_bytes, align, IMAGE_ARGB8888);
}

static int set_image_png_format(preview_host_t *host, uint32_t generation, uint32_t handle,
                                const uint8_t *bytes, uint32_t byte_count, int align,
                                preview_image_format_t format)
{
    if(!current_generation(host, generation)) return -2;
    if(!bytes || byte_count == 0) return -5;
#if LVGL_VERSION_MAJOR == 8
    (void)format;
    unsigned char *decoded = NULL;
    unsigned width = 0, height = 0;
    unsigned err = lodepng_decode32(&decoded, &width, &height, bytes, byte_count);
    int result = -9;
    if(!err && decoded && width && height && width <= 2047 && height <= 2047) {
        result = preview_host_set_image_rgba(host, generation, handle, width, height,
                                             decoded, width * height * 4u, align);
    }
    if(decoded) lv_mem_free(decoded);
    return result;
#elif LV_USE_LODEPNG
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_IMAGE) return -5;
    /* LVGL 9.5's bundled lodepng returns an lv_draw_buf_t, NOT a byte
     * array. Only its data is RGBA; its header and allocator must survive. */
    unsigned char *decoded = NULL;
    unsigned width = 0, height = 0;
    unsigned err = lodepng_decode32(&decoded, &width, &height, bytes, byte_count);
    lv_draw_buf_t *buf = (lv_draw_buf_t *)decoded;
    if(err || !buf || !buf->data || !width || !height || width > buf->data_size / 4u / height) {
        if(buf) lv_draw_buf_destroy(buf);
        return -9;
    }
    uint8_t *pixels = buf->data;
    if(format != IMAGE_ARGB8888) {
        int rc = set_image_rgba_format(host, generation, handle, width, height, pixels, buf->data_size, align, format);
        lv_draw_buf_destroy(buf);
        return rc;
    }
    const size_t size = (size_t)width * height * 4u;
    for(size_t i = 0; i < size; i += 4u) {
        uint8_t red = pixels[i];
        pixels[i] = pixels[i + 2];
        pixels[i + 2] = red;
    }
    release_object_resource(item);
    item->png_buf = buf;
    lv_image_set_src(item->obj, buf);
    set_image_align(item->obj, align);
    return 0;
#else
    (void)handle;
    (void)align;
    (void)format;
    return -7;
#endif
}

int preview_host_set_image_png(preview_host_t *host, uint32_t generation, uint32_t handle,
                               const uint8_t *bytes, uint32_t byte_count, int align)
{
    return set_image_png_format(host, generation, handle, bytes, byte_count, align, IMAGE_ARGB8888);
}

int preview_host_set_image_gif(preview_host_t *host, uint32_t generation, uint32_t handle,
                               const uint8_t *bytes, uint32_t byte_count, int align)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_IMAGE || !bytes || byte_count == 0) return -5;
    uint8_t *data = (uint8_t *)malloc(byte_count);
    if(!data) return -8;
    memcpy(data, bytes, byte_count);
    release_object_resource(item);
    item->image_data = data;
#if LVGL_VERSION_MAJOR == 8
    item->image_dsc.header.cf = LV_IMG_CF_RAW;
#else
    item->image_dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
    item->image_dsc.header.cf = LV_COLOR_FORMAT_RAW;
#endif
    item->image_dsc.data_size = byte_count;
    item->image_dsc.data = data;
    item->helper = lv_gif_create(item->obj);
    if(!item->helper) {
        release_object_resource(item);
        return -8;
    }
    lv_gif_set_src(item->helper, &item->image_dsc);
    if(!lv_gif_is_loaded(item->helper)) {
        release_object_resource(item);
        return -9;
    }
#if LVGL_VERSION_MAJOR >= 9
    lv_obj_set_size(item->helper, lv_pct(100), lv_pct(100));
    lv_obj_center(item->helper);
#endif
    set_image_align(item->helper, align);
    return 0;
}

int preview_host_set_checked(preview_host_t *host, uint32_t generation, uint32_t handle, int checked)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    if(item->kind == PREVIEW_WIDGET_LED) {
        if(checked) lv_led_on(item->obj);
        else lv_led_off(item->obj);
        return 0;
    }
    if(item->kind != PREVIEW_WIDGET_SWITCH && item->kind != PREVIEW_WIDGET_CHECKBOX) return -5;
    if(checked) lv_obj_add_state(item->obj, LV_STATE_CHECKED);
    else lv_obj_remove_state(item->obj, LV_STATE_CHECKED);
    return 0;
}

/* PreviewProgram text_align values are lv_text_align_t codes, taken from
 * codegen.pipeline.TEXT_ALIGN_CODES; the build fails if LVGL reorders them. */
_Static_assert(LV_TEXT_ALIGN_AUTO == 0 && LV_TEXT_ALIGN_LEFT == 1 && LV_TEXT_ALIGN_CENTER == 2 && LV_TEXT_ALIGN_RIGHT == 3,
               "text_align codes must match codegen.pipeline.TEXT_ALIGN_CODES");

static lv_style_selector_t selector_from_ids(int part, int state)
{
    static const lv_style_selector_t parts[] = {
        LV_PART_MAIN, LV_PART_INDICATOR, LV_PART_KNOB, LV_PART_ITEMS,
        LV_PART_SELECTED, LV_PART_CURSOR, LV_PART_SCROLLBAR
    };
    static const lv_style_selector_t states[] = {
        LV_STATE_DEFAULT, LV_STATE_PRESSED, LV_STATE_FOCUSED,
        LV_STATE_CHECKED, LV_STATE_DISABLED, LV_STATE_EDITED
    };
    if(part < 0 || part >= (int)(sizeof(parts) / sizeof(parts[0]))) part = 0;
    if(state < 0 || state >= (int)(sizeof(states) / sizeof(states[0]))) state = 0;
    return parts[part] | states[state];
}

static const lv_font_t *builtin_font_for_size(int size, int family)
{
    if(family == 1) return size <= 15 ? &lv_font_source_han_sans_sc_14_cjk : &lv_font_source_han_sans_sc_16_cjk;
    if(size <= 9) return &lv_font_montserrat_8;
    if(size <= 11) return &lv_font_montserrat_10;
    if(size <= 13) return &lv_font_montserrat_12;
    if(size <= 15) return &lv_font_montserrat_14;
    if(size <= 17) return &lv_font_montserrat_16;
    if(size <= 19) return &lv_font_montserrat_18;
    if(size <= 21) return &lv_font_montserrat_20;
    if(size <= 23) return &lv_font_montserrat_22;
    if(size <= 25) return &lv_font_montserrat_24;
    if(size <= 27) return &lv_font_montserrat_26;
    if(size <= 29) return &lv_font_montserrat_28;
    if(size <= 31) return &lv_font_montserrat_30;
    if(size <= 33) return &lv_font_montserrat_32;
    if(size <= 35) return &lv_font_montserrat_34;
    if(size <= 37) return &lv_font_montserrat_36;
    if(size <= 39) return &lv_font_montserrat_38;
    if(size <= 41) return &lv_font_montserrat_40;
    if(size <= 43) return &lv_font_montserrat_42;
    if(size <= 45) return &lv_font_montserrat_44;
    if(size <= 47) return &lv_font_montserrat_46;
    return &lv_font_montserrat_48;
}

static const lv_font_t *loaded_font_for_size(const preview_host_t *host, int size, int family)
{
    const preview_font_slot_t *best = NULL;
    int best_delta = 0x7fffffff;
    for(uint32_t i = 0; i < host->font_count; i++) {
        const preview_font_slot_t *slot = &host->fonts[i];
        if(!slot->alive || !slot->font || slot->family != family) continue;
        int delta = slot->size - size;
        if(delta < 0) delta = -delta;
        if(delta < best_delta || (delta == best_delta && best && slot->size > best->size)) {
            best = slot;
            best_delta = delta;
        }
    }
    return best ? best->font : NULL;
}

/* family 0: Latin built-ins; 1: the project's CJK subset; 2+: named project
 * fonts (font_id), one family per font. A named font that is not loaded
 * falls back to the project subset, then to the built-in CJK font. */
static const lv_font_t *font_for_size(preview_host_t *host, int size, int family)
{
    if(host && family >= 1 && host->font_count) {
        const lv_font_t *font = loaded_font_for_size(host, size, family);
        if(!font && family >= 2) font = loaded_font_for_size(host, size, 1);
        /* 工程子集字优先；缺字时由 .fallback（紧凑 CJK）兜底。 */
        if(font) return font;
    }
    return builtin_font_for_size(size, family >= 1 ? 1 : 0);
}

int preview_host_set_default_font(preview_host_t *host, uint32_t generation, int size, int family)
{
    if(!current_generation(host, generation)) return -2;
    if(size < 8 || size > 128) return -5;
    host->default_font_size = size;
    host->default_font_family = family;
    /* Widgets without a font of their own inherit this one, as from the device's page root. */
    if(host->screen) set_font_if_changed(host->screen, font_for_size(host, size, family), LV_PART_MAIN);
    return 0;
}

int preview_host_load_font(preview_host_t *host, uint32_t generation, int size, int family,
                           const uint8_t *bytes, uint32_t byte_count)
{
    if(!current_generation(host, generation)) return -2;
    if(!bytes || byte_count == 0 || size < 8 || size > 128) return -5;
#if LVGL_VERSION_MAJOR == 8 || LV_USE_FS_MEMFS
    /* 替换同 size/family 的旧槽位，避免重复加载。 */
    for(uint32_t i = 0; i < host->font_count; i++) {
        preview_font_slot_t *slot = &host->fonts[i];
        if(slot->alive && slot->size == size && slot->family == family) {
            lv_font_t *font = lv_binfont_create_from_buffer((void *)bytes, byte_count);
            if(!font) return -4;
            font->fallback = (family >= 1)
                ? &lv_font_source_han_sans_sc_14_cjk
                : &lv_font_montserrat_14;
            /* Styles (including widget helpers and non-default states) retain
             * the font pointer. Replace its data in place before disposing of
             * the old allocation, so none of those references become stale. */
            lv_font_t previous = *slot->font;
            *slot->font = *font;
            *font = previous;
            lv_binfont_destroy(font);
            lv_obj_report_style_change(NULL);
            return 0;
        }
    }
    if(host->font_count >= PREVIEW_MAX_FONTS) return -3;
    lv_font_t *font = lv_binfont_create_from_buffer((void *)bytes, byte_count);
    if(!font) return -4;
    font->fallback = (family >= 1)
        ? &lv_font_source_han_sans_sc_14_cjk
        : &lv_font_montserrat_14;
    preview_font_slot_t *slot = &host->fonts[host->font_count++];
    memset(slot, 0, sizeof(*slot));
    slot->size = size;
    slot->family = family;
    slot->alive = true;
    slot->font = font;
    if(host->screen && family == host->default_font_family) {
        set_font_if_changed(host->screen, font_for_size(host, host->default_font_size, family), LV_PART_MAIN);
    }
    return 0;
#else
    (void)family;
    return -7;
#endif
}

static int apply_style_selector(preview_host_t *host, preview_object_t *item, lv_obj_t *obj,
                       int style_id, int value, uint32_t rgb, lv_style_selector_t selector)
{
    switch(style_id) {
        case PREVIEW_STYLE_BG_GRAD_COLOR: lv_obj_set_style_bg_grad_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_BG_GRAD_DIR: lv_obj_set_style_bg_grad_dir(obj, (lv_grad_dir_t)value, selector); break;
        case PREVIEW_STYLE_LINE_COLOR: lv_obj_set_style_line_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_LINE_WIDTH: lv_obj_set_style_line_width(obj, value, selector); break;
        case PREVIEW_STYLE_BG_COLOR: lv_obj_set_style_bg_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_TEXT_COLOR: lv_obj_set_style_text_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_BORDER_COLOR: lv_obj_set_style_border_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_OUTLINE_COLOR: lv_obj_set_style_outline_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_SHADOW_COLOR: lv_obj_set_style_shadow_color(obj, lv_color_hex(rgb), selector); break;
        case PREVIEW_STYLE_TRANSFORM_SCALE: lv_obj_set_style_transform_scale(obj, value, selector); break;
        case PREVIEW_STYLE_BORDER_WIDTH: lv_obj_set_style_border_width(obj, value, selector); break;
        case PREVIEW_STYLE_RADIUS: lv_obj_set_style_radius(obj, value, selector); break;
        case PREVIEW_STYLE_OPA: lv_obj_set_style_opa(obj, value, selector); break;
        case PREVIEW_STYLE_PAD_ALL: lv_obj_set_style_pad_all(obj, value, selector); break;
        case PREVIEW_STYLE_PAD_TOP: lv_obj_set_style_pad_top(obj, value, selector); break;
        case PREVIEW_STYLE_PAD_BOTTOM: lv_obj_set_style_pad_bottom(obj, value, selector); break;
        case PREVIEW_STYLE_PAD_LEFT: lv_obj_set_style_pad_left(obj, value, selector); break;
        case PREVIEW_STYLE_PAD_RIGHT: lv_obj_set_style_pad_right(obj, value, selector); break;
        case PREVIEW_STYLE_TEXT_ALIGN: lv_obj_set_style_text_align(obj, (lv_text_align_t)value, selector); break;
        case PREVIEW_STYLE_TEXT_LETTER_SPACE: lv_obj_set_style_text_letter_space(obj, value, selector); break;
        case PREVIEW_STYLE_TEXT_LINE_SPACE: lv_obj_set_style_text_line_space(obj, value, selector); break;
        case PREVIEW_STYLE_SHADOW_WIDTH: lv_obj_set_style_shadow_width(obj, value, selector); break;
        case PREVIEW_STYLE_SHADOW_OPA: lv_obj_set_style_shadow_opa(obj, value, selector); break;
        case PREVIEW_STYLE_OUTLINE_WIDTH: lv_obj_set_style_outline_width(obj, value, selector); break;
        case PREVIEW_STYLE_OUTLINE_OPA: lv_obj_set_style_outline_opa(obj, value, selector); break;
        case PREVIEW_STYLE_TRANSFORM_ROTATION: lv_obj_set_style_transform_rotation(obj, value, selector); break;
#if LVGL_VERSION_MAJOR == 8
        case PREVIEW_STYLE_TRANSFORM_SCALE_X:
        case PREVIEW_STYLE_TRANSFORM_SCALE_Y: lv_obj_set_style_transform_zoom(obj, value, selector); break;
#else
        case PREVIEW_STYLE_TRANSFORM_SCALE_X: lv_obj_set_style_transform_scale_x(obj, value, selector); break;
        case PREVIEW_STYLE_TRANSFORM_SCALE_Y: lv_obj_set_style_transform_scale_y(obj, value, selector); break;
#endif
        case PREVIEW_STYLE_FONT_SIZE:
        case PREVIEW_STYLE_FONT_FAMILY: {
            if(style_id == PREVIEW_STYLE_FONT_SIZE) item->font_size = value;
            else item->font_family = value;
            if(selector == (LV_PART_MAIN | LV_STATE_DEFAULT)) item->explicit_font = true;
            /* Children and helper labels inherit it, as on the device. A family
             * without a size follows the current page font, also when a retained
             * host replays this op after set_default_font changed. */
            int size = item->font_size ? item->font_size : host->default_font_size;
            set_font_if_changed(obj, font_for_size(host, size, item->font_family), selector);
            break;
        }
        case PREVIEW_STYLE_INDICATOR_COLOR: lv_obj_set_style_bg_color(item->obj, lv_color_hex(rgb), LV_PART_INDICATOR | (selector & LV_STATE_ANY)); break;
        case PREVIEW_STYLE_KNOB_COLOR: lv_obj_set_style_bg_color(item->obj, lv_color_hex(rgb), LV_PART_KNOB | (selector & LV_STATE_ANY)); break;
        default: return -7;
    }
    return 0;
}

static int apply_style(preview_host_t *host, preview_object_t *item, lv_obj_t *obj,
                       int style_id, int value, uint32_t rgb, lv_style_selector_t selector)
{
#if LVGL_VERSION_MAJOR == 8
    /* The 8.4 theme's FOCUS_KEY state outranks FOCUSED for keyboard and encoder input. */
    if(selector & LV_STATE_FOCUSED) {
        int rc = apply_style_selector(host, item, obj, style_id, value, rgb, selector | LV_STATE_FOCUS_KEY);
        if(rc) return rc;
    }
#endif
    return apply_style_selector(host, item, obj, style_id, value, rgb, selector);
}

int preview_host_set_style(preview_host_t *host, uint32_t generation, uint32_t handle,
                           int style_id, int value, uint32_t rgb, int part, int state)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || !item->obj) return -5;
    lv_style_selector_t selector = selector_from_ids(part, state);
    if(item->visual && part == 0) {
        int role = frame_style_role(style_id);
        if(role != FRAME_STYLE_CONTENT) {
            /* pad_all reaches only the frame, as on the device; the program leaves
             * out the per-side padding a later pad_all replaces (codegen.framed). */
            int rc = apply_style(host, item, item->visual, style_id, value, rgb, selector);
            if(rc || role == FRAME_STYLE_FRAME) return rc;
        }
    }
    return apply_style(host, item, item->obj, style_id, value, rgb, selector);
}

static lv_flex_flow_t flex_flow(int value)
{
    static const lv_flex_flow_t values[] = {
        LV_FLEX_FLOW_ROW, LV_FLEX_FLOW_ROW_WRAP, LV_FLEX_FLOW_ROW_REVERSE,
        LV_FLEX_FLOW_ROW_WRAP_REVERSE, LV_FLEX_FLOW_COLUMN, LV_FLEX_FLOW_COLUMN_WRAP,
        LV_FLEX_FLOW_COLUMN_REVERSE, LV_FLEX_FLOW_COLUMN_WRAP_REVERSE
    };
    return (value >= 0 && value < 8) ? values[value] : LV_FLEX_FLOW_ROW;
}

static lv_flex_align_t flex_align(int value)
{
    static const lv_flex_align_t values[] = {
        LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_CENTER,
        LV_FLEX_ALIGN_SPACE_EVENLY, LV_FLEX_ALIGN_SPACE_AROUND, LV_FLEX_ALIGN_SPACE_BETWEEN
    };
    return (value >= 0 && value < 6) ? values[value] : LV_FLEX_ALIGN_START;
}

int preview_host_configure_flex(preview_host_t *host, uint32_t generation, uint32_t handle,
                                int flow, int main_place, int cross_place, int track_place,
                                int row_gap, int column_gap)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    lv_obj_set_layout(item->obj, LV_LAYOUT_FLEX);
    lv_obj_set_flex_flow(item->obj, flex_flow(flow));
    lv_obj_set_flex_align(item->obj, flex_align(main_place), flex_align(cross_place), flex_align(track_place));
    lv_obj_set_style_pad_row(item->obj, row_gap, LV_PART_MAIN);
    lv_obj_set_style_pad_column(item->obj, column_gap, LV_PART_MAIN);
    return 0;
}

static int32_t grid_track(int32_t encoded)
{
    if(encoded == -1) return LV_GRID_CONTENT;
    if(encoded <= -1001) return LV_GRID_FR(-1000 - encoded);
    return encoded;
}

int preview_host_configure_grid(preview_host_t *host, uint32_t generation, uint32_t handle,
                                const int32_t *columns, uint32_t column_count,
                                const int32_t *rows, uint32_t row_count,
                                int column_gap, int row_gap)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || !columns || !rows || column_count > PREVIEW_MAX_GRID_TRACKS || row_count > PREVIEW_MAX_GRID_TRACKS) return -5;
    for(uint32_t i = 0; i < column_count; i++) item->columns[i] = grid_track(columns[i]);
    for(uint32_t i = 0; i < row_count; i++) item->rows[i] = grid_track(rows[i]);
    item->columns[column_count] = LV_GRID_TEMPLATE_LAST;
    item->rows[row_count] = LV_GRID_TEMPLATE_LAST;
    lv_obj_set_grid_dsc_array(item->obj, item->columns, item->rows);
    lv_obj_set_style_pad_column(item->obj, column_gap, LV_PART_MAIN);
    lv_obj_set_style_pad_row(item->obj, row_gap, LV_PART_MAIN);
    return 0;
}

static lv_grid_align_t grid_align(int value)
{
    static const lv_grid_align_t values[] = {
        LV_GRID_ALIGN_START, LV_GRID_ALIGN_END, LV_GRID_ALIGN_CENTER, LV_GRID_ALIGN_STRETCH,
        LV_GRID_ALIGN_SPACE_EVENLY, LV_GRID_ALIGN_SPACE_AROUND, LV_GRID_ALIGN_SPACE_BETWEEN
    };
    return (value >= 0 && value < 7) ? values[value] : LV_GRID_ALIGN_STRETCH;
}

int preview_host_set_grid_cell(preview_host_t *host, uint32_t generation, uint32_t handle,
                               int column, int row, int column_span, int row_span,
                               int x_align, int y_align)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    lv_obj_set_grid_cell(item->obj, grid_align(x_align), column, column_span, grid_align(y_align), row, row_span);
    if(item->visual) lv_obj_set_grid_cell(item->visual, grid_align(x_align), column, column_span, grid_align(y_align), row, row_span);
    return 0;
}

int preview_host_set_visible(preview_host_t *host, uint32_t generation, uint32_t handle, int visible)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    if(visible) {
        lv_obj_remove_flag(item->obj, LV_OBJ_FLAG_HIDDEN);
        if(item->visual) lv_obj_remove_flag(item->visual, LV_OBJ_FLAG_HIDDEN);
    }
    else {
        lv_obj_add_flag(item->obj, LV_OBJ_FLAG_HIDDEN);
        if(item->visual) lv_obj_add_flag(item->visual, LV_OBJ_FLAG_HIDDEN);
    }
    return 0;
}

int preview_host_delete_object(preview_host_t *host, uint32_t generation, uint32_t handle)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    /* An animated image's helper is a child of obj. Detach it first. */
    release_object_resource(item);
    if(item->obj && lv_obj_is_valid(item->obj)) lv_obj_delete(item->obj);
    if(item->visual && lv_obj_is_valid(item->visual)) lv_obj_delete(item->visual);
    item->alive = false;
    item->obj = NULL;
    item->visual = NULL;
    return 0;
}

static void update_preview_layout(preview_host_t *host)
{
    lv_obj_update_layout(host->screen);
    if(host->batch_invalidation) {
        lv_obj_set_scrollbar_mode(host->screen, host->rebuild_scrollbar_mode);
    }
}

int preview_host_commit(preview_host_t *host, uint32_t generation)
{
    if(!current_generation(host, generation)) return -2;
    update_preview_layout(host);
    if(host->batch_invalidation) {
        host->batch_invalidation = false;
        lv_display_enable_invalidation(host->display, true);
        lv_obj_invalidate(host->screen);
    }
    lv_refr_now(host->display);
    return 0;
}

void preview_host_tick(preview_host_t *host, uint32_t elapsed_ms)
{
    if(!host) return;
    lv_tick_inc(elapsed_ms);
    lv_timer_handler();
}

bool preview_host_take_dirty(preview_host_t *host)
{
    if(!host) return false;
    bool dirty = host->dirty;
    host->dirty = false;
    return dirty;
}

int32_t preview_host_dirty_x(const preview_host_t *host) { return host ? host->dirty_x1 : 0; }
int32_t preview_host_dirty_y(const preview_host_t *host) { return host ? host->dirty_y1 : 0; }
int32_t preview_host_dirty_width(const preview_host_t *host)
{
    return host && host->dirty_x2 >= host->dirty_x1 ? host->dirty_x2 - host->dirty_x1 + 1 : 0;
}
int32_t preview_host_dirty_height(const preview_host_t *host)
{
    return host && host->dirty_y2 >= host->dirty_y1 ? host->dirty_y2 - host->dirty_y1 + 1 : 0;
}

uint32_t preview_host_width(const preview_host_t *host) { return host ? host->width : 0; }
uint32_t preview_host_height(const preview_host_t *host) { return host ? host->height : 0; }
uint32_t preview_host_stride(const preview_host_t *host) { return host ? host->stride : 0; }
const uint8_t *preview_host_rgba(const preview_host_t *host) { return host ? host->rgba : NULL; }

bool preview_host_get_coords(preview_host_t *host, uint32_t handle, int32_t *x, int32_t *y, int32_t *w, int32_t *h)
{
    preview_object_t *item = find_object(host, handle);
    if(!item || !item->obj) return false;
    lv_area_t area;
    lv_obj_get_coords(item->visual ? item->visual : item->obj, &area);
    if(x) *x = area.x1;
    if(y) *y = area.y1;
    if(w) *w = area.x2 - area.x1 + 1;
    if(h) *h = area.y2 - area.y1 + 1;
    return true;
}

void preview_host_set_pointer(preview_host_t *host, int32_t x, int32_t y, int pressed)
{
    if(!host) return;
    if(x < 0) x = 0;
    if(y < 0) y = 0;
    if(host->width && (uint32_t)x >= host->width) x = (int32_t)host->width - 1;
    if(host->height && (uint32_t)y >= host->height) y = (int32_t)host->height - 1;
#if LVGL_VERSION_MAJOR == 8
    if(pressed > 0) ensure_default_focus_group(host);
#endif
    host->pointer_x = x;
    host->pointer_y = y;
    /* A cancelled browser gesture must produce PRESS_LOST, not a click. */
    if(pressed < 0 && host->pointer_indev && host->pointer_pressed) lv_indev_wait_release(host->pointer_indev);
    host->pointer_pressed = pressed > 0;
}

void preview_host_set_key(preview_host_t *host, uint32_t key, int pressed)
{
    if(!host) return;
#if LVGL_VERSION_MAJOR == 8
    if(pressed > 0) ensure_default_focus_group(host);
#endif
    host->keypad_key = key;
    if(pressed < 0 && host->keypad_indev && host->keypad_pressed) {
        lv_obj_t *focused = lv_group_get_focused(lv_indev_get_group(host->keypad_indev));
        if(focused) lv_obj_remove_state(focused, LV_STATE_PRESSED);
        lv_indev_wait_release(host->keypad_indev);
    }
    host->keypad_pressed = pressed > 0;
}

void preview_host_add_wheel(preview_host_t *host, int32_t diff)
{
    if(!host || diff == 0) return;
#if LVGL_VERSION_MAJOR == 8
    ensure_default_focus_group(host);
#endif
    host->encoder_diff += diff;
}

int preview_host_poll_event(preview_host_t *host, uint32_t *generation, uint32_t *handle, int32_t *code, int32_t *value)
{
    if(!host || host->event_head == host->event_tail) return 0;
    preview_event_t *slot = &host->events[host->event_head];
    host->event_head = (host->event_head + 1u) % PREVIEW_MAX_EVENTS;
    if(generation) *generation = slot->generation;
    if(handle) *handle = slot->handle;
    if(code) *code = slot->code;
    if(value) *value = slot->value;
    return 1;
}

int preview_host_get_value(preview_host_t *host, uint32_t handle)
{
    preview_object_t *item = find_object(host, handle);
    return item ? (int)read_widget_value(item) : 0;
}

int preview_host_get_text(preview_host_t *host, uint32_t handle, char *output, uint32_t output_capacity)
{
    preview_object_t *item = find_object(host, handle);
    if(!item || !item->obj || item->kind != PREVIEW_WIDGET_TEXTAREA) return -1;
    const char *text = lv_textarea_get_text(item->obj);
    if(!text) text = "";
    size_t length = strlen(text);
    if(output && output_capacity > 0) {
        size_t copied = length < (size_t)(output_capacity - 1u) ? length : (size_t)(output_capacity - 1u);
        memcpy(output, text, copied);
        output[copied] = '\0';
    }
    return length > INT32_MAX ? INT32_MAX : (int)length;
}

uint32_t preview_host_object_count(const preview_host_t *host)
{
    if(!host) return 0;
    uint32_t count = 0;
    for(uint32_t i = 0; i < host->object_count; i++) {
        if(host->objects[i].alive) count++;
    }
    return count;
}

uint32_t preview_host_buffer_bytes(const preview_host_t *host)
{
    return host ? (uint32_t)host->buffer_bytes : 0;
}

static preview_transient_t *find_transient(preview_host_t *host, uint32_t handle)
{
    if(!host || handle == 0) return NULL;
    for(uint32_t i = 0; i < PREVIEW_MAX_TRANSIENT; i++) {
        if(host->transient[i].active && host->transient[i].handle == handle) return &host->transient[i];
    }
    return NULL;
}

static preview_transient_t *alloc_transient(preview_host_t *host, uint32_t handle)
{
    preview_transient_t *existing = find_transient(host, handle);
    if(existing) return existing;
    for(uint32_t i = 0; i < PREVIEW_MAX_TRANSIENT; i++) {
        if(!host->transient[i].active) {
            host->transient[i].handle = handle;
            host->transient[i].active = true;
            return &host->transient[i];
        }
    }
    return NULL;
}

static void clear_transient(preview_transient_t *slot)
{
    if(!slot) return;
    slot->active = false;
    slot->handle = 0;
    slot->x = slot->y = slot->w = slot->h = 0;
}

int preview_host_begin_transient_edit(preview_host_t *host, uint32_t generation, uint32_t handle)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item) return -5;
    preview_transient_t *slot = alloc_transient(host, handle);
    if(!slot) return -7;
    if(!preview_host_get_coords(host, handle, &slot->x, &slot->y, &slot->w, &slot->h)) return -5;
    return 0;
}

int preview_host_set_transient_geometry(preview_host_t *host, uint32_t generation, uint32_t handle,
                                        int x_kind, float x, int y_kind, float y,
                                        int w_kind, float w, int h_kind, float h)
{
    if(!find_transient(host, handle)) return -6;
    return preview_host_set_geometry(host, generation, handle, x_kind, x, y_kind, y, w_kind, w, h_kind, h);
}

int preview_host_set_transient_property(preview_host_t *host, uint32_t generation, uint32_t handle,
                                        int style_id, int value, uint32_t rgb, int part, int state)
{
    /* 热样式不改变 generation；无需 begin，允许属性面板直接乐观预览。 */
    return preview_host_set_style(host, generation, handle, style_id, value, rgb, part, state);
}

int preview_host_set_transient_visible(preview_host_t *host, uint32_t generation, uint32_t handle, int visible)
{
    return preview_host_set_visible(host, generation, handle, visible);
}

int preview_host_set_transient_checked(preview_host_t *host, uint32_t generation, uint32_t handle, int checked)
{
    return preview_host_set_checked(host, generation, handle, checked);
}

int preview_host_commit_transient_edit(preview_host_t *host, uint32_t generation, uint32_t handle)
{
    if(!current_generation(host, generation)) return -2;
    preview_transient_t *slot = find_transient(host, handle);
    if(!slot) return -6;
    clear_transient(slot);
    return 0;
}

int preview_host_rollback_transient_edit(preview_host_t *host, uint32_t generation, uint32_t handle)
{
    if(!current_generation(host, generation)) return -2;
    preview_transient_t *slot = find_transient(host, handle);
    if(!slot) return -6;
    int rc = preview_host_set_geometry(
        host, generation, handle,
        PREVIEW_SIZE_PX, (float)slot->x,
        PREVIEW_SIZE_PX, (float)slot->y,
        PREVIEW_SIZE_PX, (float)slot->w,
        PREVIEW_SIZE_PX, (float)slot->h
    );
    clear_transient(slot);
    return rc;
}

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#if LVGL_VERSION_MAJOR >= 9
#include "core/lv_refr_private.h"
#endif

#define EXPORT EMSCRIPTEN_KEEPALIVE
#else
#define EXPORT
#endif
#include "presentation_exports.h"
#ifdef __EMSCRIPTEN__
EXPORT int js_preview_lvgl_version(void)
{
    return LVGL_VERSION_MAJOR * 10000 + LVGL_VERSION_MINOR * 100 + LVGL_VERSION_PATCH;
}
EXPORT int js_preview_color_depth(void) { return LV_COLOR_DEPTH; }
EXPORT preview_host_t *js_preview_host_create(uint32_t w, uint32_t h) { return preview_host_create(w, h); }
EXPORT void js_preview_host_destroy(preview_host_t *h) { preview_host_destroy(h); }
EXPORT void js_preview_host_begin_rebuild(preview_host_t *host)
{
    if(!host || host->batch_invalidation) return;
    host->batch_invalidation = true;
    lv_display_enable_invalidation(host->display, false);
    // Root geometry changes otherwise rescan every sibling for each child.
    // Defer only the scrollbar calculation; keep scrolling and final pixels unchanged.
    host->rebuild_scrollbar_mode = lv_obj_get_scrollbar_mode(host->screen);
    lv_obj_set_scrollbar_mode(host->screen, LV_SCROLLBAR_MODE_OFF);
}

/* Only for a suspended candidate. Layout and animation must describe one
 * frame across all bands; the caller publishes it after the last band. */
EXPORT int js_preview_host_render_band(preview_host_t *host, uint32_t generation, uint32_t y, uint32_t rows)
{
    if(!current_generation(host, generation)) return -2;
    if(!host->batch_invalidation || y >= host->height || rows == 0 || rows > host->height - y) return -6;
#if LVGL_VERSION_MAJOR == 8
    if(y + rows == host->height) return preview_host_commit(host, generation);
#else
    if(y == 0) {
        update_preview_layout(host);
        lv_anim_refr_now();
    }

    lv_display_t *display = host->display;
    lv_display_enable_invalidation(display, true);
    // LVGL 9.5 has no public API to clear the full-screen invalidation queued at display creation.
    if(y == 0) lv_inv_area(display, NULL);
    lv_area_t band = {0, (int32_t)y, (int32_t)host->width - 1, (int32_t)(y + rows) - 1};
    lv_result_t result = lv_inv_area(display, &band);
    lv_display_enable_invalidation(display, false);
    if(result != LV_RESULT_OK) return -6;
    lv_display_refr_timer(lv_display_get_refr_timer(display));
    if(y + rows == host->height) {
        host->batch_invalidation = false;
        lv_display_enable_invalidation(display, true);
    }
#endif
    return 0;
}
EXPORT int js_preview_host_reset(preview_host_t *h, uint32_t g) { return preview_host_reset(h, g); }
EXPORT int js_preview_host_enter(preview_host_t *h, uint32_t g, uint32_t id, int kind, uint32_t ms)
{
    if(!current_generation(h, g)) return -2;
    preview_object_t *item = find_object(h, id);
    if(!item) return -5;
    ui_object_enter(item->obj, kind, ms, 24);
    if(item->visual) ui_object_enter(item->visual, kind, ms, 24);
    return 0;
}
EXPORT int js_preview_host_transition(preview_host_t *h, preview_host_t *previous, int kind, uint32_t ms)
{
    if(!h || !previous || kind < UI_FADE || kind > UI_OVER_RIGHT) return -6;
    lv_display_set_default(h->display);
    /* The previous host may itself be mid-transition. Its direct draw buffer
     * is the last composited frame, including the outgoing screen. */
    /* The framebuffer includes the global bars. A page-only snapshot keeps
     * their pixels from moving a second time in the outgoing transition. */
#if LVGL_VERSION_MAJOR == 8
    lv_obj_t *layer = ui_motion_image_layer(lv_snapshot_take(previous->screen, LV_IMG_CF_TRUE_COLOR_ALPHA));
#else
    lv_obj_t *layer = ui_motion_image_layer(h->overlay_count ?
        lv_snapshot_take(previous->screen, LV_COLOR_FORMAT_ARGB8888) :
        lv_draw_buf_dup(lv_display_get_buf_active(previous->display)));
#endif
    ui_motion_present(layer, h->screen, kind, ms);
    return 0;
}
EXPORT int js_preview_host_ease_value(preview_host_t *h, uint32_t g, uint32_t id, int low, int high, int value, uint32_t ms)
{
    if(!current_generation(h, g)) return -2;
    preview_object_t *item = find_object(h, id);
    if(!item || (item->kind != PREVIEW_WIDGET_SLIDER && item->kind != PREVIEW_WIDGET_BAR)) return -6;
    lv_obj_set_style_anim_duration(item->obj, ms, LV_PART_MAIN);
    lv_bar_set_range(item->obj, low, high);
    lv_bar_set_value(item->obj, value, LV_ANIM_ON);
    return 0;
}
EXPORT int js_preview_host_adopt_generation(preview_host_t *h, uint32_t g) { return preview_host_adopt_generation(h, g); }
EXPORT int js_preview_host_create_object(preview_host_t *h, uint32_t g, uint32_t id, int k, int plain_root)
{
    int rc = preview_host_create_object(h, g, id, k);
    if(rc == 0 && plain_root) {
        preview_object_t *item = find_object(h, id);
        lv_obj_remove_style_all(item->obj);
        if(item->visual) lv_obj_remove_style_all(item->visual);
    }
    return rc;
}
EXPORT int js_preview_host_attach(preview_host_t *h, uint32_t g, uint32_t id, uint32_t p) { return preview_host_attach(h, g, id, p); }
EXPORT int js_preview_host_set_geometry(preview_host_t *h, uint32_t g, uint32_t id, int xk, float x, int yk, float y, int wk, float w, int hk, float he) { return preview_host_set_geometry(h, g, id, xk, x, yk, y, wk, w, hk, he); }
EXPORT int js_preview_host_set_text(preview_host_t *h, uint32_t g, uint32_t id, const char *t, int r) { return preview_host_set_text(h, g, id, t, r); }
EXPORT int js_preview_host_set_chart_series(preview_host_t *h, uint32_t g, uint32_t id, const int32_t *samples, uint32_t count, uint32_t rgb, int32_t min, int32_t max, unsigned slot)
{
    if (slot && (!h->palette || slot > h->palette->count)) return -5;
    if (slot) rgb = lv_color_to_u32(h->palette->slots[slot-1].props[0].value.color);
    int rc = preview_host_set_chart_series(h, g, id, samples, count, rgb, min, max);
    if (rc == 0) find_object(h, id)->chart_color_slot = slot;
    return rc;
}
EXPORT int js_preview_host_set_tab(preview_host_t *h, uint32_t g, uint32_t id, uint32_t index, const char *title) { return preview_host_set_tab(h, g, id, index, title); }
EXPORT int js_preview_host_set_table_size(preview_host_t *h, uint32_t g, uint32_t id, uint32_t rows, uint32_t cols, int32_t width) { return preview_host_set_table_size(h, g, id, rows, cols, width); }
EXPORT int js_preview_host_set_table_cell(preview_host_t *h, uint32_t g, uint32_t id, uint32_t row, uint32_t col, const char *text) { return preview_host_set_table_cell(h, g, id, row, col, text); }
#endif

int preview_host_set_chart_series(preview_host_t *host, uint32_t generation, uint32_t handle,
                                  const int32_t *samples, uint32_t count, uint32_t rgb,
                                  int32_t minimum, int32_t maximum)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_CHART || !samples || count < 2 || count > 65535 || minimum >= maximum) return -5;
    lv_chart_set_type(item->obj, LV_CHART_TYPE_LINE);
    lv_chart_set_point_count(item->obj, count);
    lv_chart_set_axis_range(item->obj, LV_CHART_AXIS_PRIMARY_Y, minimum, maximum);
    lv_chart_series_t *series = lv_chart_get_series_next(item->obj, NULL);
    if(series) lv_chart_set_series_color(item->obj, series, lv_color_hex(rgb));
    else series = lv_chart_add_series(item->obj, lv_color_hex(rgb), LV_CHART_AXIS_PRIMARY_Y);
    if(!series) return -4;
#if LVGL_VERSION_MAJOR == 8
    for(uint32_t i = 0; i < count; ++i) lv_chart_set_value_by_id(item->obj, series, i, samples[i]);
#else
    lv_chart_set_series_values(item->obj, series, samples, count);
#endif
    return 0;
}

int preview_host_set_tab(preview_host_t *host, uint32_t generation, uint32_t handle,
                         uint32_t index, const char *title)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_TABVIEW || !title) return -5;
    uint32_t count = lv_tabview_get_tab_count(item->obj);
    if(index < count) lv_tabview_set_tab_text(item->obj, index, title);
    else if(index == count) {
        lv_obj_t *page = lv_tabview_add_tab(item->obj, title);
        if(!page) return -4;
        if(index == 0) item->helper = page;
    }
    else return -5;
    return 0;
}

int preview_host_set_table_size(preview_host_t *host, uint32_t generation, uint32_t handle,
                                uint32_t rows, uint32_t columns, int32_t width)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_TABLE || !columns || !rows || rows > 65535 / columns) return -5;
    if(rows < lv_table_get_row_count(item->obj)) lv_table_set_row_count(item->obj, rows);
    lv_table_set_column_count(item->obj, columns);
    lv_table_set_row_count(item->obj, rows);
    if(width <= 0) width = LV_DPI_DEF;
    for(uint32_t col = 0; col < columns; col++) {
        if(lv_table_get_column_width(item->obj, col) != width) lv_table_set_column_width(item->obj, col, width);
    }
    return 0;
}

int preview_host_set_table_cell(preview_host_t *host, uint32_t generation, uint32_t handle,
                                uint32_t row, uint32_t col, const char *text)
{
    if(!current_generation(host, generation)) return -2;
    preview_object_t *item = find_object(host, handle);
    if(!item || item->kind != PREVIEW_WIDGET_TABLE || !text) return -5;
    const char *previous = lv_table_get_cell_value(item->obj, row, col);
    if(!previous || strcmp(previous, text) != 0) lv_table_set_cell_value(item->obj, row, col, text);
    return 0;
}
#ifdef __EMSCRIPTEN__
EXPORT int js_preview_host_set_value(preview_host_t *h, uint32_t g, uint32_t id, int mn, int mx, int v) { return preview_host_set_value(h, g, id, mn, mx, v); }
EXPORT int js_preview_host_set_options(preview_host_t *h, uint32_t g, uint32_t id, const char *t) { return preview_host_set_options(h, g, id, t); }
EXPORT int js_preview_host_set_placeholder(preview_host_t *h, uint32_t g, uint32_t id, const char *t) { return preview_host_set_placeholder(h, g, id, t); }
EXPORT int js_preview_host_set_keyboard_target(preview_host_t *h, uint32_t g, uint32_t id, uint32_t t) { return preview_host_set_keyboard_target(h, g, id, t); }
EXPORT int js_preview_host_set_scrollable(preview_host_t *h, uint32_t g, uint32_t id, int v) { return preview_host_set_scrollable(h, g, id, v); }
static int apply_image_scale(preview_host_t *host, uint32_t id, int rc, int scale)
{
    if(rc == 0 && scale > 0 && scale != LV_SCALE_NONE) {
        preview_object_t *item = find_object(host, id);
        lv_image_set_scale(item->helper ? item->helper : item->obj, scale);
    }
    return rc;
}
EXPORT int js_preview_host_set_image_rgba(preview_host_t *h, uint32_t g, uint32_t id, uint32_t w, uint32_t he, const uint8_t *p, uint32_t n, int a, int scale, int format) {
    return apply_image_scale(h, id, set_image_rgba_format(h, g, id, w, he, p, n, a, format), scale);
}
EXPORT int js_preview_host_set_image_gif(preview_host_t *h, uint32_t g, uint32_t id, const uint8_t *p, uint32_t n, int a, int scale, int first_frame) {
    int rc = preview_host_set_image_gif(h, g, id, p, n, a);
#if LVGL_VERSION_MAJOR == 8
    if(!rc && first_frame) {
        lv_gif_t *gif = (lv_gif_t *)find_object(h, id)->helper;
        lv_timer_pause(gif->timer);
    }
#else
    (void)first_frame;
#endif
    return apply_image_scale(h, id, rc, scale);
}
EXPORT int js_preview_host_set_image_png(preview_host_t *h, uint32_t g, uint32_t id, const uint8_t *p, uint32_t n, int a, int scale, int format) {
    return apply_image_scale(h, id, set_image_png_format(h, g, id, p, n, a, format), scale);
}
EXPORT int js_preview_host_load_font(preview_host_t *h, uint32_t g, int size, int family, const uint8_t *p, uint32_t n) { return preview_host_load_font(h, g, size, family, p, n); }
EXPORT int js_preview_host_set_default_font(preview_host_t *h, uint32_t g, int size, int family) { return preview_host_set_default_font(h, g, size, family); }
EXPORT int js_preview_host_set_checked(preview_host_t *h, uint32_t g, uint32_t id, int v) { return preview_host_set_checked(h, g, id, v); }
EXPORT int js_preview_host_set_style(preview_host_t *h, uint32_t g, uint32_t id, int s, int v, uint32_t rgb, int p, int st) { return preview_host_set_style(h, g, id, s, v, rgb, p, st); }
EXPORT int js_preview_host_configure_flex(preview_host_t *h, uint32_t g, uint32_t id, int f, int m, int c, int t, int rg, int cg) { return preview_host_configure_flex(h, g, id, f, m, c, t, rg, cg); }
EXPORT int js_preview_host_configure_grid(preview_host_t *h, uint32_t g, uint32_t id, const int32_t *c, uint32_t cn, const int32_t *r, uint32_t rn, int cg, int rg) { return preview_host_configure_grid(h, g, id, c, cn, r, rn, cg, rg); }
EXPORT int js_preview_host_set_grid_cell(preview_host_t *h, uint32_t g, uint32_t id, int c, int r, int cs, int rs, int xa, int ya) { return preview_host_set_grid_cell(h, g, id, c, r, cs, rs, xa, ya); }
EXPORT int js_preview_host_set_visible(preview_host_t *h, uint32_t g, uint32_t id, int v) { return preview_host_set_visible(h, g, id, v); }
EXPORT int js_preview_host_delete_object(preview_host_t *h, uint32_t g, uint32_t id) { return preview_host_delete_object(h, g, id); }
EXPORT int js_preview_host_commit(preview_host_t *h, uint32_t g) { return preview_host_commit(h, g); }
EXPORT int js_preview_host_begin_transient_edit(preview_host_t *h, uint32_t g, uint32_t id) { return preview_host_begin_transient_edit(h, g, id); }
EXPORT int js_preview_host_set_transient_geometry(preview_host_t *h, uint32_t g, uint32_t id, int xk, float x, int yk, float y, int wk, float w, int hk, float he) { return preview_host_set_transient_geometry(h, g, id, xk, x, yk, y, wk, w, hk, he); }
EXPORT int js_preview_host_set_transient_property(preview_host_t *h, uint32_t g, uint32_t id, int s, int v, uint32_t rgb, int p, int st) { return preview_host_set_transient_property(h, g, id, s, v, rgb, p, st); }
EXPORT int js_preview_host_set_transient_visible(preview_host_t *h, uint32_t g, uint32_t id, int v) { return preview_host_set_transient_visible(h, g, id, v); }
EXPORT int js_preview_host_set_transient_checked(preview_host_t *h, uint32_t g, uint32_t id, int v) { return preview_host_set_transient_checked(h, g, id, v); }
EXPORT int js_preview_host_commit_transient_edit(preview_host_t *h, uint32_t g, uint32_t id) { return preview_host_commit_transient_edit(h, g, id); }
EXPORT int js_preview_host_rollback_transient_edit(preview_host_t *h, uint32_t g, uint32_t id) { return preview_host_rollback_transient_edit(h, g, id); }
EXPORT int js_preview_host_object_count(preview_host_t *h) { return (int)preview_host_object_count(h); }
EXPORT int js_preview_host_buffer_bytes(preview_host_t *h) { return (int)preview_host_buffer_bytes(h); }
EXPORT void js_preview_host_tick(preview_host_t *h, uint32_t ms) { preview_host_tick(h, ms); }
EXPORT int js_preview_host_take_dirty(preview_host_t *h) { return preview_host_take_dirty(h) ? 1 : 0; }
EXPORT int js_preview_host_dirty_x(preview_host_t *h) { return preview_host_dirty_x(h); }
EXPORT int js_preview_host_dirty_y(preview_host_t *h) { return preview_host_dirty_y(h); }
EXPORT int js_preview_host_dirty_width(preview_host_t *h) { return preview_host_dirty_width(h); }
EXPORT int js_preview_host_dirty_height(preview_host_t *h) { return preview_host_dirty_height(h); }
EXPORT uintptr_t js_preview_host_rgba(preview_host_t *h) { return (uintptr_t)preview_host_rgba(h); }
EXPORT uint32_t js_preview_host_stride(preview_host_t *h) { return preview_host_stride(h); }
EXPORT uint32_t js_preview_host_width(preview_host_t *h) { return preview_host_width(h); }
EXPORT uint32_t js_preview_host_height(preview_host_t *h) { return preview_host_height(h); }
EXPORT int js_preview_host_get_coords(preview_host_t *h, uint32_t id, int32_t *x, int32_t *y, int32_t *w, int32_t *he) { return preview_host_get_coords(h, id, x, y, w, he) ? 1 : 0; }
EXPORT void js_preview_host_set_pointer(preview_host_t *h, int32_t x, int32_t y, int pressed) { preview_host_set_pointer(h, x, y, pressed); }
EXPORT void js_preview_host_set_key(preview_host_t *h, uint32_t key, int pressed) { preview_host_set_key(h, key, pressed); }
EXPORT void js_preview_host_focus_chain(preview_host_t *h, const uint32_t *handles, uint32_t count, uint32_t preferred)
{
    preview_host_focus_chain(h, handles, count, preferred);
}

EXPORT uint32_t js_preview_host_focused(preview_host_t *h)
{
    return preview_host_focused(h);
}

EXPORT void js_preview_host_encoder_edit(preview_host_t *h, int editing, int restore, int32_t value)
{
    if(!h || !h->input_group) return;
    preview_object_t *item = find_object(h, js_preview_host_focused(h));
    if(!item) return;
    /* Restoring a spinbox updates its underlying textarea and synchronously
     * sends VALUE_CHANGED. An encoder cancellation must not become a write. */
    h->configuring_group = true;
    if(restore) {
        switch(item->kind) {
            case PREVIEW_WIDGET_SLIDER: lv_slider_set_value(item->obj, value, LV_ANIM_OFF); break;
            case PREVIEW_WIDGET_ARC: lv_arc_set_value(item->obj, value); refresh_arc_value_label(item); break;
            case PREVIEW_WIDGET_SPINBOX: lv_spinbox_set_value(item->obj, value); break;
            case PREVIEW_WIDGET_DROPDOWN: lv_dropdown_set_selected(item->obj, value); break;
            case PREVIEW_WIDGET_ROLLER: lv_roller_set_selected(item->obj, value, LV_ANIM_OFF); break;
            default: break;
        }
    }
    lv_group_set_editing(h->input_group, editing != 0);
    h->configuring_group = false;
}
EXPORT void js_preview_host_add_wheel(preview_host_t *h, int32_t diff) { preview_host_add_wheel(h, diff); }
EXPORT int js_preview_host_poll_event(preview_host_t *h, uint32_t *g, uint32_t *id, int32_t *code, int32_t *value) { return preview_host_poll_event(h, g, id, code, value); }
EXPORT int js_preview_host_get_value(preview_host_t *h, uint32_t id) { return preview_host_get_value(h, id); }
EXPORT int js_preview_host_get_text(preview_host_t *h, uint32_t id, char *out, uint32_t size) { return preview_host_get_text(h, id, out, size); }
#endif
