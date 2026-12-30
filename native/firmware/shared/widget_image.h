#ifndef STUDIO_WIDGET_IMAGE_H
#define STUDIO_WIDGET_IMAGE_H
/* One LVGL image descriptor per live object. Generated data is pre-packed
 * in flash. The desktop worker accepts straight RGBA and owns its copy. */
#if LVGL_VERSION_MAJOR == 8
typedef lv_img_dsc_t studio_image_t;
#define STUDIO_IMAGE_ALLOC lv_mem_alloc
#define STUDIO_IMAGE_FREE lv_mem_free
#define STUDIO_IMAGE_DELETE lv_obj_del
#define STUDIO_IMAGE_BYTES 3
#if LV_COLOR_DEPTH != 16 || LV_COLOR_16_SWAP
#error "Studio 8.4 images require RGB565, LV_COLOR_16_SWAP == 0"
#endif
#else
#include "src/misc/cache/instance/lv_image_cache.h"
typedef lv_image_dsc_t studio_image_t;
#define STUDIO_IMAGE_ALLOC lv_malloc
#define STUDIO_IMAGE_FREE lv_free
#define STUDIO_IMAGE_DELETE lv_obj_delete
#define STUDIO_IMAGE_BYTES 4
#endif

static inline void studio_uncache_image(studio_image_t *img) {
#if LVGL_VERSION_MAJOR == 8
    lv_img_cache_invalidate_src(img);
#else
    lv_image_cache_drop(img);
#endif
}

static void studio_drop_image(lv_event_t *event) {
    studio_image_t *img = (studio_image_t *)lv_event_get_user_data(event);
    studio_uncache_image(img);
    STUDIO_IMAGE_FREE(img);
}

#ifndef STUDIO_IMAGE_NATIVE
/* Shared by the initial desktop image and subsequent streamed frames. */
static inline void studio_copy_rgba(uint8_t *dest, const uint8_t *pixels, uint32_t count) {
    for (uint32_t i = 0; i < count; ++i, pixels += 4) {
#if LVGL_VERSION_MAJOR == 8
        *dest++ = (uint8_t)(((pixels[1] & 28u) << 3) | (pixels[2] >> 3));
        *dest++ = (uint8_t)((pixels[0] & 248u) | (pixels[1] >> 5));
#else
        *dest++ = pixels[2];
        *dest++ = pixels[1];
        *dest++ = pixels[0];
#endif
        *dest++ = pixels[3];
    }
}
#endif

/* Also used when streamed video switches between opaque and alpha frames. */
static inline void studio_image_format(studio_image_t *img, bool rgb565) {
    const uint32_t stride = img->header.w * (rgb565 ? 2u : STUDIO_IMAGE_BYTES);
    img->data_size = stride * img->header.h;
#if LVGL_VERSION_MAJOR == 8
    img->header.cf = rgb565 ? LV_IMG_CF_TRUE_COLOR : LV_IMG_CF_TRUE_COLOR_ALPHA;
#else
    img->header.magic = LV_IMAGE_HEADER_MAGIC;
    img->header.stride = (uint16_t)stride;
    img->header.cf = rgb565 ? LV_COLOR_FORMAT_RGB565 : LV_COLOR_FORMAT_ARGB8888;
#endif
}

static inline studio_image_t *studio_prepare_image(int w, int h, const uint8_t *pixels, uint16_t frame_count,
                                                   size_t header_size, bool rgb565) {
    if (!pixels || w < 1 || h < 1 || w > 2047 || h > 2047)
        return NULL;
    size_t size = header_size;
#ifdef STUDIO_IMAGE_NATIVE
    (void)frame_count;
#else
    const uint32_t count = (uint32_t)w * h;
    size += count * STUDIO_IMAGE_BYTES * frame_count;
    rgb565 = false; /* the desktop preview always converts RGBA with alpha */
#endif
    studio_image_t *img = (studio_image_t *)STUDIO_IMAGE_ALLOC(size);
    if (!img)
        return NULL;
    memset(img, 0, header_size);
    /* Both are 1..2047 here. The mask shows that they fit the 11-bit fields of LVGL 8. */
    img->header.w = (uint32_t)w & 0x7ffu;
    img->header.h = (uint32_t)h & 0x7ffu;
    studio_image_format(img, rgb565);
#ifdef STUDIO_IMAGE_NATIVE
    img->data = pixels;
#else
    uint8_t *dest = (uint8_t *)img + header_size;
    img->data = dest;
    studio_copy_rgba(dest, pixels, count * frame_count);
#endif
    return img;
}

