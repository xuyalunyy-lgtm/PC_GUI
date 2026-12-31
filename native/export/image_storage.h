#pragma once
#include <QByteArray>
#include <QList>

namespace studio::firmware {
struct StoredImage {
    QByteArray bytes;
    QList<quint32> offsets;
    quint32 margin = 0;
};
StoredImage storeFrames(const QByteArray &pixels, int frames);
} // namespace studio::firmware
