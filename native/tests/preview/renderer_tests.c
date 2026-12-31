#include "renderer.h"
#include <stdio.h>
#include <string.h>

/* Also run checks in release builds with NDEBUG set. */
#define CHECK(expr)                                                                                          \
    do {                                                                                                     \
        if (!(expr)) {                                                                                       \
            fprintf(stderr, "line %d: %s\n", __LINE__, #expr);                                               \
            return 1;                                                                                        \
        }                                                                                                    \
    } while (0)

enum { WIDTH = 101, HEIGHT = 63 };
static uint8_t pixels[WIDTH * HEIGHT * 4];
#define PIXEL(x, y) (&pixels[4 * ((y) * WIDTH + (x))])

static unsigned timer_count(void) {
    unsigned count = 0;
    for (lv_timer_t *timer = lv_timer_get_next(NULL); timer; timer = lv_timer_get_next(timer))
        ++count;
    return count;
}

/* Keep the shared firmware parser in sync with the model's controlContracts test. */
static int row_limits(void) {
    const struct {
        const char *name;
        int limit;
    } cases[] = {{"list", 128}, {"table", 64}, {"tabview", 16}, {"tileview", 16}};
    preview_display *view = preview_create(320, 190);
    CHECK(view);
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        char text[2 * 129];
        const int count = cases[i].limit;
        for (int row = 0; row < count; ++row) {
            text[2 * row] = 'A';
            text[2 * row + 1] = '\n';
        }
        text[2 * count - 1] = '\0';
        const int kind = preview_kind(cases[i].name);
        CHECK(kind > 0);
        preview_widget widget = {.visible = true, .kind = kind, .maximum = 100,
                                 .width = 300, .height = 160, .opacity = 255, .text = text};
        CHECK(preview_render(view, 0, &widget, 1));
        memcpy(text + 2 * count - 1, "\nB", 3);
        CHECK(!preview_render(view, 0, &widget, 1));
    }
    preview_widget list = {.visible = true, .kind = preview_kind("list"), .maximum = 100,
                           .width = 300, .height = 160, .opacity = 255, .text = "Design",
                           .virtual_rows = true, .row_count = 700, .row_bytes = 32};
    CHECK(preview_render(view, 0, &list, 1));
    preview_wheel(view, 50, 60, -120);
    preview_tick(view, 250);
    preview_widget empty = list;
    empty.row_count = 0;
    preview_update(view, &list, &empty, 1);
    preview_tick(view, 100);
    preview_update(view, &empty, &list, 1);
    preview_tick(view, 100);
    preview_destroy(view);
    return 0;
}

