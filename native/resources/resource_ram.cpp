#include "resource_estimate.h"
#include "../export/firmware_assets.h"
#include "../model/scene.h"

#include <QHash>
#include <QJsonArray>
#include <QSet>
#include <utility>

namespace studio {
namespace {

// Reference profile: i686 clang, RGB565, 32-bit coordinates, no theme, LVGL
// built-in allocator. Compare free_size with 40 identical create_widget()
// calls on an empty build() root, after lv_obj_update_layout. Includes style
// lists, events, children and allocator overhead. Rounded to words, not an ABI.
struct Profile {
    bool v8, compact;
    RamSettings::Video input;
    bool ahead = false; // animations keep a second frame for the reader task
    QList<DataPoint> points = {};
    bool inPlace = false; // frames are read over the pixels on screen
    int opaqueBpp = 2, alphaBpp = 4; // bytes per pixel of the project's two image layouts
    int bytes(int lv8, int lv9) const { return v8 ? lv8 : lv9; }

    qint64 lvglStatic(const QSet<QString> &types) const {
        // LVGL .data/.bss of a minimal display + pointer, excluding LV_MEM_SIZE,
        // to keep fixed-pool reservations separate from static data.
        qint64 total = bytes(1053, 509);
        if (types.contains("textarea") || types.contains("spinbox") || types.contains("keyboard"))
            total += 4;
        if (types.contains("keyboard"))
            total += bytes(72, 80);
        if (v8) {
            if (types.contains("keyboard") || types.contains("tabview"))
                total += 28;
            if (types.contains("tabview"))
                total += 8;
            if (types.contains("tileview"))
                total += 12;
            if (types.contains("spinner"))
                total += 8;
            if (types.contains("spangroup"))
                total += 1796;
        }
        return total;
    }

