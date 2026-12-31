#pragma once

#include "font_export.h"
#include "scene.h"
#include <QJsonArray>
#include <QJsonObject>

namespace studio::firmware {
// The caller supplies a resolved scene. The estimator and C generator share
// storage policy, packing, and the exact per-widget glyph requirements.
// One pixel layout of a stored image.
enum class Pixels { Rgb565, Rgb565A8, Rgb888, Argb8888 };
inline int pixelBytes(Pixels pixels) {
    return pixels == Pixels::Rgb565 ? 2 : pixels == Pixels::Argb8888 ? 4 : 3;
}
// What the report and the update notes call it.
QString pixelName(Pixels pixels);
// What a project stores its images as. An image without a transparent pixel,
// shown at full opacity, takes the opaque layout. Every other one takes the
// layout with alpha, and so does the preview for all of them.
struct ImageFormat {
    QString id, label;
    bool v8 = false;
    bool separateOpaque = true; // false: every image keeps its alpha channel
    Pixels opaque = Pixels::Rgb565, alpha = Pixels::Rgb565A8;
    // An export target for an LVGL 8 display with LV_COLOR_16_SWAP: the two
    // bytes of every RGB565 pixel change places.
    bool swap16 = false;
    // LVGL 9 keeps the alpha of RGB565A8 behind the colours of the frame.
    bool planarAlpha() const { return !v8 && alpha == Pixels::Rgb565A8; }
};
// The choices of one LVGL version, the recommended one first.
QList<ImageFormat> imageFormats(const QString &lvgl);
// "imageFormat" of the project. Projects from before the option existed keep
// what they were exported with.
ImageFormat imageFormat(const QJsonObject &project);
struct PackedImage {
    QByteArray bytes;
    bool opaque = false;
};
PackedImage packImage(const QJsonObject &widget, const ImageFormat &format);
// points: the data points of the project, for the text a bound label may show.
void collectGlyphs(const QJsonObject &widget, const QJsonArray &siblings, const QList<DataPoint> &points,
                   CharacterSets &sets);
// "fontBpp" of the project: the bits a pixel of a stored glyph takes. 4 keeps
// 16 levels in half the bytes. Projects without the key keep their 8 bits.
inline int glyphBits(const QJsonObject &project) {
    return project["fontBpp"].toInt(8) == 4 ? 4 : 8;
}
} // namespace studio::firmware
