/* Desktop verification entry point. Link the generated C directly to the
   matching LVGL library. No editor code, font files or live preview process. */
#include "studio_ui.h"
#include "core/studio_features.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#if LV_COLOR_DEPTH != 16 || LVGL_VERSION_PATCH != 0
#error "Verification requires the same RGB565 LVGL build as the preview"
#endif

#ifdef STUDIO_IMAGE_READ
/* The check runs next to output/ and reads the delivered file, as a board
   reads its flash. */
static bool read_asset(void *context, uint32_t offset, void *buffer, uint32_t size) {
    static FILE *file;
    (void)context;
    if (!file)
        file = fopen("output/firmware/assets/studio_assets.bin", "rb");
    return file && fseek(file, (long)offset, SEEK_SET) == 0 && fread(buffer, 1, size, file) == size;
}
#endif

#if defined(_WIN32) && defined(UNICODE)
#include <wchar.h>
typedef wchar_t arg_t;
#define entry wmain
#define open_output(path) _wfopen(path, L"wb")
#define parse_integer wcstoll
#define batch_mode(arg) (wcscmp(arg, L"--batch") == 0)
#else
typedef char arg_t;
#define entry main
#define open_output(path) fopen(path, "wb")
#define parse_integer strtoll
#define batch_mode(arg) (strcmp(arg, "--batch") == 0)
#endif

static bool rendered;
#if LVGL_VERSION_MAJOR == 8
static lv_disp_drv_t driver;
static lv_disp_draw_buf_t buffer;
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *data) {
    (void)area;
    (void)data;
    rendered = true;
    lv_disp_flush_ready(drv);
}
#else
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data) {
    (void)area;
    (void)data;
    rendered = true;
    lv_display_flush_ready(display);
}
#endif

/* A byte ID and a byte size, or 255 followed by an ID and a little-endian
   16-bit size for long text. Zero size denotes one host-native int32_t.
   Text includes its NUL so "" is not "unset". */
static bool read_sample(void) {
    const int first = fgetc(stdin);
    const int id = first == UINT8_MAX ? fgetc(stdin) : first;
    int size = fgetc(stdin);
    if (id < 0 || id >= STUDIO_DATA_COUNT || size < 0)
        return false;
    if (first == UINT8_MAX) {
        const int high = fgetc(stdin);
        if (high <= 0)
            return false;
        size += high << 8;
    }
    if (!size) {
        int32_t number;
        return fread(&number, sizeof number, 1, stdin) == 1 &&
               studio_data_set((studio_data_t)id, number) == STUDIO_OK;
    }
#ifdef STUDIO_TEXT_STORAGE_BYTES
    char text[1024 + 1];
    return (size_t)size <= sizeof text && fread(text, 1, (size_t)size, stdin) == (size_t)size &&
           text[size - 1] == '\0' && !memchr(text, '\0', (size_t)size - 1) &&
           studio_data_set_text((studio_data_t)id, text) == STUDIO_OK;
#else
    return false;
#endif
}

static bool inject(int argc, arg_t **argv, int page, int samples) {
    const studio_operation_t operations[] = {STUDIO_TEMPERATURE, STUDIO_ALARM, STUDIO_DOOR, STUDIO_REPLACE};
    for (int i = 2; i < argc; ++i) {
        if (i < 5 && argv[i][0] == '-' && argv[i][1] == 0)
            continue;
        arg_t *end;
        errno = 0;
        const long long sample = parse_integer(argv[i], &end, 10);
        if (errno || end == argv[i] || *end || sample < INT32_MIN || sample > INT32_MAX ||
            studio_post(operations[i - 2], (int32_t)sample) != STUDIO_OK)
            return false;
    }
    for (int i = 0; i < samples; ++i)
        if (!read_sample())
            return false;
    if (page >= 0 && studio_post(STUDIO_REPLACE, page) != STUDIO_OK)
        return false;
    return studio_process() == STUDIO_OK;
}

