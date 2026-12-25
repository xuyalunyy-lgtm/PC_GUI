#pragma once
/* Host-side names for the 8.4 driver API. Lifetime is owned by the
 * preview_host, including each display's registered input drivers. */
#include "extra/libs/png/lodepng.h"
#include "font/lv_font_loader.h"

typedef lv_disp_t lv_display_t;
typedef lv_point_t lv_point_precise_t;
typedef lv_img_dsc_t lv_image_dsc_t;
typedef lv_indev_drv_t preview_input_t;
#define lv_display_delete lv_disp_remove
#define lv_display_set_default lv_disp_set_default
#define lv_display_get_layer_top lv_disp_get_layer_top
#define lv_display_get_screen_active lv_disp_get_scr_act
#define lv_display_get_user_data(display) ((display)->driver->user_data)
#define lv_display_enable_invalidation lv_disp_enable_invalidation
#define lv_indev_get_user_data(drv) ((drv)->user_data)
#define lv_indev_get_group(indev) ((indev)->group)
#define lv_obj_get_display lv_obj_get_disp
#define lv_event_get_current_target_obj lv_event_get_current_target
#define lv_group_delete lv_group_del
#define lv_obj_get_child_count lv_obj_get_child_cnt
#define lv_obj_delete lv_obj_del
#define lv_obj_remove_state lv_obj_clear_state
#define lv_obj_remove_flag lv_obj_clear_flag
#define lv_obj_set_style_transform_rotation lv_obj_set_style_transform_angle
#define lv_obj_set_style_transform_scale lv_obj_set_style_transform_zoom
#define lv_obj_set_style_anim_duration lv_obj_set_style_anim_time
#define lv_button_create lv_btn_create
#define lv_tabview_get_tab_active lv_tabview_get_tab_act
#define lv_tabview_set_active lv_tabview_set_act
#define lv_tabview_get_tab_count(obj) lv_obj_get_child_cnt(lv_tabview_get_content(obj))
#define lv_tabview_set_tab_text lv_tabview_rename_tab
#define lv_tileview_get_tile_active lv_tileview_get_tile_act
#define lv_tileview_set_tile lv_obj_set_tile
#define lv_dropdown_get_option_count lv_dropdown_get_option_cnt
#define lv_roller_get_option_count lv_roller_get_option_cnt
#define lv_table_get_row_count lv_table_get_row_cnt
#define lv_table_set_row_count lv_table_set_row_cnt
#define lv_table_set_column_count lv_table_set_col_cnt
#define lv_table_set_column_width lv_table_set_col_width
#define lv_table_get_column_width lv_table_get_col_width
#define lv_chart_set_axis_range lv_chart_set_range
#define lv_span_get_style(span) (&(span)->style)
#define lv_spangroup_add_span lv_spangroup_new_span
#define lv_spangroup_refresh lv_spangroup_refr_mode
#define lv_color_to_u32 lv_color_to32
#define lv_font_source_han_sans_sc_14_cjk lv_font_simsun_16_cjk
#define lv_font_source_han_sans_sc_16_cjk lv_font_simsun_16_cjk
#define lv_binfont_destroy lv_font_free
#define lv_image_cache_drop lv_img_cache_invalidate_src
#define lv_image_set_scale lv_img_set_zoom
#define LV_SCALE_NONE LV_IMG_ZOOM_NONE
#define lv_gif_is_loaded(obj) (((lv_gif_t *)(obj))->gif != NULL)

/* The 8.4 loader uses synchronous filesystem callbacks. Only expose the
 * submitted subset for the duration of lv_font_load, never the OS filesystem. */
typedef struct {
    const uint8_t *bytes;
    uint32_t size, pos;
} preview_font_file_t;

static void *font_open(lv_fs_drv_t *drv, const char *path, lv_fs_mode_t mode)
{
    return mode == LV_FS_MODE_RD && strcmp(path, "subset") == 0 ? drv->user_data : NULL;
}

static lv_fs_res_t font_close(lv_fs_drv_t *drv, void *file)
{
    (void)drv;
    (void)file;
    return LV_FS_RES_OK;
}

static lv_fs_res_t font_read(lv_fs_drv_t *drv, void *file, void *buf, uint32_t n, uint32_t *read)
{
    (void)drv;
    preview_font_file_t *f = file;
    if(read) *read = 0;
    if(n > f->size - f->pos) return LV_FS_RES_FS_ERR;
    memcpy(buf, f->bytes + f->pos, n);
    f->pos += n;
    if(read) *read = n;
    return LV_FS_RES_OK;
}

static lv_fs_res_t font_seek(lv_fs_drv_t *drv, void *file, uint32_t offset, lv_fs_whence_t whence)
{
    (void)drv;
    preview_font_file_t *f = file;
    uint32_t start = whence == LV_FS_SEEK_SET ? 0 : whence == LV_FS_SEEK_CUR ? f->pos : f->size;
    if(offset > f->size - start) return LV_FS_RES_FS_ERR;
    f->pos = start + offset;
    return LV_FS_RES_OK;
}

static lv_fs_res_t font_tell(lv_fs_drv_t *drv, void *file, uint32_t *pos)
{
    (void)drv;
    *pos = ((preview_font_file_t *)file)->pos;
    return LV_FS_RES_OK;
}

static lv_font_t *lv_binfont_create_from_buffer(void *bytes, uint32_t size)
{
    static lv_fs_drv_t fs;
    if(!fs.letter) {
        lv_fs_drv_init(&fs);
        fs.letter = 'M';
        fs.open_cb = font_open;
        fs.read_cb = font_read;
        fs.tell_cb = font_tell;
        fs.seek_cb = font_seek;
        fs.close_cb = font_close;
        lv_fs_drv_register(&fs);
    }
    preview_font_file_t input = {bytes, size, 0};
    fs.user_data = &input;
    lv_font_t *font = lv_font_load("M:subset");
    fs.user_data = NULL;
    return font;
}
