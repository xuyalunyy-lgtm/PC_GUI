#include "studio_ui.h"
#include "core/studio_features.h"
#include "assets/fonts/studio_glyphs.h"

#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Runs against the project with 4-bit glyphs ("fontBpp": 4) that
   studio_export_test wrote. Every glyph of every font is read through the
   callbacks of the export, and every page is drawn with three sets of fonts:
     - the fonts of the export,
     - LVGL's own font engine (lv_font_fmt_txt, 4 bits a pixel) over the SAME
       stored bytes: the bytes are in LVGL's layout,
     - a byte a pixel with the value level * 17: what the preview draws.
   The three frames must be the same, pixel for pixel.
   Argument: the height of the display's draw buffer in rows, 5 without one.
   A low buffer cuts the glyphs into bands, where LVGL 8 starts in the middle
   of the packed rows. 0 draws the whole screen at once. */
#if !defined(STUDIO_GLYPH_BITS) || STUDIO_GLYPH_BITS != 4
#error "glyph_check.c is for an export with 4-bit glyphs."
#endif
#if LV_COLOR_DEPTH != 16
#error "glyph_check.c compares RGB565 frames."
#endif

#define PIXELS (STUDIO_WIDTH * STUDIO_HEIGHT)
#define UNDRAWN 0xF81F /* not a colour of the fixture: every pixel must arrive */
static uint16_t frame[PIXELS];

#if LVGL_VERSION_MAJOR == 8
#define child_count lv_obj_get_child_cnt
static void flush(lv_disp_drv_t *driver, const lv_area_t *area, lv_color_t *data) {
    for (lv_coord_t y = area->y1; y <= area->y2; ++y)
        for (lv_coord_t x = area->x1; x <= area->x2; ++x)
            frame[y * STUDIO_WIDTH + x] = (data++)->full;
    lv_disp_flush_ready(driver);
}
#else
#define child_count lv_obj_get_child_count
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    const int32_t width = lv_area_get_width(area);
    const uint32_t stride = lv_draw_buf_width_to_stride((uint32_t)width, LV_COLOR_FORMAT_RGB565);
    for (int32_t y = area->y1; y <= area->y2; ++y)
        memcpy(&frame[y * STUDIO_WIDTH + area->x1], data + (size_t)(y - area->y1) * stride,
               (size_t)width * 2);
    lv_display_flush_ready(display);
}
#endif

/* A font of the export and the fonts it is compared with. */
typedef struct {
    const lv_font_t *font;
    lv_font_t native, plain, wrong;
    lv_font_fmt_txt_dsc_t native_dsc, wrong_dsc;
    lv_font_fmt_txt_cmap_t map;
    lv_font_fmt_txt_glyph_dsc_t *native_glyphs;
    uint16_t *codes;
    uint8_t *bytes;   /* a byte a pixel */
    uint8_t *swapped; /* the stored bytes with their halves exchanged */
    uint32_t *starts; /* of each glyph in bytes */
} twin_t;
#define MAX_FONTS 8
static twin_t twins[MAX_FONTS];
static int twin_count;

static void *block(size_t count, size_t size) {
    void *memory = calloc(count ? count : 1, size);
    assert(memory);
    return memory;
}

/* The level of one pixel in the layout of LVGL's 4-bit fonts. */
static uint8_t level(const uint8_t *stored, uint32_t pixel) {
    const uint8_t pair = stored[pixel >> 1];
    return (uint8_t)((pixel & 1) ? (pair & 0x0f) : (pair >> 4));
}

static const glyph_t *find(const twin_t *twin, uint32_t cp, uint32_t *index) {
    const glyph_set_t *set = twin->font->dsc;
    for (uint32_t i = 0; i < set->count; ++i)
        if (set->glyphs[i].codepoint == cp) {
            *index = i;
            return &set->glyphs[i];
        }
    return NULL;
}

/* The reference with a byte a pixel: the metrics of the export, and the
   pixels handed out as an 8-bit project hands out its own. */