static inline lv_obj_t *studio_show_image(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                          studio_image_t *img, lv_event_cb_t drop) {
    if (!img)
        return NULL;
#if LVGL_VERSION_MAJOR == 8
    lv_obj_t *obj = lv_img_create(parent);
#else
    lv_obj_t *obj = lv_image_create(parent);
#endif
    if (!obj) {
        STUDIO_IMAGE_FREE(img);
        return NULL;
    }
    lv_obj_remove_style_all(obj);
    lv_obj_clear_flag(obj, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    if (!lv_obj_add_event_cb(obj, drop, LV_EVENT_DELETE, img)) {
        STUDIO_IMAGE_DELETE(obj);
        STUDIO_IMAGE_FREE(img);
        return NULL;
    }
#if LVGL_VERSION_MAJOR == 8
    lv_img_set_src(obj, img);
    lv_obj_set_style_img_opa(obj, (lv_opa_t)opacity, 0);
    /* 8.4's mosaic loop compares the start coordinate against the inclusive
       end with '<'. Extend its limit by one only on degenerate axes so it
       draws exactly one tile, without changing the frame or source pixels. */
    if (w == 1)
        lv_obj_set_style_pad_right(obj, -1, 0);
    if (h == 1)
        lv_obj_set_style_pad_bottom(obj, -1, 0);
#else
    lv_image_set_src(obj, img);
    lv_obj_set_style_image_opa(obj, (lv_opa_t)opacity, 0);
#endif
    lv_obj_set_pos(obj, x, y);
    lv_obj_set_size(obj, w, h);
    return obj;
}

static inline lv_obj_t *studio_create_image_format(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                                   const uint8_t *pixels, bool rgb565) {
    studio_image_t *img = studio_prepare_image(w, h, pixels, 1, sizeof(studio_image_t), rgb565);
    return studio_show_image(parent, x, y, w, h, opacity, img, studio_drop_image);
}

#ifndef STUDIO_IMAGE_NATIVE
static inline lv_obj_t *studio_create_image(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                            const uint8_t *pixels) {
    return studio_create_image_format(parent, x, y, w, h, opacity, pixels, false);
}
#endif

#if !defined(STUDIO_IMAGE_NATIVE) || defined(STUDIO_USE_SEQUENCE)
/* The descriptor stays at a stable address for the object's entire lifetime.
 * Only its data pointer changes. Firmware never copies frame bytes to RAM. */
typedef struct {
    studio_image_t image;
    const uint8_t *first;
    lv_obj_t *object;
    lv_timer_t *timer;
    uint32_t epoch;
    uint16_t count;
    uint16_t interval;
} studio_sequence_t;

static void studio_sequence_tick(lv_timer_t *timer) {
#if LVGL_VERSION_MAJOR == 8
    studio_sequence_t *seq = (studio_sequence_t *)timer->user_data;
#else
    studio_sequence_t *seq = (studio_sequence_t *)lv_timer_get_user_data(timer);
#endif
    /* Correct late callbacks instead of accumulating a delay on every frame.
     * Advance the epoch in whole cycles so a 32-bit tick wrap is harmless. */
    const uint32_t cycle = (uint32_t)seq->count * seq->interval;
    const uint32_t elapsed = lv_tick_get() - seq->epoch;
    const uint32_t position = elapsed % cycle;
    seq->epoch += elapsed - position;
    lv_timer_set_period(timer, seq->interval - position % seq->interval);
    const uint8_t *frame = seq->first + (position / seq->interval) * seq->image.data_size;
    if (frame == seq->image.data)
        return;
    studio_uncache_image(&seq->image);
    seq->image.data = frame;
    lv_obj_invalidate(seq->object);
}

static void studio_drop_sequence(lv_event_t *event) {
    studio_sequence_t *seq = (studio_sequence_t *)lv_event_get_user_data(event);
    if (seq->timer) {
#if LVGL_VERSION_MAJOR == 8
        lv_timer_del(seq->timer);
#else
        lv_timer_delete(seq->timer);
#endif
    }
    studio_drop_image(event);
}

static inline lv_obj_t *studio_create_sequence_format(lv_obj_t *parent, int x, int y, int w, int h,
                                                      int opacity, const uint8_t *pixels,
                                                      uint16_t frame_count, uint16_t frame_ms, bool rgb565) {
    if (frame_count < 2 || frame_count > 32 || frame_ms < 20 || frame_ms > 5000)
        return NULL;
    studio_image_t *img = studio_prepare_image(w, h, pixels, frame_count, sizeof(studio_sequence_t), rgb565);
    lv_obj_t *obj = studio_show_image(parent, x, y, w, h, opacity, img, studio_drop_sequence);
    if (!obj)
        return NULL;
    studio_sequence_t *seq = (studio_sequence_t *)img;
    seq->first = img->data;
    seq->object = obj;
    seq->count = frame_count;
    seq->interval = frame_ms;
    seq->epoch = lv_tick_get();
    seq->timer = lv_timer_create(studio_sequence_tick, frame_ms, seq);
    if (!seq->timer) {
        STUDIO_IMAGE_DELETE(obj);
        return NULL;
    }
    return obj;
}
#ifndef STUDIO_IMAGE_NATIVE
static inline lv_obj_t *studio_create_sequence(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                               const uint8_t *pixels, uint16_t frame_count,
                                               uint16_t frame_ms) {
    return studio_create_sequence_format(parent, x, y, w, h, opacity, pixels, frame_count, frame_ms, false);
}
#endif
#endif
#endif
