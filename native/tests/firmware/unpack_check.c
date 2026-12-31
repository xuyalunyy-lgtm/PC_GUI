#include "../../firmware/shared/widget_unpack.h"
#undef NDEBUG
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static void seal(uint8_t *block, size_t length) {
    block[0] = 0;
    for (size_t i = 1; i < length; ++i)
        block[0] ^= block[i];
}

int main(void) {
    /* One literal, a 58-byte overlapping match, then five literals. */
    uint8_t data[] = {0, 0x1f, 'A', 1, 0, 39, 0x50, 'A', 'A', 'A', 'A', 'A'};
    seal(data, sizeof data);
    uint32_t margin = 0;
    assert(studio_unpack(data, sizeof data, NULL, 64, 64, &margin) && margin == 1);
    uint8_t *out = malloc(64 + margin);
    assert(out);
    uint8_t *tail = out + 64 + margin - sizeof data;
    memcpy(tail, data, sizeof data);
    assert(studio_unpack(tail, sizeof data, out, 64, margin, NULL));
    for (unsigned i = 0; i < 64; ++i)
        assert(out[i] == 'A');
    assert(!studio_unpack(data, sizeof data, out, 64, 0, NULL));
    for (unsigned i = 0; i < sizeof data; ++i) {
        uint8_t *shortened = malloc(i ? i : 1);
        assert(shortened);
        memcpy(shortened, data, i);
        seal(shortened, i);
        assert(!studio_unpack(shortened, i, out, 64, margin, NULL));
        free(shortened);
        for (unsigned change = 1; change <= 255; ++change) {
            memcpy(tail, data, sizeof data);
            tail[i] ^= change;
            assert(!studio_unpack(tail, sizeof data, out, 64, margin, NULL));
            /* Exercise the parser even with a matching check byte. */
            seal(tail, sizeof data);
            (void)studio_unpack(tail, sizeof data, out, 64, margin, NULL);
        }
    }
    data[3] = 0;
    seal(data, sizeof data);
    assert(!studio_unpack(data, sizeof data, out, 64, margin, NULL));
    free(out);
    return 0;
}