static bool save(const arg_t *path, const uint8_t *pixels, size_t stride, int page) {
    FILE *out = page >= 0 ? stdout : open_output(path);
    if (!out)
        return false;
    if (page >= 0 && fprintf(out, "FRAME %d\n", page) < 0)
        return false;
    unsigned char row[STUDIO_WIDTH * 4];
    bool ok = true;
    for (int y = 0; ok && y < STUDIO_HEIGHT; ++y) {
        const uint16_t *src = (const uint16_t *)(pixels + y * stride);
        for (int x = 0; x < STUDIO_WIDTH; ++x) {
            const unsigned pixel = src[x];
            const unsigned r = pixel >> 11, g = (pixel >> 5) & 63, b = pixel & 31;
            row[4 * x] = (r << 3) | (r >> 2);
            row[4 * x + 1] = (g << 2) | (g >> 4);
            row[4 * x + 2] = (b << 3) | (b >> 2);
            row[4 * x + 3] = 255;
        }
        ok = fwrite(row, 1, sizeof row, out) == sizeof row;
    }
    return (page >= 0 ? fflush(out) : fclose(out)) == 0 && ok;
}

/* A fresh display, generated UI, input queue and drawing buffer for every
   check. Only the immutable executable and LVGL initialization are shared. */
static int render(int argc, arg_t **argv, int page, int samples) {
    rendered = false;
#if LVGL_VERSION_MAJOR == 8
    const size_t stride = STUDIO_WIDTH * sizeof(lv_color_t);
#else
    const size_t stride = lv_draw_buf_width_to_stride(STUDIO_WIDTH, LV_COLOR_FORMAT_RGB565);
#endif
    uint8_t *pixels = calloc(STUDIO_HEIGHT, stride);
    if (!pixels)
        return 2;
#if LVGL_VERSION_MAJOR == 8
    lv_disp_draw_buf_init(&buffer, pixels, NULL, STUDIO_WIDTH * STUDIO_HEIGHT);
    lv_disp_drv_init(&driver);
    driver.hor_res = STUDIO_WIDTH;
    driver.ver_res = STUDIO_HEIGHT;
    driver.draw_buf = &buffer;
    driver.full_refresh = true;
    driver.flush_cb = flush;
    lv_disp_t *display = lv_disp_drv_register(&driver);
    if (!display)
        return 2;
    lv_obj_t *host = lv_disp_get_scr_act(display);
#else
    lv_display_t *display = lv_display_create(STUDIO_WIDTH, STUDIO_HEIGHT);
    if (!display)
        return 2;
    lv_display_set_color_format(display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(display, pixels, NULL, STUDIO_HEIGHT * stride, LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(display, flush);
    lv_obj_t *host = lv_display_get_screen_active(display);
#endif
    lv_obj_remove_style_all(host);
    lv_obj_clear_flag(host, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scrollbar_mode(host, LV_SCROLLBAR_MODE_OFF);
#ifdef STUDIO_IMAGE_READ
    const studio_port_t port = {.read_asset = read_asset};
    if (studio_start(host, &port) != STUDIO_OK)
        return 3;
#else
    if (studio_start(host, NULL) != STUDIO_OK)
        return 3;
#endif
    if (!inject(argc, argv, page, samples))
        return 4;
    lv_refr_now(display);
    if (!rendered || !save(argv[1], pixels, stride, page))
        return 5;
    studio_stop();
#if LVGL_VERSION_MAJOR == 8
    lv_disp_remove(display);
    if (driver.draw_ctx)
        lv_mem_free(driver.draw_ctx);
#else
    lv_display_delete(display);
#endif
    free(pixels);
    return 0;
}

int entry(int argc, arg_t **argv) {
    if (argc < 2 || argc > 6)
        return 1;
    lv_init();
    if (!batch_mode(argv[1]))
        return render(argc, argv, -1, 0);
    /* --batch temperature alarm door. Each request is "<page>\n", or
       "<page> <count>\n" followed by count binary samples. Return
       FRAME <page>\n followed by exactly W * H * 4 RGBA bytes. */
    if (argc != 5)
        return 1;
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) == -1 || _setmode(_fileno(stdout), _O_BINARY) == -1)
        return 5;
#endif
    char line[32];
    while (fgets(line, sizeof line, stdin)) {
        char *end;
        errno = 0;
        long page = strtol(line, &end, 10);
        if (errno || end == line || page < 0 || page >= STUDIO_PAGE_COUNT)
            return 1;
        long samples = 0;
        if (*end == ' ') {
            const char *start = end + 1;
            samples = strtol(start, &end, 10);
            if (errno || end == start || samples < 0 || samples > STUDIO_DATA_COUNT)
                return 1;
        }
        if (*end != '\n')
            return 1;
        const int result = render(argc, argv, (int)page, (int)samples);
        if (result)
            return result;
    }
    return ferror(stdin) ? 1 : 0;
}
