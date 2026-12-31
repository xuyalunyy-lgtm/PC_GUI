#include "resource_estimate.h"
#include "../export/image_storage.h"
#include "../export/firmware_assets.h"
#include "../model/scene.h"
#include "../preview/glyph.h"

#include <QJsonDocument>
#include <QCryptographicHash>
#include <QDateTime>
#include <QFileInfo>
#include <QGuiApplication>
#include <QHash>
#include <algorithm>
#include <utility>

namespace studio {
namespace {
// ABI model for the C declarations in studio_layout.h.in and glyphs.h.in.
// 32-bit pointers, 4-byte struct alignment, no packing pragmas.
constexpr int pageBytes = 20 + 4;  // page descriptor and registry pointer
constexpr int bindingBytes = 16;   // one bound property
constexpr int dataPointBytes = 12; // one row of the data point table
constexpr int basicWidgetBytes = 36, extendedWidgetBytes = 44;
constexpr int glyphBytes = 20, glyphSetBytes = 12;
constexpr int maxCachedImages = 4096, maxCachedGlyphs = 16384;
constexpr qint64 maxCachedPixels = 192LL * 1024 * 1024;

struct Features {
    bool v8 = false, image = false, sequence = false, video = false;
    bool button = false, labels = false, compact = false;
    bool diagnostics = false; // the log and the counters, with their texts
    bool halfGlyphs = false;  // fonts with 4 bits a pixel
    // Bound text, bound control values, and events of buttons and controls.
    bool boundText = false, values = false, buttonEvents = false, controlEvents = false;
    int points = 3;
    bool rows = false;
    QSet<QString> controls;

