#pragma once
#include "pipeline.h"

namespace studio::generation {
class Images {
public:
    // Read mode: the pixels are not addressable on the board. They go into
    // one binary file, and a page refers to an image by its offset there.
    Images(const ProjectSettings &s, const firmware::ImageFormat &format)
        : read(s.readsImages()), compressed(s.imageCompression == "lz4"), format(format) {}
    struct Reference {
        QByteArray payload;
        bool opaque = false;
    };
    Reference add(const QJsonObject &widget);
    void describe(const Analysis &plan, MediaInfo &media) const;
    bool write(Files &files, QFile *simulator, QString *error) const;

private:
    struct Asset {
        QByteArray symbol, bytes;
        bool animation;
        QList<quint32> offsets;
    };

    static constexpr qint64 maxFileBytes = 0x7fffffff;
    static constexpr int headerBytes = 16;
    struct Layout {
        QList<qint64> offsets;
        qint64 size = 0;
    };

    QByteArray reference(const QByteArray &symbol) const {
        return read && !compressed ? "&" + symbol : symbol;
    }

    QByteArray intern(const QByteArray &packed, int frames);
    Layout layout() const;
    QByteArray fileHeader(qint64 size) const;
    qint64 largestBlock = 0;
    const bool read, compressed;
    firmware::ImageFormat format;
    quint32 margin = 0;
    QHash<QPair<QByteArray, int>, int> index;
    QSet<QByteArray> symbols;
    QList<Asset> data;
};
} // namespace studio::generation
