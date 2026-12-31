#ifndef STUDIO_WIDGET_IMAGE_H
#define STUDIO_WIDGET_IMAGE_H
/* One LVGL image descriptor per live object. Generated data is pre-packed
 * in flash. The desktop worker accepts straight RGBA and owns its copy.
 * With STUDIO_IMAGE_READ the pre-packed data is in storage that cannot be
 * addressed: the source is the offset of the asset, and the object owns a
 * copy of one frame that the port has read. With STUDIO_FRAME_READAHEAD an
 * animation owns a second frame, which another task fills ahead of time. */
#if LVGL_VERSION_MAJOR == 8
typedef lv_img_dsc_t studio_image_t;
#define STUDIO_IMAGE_ALLOC lv_mem_alloc
#define STUDIO_IMAGE_FREE lv_mem_free
#define STUDIO_IMAGE_DELETE lv_obj_del
#else
/* lv_image_cache_drop. Up to 9.3 lvgl.h declares it. The header below
   exists from 9.3 on, and from 9.4 on lvgl.h no longer includes it. */
#if LVGL_VERSION_MINOR >= 3
#include "src/misc/cache/instance/lv_image_cache.h"
#endif
typedef lv_image_dsc_t studio_image_t;
#define STUDIO_IMAGE_ALLOC lv_malloc
#define STUDIO_IMAGE_FREE lv_free
#define STUDIO_IMAGE_DELETE lv_obj_delete
#endif

/* How the pixels of an image are laid out, rows packed with no padding.
 * RGB565   2 bytes, little-endian.
 * RGB565A8 3 bytes. LVGL 8: every pixel is followed by its alpha. LVGL 9:
 *          the colours of the whole frame come first, then all the alpha.
 * RGB888   3 bytes: blue, green, red. LVGL 9 only.
 * ARGB8888 4 bytes: blue, green, red, alpha. LVGL 9 only. */
#define STUDIO_PIXELS_RGB565 0
#define STUDIO_PIXELS_RGB565A8 1
#define STUDIO_PIXELS_RGB888 2
#define STUDIO_PIXELS_ARGB8888 3
typedef uint8_t studio_pixels_t;

/* The project decides, in studio_features.h, what an image with no
 * transparency is stored as and what the other ones are. */
#ifndef STUDIO_IMAGE_ALPHA
#define STUDIO_IMAGE_OPAQUE STUDIO_PIXELS_RGB565
#if LVGL_VERSION_MAJOR == 8
#define STUDIO_IMAGE_ALPHA STUDIO_PIXELS_RGB565A8
#else
#define STUDIO_IMAGE_ALPHA STUDIO_PIXELS_ARGB8888
#endif
#endif
#define STUDIO_IMAGE_PIXELS(opaque) ((studio_pixels_t)((opaque) ? STUDIO_IMAGE_OPAQUE : STUDIO_IMAGE_ALPHA))

#if LVGL_VERSION_MAJOR == 8
/* LVGL 8 has one true-colour layout, that of the display. */
/* An export target may be a display with LV_COLOR_16_SWAP. Its pixels are
   then stored with their two bytes swapped as well. */
#ifndef STUDIO_IMAGE_SWAP16
#define STUDIO_IMAGE_SWAP16 0
#endif
#if LV_COLOR_DEPTH != 16 || LV_COLOR_16_SWAP != STUDIO_IMAGE_SWAP16
#error "LVGL 8 images are RGB565 in the byte order of the export target: check LV_COLOR_DEPTH and LV_COLOR_16_SWAP"
#endif
#if STUDIO_IMAGE_OPAQUE > STUDIO_PIXELS_RGB565A8 || STUDIO_IMAGE_ALPHA != STUDIO_PIXELS_RGB565A8
#error "LVGL 8.4 stores images as RGB565 and RGB565 + A8 only"
#endif
#elif defined(STUDIO_IMAGE_NATIVE) && LV_USE_DRAW_SW
/* The software renderer leaves out the code of a layout that is switched off,
 * and the image would then not be drawn at all. */
#define STUDIO_USES_PIXELS(p) (STUDIO_IMAGE_OPAQUE == (p) || STUDIO_IMAGE_ALPHA == (p))
/* RGB565A8 is drawn as RGB565 through a mask. Its own switch is for images
 * that are rotated or scaled, which a generated page never does. */
