#include "firmware_assets.h"
#include <QtEndian>

namespace studio {
namespace {
// A sequence uses one descriptor and a single stride. If any frame has alpha
// we must keep the original channels for *all* frames, including earlier ones.
QByteArray imagePixels(const QJsonObject &w, int count, firmware::Pixels pixels, bool planar,
                       bool swap16 = false) {
    using firmware::Pixels;
    const auto frames = w["frames"].toArray();
    const int size = firmware::pixelBytes(pixels);
    const bool opaque = pixels == Pixels::Rgb565 || pixels == Pixels::Rgb888;
    const bool narrow = pixels == Pixels::Rgb565 || pixels == Pixels::Rgb565A8;
    QByteArray packed(count * size * (frames.size() + 1), Qt::Uninitialized);
    auto *out = reinterpret_cast<uchar *>(packed.data());
    // Decode one frame at a time directly into the contiguous native array.
    for (qsizetype frame = 0; frame <= frames.size(); ++frame) {
        const auto value = frame == 0 ? w["pixels"] : frames.at(frame - 1);
        const auto bytes = QByteArray::fromBase64Encoding(value.toString().toLatin1(),
                                                          QByteArray::AbortOnBase64DecodingErrors);
        if (!bytes || bytes.decoded.size() != count * 4)
            return {};
        const auto *src = reinterpret_cast<const uchar *>(bytes.decoded.constData());
        // LVGL 9 reads the alpha of RGB565A8 after all the colours of a frame.
        auto *alpha = planar ? out + count * 2 : nullptr;
        for (int i = 0; i < count; ++i, src += 4) {
            if (opaque && src[3] != 255)
                return {};
            if (narrow) {
                const uchar low = ((src[1] & 28u) << 3) | (src[2] >> 3),
                            high = (src[0] & 248u) | (src[1] >> 5);
                *out++ = swap16 ? high : low;
                *out++ = swap16 ? low : high;
            } else {
                *out++ = src[2];
                *out++ = src[1];
                *out++ = src[0];
            }
            if (alpha)
                *alpha++ = src[3];
            else if (!opaque)
                *out++ = src[3];
        }
        if (alpha)
            out = alpha;
    }
    return packed;
}

} // namespace

QString firmware::pixelName(Pixels pixels) {
    switch (pixels) {
    case Pixels::Rgb565:
        return "RGB565";
    case Pixels::Rgb565A8:
        return "RGB565 + A8";
    case Pixels::Rgb888:
        return "RGB888";
    case Pixels::Argb8888:
        break;
    }
    return "ARGB8888";
}

QList<firmware::ImageFormat> firmware::imageFormats(const QString &lvgl) {
    // LVGL 8 has one true-colour layout, the one of LV_COLOR_DEPTH.
    if (lvglMajor(lvgl) == LvglMajor::V8)
        return {{"rgb565", "RGB565（透明图加 A8）", true, true, Pixels::Rgb565, Pixels::Rgb565A8}};
    return {{"rgb565", "RGB565（透明图加 A8，最省）", false, true, Pixels::Rgb565, Pixels::Rgb565A8},
            {"rgb565-argb8888", "RGB565（透明图用 ARGB8888）", false, true, Pixels::Rgb565, Pixels::Argb8888},
            {"rgb888", "RGB888（透明图用 ARGB8888）", false, true, Pixels::Rgb888, Pixels::Argb8888},
            {"argb8888", "ARGB8888（全部 4 字节）", false, false, Pixels::Argb8888, Pixels::Argb8888}};
}

namespace {
firmware::ImageFormat chosenFormat(const QJsonObject &project) {
    using firmware::imageFormats;
    using firmware::Pixels;
    const auto choices = imageFormats(project["lvgl"].toString());
    auto id = readSettings(project).imageFormat;
    if (id.isEmpty()) {
        // Before the option: LVGL 9 kept full precision unless the project
        // had opted in, and either version kept every alpha channel on request.
        const auto storage = project["imageStorage"];
        if (choices.size() == 1 && storage == "native")
            return {"rgb565a8",      "RGB565 + A8（全部 3 字节）", true, false, Pixels::Rgb565A8,
                    Pixels::Rgb565A8};
        const bool compact = storage.isUndefined() ? project["example"] == "album" : storage == "rgb565";
        id = compact ? "rgb565-argb8888" : "argb8888";
    }
    for (const auto &choice : choices)
        if (choice.id == id)
            return choice;
    return choices.first(); // LVGL 8 has no other one
}
} // namespace

firmware::ImageFormat firmware::imageFormat(const QJsonObject &project) {
    auto format = chosenFormat(project);
    format.swap16 = format.v8 && readSettings(project).swap16;
    return format;
}

firmware::PackedImage firmware::packImage(const QJsonObject &w, const ImageFormat &format) {
    const int width = w["w"].toInt(), height = w["h"].toInt();
    if (width < 1 || height < 1 || width > 2047 || height > 2047)
        return {};
    const auto count = width * height;
    if (format.separateOpaque && w["opacity"].toInt(255) == 255) {
        auto packed = imagePixels(w, count, format.opaque, false, format.swap16);
        if (!packed.isEmpty())
            return {packed, true};
    }
    return {imagePixels(w, count, format.alpha, format.planarAlpha(), format.swap16), false};
}

} // namespace studio