    // loaded: pixel bytes this image keeps in RAM, 0 when it is drawn from Flash.
    RamItem widget(const QJsonObject &w, const QString &type, bool canShow, qint64 loaded) const {
        const QString text = w["text"].toString();
        if (type == "image") {
            if (!w["videoId"].toString().isEmpty()) {
                // Matches submit_video_frame. RGB565 always stays packed.
                // Native input is copied in full if even one pixel has alpha.
                const bool packed = input == RamSettings::Video::Rgb565;
                const bool convertible =
                    compact && input == RamSettings::Video::NativeOpaque && w["opacity"].toInt(255) == 255;
                const int inputBpp = packed ? 2 : alphaBpp;
                const int storedBpp = convertible ? opaqueBpp : inputBpp;
                const qint64 pixels = qint64(w["w"].toInt()) * w["h"].toInt();
                if (!canShow)
                    return {bytes(256, 316) + loaded, 0,
                            loaded ? "始终隐藏，保留视频对象和读入的封面" : "始终隐藏，仅保留视频对象"};
                // A frame that fits is stored where the poster was read to.
                // The only cost a null buffer leaves is the decoder's input.
                if (loaded && pixels * storedBpp <= loaded)
                    return {
                        bytes(256, 316) + loaded, 0,
                        QString(inPlace
                                    ? "播放时复用封面缓冲，恢复封面时原地读回，另计输入每像素 %1 字节"
                                    : "播放时复用封面缓冲，恢复封面时临时再读一帧，另计输入每像素 %1 字节")
                            .arg(inputBpp),
                        pixels * inputBpp};
                const QString poster = loaded ? "封面读入 RAM，帧比封面大，" : QString();
                return {
                    bytes(256, 316) + loaded, pixels * storedBpp,
                    poster +
                        QString("帧副本每像素 %1 字节，另计输入每像素 %2 字节").arg(storedBpp).arg(inputBpp),
                    pixels * inputBpp};
            }
            if (!w["frames"].toArray().isEmpty()) {
                // The spare frame starts on a word boundary. Four more
                // members of the descriptor and the reader's request are
                // below the rounding of this estimate.
                if (loaded && ahead)
                    return {bytes(292, 356) + loaded + ((loaded + 3) & ~qint64(3)), 0,
                            "RAM 中保留两帧：正在显示的一帧和后台预读的下一帧"};
                return {bytes(292, 356) + loaded, 0,
                        !loaded   ? "序列帧共用描述符和定时器，像素从 Flash 读取"
                        : inPlace ? "常驻一帧，换帧时原地读取，不另占内存"
                                  : "常驻一帧，换帧时临时再读一帧，读完才更新画面"};
            }
            return {bytes(236, 296) + loaded, 0, loaded ? "整张读入 RAM，随页面释放" : "仅图像对象和描述符"};
        }
        if (isBasicControl(type)) {
            const bool button = type == "button";
            const bool event =
                button && (!w["action"].toString().isEmpty() || !w["event"].toString().isEmpty());
            const auto *point = findData(points, w["textSignal"].toString());
            const bool bound = point != nullptr;
            const bool label = bound || !text.isEmpty();
            qint64 size = button ? bytes(156, 168) : bytes(136, 132);
            if (label)
                size += bytes(272, 328);
            // Parent objects have a shared special-attribute block when they
            // own either an event list or a child label.
            if (event)
                size += label ? bytes(16, 32) : bytes(60, 92);
            if (w.contains("textMap"))
                return {size, 0, "文字状态表引用 Flash 静态文本"};
            if (bound) {
                // Once the data arrives the label owns a copy of its text.
                // Count the longest one: "-2147483648" or the whole text.
                auto format = w["textFormat"].toString();
                if (format.isEmpty())
                    format = defaultTextFormat(point->id);
                const qint64 longest =
                    format.toUtf8().size() - 2 +
                    (point->type == "text" ? point->length : 11 + (w["textDecimals"].toInt() ? 1 : 0));
                size += ((longest + 4) & ~qint64(3)) + 4;
            }
            return {size, 0,
                    !bound                       ? label ? "含子标签，静态文本存于 Flash" : "对象及局部样式"
                    : point->id == "temperature" ? "含温度标签及动态文本"
                                                 : "含数据绑定标签及动态文本"};
        }

        // Only controls copying text need additional storage. Do not decode
        // image/video payloads or walk the project's media table on page changes.
        const auto copied = [&] {
            return (text.toUtf8().size() + 4) & ~qint64(3);
        };
        qint64 size = 0;
        QString detail;
        if (type == "bar")
            size = bytes(260, 256);
        else if (type == "slider")
            size = bytes(416, 428);
        else if (type == "switch")
            size = bytes(336, 364);
        else if (type == "checkbox")
            size = bytes(260, 252) + copied();
        else if (type == "arc")
            size = bytes(284, 304);
        else if (type == "led")
            size = bytes(156, 148);
        else if (type == "spinbox")
            size = bytes(572, 660);
        else if (type == "textarea")
            size = bytes(556, 676) + copied();
        else if (type == "dropdown")
            size = bytes(596, 664) + copied();
        else if (type == "roller")
            size = bytes(452, 516) + copied();
        else if (type == "spinner")
            size = bytes(440, 528);
        else if (type == "line")
            size = bytes(248, 276);
        else if (type == "keyboard")
            size = w["value"] == 2 ? bytes(704, 804) : bytes(1124, 1264);
        else if (type == "scale" || type == "meter")
            size = bytes(316, 740);
        else if (type == "chart") {
            const auto points = text.count(',') + 1;
            size = bytes(452, 384) + 4 * points;
            detail = QString("含 %1 个采样点").arg(points);
        } else if (type == "table") {
            int rows = 1, columns = 1, col = 1, fields = 1;
            for (const QChar c : text) {
                if (c == '\n') {
                    ++rows;
                    ++fields;
                    col = 1;
                } else if (c == '\t') {
                    ++fields;
                    columns = qMax(columns, ++col);
                }
            }
            // LVGL reserves a rectangular pointer grid but allocates cell
            // records and their strings only for fields supplied by the UI.
            size = bytes(348, 352) + 4LL * (rows + columns + qint64(rows) * columns) +
                   qint64(fields) * bytes(12, 16) + copied();
            detail = QString("%1 行 × %2 列，含单元格与文本").arg(rows).arg(columns);
        } else if (const auto *source = findData(points, w["textSignal"].toString());
                   type == "list" && source && source->type == "rows") {
            const auto poolSize = w["h"].toInt() / rowPitch(w["fontSize"].toInt(16)) + 2;
            size = bytes(272, 256) + bytes(356, 380) + poolSize * (bytes(444, 568) + source->length + 1);
            detail = QString("按需列表：复用 %1 行，每行文本缓冲 %2 字节，不含业务数据")
                         .arg(poolSize).arg(source->length + 1);
        } else if (type == "spangroup") {
            const auto spans = 1 + text.count('\n') + text.count('\t');
            size = 208 + bytes(56, 64) * spans + copied();
            detail = QString("含 %1 个富文本片段").arg(spans);
        } else {
            const auto rows = 1 + text.count('\n');
            if (type == "list")
                size = bytes(272, 256) + bytes(444, 568) * rows + copied();
            else if (type == "tabview")
                size = bytes(748, 692) + bytes(392, 952) * rows + 2 * copied();
            else if (type == "tileview")
                size = bytes(260, 280) + bytes(368, 420) * rows + copied();
            else
                return {bytes(136, 132), 0, "按基础对象估算"};
            detail = QString("含 %1 项及其子控件").arg(rows);
        }
        // One listener for the event and the bound value. A control that
        // had no event list yet also gets the block that holds it.
        const bool driven = !w["valueSignal"].toString().isEmpty();
        if (driven || (!w["event"].toString().isEmpty() && reportsEvent(type))) {
            const bool bare = type == "bar" || type == "led" || type == "checkbox" || type == "dropdown";
            size += bare ? bytes(56, 76) : bytes(16, 24);
            // LVGL 8 animates a switch that is set, for a moment.
            if (driven && v8 && type == "switch")
                size += 164;
            detail += QString(detail.isEmpty() ? "" : "，") + "含事件监听";
        }
        return {size, 0, detail};
    }
};

struct Route {
    QString name;
    QList<int> targets;
    bool back = false;
    qint64 animationScratch = 0, posterScratch = 0;
};

qint64 displayBytes(const QJsonObject &scene, const RamSettings &s) {
    using Display = RamSettings::Display;
    const bool partial = s.display == Display::PartialSingle || s.display == Display::PartialDouble;
    const bool two = s.display == Display::FullDouble || s.display == Display::PartialDouble;
    const int height = scene["height"].toInt();
    const int rows = partial ? qMin(height, qMax(1, s.rows)) : height;
    return qint64(scene["width"].toInt()) * rows * (s.depth == 32 ? 4 : 2) * (two ? 2 : 1);
}

DeviceUse deviceUse(const RamReport &r, qint64 ui, qint64 input, qint64 display) {
    const auto &s = r.settings;
    const qint64 heap = ui - r.staticBytes - r.lvglStatic;
    // An undersized pool cannot meet the requested heap. Keep the required
    // minimum in the total and report the shortage independently.
    return {ui,       heap,     qMax<qint64>(0, s.pool - heap), display, input, input ? s.decoder : 0,
            s.stacks, s.reserve};
}

// The root has been evicted only after at least keep+1 pushes. Find all
// possible starts of the final retained walk following a nonempty prefix.
// Even a cycle returning to the initial page creates a distinct instance.
QList<bool> afterRoot(const QList<Route> &routes, int root, int keep) {
    QList<bool> seen(routes.size(), false);
    QList<int> level{root};
    for (int depth = 1; !level.isEmpty() && depth + keep < 32; ++depth) {
        QList<int> next;
        for (int page : std::as_const(level)) {
            for (int target : routes[page].targets) {
                if (seen[target])
                    continue;
                seen[target] = true;
                next.append(target);
            }
        }
        level = std::move(next);
    }
    return seen;
}

// A push builds the destination before releasing old objects. Only the frame
// of a video that is playing is given back first, with its poster restored.
// Price each live state separately: a page with a smaller UI heap may have
// a larger decoder input. Never add the maxima of independent columns.
void estimatePeak(RamReport &r, const QList<Route> &routes, int keep, const QList<int> &live, int root) {
    const auto &pages = r.pages;
    const int n = int(pages.size());
    const qint64 fixed = r.resident + r.staticBytes;
    r.peak = fixed;
    r.devicePeak = deviceUse(r, fixed, 0, r.device.display);
    if (live.isEmpty())
        return;
    enum class Move { Stay, Push, Back, Root };
    auto consider = [&](qint64 cost, int source, int target, Move move, auto &&getPath) {
        // Synchronous reads are serialized on the UI thread. A push restores
        // the old video's poster before it constructs the destination, and
        // animation timers cannot run during construction or navigation.
        // So a staging buffer only ever adds to a page that is at rest.
        const auto &route = routes[source];
        const auto staging = move == Move::Stay ? qMax(route.animationScratch, route.posterScratch) : 0;
        const auto ui = fixed + cost + staging;
        const auto device = deviceUse(r, ui, pages[source].input, r.device.display);
        if (ui <= r.peak && device.total() <= r.devicePeak.total())
            return;
        QStringList names;
        for (int p : getPath())
            names.append(routes[p].name);
        if (target >= 0)
            names.append(routes[target].name);
        QString path = names.join(" → ");
        switch (move) {
        case Move::Stay:
            path += "（停留）";
            break;
        case Move::Push:
            path += "（新页已建，旧页尚未释放）";
            break;
        case Move::Back:
            path += "（返回重建）";
            break;
        case Move::Root:
            path += "（假设固件调用 STUDIO_ROOT，重建首页）";
            break;
        }
        if (staging)
            path += move == Move::Stay && route.animationScratch > route.posterScratch
                        ? "，含动图换帧临时缓冲"
                        : "，含恢复视频封面临时缓冲";
        if (ui > r.peak) {
            r.peak = ui;
            r.peakPath = path;
        }
        if (device.total() > r.devicePeak.total()) {
            r.devicePeak = device;
            r.devicePeakPath = path;
        }
    };
    // A paused edit can remove links while preserving live parents. The
    // maximum always includes a potentially visible bound video.
    const int active = live.last();
    const qint64 liveCost = r.parents + pages[active].total();
    const auto livePath = [&] {
        return live;
    };
    consider(liveCost, active, -1, Move::Stay, livePath);
    for (int target : routes[active].targets)
        consider(liveCost - pages[active].video + pages[target].objects, active, target, Move::Push,
                 livePath);

    // Maximise object bytes for each retained suffix and final page. Only
    // the visible page owns an input frame. A second pass restricts starts
    // to suffixes where a firmware STUDIO_ROOT would rebuild the first page.
    const auto eligible = afterRoot(routes, root, keep);
    for (bool rebuild : {false, true}) {
        QList<qint64> sums(n, 0);
        for (int i = 0; i < n; ++i)
            if (!rebuild || eligible[i])
                sums[i] = pages[i].objects;
        QList<QList<int>> predecessor;
        for (int depth = 1; depth <= keep + 1; ++depth) {
            QList<qint64> longer(n, 0);
            QList<int> from(n, -1);
            bool any = false;
            for (int p = 0; p < n; ++p) {
                if (!sums[p])
                    continue;
                auto path = [&] {
                    QList<int> ids{p};
                    for (int i = depth - 2; i >= 0; --i)
                        ids.prepend(predecessor[i][ids.first()]);
                    return ids;
                };
                const auto cost = sums[p] + pages[p].video;
                if (rebuild && depth == keep + 1) {
                    consider(cost + pages[root].objects, p, root, Move::Root, path);
                    continue;
                }
                if (!rebuild)
                    consider(cost, p, -1, Move::Stay, path);
                for (int target : routes[p].targets) {
                    if (!rebuild) {
                        consider(sums[p] + pages[target].objects, p, target, Move::Push, path);
                        if (keep == 0 && routes[target].back)
                            consider(pages[target].total() + pages[p].objects, target, p, Move::Back,
                                     [target] { return QList<int>{target}; });
                    }
                    const auto combined = sums[p] + pages[target].objects;
                    if (depth <= keep && combined > longer[target]) {
                        longer[target] = combined;
                        from[target] = p;
                        any = true;
                    }
                }
            }
            if (!any)
                break;
            predecessor.append(std::move(from));
            sums = std::move(longer);
        }
    }
}

} // namespace

RamReport estimateRam(const QJsonObject &scene, const QStringList &stack, const RamSettings &settings,
                      bool videoVisible, const FlashReport *flash) {
    RamReport result;
    result.settings = settings;
    const auto projectSettings = readSettings(scene);
    const bool v8 = projectSettings.lvgl == LvglMajor::V8;
    const auto format = firmware::imageFormat(scene);
    const bool ahead = projectSettings.imageAccess == "readahead";
    const bool read = projectSettings.readsImages();
    const bool inPlace = read && projectSettings.imageSwap == "inplace";
    const Profile profile{v8,
                          format.separateOpaque,
                          settings.video,
                          ahead,
                          dataPoints(scene),
                          inPlace,
                          firmware::pixelBytes(format.opaque),
                          firmware::pixelBytes(format.alpha)};
    const int keep = qBound(0, projectSettings.keepParents, 16);
    const auto pages = scene["pages"].toArray();
    QHash<QString, int> indices;
    QList<Route> routes;
    for (const auto &value : pages) {
        const auto page = value.toObject();
        const QString id = page["id"].toString();
        indices.insert(id, int(routes.size()));
        routes.append(Route{page["name"].toString(id).simplified(), {}, false});
    }
    QSet<QString> types;
    bool video = false, events = false, controlEvents = false;
    result.pages.reserve(pages.size());
    for (const auto &value : pages) {
        RamPage page;
        page.objects = profile.bytes(160, 176);
        auto &route = routes[result.pages.size()];
        const auto widgets = value.toObject()["widgets"].toArray();
        page.widgets.reserve(widgets.size());
        for (const auto &entry : widgets) {
            const auto w = entry.toObject();
            const auto type = w["type"].toString();
            types.insert(type);
            if (!w["event"].toString().isEmpty()) {
                events = true;
                controlEvents |= type != "button";
            }
            const bool canShow = !w["initialHidden"].toBool() || !w["visibleSignal"].toString().isEmpty();
            if (type == "button" && canShow) {
                if (w["action"] == "back")
                    route.back = true;
                if (w["action"] == "push") {
                    const int to = indices.value(w["target"].toString(), -1);
                    if (to >= 0)
                        route.targets.append(to);
                }
            }
            if (type == "image" && !w["videoId"].toString().isEmpty())
                video = true;
            qint64 loaded = 0;
            if (read && type == "image") {
                // One frame: a still image, the poster of a video, or the
                // frame of an animation that is on screen.
                const int frames = 1 + int(w["frames"].toArray().size());
                const auto p = result.pages.size(), i = page.widgets.size();
                if (flash && p < flash->pages.size() && i < flash->pages.at(p).widgets.size())
                    loaded = flash->pages.at(p).widgets.at(i).media / frames;
                if (!loaded) {
                    const bool packed = profile.compact && w["opacity"].toInt(255) == 255;
                    loaded = qint64(w["w"].toInt()) * w["h"].toInt() * (packed ? profile.opaqueBpp : profile.alphaBpp);
                }
                result.readImages = true;
            }
            const auto margin = flash && projectSettings.imageCompression == "lz4" ? flash->frameMargin : 0;
            qint64 scratch = loaded;
            if (loaded && flash && projectSettings.imageCompression == "lz4") {
                const auto p = result.pages.size(), i = page.widgets.size();
                if (p < flash->pages.size() && i < flash->pages.at(p).widgets.size())
                    scratch = flash->pages.at(p).widgets.at(i).largestStoredFrame;
                if (!scratch)
                    scratch = loaded;
            }
            auto item = profile.widget(w, type, canShow, loaded);
            if (loaded && margin) {
                item.bytes += margin;
                if (ahead && !w["frames"].toArray().isEmpty())
                    item.bytes += ((loaded + margin + 3) & ~qint64(3)) - ((loaded + 3) & ~qint64(3));
            }
            // Additional LVGL local style storage and state selectors (conservative).
            if (w.contains("enabledSignal"))
                item.bytes += 40;
            if (w.contains("colorMap"))
                item.bytes += 24;
            page.objects += item.bytes; // hidden objects are built too
            // A prefetching animation already includes its spare buffer.
            // Falling back to synchronous reads also fits this two-frame
            // budget. A larger video frame leaves the inline poster free.
            // Reading in place needs no staging buffer at all.
            if (loaded && !inPlace && (!ahead || w.contains("frameSignal")) && !w["frames"].toArray().isEmpty())
                route.animationScratch = qMax(route.animationScratch, scratch);
            if (loaded && !inPlace && item.input && !item.video)
                route.posterScratch = scratch;
            // A page supports at most one video. Keep its input and stored
            // sizes together, including when the poster starts hidden.
            if (item.video || item.input) {
                page.video = item.video;
                page.input = item.input;
            }
            page.widgets.append(std::move(item));
        }
        result.pages.append(std::move(page));
    }
    // studio_context_t: host + port, stack, FIFO, counters and status, then
    // the data center: one value and one state byte per data point, the
    // text store, and three flags. Video adds live_videos and a monotonic
    // token serial (not per video).
    qint64 data = 4 * profile.points.size() + profile.points.size();
    for (const auto &point : profile.points)
        if (point.type == "text")
            data += point.length + 1;
        else if (point.type == "rows")
            data += 8; // callback and context on a 32-bit target
    if (controlEvents && types.contains("spinbox"))
        data = ((data + 3) & ~qint64(3)) + 8; // the last step of a number input
    data = (data + 3 + 3) & ~qint64(3);
    result.staticBytes = 32 + (events ? 4 : 0) + 32 * 8 + 16 * 16 + 16 + data + (video ? 8 : 0);
    // Diagnostics: the counters, eight waiting reports and the log function.
    if (projectSettings.diagnostics)
        result.staticBytes += 320;
    result.lvglStatic = profile.lvglStatic(types);
    result.resident = result.lvglStatic + profile.bytes(3448, 6068); // initial LVGL heap, incl. TLSF
    QList<int> live;
    for (auto it = stack.crbegin(); it != stack.crend() && live.size() <= keep; ++it) {
        const int p = indices.value(*it, -1);
        if (p >= 0)
            live.prepend(p);
    }
    const int root = indices.value(scene["initialPage"].toString(), 0);
    if (live.isEmpty() && !pages.isEmpty())
        live.append(root);
    qint64 input = 0;
    if (!live.isEmpty()) {
        const auto &active = result.pages.at(live.last());
        result.current = active.objects;
        if (videoVisible) {
            result.video = active.video;
            input = active.input;
        }
        for (int i = 0; i + 1 < live.size(); ++i)
            result.parents += result.pages.at(live.at(i)).objects;
    }
    result.device = deviceUse(result, result.total(), input, displayBytes(scene, settings));
    estimatePeak(result, routes, keep, live, root);
    result.note = "按 32 位、无主题的 LVGL 内置分配器校准估算，含默认 32 层页面栈和 16 条消息。"
                  "峰值考虑按钮跳转、返回和固件直接回首页，未覆盖自定义路由。";
    if (video)
        result.note +=
            read ? inPlace
                       ? "视频帧不大于封面时复用封面缓冲，恢复封面时原地读回，否则按一帧副本估算，"
                       : "视频帧不大于封面时复用封面缓冲，峰值含恢复封面所需的临时缓冲，否则按一帧副本估算，"
                         "设备预算另计一帧独立输入。"
                 : "视频可见时按一帧副本估算，设备预算另计一帧独立输入。";
    if (result.readImages)
        result.note += ahead ? "图片从 SD 卡或外部 Flash 读入 LVGL 堆，静态图和视频封面整张、"
                               "动图两帧（含后台预读的下一帧，按已提供读帧任务估算），随页面创建和释放。"
                       : inPlace
                           ? "图片从 SD 卡或外部 Flash 读入 LVGL 堆，静态图和视频封面整张、动图常驻一帧，"
                             "换帧时原地读取，不另占内存。"
                           : "图片从 SD 卡或外部 Flash 读入 LVGL 堆，静态图和视频封面整张、动图常驻一帧，"
                             "峰值另计当前页最大的换帧临时缓冲。";
    result.note += "UI 不含显示缓冲、解码、任务栈、临时绘制与碎片。";
    return result;
}

} // namespace studio
