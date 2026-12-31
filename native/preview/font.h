#pragma once

#include "renderer.h"
#include "glyph.h"
#include <QCache>
#include <QRawFont>
#include <memory>
#include <map>

// Qt supplies only glyph masks. Layout, clipping, text drawing and blending
// stay in the selected LVGL renderer.
using GlyphCache = QCache<quint64, Glyph>;

class PreviewFont final {
public:
    PreviewFont(QRawFont source, int pixelSize, GlyphCache &cache, int bits);
    const lv_font_t *handle() const { return &font; }

private:
    static const Glyph *glyph(const lv_font_t *font, uint32_t codepoint);
    static bool describe(const lv_font_t *, lv_font_glyph_dsc_t *, uint32_t, uint32_t);
#ifdef PREVIEW_LVGL8
    static const uint8_t *bitmap(const lv_font_t *, uint32_t);
#else
    static const void *bitmap(lv_font_glyph_dsc_t *, lv_draw_buf_t *);
#endif
    QRawFont raw;
    GlyphCache &cache;
    int bits; // 4: the masks hold the 16 levels of a project with 4-bit fonts
    lv_font_t font{};
};

class FontSet final {
public:
    // depth: bits a pixel of the project's fonts, 8 or 4 ("fontBpp").
    explicit FontSet(const QString &path, int depth = 8);
    bool valid() const { return source.isValid(); }
    const lv_font_t *at(int pixelSize);

private:
    QRawFont source;
    int bits;
    // One byte budget across sizes. Changing simulated text cannot grow this
    // worker indefinitely, even when new characters arrive at every sample.
    GlyphCache cache{8 * 1024 * 1024};
    std::map<int, PreviewFont> sizes;
};
