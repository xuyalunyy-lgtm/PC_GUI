"""Private adapter used by generated LVGL 8 translation units."""

HEADER = '''#pragma once
#include "lvgl.h"
#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#if LVGL_VERSION_MAJOR != 8
#error "This UI was generated for LVGL 8"
#endif
#define lv_obj_remove_flag lv_obj_clear_flag
#define lv_obj_remove_state lv_obj_clear_state
#define lv_obj_delete lv_obj_del
#define lv_malloc lv_mem_alloc
#define lv_free lv_mem_free
#define LV_IMAGE_DECLARE LV_IMG_DECLARE

#if LV_USE_METER
static inline lv_obj_t *ui_meter_create(lv_obj_t *parent) {
    lv_obj_t *meter = lv_meter_create(parent);
    if (meter) lv_meter_add_scale(meter);
    return meter;
}
#endif

#if LV_USE_IMG
/* LVGL 8 zooms the raster, not its layout box. Keep those objects separate. */
static inline lv_obj_t *ui_image_box_create(lv_obj_t *parent) {
    lv_obj_t *box = lv_obj_create(parent);
    if (!box) return NULL;
    lv_obj_remove_style_all(box);
    /* Match an LVGL image: a decorative icon must not take its parent's clicks. */
    lv_obj_clear_flag(box, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
    lv_obj_t *image = lv_img_create(box);
    if (!image) { lv_obj_del(box); return NULL; }
    lv_img_set_size_mode(image, LV_IMG_SIZE_MODE_REAL);
    lv_obj_center(image);
    return box;
}

static inline void ui_image_fit(lv_event_t *event) {
    lv_obj_t *box = lv_event_get_target(event);
    lv_obj_t *img = lv_obj_get_child(box, 0);
    lv_img_header_t header;
    const void *src = lv_img_get_src(img);
    if (!src || lv_img_decoder_get_info(src, &header) != LV_RES_OK || !header.w || !header.h) return;
    int32_t width = lv_obj_get_content_width(box), height = lv_obj_get_content_height(box);
    /* A refresh can arrive before first layout. Setting zoom then would force
     * layout recursively and overwrite the size-changed handler's result. */
    if (width <= 0 || height <= 0) return;
    int32_t zx = width * 256 / header.w;
    int32_t zy = height * 256 / header.h;
    int32_t zoom = lv_event_get_user_data(event) ? LV_MAX(zx, zy) : LV_MIN(zx, zy);
    lv_img_set_zoom(img, (uint16_t)LV_CLAMP(1, zoom, UINT16_MAX));
}

typedef struct {
    lv_obj_t *box;
    lv_obj_t *replacement;
} ui_image_update_t;

static inline bool ui_images_set_src(ui_image_update_t *updates, size_t count, const void *src) {
    /* lv_img_set_src can retain an unreadable filename. Open it with the
     * registered decoders before changing any of the bound images. */
    if (src && lv_img_src_get_type(src) == LV_IMG_SRC_FILE) {
        lv_img_decoder_dsc_t probe;
        if (lv_img_decoder_open(&probe, src, lv_color_black(), 0) != LV_RES_OK) return false;
        lv_img_decoder_close(&probe);
    }
#if LV_USE_GIF
    const lv_img_dsc_t *dsc = src && lv_img_src_get_type(src) == LV_IMG_SRC_VARIABLE ? (const lv_img_dsc_t *)src : NULL;
    bool gif = dsc && dsc->header.cf == LV_IMG_CF_RAW && dsc->data && dsc->data_size >= 13
               && memcmp(dsc->data, "GIF89a", 6) == 0;
    /* A public binding can target multiple boxes. Prepare all decoders before
     * releasing any old image, so a failed update preserves the entire group. */
    for (size_t i = 0; i < count; i++) {
        lv_obj_t *image = lv_obj_get_child(updates[i].box, 0);
        bool was_gif = lv_obj_check_type(image, &lv_gif_class);
        if (!gif && !was_gif) continue;
        if (gif && was_gif) {
            /* lv_img_get_src returns the decoded canvas. gifdec retains the
             * original stream address separately for the decoder's lifetime. */
            gd_GIF *decoder = ((lv_gif_t *)image)->gif;
            if (decoder && (const void *)decoder->data == dsc->data) continue;
        }
        lv_obj_t *next = gif ? lv_gif_create(updates[i].box) : lv_img_create(updates[i].box);
        updates[i].replacement = next;
        if (!next) goto failed;
        if (gif) {
            lv_gif_set_src(next, src);
        } else {
            lv_img_set_src(next, src);
        }
        if (src && !lv_img_get_src(next)) goto failed;
        lv_img_set_size_mode(next, LV_IMG_SIZE_MODE_REAL);
        lv_img_set_zoom(next, lv_img_get_zoom(image));
        lv_obj_center(next);
    }
#endif
    for (size_t i = 0; i < count; i++) {
        lv_obj_t *box = updates[i].box;
        lv_obj_t *image = lv_obj_get_child(box, 0);
#if LV_USE_GIF
        if (updates[i].replacement) {
            lv_obj_move_to_index(updates[i].replacement, 0);
            lv_obj_del(image);
        } else if (gif) {
            continue;  /* Already playing this stream; leave its timer alone. */
        } else
#endif
        {
            lv_img_set_src(image, src);
        }
        lv_event_send(box, LV_EVENT_REFRESH, NULL);
    }
    return true;
#if LV_USE_GIF
failed:
    for (size_t i = 0; i < count; i++) {
        if (updates[i].replacement) lv_obj_del(updates[i].replacement);
    }
    return false;
#endif
}

static inline bool ui_image_set_src(lv_obj_t *box, const void *src) {
    ui_image_update_t update = {box, NULL};
    return ui_images_set_src(&update, 1, src);
}
#endif

#ifdef __cplusplus
}
#endif
'''
