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
    PreviewFont(QRawFont source, int pixelSize, GlyphCache &cache);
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
    lv_font_t font{};
};

class FontSet final {
public:
    explicit FontSet(const QString &path);
    bool valid() const { return source.isValid(); }
    const lv_font_t *at(int pixelSize);

private:
    QRawFont source;
    // One byte budget across sizes. Changing simulated text cannot grow this
    // worker indefinitely, even when new characters arrive at every sample.
    GlyphCache cache{8 * 1024 * 1024};
    std::map<int, PreviewFont> sizes;
};
