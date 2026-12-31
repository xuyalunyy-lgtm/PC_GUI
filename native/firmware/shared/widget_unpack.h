#ifndef STUDIO_WIDGET_UNPACK_H
#define STUDIO_WIDGET_UNPACK_H
#include <stdint.h>
#include <stdbool.h>

/* A packed frame starts with one check byte, followed by a raw LZ4 block.
   A NULL output validates the lengths without writing. At export, measure
   the maximum overlap needed to keep the unread suffix beyond the output. */
static inline bool studio_unpack(const uint8_t *block, uint32_t stored, uint8_t *out,
                                 uint32_t size, uint32_t margin, uint32_t *needed)
{
    if (!block || stored < 2 || stored >= size || size > INT32_MAX || margin > INT32_MAX)
        return false;
    uint8_t check = 0;
    for (uint32_t i = 0; i < stored; ++i) check ^= block[i];
    if (check) return false;
    uint32_t src = 1, dst = 0;
    while (src < stored) {
        const uint8_t token = block[src++];
        for (unsigned match = 0; match < 2; ++match) {
            uint32_t distance = 0;
            if (match) {
                if (stored - src < 2) return false;
                distance = block[src] | ((uint32_t)block[src + 1] << 8);
                src += 2;
                if (!distance || distance > dst) return false;
            }
            uint32_t length = match ? token & 15u : token >> 4;
            if (length == 15) {
                uint32_t more;
                do {
                    if (src == stored) return false;
                    more = block[src++];
                    if (length > size || more > size - length) return false;
                    length += more;
                } while (more == 255);
            }
            if (match) length += 4;
            if (length > size - dst) return false;
            if (!match) {
                if (length > stored - src) return false;
                if (out)
                    for (uint32_t j = 0; j < length; ++j) out[dst + j] = block[src + j];
                src += length;
                dst += length;
                if (src == stored) return dst == size;
            } else {
                const uint32_t remaining = stored - src;
                const uint32_t room = size - dst - length;
                if (remaining > room) {
                    const uint32_t overlap = remaining - room;
                    if (needed && *needed < overlap) *needed = overlap;
                    if (overlap > margin) return false;
                }
                if (out)
                    for (uint32_t j = 0; j < length; ++j) out[dst + j] = out[dst + j - distance];
                dst += length;
            }
        }
    }
    return false;
}
#endif
