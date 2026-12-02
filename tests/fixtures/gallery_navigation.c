/* Exercise the delivered API using a headless LVGL display. */
#include "ui_generated.h"
#include <stdio.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Failed: %s\n", #expr); return 1; } } while (0)

static bool fail_next_snapshot;

/* Only the generated router is compiled with lv_malloc redirected here. */
void *test_router_malloc(size_t bytes)
{
    if (fail_next_snapshot) {
        fail_next_snapshot = false;
        return NULL;
    }
    return lv_malloc(bytes);
}

int main(int argc, char **argv)
{
    bool small = argc == 2 && strcmp(argv[1], "small") == 0;
    lv_init();
    lv_display_t *display = lv_display_create(small ? 320 : 480, small ? 240 : 320);
    CHECK(display);
    ui_router_t *router = ui_router_create(lv_screen_active(), NULL, NULL);
    CHECK(router);
    const lv_font_t *title_font = lv_obj_get_style_text_font(ui_router_page_basic(router)->title, LV_PART_MAIN);
    lv_font_glyph_dsc_t glyph;
    CHECK(title_font != LV_FONT_DEFAULT);
    CHECK(lv_font_get_glyph_dsc(title_font, &glyph, 0x57FA, 0)); /* 基, in the title */
    CHECK(glyph.resolved_font == title_font);
    lv_obj_update_layout(lv_screen_active());
    lv_obj_t *title = ui_router_page_basic(router)->title;
    lv_point_t measured;
    lv_text_get_size(&measured, lv_label_get_text(title), title_font,
                     lv_obj_get_style_text_letter_space(title, LV_PART_MAIN),
                     lv_obj_get_style_text_line_space(title, LV_PART_MAIN),
                     lv_obj_get_content_width(title), LV_TEXT_FLAG_NONE);
    CHECK(measured.y <= lv_obj_get_content_height(title));
    lv_obj_t *next = ui_router_page_basic(router)->next;
    lv_area_t box;
    lv_obj_get_coords(next, &box);
    CHECK(box.x1 == (small ? 220 : 330) && box.y1 == (small ? 20 : 10));
    CHECK(lv_area_get_width(&box) == (small ? 87 : 130));
    CHECK(lv_area_get_height(&box) == (small ? 23 : 34));
    lv_point_t point = {(box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2};
    CHECK(lv_indev_search_obj(lv_screen_active(), &point) == next);
    lv_obj_send_event(next, LV_EVENT_CLICKED, NULL);
    CHECK(ui_router_current_page(router) == UI_PAGE_ID_INPUT);
    char text[512];
    memset(text, 'A', 300);
    text[300] = '\0';
    const char *suffix = "\xE4\xB8\xAD\xE6\x96\x87-End"; /* 中文-End */
    for (int pass = 0; pass < 2; ++pass) {
        if (pass == 1) strcpy(text + 254, suffix);
        ui_page_input_t *page = ui_router_page_input(router);
        CHECK(page);
        const lv_font_t *input_font = lv_obj_get_style_text_font(page->name_input, LV_PART_MAIN);
        CHECK(lv_font_get_glyph_dsc(input_font, &glyph, 0x6587, 0)); /* 文, supplied by the board font */
        CHECK(glyph.resolved_font == LV_FONT_DEFAULT);
        lv_textarea_set_text(page->name_input, text);
        if (pass == 0) {
            fail_next_snapshot = true;
            CHECK(!ui_router_navigate(router, UI_PAGE_ID_DATA));
            CHECK(ui_router_page_input(router) == page);
            CHECK(strcmp(lv_textarea_get_text(page->name_input), text) == 0);
        }
        CHECK(ui_router_navigate(router, UI_PAGE_ID_DATA));
        CHECK(ui_router_navigate(router, UI_PAGE_ID_EXTRA));
        lv_obj_update_layout(lv_screen_active());
        ui_page_extra_t *extra = ui_router_page_extra(router);
        CHECK(lv_obj_get_width(extra->hero) == (small ? 80 : 120));
        CHECK(lv_image_get_inner_align(extra->hero) == LV_IMAGE_ALIGN_CONTAIN);
        CHECK(lv_obj_get_width(extra->card) == (small ? 64 : 96));
        CHECK(ui_router_back(router));
        CHECK(ui_router_back(router));
        page = ui_router_page_input(router);
        CHECK(page && strcmp(lv_textarea_get_text(page->name_input), text) == 0);
    }
    ui_router_destroy(router);
    lv_display_delete(display);
    lv_deinit();
    return 0;
}
