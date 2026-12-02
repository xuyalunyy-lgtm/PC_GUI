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

int main(void)
{
    lv_init();
    lv_display_t *display = lv_display_create(480, 320);
    CHECK(display);
    ui_router_t *router = ui_router_create(lv_screen_active(), NULL, NULL);
    CHECK(router);
    const lv_font_t *title_font = lv_obj_get_style_text_font(ui_router_page_basic(router)->title, LV_PART_MAIN);
    lv_font_glyph_dsc_t glyph;
    CHECK(title_font != LV_FONT_DEFAULT);
    CHECK(lv_font_get_glyph_dsc(title_font, &glyph, 0x57FA, 0)); /* 基, in the title */
    CHECK(glyph.resolved_font == title_font);
    CHECK(ui_router_navigate(router, UI_PAGE_ID_INPUT));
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