#if (STUDIO_USES_PIXELS(STUDIO_PIXELS_RGB565) || STUDIO_USES_PIXELS(STUDIO_PIXELS_RGB565A8)) &&              \
    !LV_DRAW_SW_SUPPORT_RGB565
#error "This project stores images as RGB565: set LV_DRAW_SW_SUPPORT_RGB565 to 1 in lv_conf.h"
#endif
#if STUDIO_USES_PIXELS(STUDIO_PIXELS_RGB888) && !LV_DRAW_SW_SUPPORT_RGB888
#error "This project stores images as RGB888: set LV_DRAW_SW_SUPPORT_RGB888 to 1 in lv_conf.h"
#endif
#if STUDIO_USES_PIXELS(STUDIO_PIXELS_ARGB8888) && !LV_DRAW_SW_SUPPORT_ARGB8888
#error "This project stores images as ARGB8888: set LV_DRAW_SW_SUPPORT_ARGB8888 to 1 in lv_conf.h"
#endif
#endif

static inline uint32_t studio_pixel_bytes(studio_pixels_t pixels) {
    return pixels == STUDIO_PIXELS_RGB565 ? 2u : pixels == STUDIO_PIXELS_ARGB8888 ? 4u : 3u;
}

/* Distance between the two frames of an animation that reads ahead. */
#define STUDIO_FRAME_STEP(bytes) (((bytes) + 3u) & ~3u)
#ifdef STUDIO_ASSET_PACKED
/* Frames may be stored packed. The source of an image is then the list of the
 * offsets of its frames: frame i is the bytes [source[i], source[i + 1]), an
 * LZ4 block when that is shorter than the pixels. A block that receives pixels
 * is STUDIO_ASSET_MARGIN bytes longer than them: the stored bytes are read to
 * its end and unpacked from its start, with no second buffer. */
#include "assets/studio_assets.h"
#define STUDIO_FRAME_ROOM(bytes) ((bytes) + STUDIO_ASSET_MARGIN)
#else
#define STUDIO_FRAME_ROOM(bytes) (bytes)
#endif
/* How soon an animation looks again while the reader task is behind. */
#ifndef STUDIO_AHEAD_POLL_MS
#define STUDIO_AHEAD_POLL_MS 10
#endif

static inline void studio_uncache_image(studio_image_t *img) {
#if LVGL_VERSION_MAJOR == 8
    lv_img_cache_invalidate_src(img);
#else
    lv_image_cache_drop(img);
#endif
}

#ifdef STUDIO_IMAGE_READ
/* A driver may write a prefix and still return false. Never expose those
 * bytes to LVGL. An inactive destination can itself serve as the staging
 * buffer. Only an in-place update needs a temporary allocation.
 *
 * STUDIO_IMAGE_INPLACE gives that guarantee up for RAM: the pixels on screen
 * are read over where they are, with no second buffer and no copy. After a
 * failed read the image may hold parts of two frames until a read succeeds. */
#ifdef STUDIO_ASSET_PACKED
static inline bool studio_replace_pixels(studio_image_t *img, uint8_t *dest, const uint32_t *source,
                                         uint32_t frame, uint32_t size) {
#ifdef STUDIO_IMAGE_INPLACE
    const bool complete = studio_read_frame(source, frame, dest, size);
    if (complete || dest == img->data)
        studio_uncache_image(img);
    return complete;
#else
    if (dest != img->data) { /* an inactive destination is its own staging buffer */
        const bool complete = studio_read_frame(source, frame, dest, size);
        if (complete)
            studio_uncache_image(img);
        return complete;
    }
    /* The frame on screen. Stage the stored bytes - packed, they are the smaller
       ones - and turn them into pixels over the old frame once all are there. */
    const uint32_t stored = source[frame + 1u] - source[frame];
    if (stored > size)
        return false;
    uint8_t *staged = (uint8_t *)STUDIO_IMAGE_ALLOC(stored);
    if (!staged)
        return false;
    bool complete = studio_read_asset(source[frame], staged, stored);
    if (complete) {
        studio_uncache_image(img);
        complete = studio_put_frame(source[frame], staged, stored, dest, size);
    }
    STUDIO_IMAGE_FREE(staged);
    return complete;
#endif
}
#else
static inline bool studio_replace_pixels(studio_image_t *img, uint8_t *dest, uint32_t offset, uint32_t size) {
#ifdef STUDIO_IMAGE_INPLACE
    const bool complete = studio_read_asset(offset, dest, size);
    if (complete || dest == img->data)
        studio_uncache_image(img);
    return complete;
#else
    uint8_t *staged = dest == img->data ? (uint8_t *)STUDIO_IMAGE_ALLOC(size) : dest;
    if (!staged)
        return false;
    const bool complete = studio_read_asset(offset, staged, size);
    if (complete) {
        studio_uncache_image(img);
        if (staged != dest)
            memcpy(dest, staged, size);
    }
    if (staged != dest)
        STUDIO_IMAGE_FREE(staged);
    return complete;
#endif
}
#endif
#endif