int main(void) {
    CHECK(!preview_create(0, HEIGHT));
    preview_widget items[] = {
        {.button = true,
         .visible = false,
         .x = 1,
         .y = 1,
         .width = 10,
         .height = 10,
         .background = 0x00ff00,
         .opacity = 255},
        {.button = true,
         .visible = true,
         .x = 15,
         .y = 10,
         .width = 60,
         .height = 40,
         .background = 0xff0000,
         .opacity = 255,
         .radius = 10},
        {.visible = true,
         .x = 80,
         .y = 30,
         .width = 14,
         .height = 24,
         .background = 0xffffff,
         .opacity = 128},
    };
    unsigned timers_after_destroy = 0;
    for (int pass = 0; pass < 2; ++pass) {
        preview_display *view = preview_create(WIDTH, HEIGHT);
        CHECK(view);
        CHECK(preview_render(view, 0x0000ff, items, 3));
        preview_read_rows(view, 0, HEIGHT, pixels);
        CHECK(!memcmp(PIXEL(100, 62), "\x00\x00\xff\xff", 4));
        CHECK(!memcmp(PIXEL(45, 30), "\xff\x00\x00\xff", 4));
        CHECK(PIXEL(15, 10)[2] == 255);
        CHECK(PIXEL(4, 4)[2] == 255);
        CHECK(PIXEL(83, 40)[0] >= 115 && PIXEL(83, 40)[0] <= 140);
        CHECK(preview_pointer(view, 4, 4, true) == -1);
        CHECK(preview_pointer(view, 4, 4, false) == -1);
        CHECK(preview_pointer(view, 45, 30, true) == -1);
        preview_read_rows(view, 0, HEIGHT, pixels);
        CHECK(PIXEL(45, 30)[0] < 220 && PIXEL(45, 30)[0] >= 170);
        uint32_t before = lv_tick_get();
        preview_tick(view, 37);
        CHECK(lv_tick_get() - before == 37);
        CHECK(preview_pointer(view, 45, 30, false) == 1);
        CHECK(preview_pointer(view, 45, 30, false) == -1);
        CHECK(preview_pointer(view, 45, 30, true) == -1);
        CHECK(preview_render(view, 0x0000ff, items, 3));
        CHECK(preview_pointer(view, 45, 30, false) == -1);
        CHECK(preview_pointer(view, 45, 30, true) == -1);
        CHECK(preview_pointer(view, 45, 30, false) == 1);

        /* The desktop renderer must own every frame after returning. Verify
           both page deletion and display deletion unregister the LVGL timer. */
        uint8_t rgba[] = {255, 0, 0, 255, 0, 255, 0, 255};
        preview_widget image = {.kind = preview_kind("image"),
                                .visible = true,
                                .width = 1,
                                .height = 1,
                                .pixels = rgba,
                                .frame_count = 2,
                                .frame_ms = 50,
                                .opacity = 255};
        const unsigned existing_timers = timer_count();
        CHECK(!preview_video(view, 1, rgba, 4, true)); /* A button. */
        CHECK(preview_render(view, 0, &image, 1));
        CHECK(!preview_video(view, 0, rgba, 4, true)); /* A timed sequence. */
        CHECK(timer_count() == existing_timers + 1);
        memset(rgba, 0, sizeof(rgba));
        preview_tick(view, 50);
        preview_read_rows(view, 0, 1, pixels);
        CHECK(!memcmp(PIXEL(0, 0), "\x00\xff\x00\xff", 4));
        preview_tick(view, 50);
        preview_read_rows(view, 0, 1, pixels);
        CHECK(!memcmp(PIXEL(0, 0), "\xff\x00\x00\xff", 4));
        CHECK(preview_render(view, 0, NULL, 0));
        CHECK(timer_count() == existing_timers);
        CHECK(!preview_video(view, 0, rgba, 4, true));
        preview_widget poster = image;
        poster.frame_count = 1;
        poster.frame_ms = 0;
        CHECK(preview_render(view, 0, &poster, 1));
        CHECK(!preview_video(view, -1, rgba, 4, true));
        CHECK(!preview_video(view, 1, rgba, 4, true));
        CHECK(!preview_video(view, 0, NULL, 4, true));
        CHECK(!preview_video(view, 0, rgba, 8, true));
        CHECK(!preview_video(view, 0, rgba, 3, true));
        before = lv_tick_get();
        for (unsigned i = 0; i < 100; ++i) {
            rgba[0] = i % 2 ? 255 : 0;
            rgba[1] = i % 2 ? 0 : 255;
            rgba[3] = 255;
            CHECK(preview_video(view, 0, rgba, 4, true));
            preview_read_rows(view, 0, 1, pixels);
            CHECK(!memcmp(PIXEL(0, 0), rgba, 4));
        }
        CHECK(lv_tick_get() == before && timer_count() == existing_timers);
        CHECK(preview_render(view, 0, &image, 1));
        preview_destroy(view);
        if (pass == 0)
            timers_after_destroy = timer_count();
        else
            CHECK(timer_count() == timers_after_destroy);
    }

    /* A live cursor can differ from that of a prefilled field. Assert the
       actual text after real pointer events as well as the wire-level frames. */
    preview_display *view = preview_create(320, 190);
    CHECK(view);
    preview_widget fields[] = {
        {.kind = preview_kind("keyboard"),
         .input_index = 1,
         .value = 2,
         .maximum = 100,
         .visible = true,
         .x = 10,
         .y = 60,
         .width = 300,
         .height = 120,
         .opacity = 255,
         .text = ""},
        {.kind = preview_kind("textarea"),
         .input_index = -1,
         .maximum = 100,
         .visible = true,
         .x = 8,
         .y = 5,
         .width = 136,
         .height = 46,
         .opacity = 255,
         .text = ""},
    };
#ifdef PREVIEW_LVGL8
    lv_obj_t *root = lv_obj_get_child(lv_scr_act(), 0);
#else
    lv_obj_t *root = lv_obj_get_child(lv_screen_active(), 0);
#endif
    CHECK(preview_render(view, 0, fields, 2));
    lv_obj_t *field = lv_obj_get_child(root, 1);
    CHECK(lv_keyboard_get_textarea(lv_obj_get_child(root, 0)) == field);
    CHECK(!strcmp(lv_textarea_get_text(field), ""));
    CHECK(preview_pointer(view, 40, 75, true) == -1);
    CHECK(preview_pointer(view, 40, 75, false) == -1);
    CHECK(!strcmp(lv_textarea_get_text(field), "1"));
    CHECK(preview_pointer(view, 100, 75, true) == -1);
    CHECK(preview_pointer(view, 100, 75, false) == -1);
    CHECK(!strcmp(lv_textarea_get_text(field), "12"));
    fields[0].input_index = -1;
    CHECK(preview_render(view, 0, fields, 2));
    CHECK(!lv_keyboard_get_textarea(lv_obj_get_child(root, 0)));
    CHECK(preview_pointer(view, 40, 75, true) == -1);
    CHECK(preview_pointer(view, 40, 75, false) == -1);
    CHECK(!strcmp(lv_textarea_get_text(lv_obj_get_child(root, 1)), ""));
    preview_destroy(view);
    CHECK(row_limits() == 0);
    return 0;
}
