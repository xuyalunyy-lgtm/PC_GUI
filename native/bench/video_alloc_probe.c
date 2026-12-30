/* Measurement only. GNU ld --wrap redirects the simulator's call into the
   generated API and observes its LVGL allocator, leaving studio_ui.o intact. */
#include "studio_ui.h"
#include <stdio.h>

#ifdef STUDIO_HAS_VIDEO
static bool collecting;
static size_t total, largest;

#if LVGL_VERSION_MAJOR == 8
#define REAL_ALLOC __real_lv_mem_alloc
#define WRAP_ALLOC __wrap_lv_mem_alloc
#else
#define REAL_ALLOC __real_lv_malloc
#define WRAP_ALLOC __wrap_lv_malloc
#endif

void *REAL_ALLOC(size_t bytes);
void *WRAP_ALLOC(size_t bytes) {
    void *out = REAL_ALLOC(bytes);
    if (collecting && out) {
        total += bytes;
        if (bytes > largest)
            largest = bytes;
    }
    return out;
}

studio_status_t __real_studio_video_frame(uint32_t token, const uint8_t *pixels, uint32_t bytes);
studio_status_t __wrap_studio_video_frame(uint32_t token, const uint8_t *pixels, uint32_t bytes) {
    total = largest = 0;
    collecting = true;
    const studio_status_t status = __real_studio_video_frame(token, pixels, bytes);
    collecting = false;
    if (status == STUDIO_OK && pixels && total)
        fprintf(stderr, "ALLOC %u %u %zu %zu\n", (unsigned)token, (unsigned)bytes, largest, total);
    return status;
}
#endif
