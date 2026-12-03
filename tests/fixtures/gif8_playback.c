/* Exercise the exported image box and its actual LVGL 8 decoder. */
#include "ui_generated.h"
#include "ui_lvgl8.h"
#include "ui_component_badge.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

LV_IMG_DECLARE(ui_img_demo);
LV_IMG_DECLARE(ui_img_placeholder);
LV_IMG_DECLARE(ui_img_large);
LV_IMG_DECLARE(ui_img_second);

#if LV_USE_GIF
static bool logged_asset;
static void log_message(const char *message)
{
    if (strstr(message, "large.gif")) logged_asset = true;
}
#endif

static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels)
{
    (void)area;
    (void)pixels;
    lv_disp_flush_ready(drv);
}

int main(int argc, char **argv)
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
#if LV_USE_GIF
    if (argc == 2 && strcmp(argv[1], "saved") == 0) {
        if (!ui_router_page_saved(router)) return 30;
        /* Either decoder fits; allocating both exceeds the 48 KiB heap. */
        if (ui_control_saved_icon_set_asset(router, &ui_img_placeholder) != UI_CONTROL_OK) return 31;
        if (ui_control_saved_icon_set_asset(router, &ui_img_second) != UI_CONTROL_OK) {
            lv_mem_monitor_t mem;
            lv_mem_monitor(&mem);
            fprintf(stderr, "alternate GIF did not fit: %lu free, %lu contiguous\n",
                    (unsigned long)mem.free_size, (unsigned long)mem.free_biggest_size);
            return 40;
        }
        if (ui_controls_begin_update(router) != UI_CONTROL_QUEUED ||
            ui_control_saved_icon_set_asset(router, &ui_img_large) != UI_CONTROL_QUEUED) return 41;
        if (ui_router_navigate(router, UI_PAGE_ID_LARGE)) return 32;
        ui_page_saved_t *saved = ui_router_page_saved(router);
        if (!saved || !ui_router_current_root(router)) return 33;
        lv_obj_t *child = lv_obj_get_child(saved->icon, 0);
        if (!lv_obj_check_type(child, &lv_gif_class) ||
            (const void *)((lv_gif_t *)child)->gif->data != ui_img_second.data) return 34;
        if (ui_controls_end_update(router) != UI_CONTROL_APPLY_FAILED ||
            lv_obj_get_child(saved->icon, 0) != child) return 42;
        if (ui_router_back(router)) return 35;  /* Failed navigation must not push history. */
        ui_router_destroy(router);
        return lv_mem_test() == LV_RES_OK ? 0 : 36;
    }
#endif
    lv_obj_t *box = ui_router_page_home(router)->anim;
    lv_obj_update_layout(box);
    lv_obj_t *image = lv_obj_get_child(box, 0);
    fprintf(stderr, "box %d x %d, content %d x %d, image zoom %u\n", lv_obj_get_width(box),
            lv_obj_get_height(box), lv_obj_get_content_width(box), lv_obj_get_content_height(box), lv_img_get_zoom(image));
    const void *old_src = lv_img_get_src(image);
    if (ui_control_home_anim_set_asset(router, "S:missing.bin") != UI_CONTROL_APPLY_FAILED ||
        image != lv_obj_get_child(box, 0) || old_src != lv_img_get_src(image)) return 37;
#if LV_USE_GIF
    lv_log_register_print_cb(log_message);
    if (!lv_obj_check_type(image, &lv_gif_class)) return 3;
    const lv_img_dsc_t *frame = lv_img_get_src(image);
    if (!frame || frame->header.w != 64 || frame->header.h != 48) return 4;
    size_t len = 64 * 48 * LV_IMG_PX_SIZE_ALPHA_BYTE;
    void *first = malloc(len);
    if (!first) return 5;
    memcpy(first, frame->data, len);
    int changed = 0;
    for (int tick = 0; tick < 100 && !changed; ++tick) {
        if (ui_control_home_anim_set_asset(router, &ui_img_demo) != UI_CONTROL_OK) return 12;
        if (image != lv_obj_get_child(box, 0)) return 13;
        lv_tick_inc(10);
        lv_timer_handler();
        changed = memcmp(first, frame->data, len) != 0;
    }
    free(first);
    if (!changed) return 6;
    if (lv_img_get_zoom(image) != 128) return 11;
    if (!ui_image_set_src(box, &ui_img_placeholder) || !lv_obj_check_type(lv_obj_get_child(box, 0), &lv_img_class)) return 7;
    if (!ui_image_set_src(box, &ui_img_demo) || !lv_obj_check_type(lv_obj_get_child(box, 0), &lv_gif_class)) return 8;
    image = lv_obj_get_child(box, 0);
    frame = lv_img_get_src(image);
    /* The decoder for 128x128 at 16-bit depth needs more than the entire 48 KiB pool. */
    if (ui_control_home_anim_set_asset(router, &ui_img_large) != UI_CONTROL_APPLY_FAILED) return 14;
    if (image != lv_obj_get_child(box, 0) || lv_img_get_src(image) != frame) return 15;
    if (ui_router_navigate(router, UI_PAGE_ID_LARGE) || !logged_asset || !ui_router_page_home(router)) return 16;
    if (!ui_router_navigate(router, UI_PAGE_ID_OTHER)) return 17;
    /* Leave room for one decoder, but not two. Both boxes share a binding. */
    ui_page_other_t *other = ui_router_page_other(router);
    lv_mem_monitor_t mem;
    lv_mem_monitor(&mem);
    void *reserve = mem.free_biggest_size > 24000 ? lv_mem_alloc(mem.free_biggest_size - 24000) : NULL;
    if (!ui_image_set_src(other->left, &ui_img_demo) || !ui_image_set_src(other->left, &ui_img_placeholder)) return 22;
    if (ui_page_other_set_asset(other, UI_PAGE_OTHER_ASSET_LINKED, &ui_img_demo)) return 23;
    if (lv_img_get_src(lv_obj_get_child(other->left, 0)) != &ui_img_placeholder ||
        lv_img_get_src(lv_obj_get_child(other->right, 0)) != &ui_img_placeholder) return 24;
    if (reserve) lv_mem_free(reserve);
    if (ui_control_home_anim_set_asset(router, &ui_img_large) != UI_CONTROL_DEFERRED) return 18;
    if (ui_router_back(router) || !ui_router_page_other(router)) return 19;
    if (!ui_router_back(router) || !ui_router_page_home(router)) return 20;
    if (ui_component_badge_create(lv_scr_act(), 32, 24)) return 21;
    if (!lv_obj_check_type(lv_obj_get_child(ui_router_page_home(router)->anim, 0), &lv_gif_class)) return 25;
#else
    if (lv_img_get_src(image) != &ui_img_demo || lv_img_get_zoom(image) != 128) return 9;
    if (ui_img_demo.header.cf != LV_IMG_CF_TRUE_COLOR ||
        ui_img_demo.data_size != 64 * 48 * sizeof(lv_color_t)) return 43;
#endif
    FILE *file = fopen("valid.bin", "wb");
    if (!file || fwrite(&ui_img_placeholder.header, sizeof(lv_img_header_t), 1, file) != 1 ||
        fwrite(ui_img_placeholder.data, 1, ui_img_placeholder.data_size, file) != ui_img_placeholder.data_size ||
        fclose(file)) return 38;
    if (ui_control_home_anim_set_asset(router, "S:valid.bin") != UI_CONTROL_OK) return 39;
    ui_router_destroy(router);
    lv_tick_inc(200);
    lv_timer_handler();
    return lv_mem_test() == LV_RES_OK ? 0 : 10;
}
