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

// A project may store its glyphs with 4 bits a pixel instead of 8 ("fontBpp").
// The 256 levels of the mask are rounded to 16, and LVGL draws level n as
// n * 17. The exporter packs the levels and the preview draws them, so the
// preview shows the pixels of the device.
inline int glyphLevel(int coverage) {
    return (coverage * 15 + 127) / 255;
}

// A 4-bit glyph as it is drawn, a byte a pixel.
inline void quantizeGlyph(QByteArray &mask) {
    for (auto &value : mask)
        value = char(glyphLevel(uchar(value)) * 17);
}

// The layout of LVGL's own 4-bit fonts: two pixels a byte, the first one in
// the high half, the rows one after the other without padding.
inline QByteArray packGlyph(const QByteArray &mask) {
    QByteArray packed((mask.size() + 1) / 2, '\0');
    for (qsizetype i = 0; i < mask.size(); ++i) {
        const int level = glyphLevel(uchar(mask.at(i)));
        packed[i / 2] = char(uchar(packed.at(i / 2)) | (i % 2 ? level : level << 4));
    }
    return packed;
}