static bool plain_describe(const lv_font_t *font, lv_font_glyph_dsc_t *out, uint32_t cp, uint32_t next) {
    const twin_t *twin = font->dsc;
    if (!twin->font->get_glyph_dsc(twin->font, out, cp, next))
        return false;
#if LVGL_VERSION_MAJOR == 8
    out->bpp = 8;
#else
    out->format = LV_FONT_GLYPH_FORMAT_A8;
    STUDIO_GLYPH_STRIDE(out, out->box_w);
#endif
    return true;
}

#if LVGL_VERSION_MAJOR == 8
static const uint8_t *plain_bitmap(const lv_font_t *font, uint32_t cp) {
    const twin_t *twin = font->dsc;
    uint32_t index = 0;
    return find(twin, cp, &index) ? twin->bytes + twin->starts[index] : NULL;
}
#else
#if STUDIO_GLYPH_CALLBACK_HAS_CODE
static const void *plain_bitmap(lv_font_glyph_dsc_t *info, uint32_t cp, lv_draw_buf_t *buffer) {
#else
static const void *plain_bitmap(lv_font_glyph_dsc_t *info, lv_draw_buf_t *buffer) {
    const uint32_t cp = STUDIO_GLYPH_CODE(info);
#endif
    const twin_t *twin = info->resolved_font->dsc;
    uint32_t index = 0;
    const glyph_t *g = find(twin, cp, &index);
    if (!g)
        return NULL;
    const uint8_t *src = twin->bytes + twin->starts[index];
    if (STUDIO_GLYPH_RAW(info))
        return src;
    if (!buffer)
        return NULL;
    for (uint16_t y = 0; y < g->height; ++y)
        memcpy(buffer->data + (size_t)y * buffer->header.stride, src + (size_t)y * g->width, g->width);
    return buffer;
}

/* One glyph through LVGL into a byte a pixel. */
static const void *glyph_copy(lv_font_glyph_dsc_t *dsc, uint32_t cp, lv_draw_buf_t *to) {
#if STUDIO_GLYPH_CALLBACK_HAS_CODE
    return lv_font_get_glyph_bitmap(dsc, cp, to);
#else
    (void)cp;
    return lv_font_get_glyph_bitmap(dsc, to);
#endif
}
#endif

/* Every glyph of the font through its callbacks: what they report, and the
   pixels they hand out. The last glyph of a font is one of them. */
static void check_font(const twin_t *twin) {
    const lv_font_t *font = twin->font;
    const glyph_set_t *set = font->dsc;
    lv_font_glyph_dsc_t none;
    memset(&none, 0, sizeof none);
    assert(!font->get_glyph_dsc(font, &none, 0x10FFFF, 0));
    for (uint32_t i = 0; i < set->count; ++i) {
        const glyph_t *g = &set->glyphs[i];
        const uint32_t area = (uint32_t)g->width * g->height;
        const uint8_t *stored = set->pixels + g->offset;
        lv_font_glyph_dsc_t mine, theirs;
        memset(&mine, 0xff, sizeof mine); /* 9.1 and 9.2 hand over what was there */
        memset(&theirs, 0, sizeof theirs);
        assert(lv_font_get_glyph_dsc(font, &mine, g->codepoint, 0) && mine.resolved_font == font);
        assert(lv_font_get_glyph_dsc(&twin->native, &theirs, g->codepoint, 0));
        assert(mine.box_w == g->width && mine.box_h == g->height && mine.adv_w == g->advance);
        assert(mine.ofs_x == g->left && mine.ofs_y == g->bottom && !mine.is_placeholder);
        assert(theirs.box_w == mine.box_w && theirs.box_h == mine.box_h && theirs.adv_w == mine.adv_w);
        assert(theirs.ofs_x == mine.ofs_x && theirs.ofs_y == mine.ofs_y);
        /* The half byte after an odd number of pixels is 0, as in LVGL's fonts. */
        if (area & 1)
            assert(!(stored[area / 2] & 0x0f));
#if LVGL_VERSION_MAJOR == 8
        /* LVGL 8 draws from the stored bytes, as from its own 4-bit font. */
        assert(mine.bpp == 4 && theirs.bpp == 4);
        assert(lv_font_get_glyph_bitmap(font, g->codepoint) == stored);
        if (area)
            assert(lv_font_get_glyph_bitmap(&twin->native, g->codepoint) == stored);
#else
        assert(mine.format == LV_FONT_GLYPH_FORMAT_A4 && theirs.format == LV_FONT_GLYPH_FORMAT_A4);
        if (!area)
            continue;
        lv_draw_buf_t *a = lv_draw_buf_create(g->width, g->height, LV_COLOR_FORMAT_A8, 0);
        lv_draw_buf_t *b = lv_draw_buf_create(g->width, g->height, LV_COLOR_FORMAT_A8, 0);
        assert(a && b && a->header.stride >= g->width && b->header.stride == a->header.stride);
        assert(glyph_copy(&mine, g->codepoint, a) == a && glyph_copy(&theirs, g->codepoint, b) == b);
        for (uint32_t p = 0; p < area; ++p) {
            const size_t at = (size_t)(p / g->width) * a->header.stride + p % g->width;
            assert(a->data[at] == level(stored, p) * 17 && b->data[at] == a->data[at]);
        }
        lv_draw_buf_destroy(a);
        lv_draw_buf_destroy(b);
#if !STUDIO_LVGL_BEFORE(9, 3)
        /* A renderer that asks for the stored glyph gets the packed bytes
           and no stride, exactly as from LVGL's own 4-bit font. */
        assert(mine.stride == 0 && theirs.stride == 0);
        mine.req_raw_bitmap = 1;
        theirs.req_raw_bitmap = 1;
        assert(font->get_glyph_bitmap(&mine, NULL) == stored);
        assert(twin->native.get_glyph_bitmap(&theirs, NULL) == stored);
#endif
#endif
    }
}

static twin_t *twin_of(const lv_font_t *font) {
    for (int i = 0; i < twin_count; ++i)
        if (twins[i].font == font)
            return &twins[i];
    assert(twin_count < MAX_FONTS && font->get_glyph_dsc == studio_describe_glyph);
    twin_t *twin = &twins[twin_count++];
    const glyph_set_t *set = font->dsc;
    assert(set && set->count);
    uint32_t stored = 0, pixels = 0;
    for (uint32_t i = 0; i < set->count; ++i) {
        const glyph_t *g = &set->glyphs[i];
        /* Sorted, and one after the other: (width * height * 4 + 7) / 8
           bytes each, every glyph from a whole byte. */
        assert(g->offset == stored && (!i || g->codepoint > set->glyphs[i - 1].codepoint));
        stored += ((uint32_t)g->width * g->height * 4 + 7) / 8;
        pixels += (uint32_t)g->width * g->height;
    }
    const uint32_t first = set->glyphs[0].codepoint, last = set->glyphs[set->count - 1].codepoint;
    assert(last - first < 0xFFFF && stored < (1u << 20));
    twin->font = font;
    twin->bytes = block(pixels, 1);
    twin->swapped = block(stored, 1);
    twin->starts = block(set->count, sizeof *twin->starts);
    twin->codes = block(set->count, sizeof *twin->codes);
    twin->native_glyphs = block(set->count + 1, sizeof *twin->native_glyphs);
    uint32_t at = 0;
    for (uint32_t i = 0; i < set->count; ++i) {
        const glyph_t *g = &set->glyphs[i];
        const uint32_t area = (uint32_t)g->width * g->height;
        const uint8_t *src = set->pixels + g->offset;
        twin->starts[i] = at;
        for (uint32_t p = 0; p < area; ++p)
            twin->bytes[at++] = (uint8_t)(level(src, p) * 17);
        for (uint32_t b = 0; b < (area + 1) / 2; ++b)
            twin->swapped[g->offset + b] = (uint8_t)((src[b] << 4) | (src[b] >> 4));
        /* What a glyph of LVGL's own fonts can say. */
        assert(g->width < 256 && g->height < 256 && g->advance < 256);
        assert(g->left >= -128 && g->left < 128 && g->bottom >= -128 && g->bottom < 128);
        lv_font_fmt_txt_glyph_dsc_t *n = &twin->native_glyphs[i + 1];
        n->bitmap_index = g->offset;
        n->adv_w = (uint32_t)g->advance * 16;
        n->box_w = (uint8_t)g->width;
        n->box_h = (uint8_t)g->height;
        n->ofs_x = (int8_t)g->left;
        n->ofs_y = (int8_t)g->bottom;
        twin->codes[i] = (uint16_t)(g->codepoint - first);
    }
    twin->map.range_start = first;
    twin->map.range_length = (uint16_t)(last - first + 1);
    twin->map.glyph_id_start = 1;
    twin->map.unicode_list = twin->codes;
    twin->map.list_length = (uint16_t)set->count;
    twin->map.type = LV_FONT_FMT_TXT_CMAP_SPARSE_TINY;
    twin->native_dsc.glyph_bitmap = set->pixels;
    twin->native_dsc.glyph_dsc = twin->native_glyphs;
    twin->native_dsc.cmaps = &twin->map;
    twin->native_dsc.cmap_num = 1;
    twin->native_dsc.bpp = 4;
    twin->native_dsc.bitmap_format = LV_FONT_FMT_TXT_PLAIN;
    twin->native.get_glyph_dsc = lv_font_get_glyph_dsc_fmt_txt;
    twin->native.get_glyph_bitmap = lv_font_get_bitmap_fmt_txt;
    twin->native.line_height = font->line_height;
    twin->native.base_line = font->base_line;
    twin->native.dsc = &twin->native_dsc;
    twin->wrong_dsc = twin->native_dsc;
    twin->wrong_dsc.glyph_bitmap = twin->swapped;
    twin->wrong = twin->native;
    twin->wrong.dsc = &twin->wrong_dsc;
    twin->plain = twin->native;
    twin->plain.get_glyph_dsc = plain_describe;
    twin->plain.get_glyph_bitmap = plain_bitmap;
    twin->plain.dsc = twin;
    check_font(twin);
    return twin;
}

/* The labels of the page that is shown, and the fonts they were given. */
#define MAX_LABELS 32
static lv_obj_t *labels[MAX_LABELS];
static twin_t *label_twins[MAX_LABELS];
static int label_count;

static void collect(lv_obj_t *page) {
    label_count = 0;
    for (uint32_t i = 0; i < child_count(page); ++i) {
        lv_obj_t *label = lv_obj_get_child(lv_obj_get_child(page, (int32_t)i), 0);
        if (!label || !lv_obj_check_type(label, &lv_label_class))
            continue;
        assert(label_count < MAX_LABELS);
        labels[label_count] = label;
        label_twins[label_count++] = twin_of(lv_obj_get_style_text_font(label, LV_PART_MAIN));
    }
    assert(label_count > 0);
}

enum { EXPORTED, NATIVE, PLAIN, WRONG };
static void render(lv_obj_t *host, int fonts, lv_opa_t opa, uint16_t *out) {
    for (int i = 0; i < label_count; ++i) {
        const twin_t *twin = label_twins[i];
        lv_obj_set_style_text_font(labels[i],
                                   fonts == EXPORTED ? twin->font
                                   : fonts == NATIVE ? &twin->native
                                   : fonts == PLAIN  ? &twin->plain
                                                     : &twin->wrong,
                                   0);
        lv_obj_set_style_text_opa(labels[i], opa, 0);
    }
    lv_obj_invalidate(host);
    for (int i = 0; i < PIXELS; ++i)
        frame[i] = UNDRAWN;
    lv_refr_now(NULL);
    for (int i = 0; i < PIXELS; ++i)
        assert(frame[i] != UNDRAWN);
    memcpy(out, frame, sizeof frame);
}

static int same(const char *name, int page, const uint16_t *a, const uint16_t *b) {
    for (int i = 0; i < PIXELS; ++i)
        if (a[i] != b[i]) {
            printf("page %d, %s: pixel (%d, %d) is %04x, the export draws %04x\n", page, name,
                   i % STUDIO_WIDTH, i / STUDIO_WIDTH, (unsigned)b[i], (unsigned)a[i]);
            return 0;
        }
    return 1;
}

int main(int argc, char **argv) {
    const int asked = argc > 1 ? atoi(argv[1]) : 5;
    const int rows = asked > 0 && asked < STUDIO_HEIGHT ? asked : STUDIO_HEIGHT;
    lv_init();
    uint16_t *draw_rows = block((size_t)STUDIO_WIDTH * (size_t)rows, sizeof *draw_rows);
#if LVGL_VERSION_MAJOR == 8
    static lv_disp_draw_buf_t buffer;
    static lv_disp_drv_t driver;
    lv_disp_draw_buf_init(&buffer, draw_rows, NULL, (uint32_t)(STUDIO_WIDTH * rows));
    lv_disp_drv_init(&driver);
    driver.hor_res = STUDIO_WIDTH;
    driver.ver_res = STUDIO_HEIGHT;
    driver.draw_buf = &buffer;
    driver.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&driver);
    lv_obj_t *host = lv_disp_get_scr_act(display);
#else
    lv_display_t *display = lv_display_create(STUDIO_WIDTH, STUDIO_HEIGHT);
    lv_display_set_buffers(display, draw_rows, NULL, (uint32_t)(STUDIO_WIDTH * rows) * 2u,
                           rows == STUDIO_HEIGHT ? LV_DISPLAY_RENDER_MODE_FULL
                                                 : LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *host = lv_display_get_screen_active(display);
#endif
    assert(host && studio_start(host, NULL) == STUDIO_OK);

    static uint16_t shot[PIXELS], other[PIXELS];
    int ok = 1;
    for (int page = 0; page < STUDIO_PAGE_COUNT; ++page) {
        if (page)
            assert(studio_post(STUDIO_REPLACE, page) == STUDIO_OK && studio_process() == STUDIO_OK);
        assert(studio_current_page() == page && child_count(host) == 1);
        collect(lv_obj_get_child(host, 0));
        /* As the page is, and with the text half transparent. */
        for (int pass = 0; pass < 2; ++pass) {
            const lv_opa_t opa = pass ? LV_OPA_50 : LV_OPA_COVER;
            render(host, EXPORTED, opa, shot);
            render(host, NATIVE, opa, other);
            ok &= same("LVGL's own 4-bit font", page, shot, other);
            render(host, PLAIN, opa, other);
            ok &= same("a byte a pixel", page, shot, other);
            /* A wrong layout would be noticed, and so would a page without text. */
            render(host, WRONG, opa, other);
            assert(memcmp(shot, other, sizeof shot) != 0);
            render(host, EXPORTED, opa, other);
            ok &= same("the second pass", page, shot, other);
        }
    }

    /* The fixture has what a half byte a pixel makes difficult: a font that
       ends with an odd number of pixels, and glyphs of odd width. */
    int odd_end = 0, odd_width = 0;
    uint32_t glyphs = 0;
    for (int i = 0; i < twin_count; ++i) {
        const glyph_set_t *set = twins[i].font->dsc;
        const glyph_t *last = &set->glyphs[set->count - 1];
        odd_end |= (last->width & 1) && (last->height & 1);
        for (uint32_t j = 0; j < set->count; ++j)
            odd_width |= set->glyphs[j].width & 1;
        glyphs += set->count;
    }
    assert(twin_count >= 3 && odd_end && odd_width);

    assert(studio_stop() == STUDIO_OK);
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    for (int i = 0; i < twin_count; ++i) {
        free(twins[i].bytes);
        free(twins[i].swapped);
        free(twins[i].starts);
        free(twins[i].codes);
        free(twins[i].native_glyphs);
    }
    free(draw_rows);
    printf("%s: %d fonts, %u glyphs, draw buffer of %d rows\n", ok ? "ok" : "DIFFERENT", twin_count,
           (unsigned)glyphs, rows);
    return ok ? 0 : 1;
}
