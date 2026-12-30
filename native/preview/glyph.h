#pragma once

#include <QImage>
#include <QRawFont>
#include <cstdint>
#include <cstring>

// Canonical A8 glyph shared between the native preview and firmware font emitter.
struct Glyph {
    QByteArray mask;
    int width = 0, height = 0, advance = 0, left = 0, bottom = 0;
};

inline bool rasterizeGlyph(const QRawFont &raw, uint32_t codepoint, Glyph &item) {
    const auto ids = raw.glyphIndexesForString(QString(QChar::fromUcs4(codepoint)));
    if (ids.isEmpty() || ids.first() == 0)
        return false;
    const auto id = ids.first();
    const auto rect = raw.boundingRect(id);
    QImage image = raw.alphaMapForGlyph(id, QRawFont::PixelAntialiasing);
    if (image.depth() != 8)
        image = image.convertToFormat(QImage::Format_Alpha8);
    item.width = image.width();
    item.height = image.height();
    item.left = qFloor(rect.x());
    item.bottom = -qFloor(rect.y()) - item.height;
    item.advance = qRound(raw.advancesForGlyphIndexes(ids).value(0).x());
    item.mask.resize(item.width * item.height);
    for (int y = 0; y < item.height; ++y)
        std::memcpy(item.mask.data() + y * item.width, image.constScanLine(y), item.width);
    return true;
}