    // Approximate .text deltas measured with MinGW GCC -O0 on the native
    // sequence, video, controls and album fixtures. No LVGL/board library.
    qint64 codeBytes(int fonts) const {
        // The data center and the bindings are part of every project.
        qint64 bytes = (v8 ? 4800 : 4880) + dataPointBytes * points;
        if (rows)
            bytes += v8 ? 1623 : 1575; // ARM estimate for a shared recycled list window
        if (boundText)
            bytes += 464;
        if (values)
            bytes += 1568;
        if (controlEvents)
            bytes += values ? 912 : 1168;
        if (buttonEvents)
            bytes += 216;
        if (image)
            bytes += v8 ? 1136 : 928;
        if (sequence)
            bytes += 832;
        if (video)
            bytes += (v8 ? 2240 : 2304) - (compact ? 0 : 256);
        if (button)
            bytes += 512;
        if (labels)
            bytes += 640;
        if (fonts)
            bytes += (v8 ? 528 : 768) + 24 * fonts;
        // LVGL 9 draws from a byte a pixel: a loop unpacks a 4-bit glyph
        // where an 8-bit one is copied. LVGL 8 takes both as they are stored.
        if (fonts && halfGlyphs && !v8)
            bytes += 72;
        if (!controls.isEmpty())
            bytes += 432 + controls.size() * (v8 ? 352 : 416);
        // Code and the texts of the messages. With -Os a Cortex-M needs
        // about 4 KB for both.
        if (diagnostics)
            bytes += 6100 + 1270;
        return bytes;
    }
};

struct Picture {
    QByteArray digest, stillDigest;
    qint64 bytes = 0, stillBytes = 0;
    qint64 stored = 0, largest = 0;
    quint32 margin = 0;
    bool opaque = false;
};

struct CachedPicture {
    QJsonObject widget;
    Picture picture;
    QString format; // id and LVGL version of the layout it was packed for
    bool matches(const QJsonObject &w, const QString &wanted) const {
        if (format != wanted)
            return false;
        // Qt JSON snapshots are implicitly shared. Position, bindings and
        // frame interval can change without affecting the pixel payload.
        return widget == w || (widget["w"] == w["w"] && widget["h"] == w["h"] &&
                               widget["pixels"] == w["pixels"] && widget["frames"] == w["frames"]);
    }
};

Picture measurePicture(const QJsonObject &w, const firmware::ImageFormat &format, bool compress) {
    const auto packed = firmware::packImage(w, format);
    if (packed.bytes.isEmpty())
        return {};
    Picture result;
    result.opaque = packed.opaque;
    result.bytes = packed.bytes.size();
    result.digest = QCryptographicHash::hash(packed.bytes, QCryptographicHash::Sha256);
    const int frames = 1 + w["frames"].toArray().size();
    result.stored = result.bytes;
    if (compress) {
        const auto stored = firmware::storeFrames(packed.bytes, frames);
        result.digest += QByteArray::number(frames);
        result.stored = stored.bytes.size();
        result.margin = stored.margin;
        for (int i = 0; i < frames; ++i)
            result.largest = qMax(result.largest, qint64(stored.offsets[i + 1] - stored.offsets[i]));
        return result;
    }
    if (frames > 1) {
        // A later translucent frame may prevent packing an opaque first frame.
        // Re-evaluate the poster alone only when that can change its format.
        if (format.separateOpaque && !packed.opaque) {
            const QJsonObject still{{"w", w["w"]}, {"h", w["h"]}, {"pixels", w["pixels"]}};
            auto first = firmware::packImage(still, format);
            result.stillBytes = first.bytes.size();
            result.stillDigest = QCryptographicHash::hash(first.bytes, QCryptographicHash::Sha256);
        } else {
            result.stillBytes = result.bytes / frames;
            result.stillDigest = QCryptographicHash::hash(
                QByteArrayView(packed.bytes).first(result.stillBytes), QCryptographicHash::Sha256);
        }
    }
    return result;
}

QString saving(qint64 bytes) {
    if (bytes < 1024)
        return QString::number(bytes) + " B";
    if (bytes < 1024 * 1024)
        return QString::number(bytes / 1024., 'f', 1) + " KiB";
    return QString::number(bytes / 1048576., 'f', 2) + " MiB";
}

struct Usage {
    int page, widget, width, height;
    Picture picture;
};

QString advice(const Usage &use, const QHash<QByteArray, int> &references) {
    const auto &picture = use.picture;
    const auto uses = references.value(picture.digest);
    if (uses > 1)
        return QString("像素由 %1 处共享。仅替换此处不会释放原资源。").arg(uses);
    if (picture.stillBytes) {
        const auto extra = references.contains(picture.stillDigest) ? 0 : picture.stillBytes;
        return QString("改为静态首帧可少用 %1 像素存储，动画会停止。").arg(saving(picture.bytes - extra));
    }
    const auto w = qMax(1, use.width / 2), h = qMax(1, use.height / 2);
    const qint64 delta = picture.bytes - picture.bytes / (use.width * use.height) * w * h;
    if (delta <= 0)
        return {};
    return QString("若布局允许，显示尺寸减至 %1 × %2，同格式下可少用约 %3，细节会减少。")
        .arg(w)
        .arg(h)
        .arg(saving(delta));
}
} // namespace

struct FlashEstimator::Cache {
    QHash<QString, CachedPicture> images;
    QHash<quint64, int> masks;
    qint64 fontModified = -1, fontBytes = -1;
};

FlashEstimator::FlashEstimator() : cache(std::make_unique<Cache>()) {
}
FlashEstimator::~FlashEstimator() = default;

FlashReport FlashEstimator::estimate(const QJsonObject &scene) {
    FlashReport report;
    const auto fail = [](const QString &message) {
        FlashReport failed;
        failed.error = message;
        return failed;
    };
    const auto pages = scene["pages"].toArray();
    const auto points = dataPoints(scene);
    Features features;
    const auto settings = readSettings(scene);
    const bool compress = settings.imageCompression == "lz4" && settings.readsImages();
    qint64 fileSize = 0;
    features.v8 = settings.lvgl == LvglMajor::V8;
    features.points = int(points.size());
    const auto format = firmware::imageFormat(scene);
    features.compact = format.separateOpaque;
    features.diagnostics = settings.diagnostics;
    // A glyph of a project with 4-bit fonts takes half a byte a pixel.
    features.halfGlyphs = firmware::glyphBits(scene) == 4;
    for (const auto page : pages) {
        for (const auto value : page.toObject()["widgets"].toArray()) {
            const auto type = value.toObject()["type"].toString();
            if (type == "button")
                features.button = true;
            else if (type == "image")
                features.image = true;
            else if (!isBasicControl(type))
                features.controls.insert(type);
        }
    }
    // When a single extended control is present the exported record grows
    // for *every* widget in the project, including widgets on earlier pages.
    const int recordBytes = features.controls.isEmpty() ? basicWidgetBytes : extendedWidgetBytes;
    QSet<QString> strings;
    const auto literalBytes = [&strings](const QString &s) -> qint64 {
        if (strings.contains(s))
            return 0;
        strings.insert(s);
        return s.toUtf8().size() + 1;
    };
    QHash<QString, CachedPicture> next;
    QHash<QByteArray, int> references;
    QList<Usage> usage;
    qint64 retained = 0;
    const QFileInfo font(QCoreApplication::applicationDirPath() + "/fonts/SourceHanSansSC-Regular.otf");
    const qint64 modified = font.lastModified().toMSecsSinceEpoch();
    if (cache->fontModified != modified || cache->fontBytes != font.size()) {
        cache->masks.clear();
        cache->fontModified = modified;
        cache->fontBytes = font.size();
    }
    // Never carry a QRawFont between worker threads. Only retain mask sizes.
    QSet<QByteArray> stateTables;
    QRawFont raw;
    CharacterSets seen;
    QHash<int, qint64> maskBytes;
    QHash<int, QPair<int, int>> fontOwners;
    for (int pi = 0; pi < pages.size(); ++pi) {
        const auto page = pages.at(pi).toObject();
        const auto id = page["id"].toString();
        const auto widgets = page["widgets"].toArray();
        auto &row = report.pages.emplaceBack();
        row.bytes = pageBytes + literalBytes(id);
        report.metadata += row.bytes;
        for (int wi = 0; wi < widgets.size(); ++wi) {
            const auto w = widgets.at(wi).toObject();
            const auto name = w["id"].toString();
            const auto type = w["type"].toString();
            const auto video = w["videoId"].toString();
            const int width = w["w"].toInt(), height = w["h"].toInt();
            auto &item = row.widgets.emplaceBack();
            item.bytes = recordBytes;
            if (type != "image")
                item.bytes += literalBytes(w["text"].toString());
            if (w["action"] == "confirm")
                item.bytes += literalBytes(name);
            // One binding row per bound property, and the text around a value.
            if (!w["visibleSignal"].toString().isEmpty())
                item.bytes += bindingBytes;
            for (auto key : {"enabledSignal", "frameSignal"})
                if (w.contains(key))
                    item.bytes += bindingBytes;
            for (auto key : {"textMap", "colorMap"}) {
                if (!w.contains(key))
                    continue;
                item.bytes += bindingBytes;
                const auto rows = w[key].toArray();
                const auto identity = QJsonDocument(rows).toJson(QJsonDocument::Compact);
                if (!stateTables.contains(identity)) {
                    stateTables.insert(identity);
                    item.bytes += 8 + 16 * rows.size();
                    for (auto entry : rows)
                        if (entry.toObject().contains("text"))
                            item.bytes += literalBytes(entry.toObject()["text"].toString());
                }
            }
            if (const auto *point = findData(points, w["textSignal"].toString()); point && point->type == "rows") {
                item.bytes += bindingBytes;
                features.rows = true;
            } else if (point && !w.contains("textMap")) {
                auto format = w["textFormat"].toString();
                if (format.isEmpty())
                    format = defaultTextFormat(point->id);
                const auto at = format.indexOf("{}");
                item.bytes += bindingBytes + literalBytes(format.left(at)) + literalBytes(format.mid(at + 2));
                features.boundText = true;
            }
            if (!w["valueSignal"].toString().isEmpty()) {
                item.bytes += bindingBytes;
                features.values = true;
            }
            if (!w["event"].toString().isEmpty())
                (type == "button" ? features.buttonEvents : features.controlEvents) = true;
            if (!video.isEmpty())
                item.bytes += literalBytes(video);
            report.metadata += item.bytes;
            if (type == "image") {
                const int frames = 1 + w["frames"].toArray().size();
                const QString key = id + "/" + name;
                // Full opacity decides, with the pixels, which layout is used.
                const QString layout = format.id + (compress ? "/lz4" : "") + (format.swap16 ? "/swap" : "") + (features.v8 ? "/8" : "/9") +
                                       (w["opacity"].toInt(255) == 255 ? "/opaque" : "/alpha");
                const auto old = cache->images.constFind(key);
                const auto picture = old != cache->images.cend() && old->matches(w, layout)
                                         ? old->picture
                                         : measurePicture(w, format, compress);
                if (picture.bytes == 0)
                    return fail("无法读取图片像素 " + key);
                const qint64 pixels = qint64(width) * height * frames * 4;
                if (next.size() < maxCachedImages && retained + pixels <= maxCachedPixels) {
                    next.insert(key, {w, picture, layout});
                    retained += pixels;
                }
                features.sequence |= frames > 1;
                features.video |= !video.isEmpty();
                item.media = picture.bytes;
                item.largestStoredFrame = picture.largest;
                report.frameMargin = qMax(report.frameMargin, picture.margin);
                const bool shared = references[picture.digest]++ != 0;
                if (!shared) {
                    if (compress) {
                        const auto overhead = fileSize ? (4 - fileSize % 4) % 4 : 16;
                        fileSize += overhead + picture.stored;
                        report.fileOverhead += overhead;
                        const auto metadata = overhead + 4 * (frames + 1);
                        report.metadata += metadata;
                        item.bytes += metadata;
                    }
                    (frames > 1 ? report.animations : report.images) += picture.stored;
                    item.bytes += picture.stored;
                }
                item.detail = QString("%1 × %2 · %3 · %4 帧")
                                  .arg(width)
                                  .arg(height)
                                  .arg(firmware::pixelName(picture.opaque ? format.opaque : format.alpha))
                                  .arg(frames);
                if (compress)
                    item.detail += QString(" · LZ4 存储 %1 / 原始 %2 字节").arg(picture.stored).arg(picture.bytes);
                if (!video.isEmpty())
                    item.detail += " · 仅含视频封面";
                if (shared)
                    item.detail += " · 像素已在首次引用处计入";
                usage.append({pi, wi, width, height, picture});
            } else {
                if (!features.controls.contains(type) &&
                    (!w["text"].toString().isEmpty() || !w["textSignal"].toString().isEmpty()))
                    features.labels = true;
                CharacterSets required;
                firmware::collectGlyphs(w, widgets, points, required);
                qint64 cost = 0;
                for (auto group = required.cbegin(); group != required.cend(); ++group) {
                    const int size = group.key();
                    if (!seen.contains(size)) {
                        cost += glyphSetBytes + (features.v8 ? 32 : 36);
                        fontOwners.insert(size, {pi, wi});
                    }
                    auto &used = seen[size];
                    for (const uint cp : group.value()) {
                        if (used.contains(cp))
                            continue;
                        used.insert(cp);
                        const quint64 key = (quint64(size) << 32) | cp;
                        int bytes = cache->masks.value(key, -1);
                        if (bytes < 0) {
                            if (!raw.isValid()) {
                                if (!qobject_cast<QGuiApplication *>(QCoreApplication::instance()))
                                    return fail("字库估算需要原生图形环境。");
                                raw = QRawFont(font.absoluteFilePath(), 16, QFont::PreferNoHinting);
                                if (!raw.isValid())
                                    return fail("无法载入项目字体 " + font.fileName());
                            }
                            if (raw.pixelSize() != size)
                                raw.setPixelSize(size);
                            Glyph glyph;
                            if (!rasterizeGlyph(raw, cp, glyph))
                                return fail(QString("字体缺少字符 U+%1（%2 px）。")
                                                .arg(cp, 4, 16, QChar('0'))
                                                .arg(size));
                            bytes = int(glyph.mask.size());
                            if (cache->masks.size() < maxCachedGlyphs)
                                cache->masks.insert(key, bytes);
                        }
                        // The cache keeps pixels: the same for both depths.
                        if (features.halfGlyphs)
                            bytes = (bytes + 1) / 2;
                        cost += glyphBytes + bytes;
                        maskBytes[size] += bytes;
                    }
                }
                if (cost)
                    item.detail = "首次引用的字形和字号信息约 " + saving(cost);
                report.fonts += cost;
                item.bytes += cost;
            }
            row.bytes += item.bytes;
        }
    }
    // The emitter gives all-space subsets a one-byte placeholder bitmap.
    auto sizes = fontOwners.keys();
    std::sort(sizes.begin(), sizes.end());
    for (int size : sizes) {
        const auto owner = fontOwners.value(size);
        if (!maskBytes.value(size)) {
            auto &page = report.pages[owner.first];
            ++page.widgets[owner.second].bytes;
            ++page.bytes;
            ++report.fonts;
        }
        const auto count = seen.value(size).size();
        const qint64 bytes = glyphSetBytes + (features.v8 ? 32 : 36) + glyphBytes * count +
                             qMax<qint64>(1, maskBytes.value(size));
        report.assets.append({owner.first, owner.second, QString("字体 · %1 px").arg(size),
                              QString(features.halfGlyphs ? "%1 个去重字形（4 位灰度），含位图和索引"
                                                          : "%1 个去重字形，含位图和索引")
                                  .arg(count),
                              bytes});
    }
    QSet<QByteArray> listed;
    for (const auto &entry : std::as_const(usage)) {
        auto &item = report.pages[entry.page].widgets[entry.widget];
        item.advice = compress ? QString() : advice(entry, references);
        const auto &digest = entry.picture.digest;
        if (listed.contains(digest))
            continue;
        listed.insert(digest);
        report.assets.append({entry.page,
                              entry.widget,
                              {},
                              item.detail + QString(" · %1 处引用").arg(references.value(digest)),
                              entry.picture.stored});
    }
    cache->images.swap(next); // never retain more than the most recent scene
    report.code = features.codeBytes(int(seen.size()));
    if (fileSize)
        report.code += 512; // decoder and storage dispatch, excluding optional diagnostics
    // The data dictionary, measured like the rest of the code: its functions,
    // a row of 16 bytes and the name for each data point, a pointer and the
    // name for each event, page_enter and page_leave among them.
    if (settings.dictionary) {
        report.code += 896 + 2 * (4 + 11);
        for (const auto &point : points)
            report.code += 16 + point.id.size() + 1;
        for (const auto &event : eventNames(scene))
            report.code += 4 + event.size() + 1;
    }
    // Both options: the dictionary also reports and counts what it refuses
    // itself, a function and its texts.
    if (features.diagnostics && settings.dictionary)
        report.code += 590;
    report.note =
        QString("像素按实际导出格式去重，视频仅计封面。字体按 %1字形及索引估算，元数据按 32 位指针。"
                "共享数据计入首次引用，代码按 GCC 的功能分项估算，未计 LVGL 库、业务代码和链接对齐。")
            .arg(features.halfGlyphs ? "4 位" : "A8 ");
    return report;
}
} // namespace studio
