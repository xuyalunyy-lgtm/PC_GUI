#include "resource_estimate.h"

#include <QHash>
#include <QJsonArray>
#include <QSet>

namespace studio {
namespace {

// Reference profile: i686 clang, RGB565, 32-bit coordinates, no theme, LVGL
// built-in allocator. Compare free_size with 40 identical create_widget()
// calls on an empty build() root, after lv_obj_update_layout. Includes style
// lists, events, children and allocator overhead. Rounded to words, not an ABI.
struct Profile {
    bool v8, compact;
    int bytes(int lv8, int lv9) const { return v8 ? lv8 : lv9; }

    qint64 resident(const QSet<QString> &types) const
    {
        // LVGL .data/.bss of a minimal display + pointer, excluding LV_MEM_SIZE,
        // plus occupied pool bytes after registration (including TLSF metadata).
        qint64 total = bytes(1053 + 3448, 509 + 6068);
        if (types.contains("textarea") || types.contains("spinbox") || types.contains("keyboard")) total += 4;
        if (types.contains("keyboard")) total += bytes(72, 80);
        if (v8) {
            if (types.contains("keyboard") || types.contains("tabview")) total += 28;
            if (types.contains("tabview")) total += 8;
            if (types.contains("tileview")) total += 12;
            if (types.contains("spinner")) total += 8;
            if (types.contains("spangroup")) total += 1796;
        }
        return total;
    }

