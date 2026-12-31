#include "media.h"
#include "catalog.h"
#include "document.h"
#include "video_reader.h"

#include <QDirIterator>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImageReader>
#include <QMap>
#include <QPainter>
#include <QRect>
#include <QTime>
#include <algorithm>
#include <cmath>
#include <future>

namespace studio {
namespace {
constexpr int maxSamples = 32;
constexpr int maxInputFrames = 400;
constexpr int maxDimension = 4096;
const QString ink = "#f8f9fb", panel = "#e9eef4", paper = "#182131", muted = "#5d6a7c", accent = "#2459b5";
const QSize detailArea(640, 408);

struct Asset {
    QString name;
    QImage first;
    QJsonObject data;
    qint64 durationMs = 0;
    int animationMs = 0;
    double score = -1;
};

QString encode(const QImage &input) {
    const auto image = input.convertToFormat(QImage::Format_RGBA8888);
    return QString::fromLatin1(
        QByteArray::fromRawData(reinterpret_cast<const char *>(image.constBits()), image.sizeInBytes())
            .toBase64());
}

// A trailer often starts with a fade or a logo. Prefer a frame with visible
// midtones, tonal range and colour, especially at small thumbnail sizes.
double coverScore(const QImage &frame) {
    const auto sample = frame.scaled(48, 27).convertToFormat(QImage::Format_RGB32);
    if (sample.isNull())
        return -1;
    double sum = 0, squares = 0, chroma = 0;
    for (int y = 0; y < sample.height(); ++y)
        for (int x = 0; x < sample.width(); ++x) {
            const auto pixel = sample.pixel(x, y);
            const int gray = qGray(pixel);
            sum += gray;
            squares += gray * gray;
            const auto colors = {qRed(pixel), qGreen(pixel), qBlue(pixel)};
            chroma += std::max(colors) - std::min(colors);
        }
    const double n = sample.width() * sample.height(), mean = sum / n;
    const double score = std::sqrt(qMax(0., squares / n - mean * mean)) + .85 * chroma / n +
                         .25 * (128 - std::abs(mean - 128));
    // Avoid choosing a letterboxed trailer for the work's cover if there
    // is a full-frame alternative in the collection.
    int blackEdges = 0;
    for (int x = 0; x < sample.width(); ++x)
        if (qGray(sample.pixel(x, 0)) < 10 && qGray(sample.pixel(x, sample.height() - 1)) < 10)
            ++blackEdges;
    return blackEdges > sample.width() * .85 ? score * .68 : score;
}

Asset decodeVideo(const QFileInfo &info, int number, qint64 remaining, QJsonObject &clip, QString *error) {
    QFile file(info.filePath());
    if (info.size() <= 0 || info.size() > remaining) {
        *error = "视频为空或视频总量超过 96 MiB";
        return {};
    }
    if (!file.open(QIODevice::ReadOnly)) {
        *error = file.errorString();
        return {};
    }
    const auto bytes = file.read(info.size());
    if (bytes.size() != info.size()) {
        *error = "未能完整读取视频";
        return {};
    }
    // Keep the decoder and its COM apartment off the Qt GUI thread.
    auto asset = std::async(std::launch::async, [&] {
                     VideoReader reader;
                     Asset item;
                     if (!reader.open(bytes, error))
                         return item;
                     item.durationMs = reader.durationMs();
                     if (item.durationMs <= 0 || item.durationMs >= 86400000) {
                         *error = "无法获取有效的视频时长";
                         return item;
                     }
                     for (int percent : {20, 50, 70, 80}) {
                         auto frame = reader.frameAt(item.durationMs * percent / 100, {640, 400}, error);
                         if (frame.isNull())
                             return Asset{};
                         const auto score = coverScore(frame);
                         // Prefer a clear later scene over introductory credits.
                         if (score > item.score || (percent == 80 && score > item.score * .74)) {
                             item.first = frame;
                             item.score = score;
                         }
                     }
                     return item;
                 }).get();
    if (asset.first.isNull()) {
        if (error->isEmpty())
            *error = "无法解码 MP4";
        return {};
    }
    const auto poster = asset.first.scaled(detailArea, Qt::KeepAspectRatio, Qt::SmoothTransformation);
    const auto key = QString("clip%1").arg(number);
    asset.name = info.completeBaseName().section('-', 1);
    asset.name.replace("预告PV", "预告")
        .replace("PV", "宣传片")
        .replace("KV", "主视觉")
        .replace('-', QString(" · "));
    asset.data = {{"pixels", encode(poster)},
                  {"imageWidth", poster.width()},
                  {"imageHeight", poster.height()},
                  {"videoId", key}};
    clip = {{"id", key},
            {"name", info.fileName()},
            {"durationMs", asset.durationMs},
            {"mp4", QString::fromLatin1(bytes.toBase64())}};
    return asset;
}

// The decoder composites partial GIF updates. Sample on the source timeline,
// not by frame number, so a long hold doesn't turn into a short flash.
Asset decode(const QString &file, QSize fit, bool keepOriginal, QString *error) {
    const QFileInfo info(file);
    auto fail = [&](const QString &why) {
        *error = why;
        return Asset{};
    };
    QImageReader reader(file);
    reader.setAutoTransform(true);
    const auto size = reader.size();
    if (!size.isValid() || size.isEmpty() || size.width() > maxDimension || size.height() > maxDimension)
        return fail("无法读取或图片超过 4096 × 4096");
    const int count = reader.supportsAnimation() ? reader.imageCount() : 1;
    if (count < 1)
        return fail("无法读取动图帧数");
    if (count > maxInputFrames)
        return fail(QString("原动图有 %1 帧，最多支持 %2 帧，请缩短动图").arg(count).arg(maxInputFrames));
    if (qint64(size.width()) * size.height() * count > 128 * 1024 * 1024)
        return fail(QString("原动图 %1 × %2 像素、%3 帧，超过总像素上限 134217728，请缩小原图或减少帧数")
                        .arg(size.width())
                        .arg(size.height())
                        .arg(count));
    const int samples = qMin(maxSamples, count);
    int duration = 0;
    QList<int> ends;
    if (count > 1) {
        if (!keepOriginal)
            fit = {560, 350};
        const qint64 area = qint64(fit.width()) * fit.height();
        if (fit.isEmpty() || fit.width() > 2047 || fit.height() > 2047 || area * samples > 16 * 1024 * 1024)
            return fail(QString("采样后 %1 帧，单页动图上限为 64 MiB，单边最多 2047 像素，请缩小图片控件")
                            .arg(samples));
        // The timeline requires only one integer per frame. Qt's GIF decoder
        // must still composite each update, even when we skip its output.
        QImageReader timeline(file);
        for (int i = 0; i < count; ++i) {
            if (timeline.read().isNull())
                return fail(timeline.errorString());
            duration += qBound(20, timeline.nextImageDelay(), 5000);
            ends.append(duration);
        }
    }
    Asset result;
    result.name = info.completeBaseName().section('-', 1);
    QJsonArray more;
    QSize frameSize;
    int sample = 0;
    for (int i = 0; i < count && sample < samples; ++i) {
        auto image = reader.read();
        if (image.isNull())
            return fail(reader.errorString());
        if (i == 0)
            result.first = image;
        const int end = count == 1 ? 1 : ends.at(i);
        if (qint64(sample) * duration / samples >= end)
            continue;
        if (!keepOriginal || count > 1)
            image = image.scaled(fit, keepOriginal ? Qt::IgnoreAspectRatio : Qt::KeepAspectRatio,
                                 Qt::SmoothTransformation);
        if (image.isNull() || (sample && image.size() != frameSize))
            return fail("图像帧尺寸无效");
        const auto pixels = encode(image);
        frameSize = image.size();
        while (sample < samples && qint64(sample) * duration / samples < end) {
            if (sample == 0)
                result.data = {{"pixels", pixels},
                               {"imageWidth", frameSize.width()},
                               {"imageHeight", frameSize.height()}};
            else
                more.append(pixels);
            ++sample;
        }
    }
    if (samples > 1) {
        result.animationMs = duration;
        result.data["frames"] = more;
        result.data["frameMs"] = qBound(20, qRound(double(duration) / samples), 5000);
    }
    return result;
}

QJsonObject box(QString id, QRect r, QString bg, int radius = 0) {
    auto w = makeWidget(id, "box", r, "", bg, paper);
    w["radius"] = radius;
    return w;
}
QJsonObject label(QString id, QRect r, QString text, int size = 14, QString color = paper) {
    return makeWidget(id, "label", r, text, ink, color, size);
}
QJsonObject button(QString id, QRect r, QString dest, QString title = {}, QString bg = panel) {
    auto b = makeWidget(id, "button", r, title, bg, paper, 24);
    b["action"] = dest.isEmpty() ? "back" : "push";
    b["target"] = dest;
    b["radius"] = 12;
    return b;
}
QJsonObject picture(QString id, QRect r, const QJsonObject &data) {
    auto w = makeWidget(id, "image", r);
    for (auto i = data.begin(); i != data.end(); ++i)
        w[i.key()] = i.value();
    return w;
}
QJsonObject cover(QString id, QRect r, const QImage &src) {
    // Scale from the source once. Keep faces in the upper third for portrait art.
    const auto fill = src.size().scaled(r.size(), Qt::KeepAspectRatioByExpanding);
    const bool fit = id != "art" && (fill.width() > r.width() * 1.55 || fill.height() > r.height() * 1.6);
    const auto target = fit ? src.size().scaled(r.size(), Qt::KeepAspectRatio) : fill;
    const QPoint pos((r.width() - target.width()) / 2, (r.height() - target.height()) / (fit ? 2 : 3));
    QImage image(r.size(), QImage::Format_RGB32);
    image.fill(QColor("#151923"));
    QPainter painter(&image);
    painter.drawImage(pos, src.scaled(target, Qt::IgnoreAspectRatio, Qt::SmoothTransformation));
    painter.end();
    return picture(id, r,
                   {{"pixels", encode(image)}, {"imageWidth", r.width()}, {"imageHeight", r.height()}});
}
QJsonObject group(QString id, QRect r, QJsonArray children) {
    auto w = makeWidget(id, "container", r);
    w["opacity"] = 0;
    w["widgets"] = children;
    return w;
}
QJsonObject page(QString id, QString title, QJsonArray widgets) {
    return {{"id", id}, {"name", title}, {"bg", ink}, {"widgets", widgets}};
}
QJsonObject header(int depth, const QString &title) {
    auto w = makeWidget("header", "component", {0, 0, 640, 68});
    w["componentId"] = "navigation";
    w["opacity"] = 0;
    w["overrides"] = QJsonObject{{"heading", QJsonObject{{"text", title}}},
                                 {"step", QJsonObject{{"text", QString("0%1 / 04").arg(depth)}}}};
    return w;
}
QString serial(int i) {
    return QString("%1").arg(i + 1, 2, 10, QChar('0'));
}

using Collection = QMap<QString, QList<Asset>>;
using Library = QMap<QString, Collection>;
struct Category {
    QString label;
    QString unit;
};
const QList<Category> categories{{"海报", "张"}, {"壁纸", "张"}, {"动图", "段"}, {"视频", "段"}};

int albumColumns(const Library &library) {
    return library.size() > 4 ? 3 : 2;
}
QRect tileArt(int columns) {
    return {0, 0, (600 - 12 * (columns - 1)) / columns, 134};
}
bool videosOnly(const Collection &series) {
    return series.size() == 1 && series.contains("视频");
}
QRect posterRect(bool cinema) {
    return cinema ? QRect(52, 86, 536, 300) : QRect(20, 90, 266, 366);
}

struct Thumbnails {
    bool rows;
    int columnWidth, width, height;
};
Thumbnails thumbnailLayout(const QList<Asset> &assets) {
    const int n = assets.size();
    const int portraits = std::count_if(assets.begin(), assets.end(), [](const Asset &asset) {
        return asset.first.width() < asset.first.height();
    });
    if (n > 1 && !portraits)
        return {true, 600, n == 2 ? 268 : 174, n == 2 ? 154 : 98};
    const int width = (600 - (n - 1) * 12) / n;
    return {false, width, qMin(width, portraits == n ? 228 : 536),
            portraits == n  ? 308
            : portraits > 0 ? 252
                            : 300};
}

// Adding a work or a portrait can change the size of other thumbnails.
// Account for the actual album layout before accepting each detail image.
qint64 coverBytes(const Library &library) {
    auto area = [](QRect r) {
        return r.width() * r.height();
    };
    qint64 pixels = library.size() * area(tileArt(albumColumns(library)));
    for (const auto &series : library) {
        pixels += area(posterRect(videosOnly(series)));
        for (const auto &assets : series) {
            const auto layout = thumbnailLayout(assets);
            pixels += assets.size() * layout.width * layout.height;
        }
    }
    return pixels * 4;
}

// Keep the original media routes and their page indices stable. The overview
// is a second-level destination, with no duplicate covers or video frames.
void addAlbumIndex(QJsonArray &pages, const Library &library, const QJsonObject &grid,
                   const QStringList &assetsInOrder) {
    const auto total = assetsInOrder.size();
    auto entry = button("showOverview", {492, 11, 128, 44}, "overview", "影集总览");
    entry["fg"] = accent;
    entry["fontSize"] = 20;
    pages[0] = page("home", "国漫影集",
                    {label("title", {17, 0, 124, 66}, "国漫影集", 29),
                     label("count", {154, 0, 220, 66},
                           QString("%1 部作品   /   %2 份素材").arg(library.size()).arg(total), 18, muted),
                     grid, entry});

    QStringList titles;
    for (auto it = library.cbegin(); it != library.cend(); ++it)
        titles.append(serial(titles.size()) + "   " + it.key().simplified());
    QStringList rows{"类型\t作品数\t素材数"};
    for (const auto &category : categories) {
        int works = 0, items = 0;
        for (const auto &series : library) {
            const auto assets = series.constFind(category.label);
            if (assets != series.cend()) {
                ++works;
                items += assets.value().size();
            }
        }
        rows.append(QString("%1\t%2\t%3").arg(category.label).arg(works).arg(items));
    }
    rows.append(QString("合计\t%1\t%2").arg(library.size()).arg(total));

    auto assets = makeWidget("assetList", "list", {20, 116, 334, 334}, assetsInOrder.join('\n'), ink, paper, 20);
    assets["name"] = "素材清单";
    assets["event"] = "asset_selected";
    auto list = makeWidget("workList", "list", {374, 116, 246, 115}, titles.join('\n'), ink, paper, 18);
    list["name"] = "作品列表";
    list["event"] = "work_selected";
    auto table = makeWidget("assetTable", "table", {374, 266, 246, 196}, rows.join('\n'), ink, paper, 16);
    table["name"] = "素材分类统计";
    table["radius"] = 0;
    pages.append(page("overview", "  影集总览",
                      {header(2, "影集总览"), label("listTitle", {18, 68, 88, 48}, "素材清单", 21),
                       label("assetsCount", {290, 68, 64, 48}, QString("%1 份").arg(total), 17, muted),
                       label("worksTitle", {372, 68, 88, 48}, "作品目录", 21),
                       label("worksCount", {566, 68, 54, 48}, QString("%1 部").arg(library.size()), 17, muted),
                       label("assetsTitle", {372, 231, 88, 35}, "素材统计", 21), assets, list, table}));
}

QJsonObject buildLibrary(const Library &library) {
    auto project = blankProject();
    project["width"] = 640;
    project["height"] = 480;
    project["example"] = "album";
    project["imageStorage"] = "rgb565";
    QJsonArray pages{QJsonObject{}}, tiles;
    auto nav = group("nav", {0, 0, 640, 68},
                     {button("back", {20, 12, 88, 44}, "", "返回"),
                      label("heading", {112, 0, 416, 68}, "素材详情", 25),
                      label("step", {530, 0, 100, 68}, "04 / 04", 18, muted)});
    const auto navChildren = nav.take("widgets");
    project["components"] = QJsonArray{
        QJsonObject{{"id", "navigation"}, {"name", "影集导航栏"}, {"root", nav}, {"widgets", navChildren}}};

    const int columns = albumColumns(library);
    const int tileWidth = tileArt(columns).width();
    int book = 0;
    QStringList assetsInOrder;
    for (auto it = library.cbegin(); it != library.cend(); ++it) {
        const auto &series = it.value();
        const QString title = it.key(), id = "work" + QString::number(++book);
        const bool cinema = videosOnly(series);
        const QImage *horizontal = nullptr, *vertical = nullptr;
        double best = -1;
        int count = 0;
        for (auto list = series.cbegin(); list != series.cend(); ++list) {
            count += list.value().size();
            for (const auto &item : list.value()) {
                const QImage &src = item.first;
                if (cinema && item.score > best) {
                    horizontal = &src;
                    best = item.score;
                }
                if (!horizontal || (horizontal->width() < horizontal->height() && src.width() > src.height()))
                    horizontal = &src;
                if (!vertical || (vertical->width() > vertical->height() &&
                                  (src.width() < src.height() || list.key() == "海报")))
                    vertical = &src;
            }
        }
        // Images and captions do not intercept input. The full tile underneath
        // is a single real LVGL button with a page-stack action.
        QJsonArray tile{button("open", {0, 0, tileWidth, 190}, id, {}, ink),
                        cover("art", tileArt(columns), *horizontal),
                        label("name", {0, 134, tileWidth, 50}, title, columns == 3 ? 21 : 23)};
        if (series.contains("视频")) {
            tile.append(box("tag", {tileWidth - 54, 100, 46, 26}, "#151923", 5));
            tile.append(label("video", {tileWidth - 54, 100, 46, 26}, "视频", 15, "#ffffff"));
        }
        auto work = group(id, {0, 0, tileWidth, 190}, tile);
        work["name"] = title;
        tiles.append(work);

        QJsonArray details{header(2, title)};
        details.append(cover("poster", posterRect(cinema), cinema ? *horizontal : *vertical));
        if (!cinema)
            details.append(label("total", {310, 90, 310, 60}, QString("共 %1 份素材").arg(count), 20, muted));
        const int detailsIndex = pages.size();
        pages.append(QJsonObject{});
        int row = 0;
        for (int k = 0; k < categories.size(); ++k) {
            const auto category = categories.at(k);
            const auto groupIt = series.constFind(category.label);
            if (groupIt == series.cend())
                continue;
            const auto &assets = groupIt.value();
            const QString target = id + "_group" + QString::number(k);
            const int height = series.size() == 4 ? 64 : series.size() == 3 ? 86 : 104;
            const int top = (series.size() > 2 ? 158 : 182) + row++ * (height + 12);
            const int n = assets.size();
            if (cinema)
                details.append(
                    button("open", {52, 398, 536, 62}, target, QString("查看视频  ·  %1 段").arg(n)));
            else
                details.append(group("group" + QString::number(k), {310, top, 310, height},
                                     {button("open", {0, 0, 310, height}, target),
                                      label("type", {10, 0, 124, height}, category.label, 24),
                                      label("count", {194, 0, 106, height},
                                            QString::number(n) + " " + category.unit, 20, muted)}));

            const int listIndex = pages.size();
            pages.append(QJsonObject{});
            const auto albumName = title + "  /  " + category.label;
            QJsonArray album{header(3, albumName)};
            const auto [rows, width, thumbWidth, thumbHeight] = thumbnailLayout(assets);
            for (int j = 0; j < n; ++j) {
                const auto &item = assets.at(j);
                // Use the same order as the detail pages. No extra thumbnails or video data.
                assetsInOrder.append(serial(assetsInOrder.size()) + "   " + title.simplified() + " · " +
                                     item.name.simplified());
                const auto key = target + "_item" + QString::number(j + 1);
                const auto time = QTime::fromMSecsSinceStartOfDay(int(item.durationMs))
                                      .toString(item.durationMs >= 3600000 ? "hh:mm:ss" : "mm:ss");
                const auto cardId = "item" + QString::number(j + 1);
                if (rows) {
                    const int h = thumbHeight + 20, w = thumbWidth;
                    const int y = 68 + (412 - n * h - (n - 1) * 12) / 2 + j * (h + 12);
                    const auto hint = item.durationMs ? "时长  " + time
                                      : item.animationMs
                                          ? QString("时长  %1 秒").arg(item.animationMs / 1000., 0, 'f', 1)
                                          : QString("%1 × %2")
                                                .arg(item.data["imageWidth"].toInt())
                                                .arg(item.data["imageHeight"].toInt());
                    const auto caption =
                        item.name.size() * 24 > 504 - w ? category.label + " " + serial(j) : item.name;
                    album.append(
                        group(cardId, {20, y, 600, h},
                              {button("open", {0, 0, 600, h}, key),
                               cover("thumbnail", {10, 10, w, h - 20}, item.first),
                               label("name", {w + 18, h / 2 - 42, 510 - w, 46}, caption, 24),
                               label("hint", {w + 18, h / 2 + 4, 510 - w, 36}, hint, 19, muted),
                               label("go", {520, 0, 68, h}, item.durationMs ? "播放" : "查看", 20, accent)}));
                } else {
                    const int h = thumbHeight, w = thumbWidth, x = 20 + j * (width + 12) + (width - w) / 2,
                              y = 68 + (412 - h - 56) / 2;
                    const QString caption =
                        item.name.size() * 23 > w - 8 ? category.label + " " + serial(j) : item.name;
                    QJsonArray card{button("open", {0, 0, w, h + 56}, key, {}, ink),
                                    cover("thumbnail", {0, 0, w, h}, item.first),
                                    label("name", {0, h, w, 56}, caption, 21)};
                    if (item.durationMs) {
                        const int badge = time.size() > 5 ? 116 : 88;
                        const QRect r(w - badge - 12, h - 48, badge, 36);
                        card.append(box("tag", r, "#151923", 6));
                        card.append(label("time", r, time, 19, "#ffffff"));
                    }
                    album.append(group(cardId, {x, y, w, h + 56}, card));
                }
                const auto &data = item.data;
                const int fw = data["imageWidth"].toInt(), fh = data["imageHeight"].toInt();
                pages.append(page(
                    key, "      " + title + " · " + item.name,
                    {header(4, title.size() + item.name.size() > 11 ? item.name : title + " · " + item.name),
                     picture("media", {(640 - fw) / 2, 68 + (412 - fh) / 2, fw, fh}, data)}));
            }
            pages[listIndex] = page(target, "    " + albumName, album);
        }
        pages[detailsIndex] = page(id, "  " + title, details);
    }
    auto grid = group("works", {20, 68, 600, 392}, tiles);
    grid["name"] = "作品列表";
    grid["layout"] = "grid";
    grid["gap"] = 12;
    grid["columns"] = columns;
    addAlbumIndex(pages, library, grid, assetsInOrder);
    project["pages"] = pages;
    return project;
}
} // namespace

QJsonObject albumForAppearance(QJsonObject project, bool dark) {
    if (!dark || project["example"] != "album")
        return project;
    const QHash<QString, QString> colors{
        {ink, "#11151d"}, {panel, "#222b39"}, {paper, "#f4f6fb"}, {muted, "#a9b6c9"}, {accent, "#8cbaff"}};
    // Only touch the template's UI colours. Media, user projects and exported
    // designs never depend on a computer's current theme.
    auto tint = [&](auto &self, QJsonObject object) -> QJsonObject {
        for (auto key : {"bg", "fg"}) {
            auto color = object.value(key).toString();
            if (colors.contains(color))
                object[key] = colors.value(color);
        }
        for (auto key : {"pages", "components", "widgets"}) {
            if (!object.contains(key))
                continue;
            QJsonArray list;
            for (auto item : object.value(key).toArray())
                list.append(self(self, item.toObject()));
            object[key] = list;
        }
        if (object.contains("root"))
            object["root"] = self(self, object.value("root").toObject());
        return object;
    };
    return tint(tint, project);
}

QJsonObject imageReplacement(const QString &file, QSize target, QString *error) {
    error->clear();
    auto data = decode(file, target, true, error).data;
    if (!error->isEmpty())
        *error = QFileInfo(file).fileName() + " · " + *error;
    if (!data.isEmpty() && !data.contains("frames")) {
        // Explicitly clear inherited animation fields on an instance override.
        data["frames"] = QJsonArray{};
        data["frameMs"] = 0;
    }
    return data;
}

QJsonObject mediaProject(const QString &folder, QString *error,
                         const std::function<bool(int, int, const QString &)> &progress) {
    error->clear();
    QStringList files;
    QDirIterator it(folder, {"*.jpg", "*.jpeg", "*.png", "*.gif", "*.mp4"}, QDir::Files | QDir::NoSymLinks,
                    QDirIterator::Subdirectories);
    while (it.hasNext())
        files.append(it.next());
    if (files.isEmpty()) {
        *error = "请选择含有“作品名-素材名”图片、GIF 或 MP4 的目录。";
        return {};
    }
    files.sort();
    Library library;
    QJsonArray videos;
    qint64 remaining = 96 * 1024 * 1024;
    qint64 budget = 0;
    QStringList skipped;
    const QDir dir(folder);
    for (int i = 0; i < files.size(); ++i) {
        const auto &path = files.at(i);
        const QFileInfo info(path);
        const auto relative = dir.relativeFilePath(path);
        auto skip = [&](const QString &reason) {
            skipped.append(relative + " · " + reason);
        };
        if (progress && !progress(i, files.size(), relative))
            return {};
        const QString title = info.completeBaseName().section('-', 0, 0).trimmed();
        const QString suffix = info.completeBaseName().section('-', 1);
        if (title.isEmpty() || suffix.trimmed().isEmpty()) {
            skip("请按“作品名-素材名”命名");
            continue;
        }
        if (!library.contains(title) && library.size() >= 6) {
            skip("影集最多容纳 6 部作品");
            continue;
        }
        const bool video = info.suffix().compare("mp4", Qt::CaseInsensitive) == 0;
        QString issue;
        QJsonObject clip;
        auto asset = video ? decodeVideo(info, videos.size() + 1, remaining, clip, &issue)
                           : decode(path, detailArea, false, &issue);
        if (!issue.isEmpty()) {
            skip(issue);
            continue;
        }
        const QString category = video                           ? "视频"
                                 : asset.data.contains("frames") ? "动图"
                                 : suffix.contains("壁纸")       ? "壁纸"
                                                                 : "海报";
        if (library.value(title).value(category).size() >= 3) {
            skip(category + "最多容纳 3 项");
            continue;
        }
        const auto &data = asset.data;
        const auto bytes = qint64(data["imageWidth"].toInt()) * data["imageHeight"].toInt() * 4 *
                           (1 + data["frames"].toArray().size());
        // Cap the temporary originals used by the cover and thumbnail views.
        if (asset.first.width() > 720 || asset.first.height() > 720)
            asset.first = asset.first.scaled(720, 720, Qt::KeepAspectRatio, Qt::SmoothTransformation);
        auto candidate = library;
        candidate[title][category].append(std::move(asset));
        if (budget + bytes + coverBytes(candidate) > 192 * 1024 * 1024) {
            skip("添加后示例像素总量（含封面和缩略图）超过 192 MiB");
            continue;
        }
        // Commit metadata and budgets only if this file is actually accepted.
        library = std::move(candidate);
        budget += bytes;
        if (video) {
            videos.append(clip);
            remaining -= info.size();
        }
    }
    *error = skipped.join('\n');
    if (library.isEmpty())
        return {};
    auto project = buildLibrary(library);
    if (!videos.isEmpty())
        project["videos"] = videos;
    return project;
}
} // namespace studio
