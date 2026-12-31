#include "document.h"
#include "project_store.h"
#include "scene.h"

#include <QFile>
#include <QCryptographicHash>
#include <QFileInfo>
#include <algorithm>
#include <QRect>
#include <QRegularExpression>
#include <QSet>
#include <cmath>

namespace studio {

static int indexOf(const QJsonArray &a, const QString &id) {
    for (int i = 0; i < a.size(); ++i)
        if (a[i].toObject()["id"].toString() == id)
            return i;
    return -1;
}

QJsonObject makeWidget(const QString &id, const QString &type, QRect r, const QString &text,
                       const QString &bg, const QString &fg, int fontSize) {
    return {{"id", id},
            {"type", type},
            {"x", r.x()},
            {"y", r.y()},
            {"w", r.width()},
            {"h", r.height()},
            {"text", text},
            {"bg", bg},
            {"fg", fg},
            {"radius", type == "label" ? 0 : 8},
            {"opacity", type == "label" ? 0 : 255},
            {"fontSize", fontSize},
            {"initialHidden", false},
            {"canvasVisible", true},
            {"visibleSignal", ""},
            {"textSignal", ""},
            {"action", ""},
            {"target", ""}};
}

QJsonObject exampleProject() {
    QJsonArray pages;
    for (bool home : {true, false}) {
        auto title = makeWidget("title", "label", {20, 12, 280, 28}, home ? "设备温度" : "设备详情",
                                "#ffffff", "#52647a");
        auto temp = makeWidget("reading", "label", {24, 42, 272, 54}, "36 °C", "#ffffff", "#18283d", 34);
        temp["textSignal"] = "temperature";
        auto warn = makeWidget("warning", "box", {20, 105, 280, 38}, "高温告警", "#ffe8d9", "#982d12");
        warn["initialHidden"] = true;
        warn["visibleSignal"] = "alarm";
        auto nav =
            makeWidget("navigate", "button", {20, home ? 166 : 184, 280, 38}, home ? "查看详情" : "返回首页",
                       home ? "#235fd5" : "#e3ebfa", home ? "#ffffff" : "#1e4aa4");
        nav["action"] = home ? "push" : "back";
        if (home)
            nav["target"] = "detail";
        QJsonArray items{title, temp, warn, nav};
        if (!home) {
            auto ack = makeWidget("confirm", "button", {20, 146, 280, 34}, "确认告警", "#235fd5", "#ffffff");
            ack["action"] = "confirm";
            items.append(ack);
        }
        pages.append(QJsonObject{{"id", home ? "home" : "detail"},
                                 {"name", home ? "首页" : "详情"},
                                 {"bg", "#f7f9fd"},
                                 {"widgets", items}});
    }
    // New projects store images for a 16-bit display, the smallest layout.
    return {{"format", 1},           {"lvgl", "9.5.0"},  {"width", 320},           {"height", 240},
            {"initialPage", "home"}, {"keepParents", 1}, {"imageFormat", "rgb565"}, {"pages", pages}};
}

static bool number(QJsonValue v, int low, int high) {
    return v.isDouble() && v.toDouble() == std::floor(v.toDouble()) && v.toDouble() >= low &&
           v.toDouble() <= high;
}
static bool color(const QJsonValue &v) {
    static const QRegularExpression rx("^#[0-9a-fA-F]{6}\\z");
    return rx.match(v.toString()).hasMatch();
}
static bool validId(const QString &id) {
    static const QRegularExpression rx("^[a-zA-Z_][a-zA-Z_0-9]{0,62}\\z");
    return rx.match(id).hasMatch();
}

static QString validateAndResolve(const QJsonObject &doc, QJsonObject *expanded,
                                  SceneImageCache *images = nullptr) {
    if (doc["format"] != 1 || (doc["lvgl"] != "8.4.0" && doc["lvgl"] != "9.5.0"))
        return "请选择原生版格式 1 的 LVGL 8.4.0 或 9.5.0 工程。";
    if (!number(doc["width"], 1, 2048) || !number(doc["height"], 1, 2048) ||
        !number(doc["keepParents"], 0, 16))
        return "屏幕尺寸或父页保留深度无效。";
    if (doc.contains("imageAccess") && doc["imageAccess"] != "direct" && doc["imageAccess"] != "read" &&
        doc["imageAccess"] != "readahead")
        return "图片读取方式 imageAccess 应为 direct、read 或 readahead。";
    if (doc.contains("imageFormat") && doc["imageFormat"] != "rgb565" &&
        doc["imageFormat"] != "rgb565-argb8888" && doc["imageFormat"] != "rgb888" &&
        doc["imageFormat"] != "argb8888")
        return "图片格式 imageFormat 应为 rgb565、rgb565-argb8888、rgb888 或 argb8888。";
    if (doc.contains("imageSwap") && doc["imageSwap"] != "staged" && doc["imageSwap"] != "inplace")
        return "换帧方式 imageSwap 应为 staged 或 inplace。";
    if (doc.contains("diagnostics") && !doc["diagnostics"].isBool())
        return "诊断信息 diagnostics 应为 true 或 false。";
    if (doc.contains("fontBpp") && doc["fontBpp"] != 4 && doc["fontBpp"] != 8)
        return "字库灰度 fontBpp 应为 4 或 8。";
    const QJsonArray pages = doc["pages"].toArray();
    if (doc.contains("simulation")) {
        auto config = doc["simulation"].toObject();
        auto groups = config["groups"].toArray();
        if (!number(config["interval"], 200, 3600000) || groups.size() < 2 || groups.size() > 64)
            return "轮播间隔需为 200 至 3600000 毫秒，模拟数据需有 2 至 64 组。";
        for (auto group : groups) {
            auto row = group.toObject();
            if (!number(row["temperature"], -200, 1000) ||
                (row.contains("alarm") && !row["alarm"].isBool()) ||
                (row.contains("door") && !row["door"].isBool()))
                return "模拟数据中的温度、告警或门状态无效。";
        }
    }
    QSet<QString> pageIds;
    for (const auto &p : pages) {
        auto obj = p.toObject();
        QString id = obj["id"].toString();
        if (!validId(id) || pageIds.contains(id) || !obj["widgets"].isArray() || !color(obj["bg"]) ||
            obj["name"].toString().trimmed().isEmpty())
            return "页面无效或重复：" + id;
        pageIds.insert(id);
    }
    if (!pageIds.contains(doc["initialPage"].toString()))
        return "找不到起始页。";
    QString sceneError;
    const auto compiled = resolveProject(doc, &sceneError, images);
    if (!sceneError.isEmpty())
        return sceneError;
    const auto components = doc["components"].toArray();
    auto checkWidgets = [&](auto &&self, const QJsonArray &widgets, const QString &path,
                            bool definition) -> QString {
        QSet<QString> ids;
        for (const auto &item : widgets) {
            const auto w = item.toObject();
            const QString id = w["id"].toString(), action = w["action"].toString();
            for (auto part : id.split('/'))
                if (!validId(part))
                    return "无效路径 " + id;
            if (ids.contains(id) ||
                (!widgetType(w["type"].toString()) && !(definition && isGroup(w["type"].toString()))) ||
                !number(w["x"], -32768, 32767) || !number(w["y"], -32768, 32767) ||
                !number(w["w"], 1, 4096) || !number(w["h"], 1, 4096) || !number(w["fontSize"], 6, 128) ||
                !number(w["opacity"], 0, 255) || !number(w["radius"], 0, 2048) || !color(w["fg"]) ||
                !color(w["bg"]) || !w["text"].isString() || w["text"].toString().contains(QChar(0)) ||
                !w["initialHidden"].isBool() || !w["canvasVisible"].isBool() ||
                !QStringList{"", "back", "confirm", "push"}.contains(action) ||
                (!action.isEmpty() && w["type"] != "button") ||
                (action == "push" && !pageIds.contains(w["target"].toString())))
                return "控件定义、动作或引用无效：" + path + "/" + id;
            if (definition && w.contains("widgets")) {
                auto issue = self(self, w["widgets"].toArray(), path + "/" + id, true);
                if (!issue.isEmpty())
                    return issue;
            }
            ids.insert(id);
        }
        return {};
    };
    QSet<QString> names;
    for (auto c : components) {
        const auto def = c.toObject();
        const auto name = def["name"].toString().trimmed();
        if (!validId(def["id"].toString()) || name.isEmpty() || names.contains(name))
            return "组件标识或名称无效，名称不能重复";
        names.insert(name);
        auto issue = checkWidgets(checkWidgets, def["widgets"].toArray(), name, true);
        if (!issue.isEmpty())
            return issue;
    }
    for (const auto &p : compiled["pages"].toArray()) {
        const auto page = p.toObject();
        auto issue = checkWidgets(checkWidgets, page["widgets"].toArray(), page["id"].toString(), false);
        if (!issue.isEmpty())
            return issue;
    }
    if (expanded)
        *expanded = compiled;
    return {};
}

QString validate(const QJsonObject &doc) {
    return validateAndResolve(doc, nullptr);
}

class Edit final : public QUndoCommand {
    Document &doc;
    // Keep each validated tree next to its source. Adjacent commands share
    // their common revision via Qt's implicit sharing.
    QJsonObject before, after, beforeScene, afterScene;
    Document::Location oldView, newView;

public:
    Edit(Document &d, QJsonObject next, QJsonObject expanded, const Document::Location &dest,
         const QString &title)
        : QUndoCommand(title), doc(d), before(d.data), after(std::move(next)), beforeScene(d.resolved),
          afterScene(std::move(expanded)), oldView{d.current, d.selected, d.scale, d.group}, newView(dest) {}
    void undo() override { doc.restore(before, oldView, beforeScene); }
    void redo() override { doc.restore(after, newView, afterScene); }
};

Document::Document(QObject *parent) : QObject(parent) {
    undo.setUndoLimit(64);
    load(exampleProject());
}

// Verification and the simulator run on this computer, on a 16-bit display in
// its own byte order. What an export target says about the display of the
// board only checks the lv_conf.h of that board and orders stored pixels for it.
static QJsonObject onHost(QJsonObject project) {
    auto board = project.value("target").toObject();
    board.remove("colorDepth");
    board.remove("swap16");
    project["target"] = board;
    return project;
}

QJsonObject Document::hostProject() const {
    return viewed.isEmpty() ? data : onHost(shown);
}

std::unique_ptr<Document> Document::verificationSnapshot() const {
    // Both trees are from the same validated revision. Qt's copy-on-write
    // values remain stable when the editor switches projects or edits them.
    // What is verified is what is shown: the snapshot of an export target is
    // a project of its own, apart from the one that is edited here.
    auto copy = std::make_unique<Document>();
    copy->values = values;
    // Verification has no application row provider. Compare the design on
    // both sides, without resetting the running editor's simulated counts.
    for (const auto &point : points)
        if (point.type == "rows")
            copy->values.custom.remove(point.id);
    copy->reservedIds = reservedIds;
    copy->restore(hostProject(), {shown["initialPage"].toString(), {}, 100},
                  viewed.isEmpty() ? resolved : onHost(shownScene));
    return copy;
}

QString Document::readOnlyNotice() const {
    return viewed.isEmpty() ? QString() : "正在查看导出目标 " + viewed + "，只读；切回“工程本身”后可编辑";
}

bool Document::viewOnly() {
    if (viewed.isEmpty())
        return false;
    emit message(readOnlyNotice());
    return true;
}

// Shows the project itself for an empty name, otherwise that export target.
// False with the reason when the target is gone or its design does not
// resolve: what is shown stays as it was.
bool Document::showTarget(const QString &name, QString *reason) {
    if (name.isEmpty()) {
        shown = data;
        shownScene = resolved;
    } else {
        const auto derived = targetProject(data, name);
        if (derived.isEmpty()) {
            *reason = "导出目标 " + name + " 已不存在";
            return false;
        }
        QJsonObject scene;
        const auto issue = validateAndResolve(derived, &scene);
        if (!issue.isEmpty()) {
            *reason = "导出目标 " + name + " 无法显示：" + issue;
            return false;
        }
        shown = derived;
        shownScene = scene;
    }
    viewed = name;
    return true;
}

bool Document::setViewTarget(const QString &name) {
    if (name == viewed)
        return true;
    if (state != Design) {
        emit message("请先停止试运行，再切换要查看的导出目标。");
        return false;
    }
    // A copy: operator[] would give a reference that follows the object.
    const QJsonValue lvgl = shown.value("lvgl");
    QString reason;
    if (!showTarget(name, &reason)) {
        emit message(reason);
        return false;
    }
    // The project, its undo stack and its saved state stay as they are. Page
    // and selection carry over: a target has the pages and widgets of the project.
    ++rev;
    if (shown.value("lvgl") != lvgl)
        ++epoch;
    refreshPage();
    emit viewTargetChanged();
    return true;
}

bool Document::load(QJsonObject project, QString *error, const QString &file) {
    QJsonObject expanded;
    SceneImageCache freshImages;
    QString msg = validateAndResolve(project, &expanded, &freshImages);
    if (!msg.isEmpty()) {
        if (error)
            *error = msg;
        return false;
    }
    imageCache = std::move(freshImages);
    state = Design;
    filename = file;
    savedDigest.clear();
    stack.clear();
    values = {};
    scale = 100;
    undo.clear();
    // clear() can be a no-op for an unedited import with no clean index.
    undo.setClean();
    reservedIds.clear();
    auto remember = [this](auto &&self, const QJsonArray &items) -> void {
        for (auto value : items) {
            auto item = value.toObject();
            reservedIds.insert(item["id"].toString());
            if (item.contains("widgets"))
                self(self, item["widgets"].toArray());
        }
    };
    remember(remember, project.value("pages").toArray());
    remember(remember, project.value("components").toArray());
    pausePoint = {};
    origin = {};
    clipboard = {};
    ++epoch;
    ++serial;
    firstResident = 0;
    // Another project is shown as itself, also when it has a target of that name.
    const bool viewing = !viewed.isEmpty();
    viewed.clear();
    restore(project, {project["initialPage"].toString(), {}, 100}, expanded);
    if (viewing)
        emit viewTargetChanged();
    emit modeChanged();
    emit sampleChanged();
    emit zoomChanged();
    return true;
}

bool Document::open(const QString &path, QString *error) {
    QJsonObject project;
    QByteArray digest;
    if (!readProjectFile(path, project, error, &digest) || !load(project, error, path))
        return false;
    savedDigest = digest;
    return true;
}

bool Document::save(const QString &path, QString *error) {
    if (QFileInfo::exists(path)) {
        if (!filename.isEmpty() && QFileInfo(filename) == QFileInfo(path)) {
            QFile previous(path);
            QCryptographicHash hash(QCryptographicHash::Sha256);
            if (!previous.open(QIODevice::ReadOnly) || !hash.addData(&previous)) {
                if (error)
                    *error = "无法读取原文件，请检查访问权限或另存为新文件。\n" + path;
                return false;
            }
            if (hash.result() != savedDigest) {
                if (error)
                    *error = "文件已在外部修改，请另存或重新打开。";
                return false;
            }
        } else {
            QJsonObject existing;
            if (!readProjectFile(path, existing, error) || !validate(existing).isEmpty()) {
                if (error)
                    *error = "该文件不是有效的原生工程。为保留原文件，请使用新文件名。";
                return false;
            }
        }
    }
    if (!writeProjectFile(path, data, error, &savedDigest))
        return false;
    filename = path;
    undo.setClean();
    return true;
}

QJsonObject Document::page() const {
    const auto pages = shown["pages"].toArray();
    return pages.at(indexOf(pages, current)).toObject();
}
QJsonArray Document::widgets() const {
    const auto pages = shownScene["pages"].toArray();
    return pages.at(indexOf(pages, current)).toObject()["widgets"].toArray();
}
QJsonObject Document::selectedWidget() const {
    return widgetById(selected);
}
QJsonObject Document::widgetById(const QString &id) const {
    const int index = positions.value(id, -1);
    return index < 0 ? QJsonObject{} : widgets().at(index).toObject();
}
void Document::refreshPage() {
    positions.clear();
    int i = 0;
    for (const auto &item : widgets())
        positions.insert(item.toObject()["id"].toString(), i++);
    if (selected.isEmpty())
        group.clear();
    else if (group.isEmpty() || group.last() != selected)
        group = {selected};
    group.removeIf([this](const QString &id) { return !positions.contains(id); });
    selected = group.isEmpty() ? QString() : group.last();
    emit resetView();
}
void Document::restore(const QJsonObject &project, const Location &view, const QJsonObject &expanded) {
    const QJsonValue lvgl = shown.value("lvgl");
    data = project;
    resolved = expanded;
    points = studio::dataPoints(expanded);
    ++edits;
    // The only place the project changes, so the view follows it from here. A
    // viewed target that is gone, renamed or no longer resolves leaves the
    // view on the project itself.
    QString lost;
    if (!showTarget(viewed, &lost))
        showTarget({}, nullptr);
    current = view.page;
    selected = view.widget;
    group = view.group;
    ++rev;
    if (shown.value("lvgl") != lvgl)
        ++epoch;
    refreshPage();
    emit contentChanged();
    if (!lost.isEmpty()) {
        emit viewTargetChanged();
        emit message(lost + "，已回到工程本身。");
    }
}
// Look at authored references, including unused definitions and masked
// overrides. A flattened page alone cannot tell whether undoing an override
// or inserting a component will need the original clip.
QSet<QString> Document::referencedVideos(const QJsonArray &items) {
    QSet<QString> ids;
    auto collect = [&](auto &&self, const QJsonArray &items) -> void {
        for (const auto &item : items) {
            const auto node = item.toObject();
            const auto id = node.value("videoId").toString();
            if (!id.isEmpty())
                ids.insert(id);
            for (const auto &entry : node.value("overrides").toObject()) {
                const auto overrideId = entry.toObject().value("videoId").toString();
                if (!overrideId.isEmpty())
                    ids.insert(overrideId);
            }
            if (node.contains("widgets"))
                self(self, node.value("widgets").toArray());
        }
    };
    collect(collect, items);
    return ids;
}

bool Document::edit(QJsonObject next, QString pageId, QString id, const QString &label,
                    QStringList selection) {
    // Also for an entry point that is added later and does not ask itself:
    // nothing reaches the undo stack while an export target is viewed.
    if (viewOnly() || state == Running || data == next)
        return false;
    QJsonObject expanded;
    auto nextImages = imageCache;
    auto msg = validateAndResolve(next, &expanded, &nextImages);
    if (!msg.isEmpty()) {
        emit message(msg);
        return false;
    }
    const auto videos = next.value("videos").toArray();
    if (!videos.isEmpty()) {
        // Drop only the clips whose last reference disappeared in this edit.
        // Undo keeps the previous document and its original bytes intact.
        auto references = [](const QJsonObject &project) {
            return referencedVideos(project.value("pages").toArray()) |
                   referencedVideos(project.value("components").toArray());
        };
        const auto used = references(next);
        if (used.size() < videos.size()) {
            const auto lost = references(data) - used;
            QJsonArray kept;
            for (const auto &clip : videos)
                if (!lost.contains(clip.toObject().value("id").toString()))
                    kept.append(clip);
            next["videos"] = kept;
            expanded["videos"] = kept;
        }
    }
    imageCache = std::move(nextImages);
    if (selection.isEmpty() && pageId == current && id == selected)
        selection = group;
    undo.push(new Edit(*this, std::move(next), std::move(expanded), {pageId, id, scale, selection}, label));
    return true;
}

bool Document::select(const QString &id) {
    return selectMany(id.isEmpty() ? QStringList{} : QStringList{id});
}
bool Document::selectMany(const QStringList &ids) {
    if (state == Running)
        return false;
    for (const auto &id : ids)
        if (!positions.contains(id))
            return false;
    auto unique = ids;
    unique.removeDuplicates();
    if (group != unique) {
        group = unique;
        selected = group.isEmpty() ? QString() : group.last();
        emit selectionChanged();
    }
    return true;
}
bool Document::switchPage(const QString &id) {
    if (state == Running || indexOf(data["pages"].toArray(), id) < 0)
        return false;
    if (current != id) {
        current = id;
        selected.clear();
        refreshPage();
    }
    return true;
}
void Document::setZoom(int value) {
    int next = qBound(10, value, 600);
    if (next != scale) {
        scale = next;
        emit zoomChanged();
    }
}
bool Document::changeProject(const QJsonObject &fields) {
    if (viewOnly() || fields.contains("pages") || fields.contains("format") || fields.contains("components"))
        return false;
    auto next = data;
    // A null takes an optional key out of the project.
    for (auto i = fields.begin(); i != fields.end(); ++i) {
        if (i.value().isNull())
            next.remove(i.key());
        else
            next[i.key()] = i.value();
    }
    return edit(next, current, selected, "修改工程");
}

QString Document::nextId(const QString &base) {
    for (int n = 1;; ++n) {
        auto key = base + QString::number(n);
        if (!reservedIds.contains(key)) {
            reservedIds.insert(key);
            return key;
        }
    }
}

bool Document::addPage() {
    if (viewOnly())
        return false;
    auto pages = data["pages"].toArray();
    auto key = nextId("page");
    pages.append(QJsonObject{
        {"id", key}, {"name", "页面 " + key.mid(4)}, {"bg", "#f7f9fd"}, {"widgets", QJsonArray{}}});
    auto next = data;
    next["pages"] = pages;
    return edit(next, key, {}, "添加页面");
}
bool Document::configurePage(const QString &name, const QString &bg, bool initial, QSize screen) {
    if (viewOnly())
        return false;
    auto pages = data["pages"].toArray();
    const int index = indexOf(pages, current);
    auto pg = pages.at(index).toObject();
    pg["name"] = name.trimmed();
    pg["bg"] = bg;
    pages[index] = pg;
    auto next = data;
    next["pages"] = pages;
    if (initial)
        next["initialPage"] = current;
    next["width"] = screen.width();
    next["height"] = screen.height();
    return edit(next, current, selected, "页面与屏幕设置");
}
bool Document::removePage() {
    if (viewOnly())
        return false;
    auto pages = data["pages"].toArray();
    if (pages.size() < 2) {
        emit message("请至少保留一个页面。");
        return false;
    }
    pages.removeAt(indexOf(pages, current));
    auto unlink = [&](auto &&self, QJsonObject obj) -> QJsonObject {
        if (obj.value("action") == "push" && obj.value("target").toString() == current) {
            obj["action"] = "";
            obj["target"] = "";
        }
        if (obj.contains("widgets")) {
            auto children = obj.value("widgets").toArray();
            for (int j = 0; j < children.size(); ++j)
                children[j] = self(self, children.at(j).toObject());
            obj["widgets"] = children;
        }
        if (obj.contains("overrides")) {
            auto overrides = obj["overrides"].toObject();
            for (auto k : overrides.keys())
                overrides[k] = self(self, overrides.value(k).toObject());
            obj["overrides"] = overrides;
        }
        return obj;
    };
    for (int i = 0; i < pages.size(); ++i)
        pages[i] = unlink(unlink, pages.at(i).toObject());
    auto next = data;
    next["pages"] = pages;
    if (data.contains("components")) {
        auto defs = data["components"].toArray();
        for (int i = 0; i < defs.size(); ++i)
            defs[i] = unlink(unlink, defs.at(i).toObject());
        next["components"] = defs;
    }
    if (data["initialPage"].toString() == current)
        next["initialPage"] = pages.first().toObject()["id"];
    return edit(next, next["initialPage"].toString(), {}, "删除页面");
}

QJsonValue Document::dataValue(const DataPoint &point) const {
    if (point.id == "temperature")
        return values.temperature;
    if (point.id == "alarm" || point.id == "door") {
        const auto &flag = point.id == "alarm" ? values.alarm : values.door;
        return flag ? QJsonValue(*flag) : QJsonValue(QJsonValue::Undefined);
    }
    // A value that no longer fits its data point counts as not sent.
    return acceptedValue(point, values.custom.value(point.id));
}
bool Document::isVisible(const QJsonObject &w) const {
    if (state == Design)
        return w["canvasVisible"].toBool(true);
    const auto signal = w["visibleSignal"].toString();
    if (!signal.isEmpty())
        if (const auto *point = findData(points, signal)) {
            const auto value = dataValue(*point);
            if (!value.isUndefined())
                return value.isBool() ? value.toBool() : value.toDouble() != 0;
        }
    return !w["initialHidden"].toBool();
}
QJsonArray Document::renderList() const {
    QJsonArray a;
    for (const auto &obj : widgets()) {
        auto w = obj.toObject();
        w["visible"] = isVisible(w);
        w.remove("contentSample");
        w.remove("rowCount");
        w.remove("rowBytes");
        if (state != Design) {
            // The same result as the bindings of the firmware.
            auto signalValue = [&](const char *key) -> QJsonValue {
                const auto *p = findData(points, w.value(key).toString());
                return p ? dataValue(*p) : QJsonValue(QJsonValue::Undefined);
            };
            const auto enabled = signalValue("enabledSignal");
            if (!enabled.isUndefined())
                w["disabled"] = !enabled.toVariant().toInt();
            const auto color = signalValue("colorSignal");
            if (!color.isUndefined()) {
                const auto row = mappedState(w.value("colorMap").toArray(), color.toVariant().toInt());
                for (auto role : {"fg", "bg"})
                    if (row.contains(role))
                        w[role] = row[role];
            }
            const auto frame = signalValue("frameSignal");
            if (!frame.isUndefined()) {
                const int index = frame.toVariant().toInt();
                w["frameIndex"] = index >= 0 && index <= w.value("frames").toArray().size() ? index : 0;
            }
            const auto *text = findData(points, w["textSignal"].toString());
            if (text) {
                const auto value = dataValue(*text);
                // A structured sample is applied after creation, as on the board.
                // Invalid rows or chart points must not replace the design.
                if (!value.isUndefined()) {
                    if (text->type == "rows") {
                        w["rowCount"] = value;
                        w["rowBytes"] = text->length + 1;
                    } else if (acceptsContent(w["type"].toString()))
                        w["contentSample"] = value;
                    else
                        w["text"] = boundText(w, *text, value);
                }
            }
            const auto *source = findData(points, w["valueSignal"].toString());
            if (source && !dataValue(*source).isUndefined()) {
                const auto type = w["type"].toString();
                const auto sent = dataValue(*source);
                int value = sent.isBool() ? sent.toBool() : int(sent.toDouble());
                if (type == "switch" || type == "checkbox")
                    value = value != 0;
                else if (type == "dropdown" || type == "roller")
                    value = qBound(0, value, int(w["text"].toString().count('\n')));
                else
                    value = qBound(w["min"].toInt(), value, w["max"].toInt(100));
                w["value"] = value;
            }
        }
        a.append(w);
    }
    return a;
}
void Document::setSample(Sample v) {
    values = v;
    emit sampleChanged();
}
QStringList Document::residentPages() const {
    // A different design page can be inspected during a pause. It is
    // independent of the retained stack until simulation resumes.
    if (state == Design || stack.isEmpty() || current != stack.last())
        return {current};
    const int from = qMax(firstResident, int(stack.size()) - 1 - data["keepParents"].toInt());
    QStringList ids;
    const auto pages = data["pages"].toArray();
    for (int i = from; i < stack.size(); ++i)
        if (indexOf(pages, stack[i]) >= 0)
            ids.append(stack[i]);
    return ids;
}
void Document::run() {
    if (state == Running)
        return;
    const bool resume = state == Paused;
    if (!resume) {
        origin = {current, selected, scale, group};
        stack = {current};
        firstResident = 0;
    } else {
        QStringList lost;
        const auto pages = data["pages"].toArray();
        const auto previous = pausePoint["pages"].toArray();
        for (int i = stack.size() - 1; i >= 0; --i)
            if (indexOf(pages, stack[i]) < 0) {
                const auto removed = stack.takeAt(i);
                if (i < firstResident)
                    --firstResident;
                lost.prepend(
                    previous.at(indexOf(previous, removed)).toObject().value("name").toString(removed));
            }
        if (stack.isEmpty())
            stack.append(data["initialPage"].toString());
        current = stack.last();
        if (!lost.isEmpty() || pausePoint["lvgl"] != data["lvgl"]) {
            ++epoch;
            emit message("已自动重新运行，保留模拟值。" +
                         (lost.isEmpty() ? QString("已切换 LVGL 版本。")
                                         : QString("已删除的页面：") + lost.join("、")));
        }
    }
    firstResident = qBound(qMax(0, int(stack.size()) - 1 - data["keepParents"].toInt()), firstResident,
                           int(stack.size()) - 1);
    state = Running;
    selected.clear();
    group.clear();
    pausePoint = {};
    refreshPage();
    emit modeChanged();
}
void Document::pause() {
    if (state != Running)
        return;
    state = Paused;
    pausePoint = data;
    emit modeChanged();
}
void Document::stop(bool stayHere) {
    if (state == Design)
        return;
    state = Design;
    ++epoch;
    stack.clear();
    pausePoint = {};
    if (!stayHere) {
        current = origin.page;
        selected = origin.widget;
        group = origin.group;
        setZoom(origin.zoom);
        if (indexOf(data["pages"].toArray(), current) < 0) {
            current = data["initialPage"].toString();
            selected.clear();
            emit message("原编辑页已删除，已回到起始页。");
        }
    }
    refreshPage();
    emit modeChanged();
}
void Document::click(const QString &id) {
    if (state != Running || !positions.contains(id))
        return;
    auto w = widgets().at(positions.value(id)).toObject();
    if (const auto *driver = findData(points, w.value("enabledSignal").toString())) {
        const auto enabled = dataValue(*driver);
        if (!enabled.isUndefined() && !enabled.toVariant().toInt())
            return;
    }
    if (!isVisible(w))
        return;
    const QString action = w["action"].toString();
    if (!w["event"].toString().isEmpty())
        emit message("上报事件 STUDIO_EVENT_" + w["event"].toString().toUpper());
    if (action == "confirm") {
        emit confirmationRequested();
        return;
    }
    if (action == "push") {
        if (stack.size() >= 32) {
            emit message("页面栈已满。");
            return;
        }
        stack.append(w["target"].toString());
        firstResident = qMax(firstResident, int(stack.size()) - 1 - data["keepParents"].toInt());
    } else if (action == "back" && stack.size() > 1) {
        stack.removeLast();
        // A pop can rebuild the destination, but never preloads its ancestors.
        firstResident = qMin(firstResident, int(stack.size()) - 1);
    } else
        return;
    current = stack.last();
    selected.clear();
    refreshPage();
}
} // namespace studio