    RamItem widget(const QJsonObject &w, const QString &type, bool canShow) const
    {
        const QString text = w["text"].toString();
        if (type == "image") {
            if (!w["videoId"].toString().isEmpty()) {
                const int bpp = compact && w["opacity"].toInt(255) == 255 ? 2 : bytes(3, 4);
                const qint64 pixels = qint64(w["w"].toInt()) * w["h"].toInt();
                return {bytes(256, 316), canShow ? pixels * bpp : 0,
                        canShow ? QString("播放时另存一帧，每像素 %1 字节").arg(bpp)
                                : QStringLiteral("始终隐藏，仅保留视频对象")};
            }
            if (!w["frames"].toArray().isEmpty())
                return {bytes(292, 356), 0, "序列帧共用描述符和定时器，像素从 Flash 读取"};
            return {bytes(236, 296), 0, "仅图像对象和描述符"};
        }
        if (type == "label" || type == "box" || type == "button") {
            const bool button = type == "button";
            const bool event = button && !w["action"].toString().isEmpty();
            const bool bound = w["textSignal"] == "temperature";
            const bool label = bound || !text.isEmpty();
            qint64 size = button ? bytes(156, 168) : bytes(136, 132);
            if (label) size += bytes(272, 328);
            // Parent objects have a shared special-attribute block when they
            // own either an event list or a child label.
            if (event) size += label ? bytes(16, 32) : bytes(60, 92);
            if (bound) size += 20;
            return {size, 0, bound ? "含温度标签及动态文本" : label ? "含子标签，静态文本存于 Flash" : "对象及局部样式"};
        }

        // Only controls copying text need additional storage. Do not decode
        // image/video payloads or walk the project's media table on page changes.
        const auto copied = [&] { return (text.toUtf8().size() + 4) & ~qint64(3); };
        qint64 size = 0;
        QString detail;
        if (type == "bar") size = bytes(260, 256);
        else if (type == "slider") size = bytes(416, 428);
        else if (type == "switch") size = bytes(336, 364);
        else if (type == "checkbox") size = bytes(260, 252) + copied();
        else if (type == "arc") size = bytes(284, 304);
        else if (type == "led") size = bytes(156, 148);
        else if (type == "spinbox") size = bytes(572, 660);
        else if (type == "textarea") size = bytes(556, 676) + copied();
        else if (type == "dropdown") size = bytes(596, 664) + copied();
        else if (type == "roller") size = bytes(452, 516) + copied();
        else if (type == "spinner") size = bytes(440, 528);
        else if (type == "line") size = bytes(248, 276);
        else if (type == "keyboard") size = w["value"] == 2 ? bytes(704, 804) : bytes(1124, 1264);
        else if (type == "scale" || type == "meter") size = bytes(316, 740);
        else if (type == "chart") {
            const auto points = text.count(',') + 1;
            size = bytes(452, 384) + 4 * points;
            detail = QString("含 %1 个采样点").arg(points);
        } else if (type == "table") {
            int rows = 1, columns = 1, col = 1, fields = 1;
            for (const QChar c : text) {
                if (c == '\n') { ++rows; ++fields; col = 1; }
                else if (c == '\t') { ++fields; columns = qMax(columns, ++col); }
            }
            // LVGL reserves a rectangular pointer grid but allocates cell
            // records and their strings only for fields supplied by the UI.
            size = bytes(348, 352) + 4LL * (rows + columns + qint64(rows) * columns)
                   + qint64(fields) * bytes(12, 16) + copied();
            detail = QString("%1 行 × %2 列，含单元格与文本").arg(rows).arg(columns);
        } else if (type == "spangroup") {
            const auto spans = 1 + text.count('\n') + text.count('\t');
            size = 208 + bytes(56, 64) * spans + copied();
            detail = QString("含 %1 个富文本片段").arg(spans);
        } else {
            const auto rows = 1 + text.count('\n');
            if (type == "list") size = bytes(272, 256) + bytes(444, 568) * rows + copied();
            else if (type == "tabview") size = bytes(748, 692) + bytes(392, 952) * rows + 2 * copied();
            else if (type == "tileview") size = bytes(260, 280) + bytes(368, 420) * rows + copied();
            else return {bytes(136, 132), 0, "按基础对象估算"};
            detail = QString("含 %1 项及其子控件").arg(rows);
        }
        return {size, 0, detail};
    }
};

struct Route {
    QString name;
    QList<int> targets;
    bool back = false;
};

// A push builds the destination before evicting old parents or restoring
// the source video's poster. The destination frame can only arrive later.
// Maximise the *object* sum over retained walks of each possible length.
// A walk may repeat a page. Bounding by keep+1 avoids enumerating cycles.
void estimatePeak(RamReport &report, const QList<Route> &routes, int keep, const QList<int> &live)
{
    const auto &pages = report.pages;
    const int n = int(pages.size());
    const qint64 fixed = report.resident + report.staticBytes;
    report.peak = report.total();
    QList<int> path = live;
    int next = -1;
    bool returning = false;
    if (!live.isEmpty()) {
        // The real stack can include links removed during a paused edit.
        for (int target : routes[live.last()].targets) {
            const auto peak = report.total() + pages[target].objects;
            if (peak > report.peak) { report.peak = peak; next = target; }
        }
    }
    QList<qint64> sums;
    sums.reserve(n);
    for (const auto &page : pages) sums.append(page.objects);
    QList<QList<int>> predecessor;
    int best = -1, length = 0;
    for (int depth = 1; depth <= keep + 1; ++depth) {
        QList<qint64> longer(n, 0);
        QList<int> from(n, -1);
        bool any = false;
        for (int p = 0; p < n; ++p) {
            if (!sums[p]) continue;
            auto consider = [&](qint64 amount, int source, int target, bool back) {
                if (fixed + amount <= report.peak) return;
                report.peak = fixed + amount;
                best = source;
                length = depth;
                next = target;
                returning = back;
            };
            const auto active = sums[p] + pages[p].video;
            consider(active, p, -1, false);
            for (int target : routes[p].targets) {
                consider(active + pages[target].objects, p, target, false);
                // When no parents are kept, Back must rebuild the predecessor.
                // With retention, this pair is covered by its steady 2-page walk.
                if (keep == 0 && routes[target].back)
                    consider(pages[target].total() + pages[p].objects, target, p, true);
                const auto combined = sums[p] + pages[target].objects;
                if (depth <= keep && combined > longer[target]) {
                    longer[target] = combined;
                    from[target] = p;
                    any = true;
                }
            }
        }
        if (!any) break;
        predecessor.append(std::move(from));
        sums = std::move(longer);
    }
    if (best >= 0) {
        path.clear();
        path.prepend(best);
        for (int i = length - 2; i >= 0; --i) path.prepend(predecessor[i][path.first()]);
    }
    QStringList names;
    for (int i : path) names.append(routes[i].name);
    report.peakPath = names.join(" → ");
    if (next >= 0) {
        report.peakPath += " → " + routes[next].name;
        report.peakPath += returning ? "（返回重建）" : "（新页已建，旧页尚未释放）";
    } else if (!path.isEmpty()) report.peakPath += "（停留）";
}

} // namespace

RamReport estimateRam(const QJsonObject &scene, const QStringList &stack)
{
    RamReport result;
    const bool v8 = scene["lvgl"] == "8.4.0";
    const auto storage = scene["imageStorage"];
    const Profile profile{v8, storage.isUndefined() ? v8 || scene["example"] == "album" : storage == "rgb565"};
    const int keep = qBound(0, scene["keepParents"].toInt(1), 16);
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
    bool video = false;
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
            const bool canShow = !w["initialHidden"].toBool() || !w["visibleSignal"].toString().isEmpty();
            if (type == "button" && canShow) {
                if (w["action"] == "back") route.back = true;
                if (w["action"] == "push") {
                    const int to = indices.value(w["target"].toString(), -1);
                    if (to >= 0) route.targets.append(to);
                }
            }
            if (type == "image" && !w["videoId"].toString().isEmpty()) video = true;
            auto item = profile.widget(w, type, canShow);
            page.objects += item.bytes; // hidden objects are built too
            page.video = qMax(page.video, item.video);
            page.widgets.append(std::move(item));
        }
        result.pages.append(std::move(page));
    }
    // studio_context_t: host + port, stack, FIFO, counters/status/samples.
    // Video adds live_videos and a monotonic token serial (not per video).
    result.staticBytes = 32 + 32 * 8 + 16 * 16 + 28 + (video ? 8 : 0);
    result.resident = profile.resident(types);
    QList<int> live;
    for (auto it = stack.crbegin(); it != stack.crend() && live.size() <= keep; ++it) {
        const int p = indices.value(*it, -1);
        if (p >= 0) live.prepend(p);
    }
    if (live.isEmpty() && !pages.isEmpty()) live.append(indices.value(scene["initialPage"].toString(), 0));
    if (!live.isEmpty()) {
        const auto &active = result.pages.at(live.last());
        result.current = active.objects;
        result.video = active.video;
        for (int i = 0; i + 1 < live.size(); ++i) result.parents += result.pages.at(live.at(i)).objects;
    }
    estimatePeak(result, routes, keep, live);
    result.note = "按 32 位、无主题的 LVGL 内置分配器校准估算，含默认 32 层页面栈和 16 条消息。"
                  "常驻仅计静态区及已用堆。峰值覆盖各页与按钮跳转，不推断固件额外路由。";
    if (video)
        result.note += QString("视频按可见时播放一帧估算，%1带透明通道的输入按每像素 %2 字节。")
                           .arg(profile.compact ? "不透明帧采用 RGB565，" : "").arg(profile.bytes(3, 4));
    result.note += "不含板级显示缓冲、解码器、任务栈、临时分配及碎片。";
    return result;
}

} // namespace studio
