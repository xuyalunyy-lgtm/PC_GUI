#include "font.h"
#include <QImage>
#include <cstring>

FontSet::FontSet(const QString &path, int depth) : source(path, 16, QFont::PreferNoHinting), bits(depth) {
}

const lv_font_t *FontSet::at(int size) {
    return sizes.try_emplace(size, source, size, cache, bits).first->second.handle();
}

PreviewFont::PreviewFont(QRawFont source, int size, GlyphCache &storage, int depth)
    : raw(std::move(source)), cache(storage), bits(depth) {
    raw.setPixelSize(size);
    font.get_glyph_dsc = describe;
    font.get_glyph_bitmap = bitmap;
    font.line_height = qCeil(raw.ascent()) + qCeil(raw.descent());
    font.base_line = qCeil(raw.descent());
    font.dsc = this;
}

const Glyph *PreviewFont::glyph(const lv_font_t *font, uint32_t codepoint) {
    auto self = static_cast<const PreviewFont *>(font->dsc);
    const quint64 key = (quint64(self->raw.pixelSize()) << 32) | codepoint;
    if (auto found = self->cache.object(key))
        return found;
    auto item = std::make_unique<Glyph>();
    if (!rasterizeGlyph(self->raw, codepoint, *item))
        return nullptr;
    // The device draws 16 levels from 4-bit fonts, and LVGL draws these
    // bytes as it draws those glyphs.
    if (self->bits == 4)
        quantizeGlyph(item->mask);
    const qsizetype cost = sizeof(Glyph) + item->mask.size();
    if (!self->cache.insert(key, item.release(), cost))
        return nullptr;
    return self->cache.object(key);
}

bool PreviewFont::describe(const lv_font_t *font, lv_font_glyph_dsc_t *out, uint32_t letter, uint32_t) {
    auto item = glyph(font, letter);
    if (!item)
        return false;
    out->adv_w = item->advance;
    out->box_w = item->width;
    out->box_h = item->height;
    out->ofs_x = item->left;
    out->ofs_y = item->bottom;
    out->is_placeholder = false;
#ifdef PREVIEW_LVGL8
    out->bpp = 8;
#else
    out->format = LV_FONT_GLYPH_FORMAT_A8;
    out->gid.index = letter;
    out->stride = item->width;
#endif
    return true;
}

#ifdef PREVIEW_LVGL8
const uint8_t *PreviewFont::bitmap(const lv_font_t *font, uint32_t letter) {
    auto item = glyph(font, letter);
    return item ? reinterpret_cast<const uint8_t *>(item->mask.constData()) : nullptr;
}
#else
const void *PreviewFont::bitmap(lv_font_glyph_dsc_t *info, lv_draw_buf_t *buffer) {
    auto item = glyph(info->resolved_font, info->gid.index);
    if (!item)
        return nullptr;
    if (info->req_raw_bitmap)
        return item->mask.constData();
    if (!buffer || buffer->header.stride < item->width ||
        buffer->data_size < size_t(buffer->header.stride) * item->height)
        return nullptr;
    for (int y = 0; y < item->height; ++y)
        std::memcpy(buffer->data + y * buffer->header.stride, item->mask.constData() + y * item->width,
                    item->width);
    return buffer;
}
#endif
