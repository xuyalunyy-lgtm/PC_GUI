/* Exercise the exported image box and its actual LVGL 8 decoder. */
#include "ui_generated.h"
#include "ui_lvgl8.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

LV_IMG_DECLARE(ui_img_demo);
LV_IMG_DECLARE(ui_img_placeholder);

static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels)
{
    (void)area;
    (void)pixels;
    lv_disp_flush_ready(drv);
}

int main(void)
{
    lv_init();
    static lv_color_t pixels[96 * 8];
    static lv_disp_draw_buf_t buffer;
    static lv_disp_drv_t display;
    lv_disp_draw_buf_init(&buffer, pixels, NULL, 96 * 8);
    lv_disp_drv_init(&display);
    display.hor_res = 96;
    display.ver_res = 72;
    display.draw_buf = &buffer;
    display.flush_cb = flush;
    if (!lv_disp_drv_register(&display)) return 1;
    ui_router_t *router = ui_router_create(lv_scr_act(), NULL, NULL);
    if (!router) return 2;
    lv_obj_t *box = ui_router_page_home(router)->anim;
    lv_obj_update_layout(box);
    lv_obj_t *image = lv_obj_get_child(box, 0);
    fprintf(stderr, "box %d x %d, content %d x %d, image zoom %u\n", lv_obj_get_width(box),
            lv_obj_get_height(box), lv_obj_get_content_width(box), lv_obj_get_content_height(box), lv_img_get_zoom(image));
#if LV_USE_GIF
    if (!lv_obj_check_type(image, &lv_gif_class)) return 3;
    const lv_img_dsc_t *frame = lv_img_get_src(image);
    if (!frame || frame->header.w != 64 || frame->header.h != 48) return 4;
    size_t len = 64 * 48 * LV_IMG_PX_SIZE_ALPHA_BYTE;
    void *first = malloc(len);
    if (!first) return 5;
    memcpy(first, frame->data, len);
    int changed = 0;
    for (int tick = 0; tick < 100 && !changed; ++tick) {
        lv_tick_inc(10);
        lv_timer_handler();
        changed = memcmp(first, frame->data, len) != 0;
    }
    free(first);
    if (!changed) return 6;
    if (lv_img_get_zoom(image) != 128) return 11;
    ui_image_set_src(box, &ui_img_placeholder);
    if (!lv_obj_check_type(lv_obj_get_child(box, 0), &lv_img_class)) return 7;
    ui_image_set_src(box, &ui_img_demo);
    if (!lv_obj_check_type(lv_obj_get_child(box, 0), &lv_gif_class)) return 8;
#else
    if (lv_img_get_src(image) != &ui_img_demo || lv_img_get_zoom(image) != 128) return 9;
#endif
    ui_router_destroy(router);
    lv_tick_inc(200);
    lv_timer_handler();
    return lv_mem_test() == LV_RES_OK ? 0 : 10;
}
