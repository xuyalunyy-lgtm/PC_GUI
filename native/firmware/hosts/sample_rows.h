#ifndef STUDIO_SAMPLE_ROWS_H
#define STUDIO_SAMPLE_ROWS_H
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

/* Only desktop hosts supply synthetic data. Firmware owns its source. */
static inline bool studio_sample_row(void *context, uint32_t row, char *text, size_t capacity) {
    (void)context;
    int n = snprintf(text, capacity, "第 %lu 行", (unsigned long)row + 1);
    if (n < 0 || (size_t)n >= capacity)
        n = snprintf(text, capacity, "%lu", (unsigned long)row + 1);
    return n >= 0 && (size_t)n < capacity;
}
#endif