static void studio_drop_image(lv_event_t *event) {
    studio_image_t *img = (studio_image_t *)lv_event_get_user_data(event);
    studio_uncache_image(img);
    STUDIO_IMAGE_FREE(img);
}

#ifndef STUDIO_IMAGE_NATIVE
/* Shared by the initial desktop image and subsequent streamed frames. One
 * frame of straight RGBA becomes one frame of a layout that has alpha. */
static inline void studio_copy_rgba(uint8_t *dest, const uint8_t *pixels, uint32_t count,
                                    studio_pixels_t format) {
#if LVGL_VERSION_MAJOR == 8
    uint8_t *alpha = NULL;
#else
    uint8_t *alpha = format == STUDIO_PIXELS_RGB565A8 ? dest + count * 2u : NULL;
#endif
    for (uint32_t i = 0; i < count; ++i, pixels += 4) {
        if (format == STUDIO_PIXELS_RGB565A8) {
            *dest++ = (uint8_t)(((pixels[1] & 28u) << 3) | (pixels[2] >> 3));
            *dest++ = (uint8_t)((pixels[0] & 248u) | (pixels[1] >> 5));
        } else {
            *dest++ = pixels[2];
            *dest++ = pixels[1];
            *dest++ = pixels[0];
        }
        if (alpha)
            *alpha++ = pixels[3];
        else
            *dest++ = pixels[3];
    }
}
#endif

static inline studio_pixels_t studio_image_pixels(const studio_image_t *img) {
#if LVGL_VERSION_MAJOR == 8
    return img->header.cf == LV_IMG_CF_TRUE_COLOR ? STUDIO_PIXELS_RGB565 : STUDIO_PIXELS_RGB565A8;
#else
    return img->header.cf == LV_COLOR_FORMAT_RGB565     ? STUDIO_PIXELS_RGB565
           : img->header.cf == LV_COLOR_FORMAT_RGB565A8 ? STUDIO_PIXELS_RGB565A8
           : img->header.cf == LV_COLOR_FORMAT_RGB888   ? STUDIO_PIXELS_RGB888
                                                        : STUDIO_PIXELS_ARGB8888;
#endif
}

/* Also used when streamed video switches between opaque and alpha frames. */
static inline void studio_image_format(studio_image_t *img, studio_pixels_t format) {
    const uint32_t count = (uint32_t)img->header.w * img->header.h;
    img->data_size = count * studio_pixel_bytes(format);
#if LVGL_VERSION_MAJOR == 8
    img->header.cf = format == STUDIO_PIXELS_RGB565 ? LV_IMG_CF_TRUE_COLOR : LV_IMG_CF_TRUE_COLOR_ALPHA;
#else
    img->header.magic = LV_IMAGE_HEADER_MAGIC;
    /* The stride of RGB565A8 is that of its colours. The alpha has none. */
    img->header.stride =
        (uint16_t)(img->header.w * (format == STUDIO_PIXELS_RGB565A8 ? 2u : studio_pixel_bytes(format)));
    img->header.cf = format == STUDIO_PIXELS_RGB565     ? LV_COLOR_FORMAT_RGB565
                     : format == STUDIO_PIXELS_RGB565A8 ? LV_COLOR_FORMAT_RGB565A8
                     : format == STUDIO_PIXELS_RGB888   ? LV_COLOR_FORMAT_RGB888
                                                        : LV_COLOR_FORMAT_ARGB8888;
#endif
}

