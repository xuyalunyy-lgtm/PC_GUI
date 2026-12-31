#include "image_storage.h"
#include "../third_party/lz4/lz4hc.h"
#include "../firmware/shared/widget_unpack.h"
#include <cstring>

namespace studio::firmware {
StoredImage storeFrames(const QByteArray &pixels, int frames) {
    StoredImage image;
    if (frames < 1 || pixels.isEmpty() || pixels.size() % frames || pixels.size() > INT32_MAX)
        return image;
    const int size = int(pixels.size() / frames);
    const int limit = size * 7LL / 8;
    QByteArray compressed(limit, Qt::Uninitialized), work;
    for (int i = 0; i < frames; ++i) {
        const char *raw = pixels.constData() + i * size;
        image.offsets.append(quint32(image.bytes.size()));
        const int n = limit < 2 ? 0 : LZ4_compress_HC(raw, compressed.data() + 1, size, limit - 1, 12);
        if (n > 0) {
            auto *src = reinterpret_cast<uint8_t *>(compressed.data());
            src[0] = 0;
            for (int k = 1; k <= n; ++k)
                src[0] ^= src[k];
            uint32_t margin = 0;
            // Never publish a block that the firmware cannot decode in place.
            if (studio_unpack(src, n + 1, nullptr, size, INT32_MAX, &margin)) {
                work.resize(size + margin);
                auto *dst = reinterpret_cast<uint8_t *>(work.data());
                auto *tail = dst + size + margin - n - 1;
                std::memcpy(tail, src, n + 1);
                if (studio_unpack(tail, n + 1, dst, size, margin, nullptr) && !std::memcmp(dst, raw, size)) {
                    image.margin = qMax(image.margin, margin);
                    image.bytes.append(compressed.constData(), n + 1);
                    continue;
                }
            }
        }
        image.bytes.append(raw, size);
    }
    image.offsets.append(quint32(image.bytes.size()));
    return image;
}
} // namespace studio::firmware