static inline studio_image_t *studio_prepare_image(int w, int h, const void *source, uint16_t frame_count,
                                                   size_t header_size, studio_pixels_t format) {
    if (!source || w < 1 || h < 1 || w > 2047 || h > 2047)
        return NULL;
    size_t size = header_size;
#if defined(STUDIO_IMAGE_READ)
    const uint32_t *offset = (const uint32_t *)source;
    const uint32_t bytes = (uint32_t)w * (uint32_t)h * studio_pixel_bytes(format);
    size += STUDIO_FRAME_ROOM(bytes);
#ifdef STUDIO_FRAME_READAHEAD
    if (frame_count > 1 && studio_ahead_enabled())
        size += STUDIO_FRAME_STEP(STUDIO_FRAME_ROOM(bytes)); /* the spare frame starts on a word */
#else
    (void)frame_count; /* later frames replace the first one in the same buffer */
#endif
#elif defined(STUDIO_IMAGE_NATIVE)
    (void)frame_count;
#else
    /* The desktop preview converts straight RGBA, always to a layout with alpha. */
    const uint8_t *pixels = (const uint8_t *)source;
    const uint32_t count = (uint32_t)w * h;
    const uint32_t bytes = count * studio_pixel_bytes(format);
    size += (size_t)bytes * frame_count;
#endif
    studio_image_t *img = (studio_image_t *)STUDIO_IMAGE_ALLOC(size);
    if (!img)
        return NULL;
    memset(img, 0, header_size);
    /* Both are 1..2047 here. The mask shows that they fit the 11-bit fields of LVGL 8. */
    img->header.w = (uint32_t)w & 0x7ffu;
    img->header.h = (uint32_t)h & 0x7ffu;
    studio_image_format(img, format);
#if defined(STUDIO_IMAGE_READ)
    uint8_t *dest = (uint8_t *)img + header_size;
    img->data = dest;
#ifdef STUDIO_ASSET_PACKED
    if (!studio_read_frame(offset, 0, dest, bytes)) {
#else
    if (!studio_read_asset(*offset, dest, bytes)) {
#endif
        STUDIO_IMAGE_FREE(img);
        return NULL;
    }
#elif defined(STUDIO_IMAGE_NATIVE)
    img->data = (const uint8_t *)source;
#else
    uint8_t *dest = (uint8_t *)img + header_size;
    img->data = dest;
    for (uint16_t i = 0; i < frame_count; ++i)
        studio_copy_rgba(dest + (size_t)i * bytes, pixels + (size_t)i * count * 4u, count, format);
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
    if (opacity != LV_OPA_COVER)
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
    if (opacity != LV_OPA_COVER)
        lv_obj_set_style_image_opa(obj, (lv_opa_t)opacity, 0);
#endif
    lv_obj_set_pos(obj, x, y);
    lv_obj_set_size(obj, w, h);
    return obj;
}

static inline lv_obj_t *studio_create_image_format(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                                   const void *source, studio_pixels_t format) {
    studio_image_t *img = studio_prepare_image(w, h, source, 1, sizeof(studio_image_t), format);
    return studio_show_image(parent, x, y, w, h, opacity, img, studio_drop_image);
}

#ifndef STUDIO_IMAGE_NATIVE
/* format: STUDIO_PIXELS_RGB565A8 or, on LVGL 9, STUDIO_PIXELS_ARGB8888. */
static inline lv_obj_t *studio_create_image(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                            const uint8_t *pixels, studio_pixels_t format) {
    return studio_create_image_format(parent, x, y, w, h, opacity, pixels, format);
}
#endif

#if !defined(STUDIO_IMAGE_NATIVE) || defined(STUDIO_USE_SEQUENCE)
/* The descriptor stays at a stable address for the object's entire lifetime.
 * Only its data pointer changes. Firmware never copies frame bytes to RAM,
 * unless STUDIO_IMAGE_READ is set: then the data pointer is stable too, and
 * a synchronous read stages one frame until it is complete. An animation
 * that reads ahead has two buffers. The reader task fills the spare one
 * while the other is on screen, and the tick only exchanges the pointers. */
typedef struct {
    studio_image_t image;
#ifdef STUDIO_IMAGE_READ
#ifdef STUDIO_ASSET_PACKED
    const uint32_t *source; /* where each frame starts in the file, and where the last one ends */
#else
    uint32_t first; /* offset of frame 0 */
#endif
    uint16_t shown; /* frame in the buffer */
#ifdef STUDIO_FRAME_READAHEAD
    uint8_t *spare;   /* NULL: frames are read in the tick */
    uint16_t loading; /* frame the spare buffer was asked for */
    uint16_t asked;   /* frame that was due at that moment */
    uint8_t ahead;    /* STUDIO_AHEAD_*, see studio_ahead_state */
#endif
#else
    const uint8_t *first;
#endif
    lv_obj_t *object;
    lv_timer_t *timer;
    uint32_t epoch;
    uint16_t count;
    uint16_t interval;
} studio_sequence_t;

#ifdef STUDIO_FRAME_READAHEAD
/* Asks for the frame after the one that is due. It has one interval to
 * arrive. False while the reader task is busy with another animation. */
static bool studio_sequence_ask(studio_sequence_t *seq, uint16_t due) {
    seq->loading = (uint16_t)((due + 1u) % seq->count);
    seq->asked = due;
    seq->ahead = STUDIO_AHEAD_NONE;
#ifdef STUDIO_ASSET_PACKED
    return studio_ahead_post(&seq->ahead, seq->source[seq->loading],
                             seq->source[seq->loading + 1u] - seq->source[seq->loading], seq->spare,
                             seq->image.data_size);
#else
    return studio_ahead_post(&seq->ahead, seq->first + seq->loading * seq->image.data_size, seq->spare,
                             seq->image.data_size);
#endif
}

/* The UI thread never waits for storage here. A frame that is ready is shown
 * once the frame it was asked at is over: on time if the storage keeps up,
 * late otherwise, and then the animation skips the frames it has missed. */
static void studio_sequence_ahead(studio_sequence_t *seq, lv_timer_t *timer, uint32_t position) {
    const uint16_t due = (uint16_t)(position / seq->interval);
    uint8_t state = studio_ahead_state(&seq->ahead);
    if (state == STUDIO_AHEAD_READY && due != seq->asked) {
        studio_uncache_image(&seq->image);
        uint8_t *const old = (uint8_t *)(uintptr_t)seq->image.data;
        seq->image.data = seq->spare;
        seq->spare = old;
        seq->shown = seq->loading;
        lv_obj_invalidate(seq->object);
        state = STUDIO_AHEAD_NONE;
    } else if (state == STUDIO_AHEAD_FAILED) {
        state = STUDIO_AHEAD_NONE; /* ask again, for the frame that is next now */
    }
    bool waiting = state == STUDIO_AHEAD_ASKED && due != seq->asked; /* behind with this frame */
    if (state == STUDIO_AHEAD_NONE)
        waiting = !studio_sequence_ask(seq, due);
    if (waiting) {
        const uint32_t left = seq->interval - position % seq->interval;
        lv_timer_set_period(timer, left < STUDIO_AHEAD_POLL_MS ? left : STUDIO_AHEAD_POLL_MS);
    }
}
#endif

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
#ifdef STUDIO_IMAGE_READ
#ifdef STUDIO_FRAME_READAHEAD
    if (seq->spare) {
        studio_sequence_ahead(seq, timer, position);
        return;
    }
#endif
    const uint16_t index = (uint16_t)(position / seq->interval);
    if (index == seq->shown)
        return;
    const uint32_t bytes = seq->image.data_size;
#ifdef STUDIO_ASSET_PACKED
    if (!studio_replace_pixels(&seq->image, (uint8_t *)(seq + 1), seq->source, index, bytes)) {
#else
    if (!studio_replace_pixels(&seq->image, (uint8_t *)(seq + 1), seq->first + index * bytes, bytes)) {
#endif
#ifdef STUDIO_IMAGE_INPLACE
        /* The buffer is no whole frame now. Read at the next tick whatever
         * is due then, also when that is the frame shown before. */
        seq->shown = UINT16_MAX;
#endif
        return; /* Otherwise the whole previous frame stays. Try again on the next tick. */
    }
    seq->shown = index;
#else
    const uint8_t *frame = seq->first + (position / seq->interval) * seq->image.data_size;
    if (frame == seq->image.data)
        return;
    studio_uncache_image(&seq->image);
    seq->image.data = frame;
#endif
    lv_obj_invalidate(seq->object);
}

#if defined(STUDIO_MAP_FRAME) || !defined(STUDIO_IMAGE_NATIVE)
static inline void studio_select_frame(lv_obj_t *obj, int32_t value) {
#if LVGL_VERSION_MAJOR == 8
    studio_sequence_t *seq = (studio_sequence_t *)(uintptr_t)lv_img_get_src(obj);
#else
    studio_sequence_t *seq = (studio_sequence_t *)(uintptr_t)lv_image_get_src(obj);
#endif
    if (!seq || seq->interval) return;
    const uint16_t index = value >= 0 && value < seq->count ? (uint16_t)value : 0;
    const uint32_t bytes = seq->image.data_size;
#ifdef STUDIO_IMAGE_READ
    if (index == seq->shown) return;
#ifdef STUDIO_ASSET_PACKED
    if (!studio_replace_pixels(&seq->image, (uint8_t *)(seq + 1), seq->source, index, bytes)) {
#else
    if (!studio_replace_pixels(&seq->image, (uint8_t *)(seq + 1), seq->first + index * bytes, bytes)) {
#endif
#ifdef STUDIO_IMAGE_INPLACE
        seq->shown = UINT16_MAX;
#endif
        return;
    }
    seq->shown = index;
#else
    const uint8_t *frame = seq->first + index * bytes;
    if (seq->image.data == frame) return;
    studio_uncache_image(&seq->image);
    seq->image.data = frame;
#endif
    lv_obj_invalidate(obj);
}
#endif

static void studio_drop_sequence(lv_event_t *event) {
    studio_sequence_t *seq = (studio_sequence_t *)lv_event_get_user_data(event);
    if (seq->timer) {
#if LVGL_VERSION_MAJOR == 8
        lv_timer_del(seq->timer);
#else
        lv_timer_delete(seq->timer);
#endif
    }
#ifdef STUDIO_FRAME_READAHEAD
    if (seq->spare && !studio_ahead_release(&seq->ahead, seq)) {
        studio_uncache_image(&seq->image);
        return; /* the reader task is writing to the block */
    }
#endif
    studio_drop_image(event);
}

static inline lv_obj_t *studio_create_sequence_format(lv_obj_t *parent, int x, int y, int w, int h,
                                                      int opacity, const void *source, uint16_t frame_count,
                                                      uint16_t frame_ms, studio_pixels_t format) {
#if defined(STUDIO_MAP_FRAME) || !defined(STUDIO_IMAGE_NATIVE)
    if (frame_count < 2 || frame_count > 32 || (frame_ms && frame_ms < 20) || frame_ms > 5000)
#else
    if (frame_count < 2 || frame_count > 32 || frame_ms < 20 || frame_ms > 5000)
#endif
        return NULL;
    studio_image_t *img = studio_prepare_image(w, h, source, frame_count, sizeof(studio_sequence_t), format);
    lv_obj_t *obj = studio_show_image(parent, x, y, w, h, opacity, img, studio_drop_sequence);
    if (!obj)
        return NULL;
    studio_sequence_t *seq = (studio_sequence_t *)img;
#ifdef STUDIO_IMAGE_READ
#ifdef STUDIO_ASSET_PACKED
    seq->source = (const uint32_t *)source;
#else
    seq->first = *(const uint32_t *)source;
#endif
#else
    seq->first = img->data;
#endif
    seq->object = obj;
    seq->count = frame_count;
    seq->interval = frame_ms;
#if defined(STUDIO_MAP_FRAME) || !defined(STUDIO_IMAGE_NATIVE)
    if (!frame_ms) return obj;
#endif
    seq->epoch = lv_tick_get();
    seq->timer = lv_timer_create(studio_sequence_tick, frame_ms, seq);
    if (!seq->timer) {
        STUDIO_IMAGE_DELETE(obj);
        return NULL;
    }
#ifdef STUDIO_FRAME_READAHEAD
    if (studio_ahead_enabled()) {
        seq->spare = (uint8_t *)(seq + 1) + STUDIO_FRAME_STEP(STUDIO_FRAME_ROOM(img->data_size));
        if (!studio_sequence_ask(seq, 0) && frame_ms > STUDIO_AHEAD_POLL_MS)
            lv_timer_set_period(seq->timer, STUDIO_AHEAD_POLL_MS);
    }
#endif
    return obj;
}
#ifndef STUDIO_IMAGE_NATIVE
static inline lv_obj_t *studio_create_sequence(lv_obj_t *parent, int x, int y, int w, int h, int opacity,
                                               const uint8_t *pixels, uint16_t frame_count,
                                               uint16_t frame_ms, studio_pixels_t format) {
    return studio_create_sequence_format(parent, x, y, w, h, opacity, pixels, frame_count, frame_ms, format);
}
#endif
#endif
#endif
