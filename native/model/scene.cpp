#include "scene.h"
#include <QSet>
#include <QRect>
#include <QImage>
#include <QRegularExpression>
#include <cmath>
#include <cstring>
#include <limits>

namespace studio {
const QList<WidgetType> &widgetTypes() {
    enum Feature { Basic = 1, Range = 2, Value = 4, Content = 8, Event = 16, Multiline = 32, Indexed = 64 };
    auto entry = [](const char *name, unsigned flags = 0, int rows = 0) {
        return WidgetType{QString::fromLatin1(name), bool(flags & Basic), bool(flags & Range),
                          bool(flags & Value), bool(flags & Content), bool(flags & Event),
                          bool(flags & Multiline), bool(flags & Indexed), rows};
    };
    static const QList<WidgetType> types{
        entry("label", Basic),
        entry("button", Basic | Event),
        entry("box", Basic),
        entry("image"),
        entry("line"),
        entry("led", Range | Value),
        entry("bar", Range | Value),
        entry("slider", Range | Value | Event),
        entry("arc", Range | Value | Event),
        entry("switch", Value | Event),
        entry("checkbox", Value | Event),
        entry("dropdown", Value | Event | Multiline | Indexed, 64),
        entry("roller", Value | Event | Multiline | Indexed, 64),
        entry("textarea", Event | Multiline),
        entry("spinbox", Range | Value | Event),
        entry("spinner"),
        entry("keyboard"),
        entry("list", Content | Event | Multiline | Indexed, 128),
        entry("table", Content | Multiline, 64),
        entry("chart", Content | Multiline),
        entry("tabview", Multiline | Indexed, 16),
        entry("tileview", Multiline | Indexed, 16),
        entry("spangroup", Multiline),
        entry("scale", Range | Value),
        entry("meter", Range | Value)};
    return types;
}
const WidgetType *widgetType(const QString &name) {
    static const auto index = [] {
        QHash<QString, const WidgetType *> result;
        for (const auto &type : widgetTypes())
            result.insert(type.name, &type);
        return result;
    }();
    return index.value(name, nullptr);
}
QStringList controlTypes() {
    static const auto names = [] {
        QStringList result;
        for (const auto &type : widgetTypes())
            result.append(type.name);
        return result;
    }();
    return names;
}
bool isGroup(const QString &t) {
    return t == "component" || t == "container" || t == "custom_container";
}
bool isBasicControl(const QString &t) {
    const auto *type = widgetType(t);
    return type && type->basic;
}
bool usesRange(const QString &t) {
    const auto *type = widgetType(t);
    return type && type->range;
}
int controlRowLimit(const QString &t) {
    const auto *type = widgetType(t);
    return type ? type->maxRows : 0;
}
QString kindOf(const QJsonObject &w) {
    return w["nodeKind"].toString(w["type"].toString());
}
bool acceptsValue(const QString &t) {
    const auto *type = widgetType(t);
    return type && type->value;
}
bool acceptsContent(const QString &t) {
    const auto *type = widgetType(t);
    return type && type->content;
}
bool reportsEvent(const QString &t) {
    const auto *type = widgetType(t);
    return type && type->event;
}

namespace {
// Becomes part of a C enumerator: STUDIO_DATA_<ID> or STUDIO_EVENT_<ID>.
bool enumName(const QString &id) {
    static const QRegularExpression rx("\\A[a-z][a-z0-9_]{0,23}\\z");
    return rx.match(id).hasMatch();
}
bool wholeNumber(const QJsonValue &v, double low, double high) {
    return v.isDouble() && v.toDouble() == std::floor(v.toDouble()) && v.toDouble() >= low &&
           v.toDouble() <= high;
}
const int int32Min = std::numeric_limits<int>::min(), int32Max = std::numeric_limits<int>::max();
} // namespace

QList<DataPoint> dataPoints(const QJsonObject &project) {
    QList<DataPoint> points;
    for (const auto *id : {"temperature", "alarm", "door"}) {
        DataPoint point;
        point.id = id;
        point.builtin = true;
        point.type = points.isEmpty() ? "int" : "bool";
        point.name = points.isEmpty() ? "温度" : points.size() == 1 ? "高温告警" : "门开告警";
        if (points.isEmpty()) {
            point.minimum = int32Min;
            point.maximum = int32Max;
        }
        points.append(point);
    }
    for (const auto item : project["data"].toArray()) {
        const auto row = item.toObject();
        DataPoint point;
        point.id = row["id"].toString();
        point.name = row["name"].toString();
        point.type = row["type"].toString();
        if (point.type == "int") {
            point.minimum = row["min"].toInt(0);
            point.maximum = row["max"].toInt(100);
        } else if (point.type == "text" || point.type == "rows") {
            point.minimum = 0;
            point.maximum = point.type == "rows" ? row["max"].toInt() : 0;
            point.length = row["length"].toInt(31);
            point.chars = row["chars"].toString();
        }
        point.code = row["code"].toInt();
        points.append(point);
    }
    return points;
}

// Source Han Sans SC uses 1160/288 units above/below the baseline.
// The two 5 px insets and the 2 px gap match widget_advanced.h.
int rowPitch(int pixels) {
    return (1160 * pixels + 999) / 1000 + (288 * pixels + 999) / 1000 + 12;
}

int rowLimit(int pixels, bool narrow) {
    return (narrow ? INT16_MAX : INT32_MAX) / rowPitch(pixels);
}

QString dataError(const QJsonObject &project) {
    const auto dictionary = project["dictionary"];
    if (!dictionary.isUndefined() && !dictionary.isBool())
        return "数据字典开关 dictionary 应为 true 或 false";
    const auto value = project["data"];
    if (value.isUndefined())
        return {};
    if (!value.isArray() || value.toArray().size() > 252)
        return "数据点列表无效，最多 252 个";
    QSet<QString> seen{"temperature", "alarm", "door", "count"};
    QHash<int, QString> codes;
    for (const auto item : value.toArray()) {
        const auto row = item.toObject();
        const auto id = row["id"].toString(), type = row["type"].toString();
        if (!item.isObject() || !enumName(id))
            return "数据点标识须以小写字母开头，只含小写字母、数字和下划线，最多 24 个字符：" + id.left(40);
        if (seen.contains(id))
            return "数据点标识重复或与内置数据点同名：" + id;
        seen.insert(id);
        // The code is what the other end of a link knows the data point by.
        const auto code = row["code"];
        if (!code.isUndefined()) {
            if (!wholeNumber(code, 1, 65535))
                return "数据点 " + id + " 的编号须为 1 至 65535 的整数";
            const auto owner = codes.value(code.toInt());
            if (!owner.isEmpty())
                return QString("数据点 %1 和 %2 的编号重复：%3").arg(owner, id).arg(code.toInt());
            codes.insert(code.toInt(), id);
        }
        const auto name = row["name"];
        if (!name.isUndefined() && (!name.isString() || name.toString().size() > 40))
            return "数据点 " + id + " 的名称最多 40 个字符";
        if (type == "int") {
            const auto low = row["min"], high = row["max"];
            if ((!low.isUndefined() && !wholeNumber(low, int32Min, int32Max)) ||
                (!high.isUndefined() && !wholeNumber(high, int32Min, int32Max)) ||
                row["min"].toInt(0) >= row["max"].toInt(100))
                return "数据点 " + id + " 的最小值须小于最大值，且都在 32 位整数范围内";
        } else if (type == "text" || type == "rows") {
            if (type == "rows" && (!wholeNumber(row["max"], 1, int32Max) ||
                                   !wholeNumber(row["length"], 1, 1024) || row.contains("min")))
                return "按需列表 " + id + " 须设置最大行数和单行字节数，最小行数固定为 0";
            const auto length = row["length"], chars = row["chars"];
            if ((!length.isUndefined() && !wholeNumber(length, 1, 1024)) ||
                (!chars.isUndefined() && (!chars.isString() || chars.toString().size() > 512)))
                return "数据点 " + id + " 的文本长度须为 1 至 1024 字节，可用字符最多 512 个";
            for (const QChar ch : chars.toString())
                if (ch.category() == QChar::Other_Control || ch.isSurrogate() ||
                    ch == QChar::ReplacementCharacter)
                    return "数据点 " + id + " 的可用字符包含不支持的字符";
        } else if (type != "bool") {
            return "数据点 " + id + " 的类型应为 int、bool、text 或 rows";
        }
    }
    return {};
}

// Column order is also the order in the target editor. The first
// choice represents an omitted override, never a value copied from the parent.
const QList<TargetField> &targetFields() {
    using D = Destination;
    static const QList<TargetField> fields{
        {"name", "名称", D::Target}, {"width", "宽度", D::Project}, {"height", "高度", D::Project},
        {"layout", "布局", D::Layout, {"scale", "keep"}, {"按比例缩放", "保持原样"}},
        {"lvgl", "LVGL", D::Project, {"8.4.0", "9.5.0"}, {"跟随工程", "8.4.0", "9.5.0"}},
        {"imageFormat", "图片格式", D::Project, {"rgb565", "rgb565-argb8888", "rgb888", "argb8888"},
         {"跟随工程", "RGB565", "RGB565（透明图 ARGB8888）", "RGB888", "ARGB8888"}},
        {"imageAccess", "图片读取", D::Project, {"direct", "read", "readahead"},
         {"跟随工程", "直接寻址 Flash", "读入 RAM", "读入 RAM，后台预读"}},
        {"colorDepth", "屏幕色深", D::Target, {"8", "16", "24", "32"},
         {"不核对", "8 位", "16 位", "24 位", "32 位"}, true},
        {"swap16", "RGB565 字节交换", D::Target, {"false", "true"}, {"否", "是"}},
        {"fontBpp", "字库灰度", D::Project, {"8", "4"}, {"跟随工程", "8 位", "4 位"}, true},
        {"imageCompression", "图片压缩", D::Project, {"none", "lz4"}, {"跟随工程", "不压缩", "LZ4 无损"}},
        {"imageSwap", "换帧方式", D::Project, {"staged", "inplace"}}};
    return fields;
}

static const TargetField *fieldFor(const QString &key) {
    for (const auto &field : targetFields())
        if (field.key == key)
            return &field;
    return nullptr;
}

LvglMajor lvglMajor(const QString &version) {
    const auto &versions = fieldFor("lvgl")->values;
    return version == versions.first() ? LvglMajor::V8
         : version == versions.last()  ? LvglMajor::V9 : LvglMajor::Invalid;
}

ProjectSettings readSettings(const QJsonObject &project) {
    const auto version = project["lvgl"].toString();
    const auto target = project["target"].toObject();
    return {lvglMajor(version), version, project["width"].toInt(), project["height"].toInt(),
            project["keepParents"].toInt(1), project["imageFormat"].toString(),
            project["imageAccess"].toString("direct"), project["imageSwap"].toString("staged"),
            project["imageCompression"].toString("none"),
            project["fontBpp"].toInt() == 4 ? 4 : 8, project["diagnostics"].toBool(),
            project["dictionary"].toBool(), target["colorDepth"].toInt(), target["swap16"].toBool(),
            target["name"].toString()};
}

static bool validOption(const QString &key, const QJsonValue &v) {
    if (v.isUndefined())
        return true;
    const auto *field = fieldFor(key);
    if (field->numeric)
        return v.isDouble() && field->values.contains(QString::number(v.toInt()));
    return field->values.contains(v.toString());
}

static QString compressionError(const QString &compression, const QString &access) {
    if (compression == "lz4" && access == "direct")
        return "LZ4 图片压缩需要读入 RAM 或后台预读，直接寻址 Flash 无法解压。";
    return {};
}

QString settingsError(const QJsonObject &p, Contract contract) {
    const bool editing = contract == Contract::Document;
    const auto s = readSettings(p);
    if (p["format"] != 1 || s.lvgl == LvglMajor::Invalid)
        return editing ? "请选择原生版格式 1 的 LVGL 8.4.0 或 9.5.0 工程。" : "仅支持格式 1 和 LVGL 8.4.0 或 9.5.0。";
    if (editing && (!wholeNumber(p["width"], 1, 2048) || !wholeNumber(p["height"], 1, 2048) ||
                    !wholeNumber(p["keepParents"], 0, 16)))
        return "屏幕尺寸或父页保留深度无效。";
    if (!editing && p.contains("imageStorage") && p["imageStorage"] != "native" && p["imageStorage"] != "rgb565")
        return "图片存储格式 imageStorage 应为 native 或 rgb565。";
    // Historical first-error order differs between the two public contracts.
    const bool badAccess = !validOption("imageAccess", p["imageAccess"]);
    const bool badFormat = !validOption("imageFormat", p["imageFormat"]);
    if (badAccess && (editing || !badFormat))
        return "图片读取方式 imageAccess 应为 direct、read 或 readahead。";
    if (badFormat)
        return "图片格式 imageFormat 应为 rgb565、rgb565-argb8888、rgb888 或 argb8888。";
    if (!validOption("imageSwap", p["imageSwap"]))
        return "换帧方式 imageSwap 应为 staged 或 inplace。";
    if (!validOption("imageCompression", p["imageCompression"]))
        return "图片压缩 imageCompression 应为 none 或 lz4。";
    if (const auto issue = compressionError(s.imageCompression, s.imageAccess); !issue.isEmpty())
        return issue;
    const bool badDiagnostics = p.contains("diagnostics") && !p["diagnostics"].isBool();
    const bool badFont = !validOption("fontBpp", p["fontBpp"]);
    if (badDiagnostics && (editing || !badFont))
        return "诊断信息 diagnostics 应为 true 或 false。";
    if (badFont)
        return "字库灰度 fontBpp 应为 4 或 8。";
    if (!editing && (s.width < 1 || s.height < 1 || s.width > 32767 || s.height > 32767 ||
                     s.keepParents < 0 || s.keepParents > 65534 || p["pages"].toArray().isEmpty() ||
                     p["pages"].toArray().size() >= 65535))
        return "画布尺寸、父页保留层数或页数无效。";
    return {};
}

QString displayError(const ProjectSettings &s, bool hasImages) {
    if (s.lvgl == LvglMajor::V8 && s.colorDepth == 24)
        return "LVGL 8 不支持 24 位色深，请修改导出目标的 colorDepth。";
    if (s.lvgl == LvglMajor::V8 && hasImages && s.colorDepth && s.colorDepth != 16)
        return "LVGL 8 的图像、动图或视频需要 16 位色深，请将导出目标的 colorDepth 设为 16。";
    return {};
}

bool validAction(const QString &type, const QString &action) {
    return action.isEmpty() || (type == "button" && (action == "push" || action == "back" || action == "confirm"));
}

bool validColor(const QString &value) {
    static const QRegularExpression rx("\\A#[0-9a-fA-F]{6}\\z");
    return rx.match(value).hasMatch();
}

namespace {
// One export target, or what targetProject() leaves under "target".
QString targetError(const QJsonObject &row, const QString &name, const QJsonValue &projectLvgl) {
    for (auto it = row.begin(); it != row.end(); ++it)
        if (!fieldFor(it.key()))
            return "导出目标 " + name + " 含有不支持的设置 " + it.key().left(40);
    for (const auto key : {"width", "height"})
        if (!row[key].isUndefined() && !wholeNumber(row[key], 1, 2048))
            return "导出目标 " + name + " 的屏幕宽高须为 1 至 2048 的整数";
    const auto lvgl = row["lvgl"].isUndefined() ? projectLvgl : row["lvgl"];
    if (lvglMajor(lvgl.toString()) == LvglMajor::Invalid)
        return "导出目标 " + name + " 的 lvgl 应为 8.4.0 或 9.5.0";
    for (const auto &field : targetFields()) {
        if (field.values.isEmpty() || field.numeric || field.key == "lvgl" || field.key == "swap16")
            continue;
        if (!validOption(field.key, row[field.key]))
            return "导出目标 " + name + " 的 " + field.key + " 应为 " + field.values.join("、");
    }
    const auto depth = row["colorDepth"];
    if (!validOption("colorDepth", depth))
        return "导出目标 " + name + " 的色深 colorDepth 应为 8、16、24 或 32";
    const auto swap = row["swap16"];
    if (!swap.isUndefined() && !swap.isBool())
        return "导出目标 " + name + " 的 swap16 应为 true 或 false";
    if (swap.toBool() && (lvglMajor(lvgl.toString()) != LvglMajor::V8 || (!depth.isUndefined() && depth != 16)))
        return "导出目标 " + name +
               " 的字节交换 swap16 只用于 LVGL 8 的 16 位屏。LVGL 9 的字节交换由显示驱动处理，这里不用设置";
    const auto glyphs = row["fontBpp"];
    if (!validOption("fontBpp", glyphs))
        return "导出目标 " + name + " 的字库灰度 fontBpp 应为 4 或 8";
    return {};
}

// The design at another screen size: positions and sizes follow each axis,
// what has one size for both (text, corners, spacing) follows the smaller.
QJsonValue scaled(const QJsonValue &value, double sx, double sy) {
    if (value.isArray()) {
        QJsonArray out;
        for (const auto item : value.toArray())
            out.append(scaled(item, sx, sy));
        return out;
    }
    if (!value.isObject())
        return value;
    auto node = value.toObject();
    for (auto it = node.begin(); it != node.end(); ++it)
        if (it.value().isArray() || it.value().isObject())
            it.value() = scaled(it.value(), sx, sy);
    auto edge = [](double at, double factor) { return int(std::floor(at * factor + 0.5)); };
    // Both edges are placed, so neighbours that touch keep touching.
    auto span = [&](const char *start, const char *length, double factor) {
        // value(): operator[] of an object that is not const adds the key.
        const bool placed = node.value(start).isDouble(), sized = node.value(length).isDouble();
        const double from = node.value(start).toDouble(), size = node.value(length).toDouble();
        if (placed)
            node[start] = edge(from, factor);
        if (sized)
            node[length] = qMax(1, edge(from + size, factor) - edge(from, factor));
    };
    span("x", "w", sx);
    span("y", "h", sy);
    const double both = qMin(sx, sy);
    auto size = [&](const char *key, int low, int high) {
        if (node.value(key).isDouble())
            node[key] = qBound(low, edge(node.value(key).toDouble(), both), high);
    };
    size("fontSize", 6, 128);
    size("radius", 0, 2048);
    size("gap", 0, 256);
    size("padding", 0, 256);
    return node;
}
} // namespace

QString targetsError(const QJsonObject &project) {
    // Only the project of one target has "target". It is checked as well,
    // because a file can say anything.
    const auto single = project["target"];
    if (!single.isUndefined()) {
        const auto row = single.toObject();
        if (!single.isObject())
            return "导出目标 target 无效";
        for (const auto &field : targetFields())
            if (field.destination != Destination::Target && row.contains(field.key))
                return "导出目标 target 无效";
        const auto issue = targetError(row, row["name"].toString().left(40), project["lvgl"]);
        if (!issue.isEmpty())
            return issue;
    }
    const auto value = project["targets"];
    if (value.isUndefined())
        return {};
    if (!value.isArray() || value.toArray().size() > 16)
        return "导出目标列表无效，最多 16 个";
    static const QRegularExpression rx("\\A[a-z0-9][a-z0-9_-]{0,23}\\z");
    QSet<QString> seen;
    for (const auto item : value.toArray()) {
        const auto row = item.toObject();
        const auto name = row["name"].toString();
        if (!item.isObject() || !rx.match(name).hasMatch())
            return "导出目标的名称须以小写字母或数字开头，只含小写字母、数字、下划线和连字符，最多 24 个字符：" +
                   name.left(40);
        if (seen.contains(name))
            return "导出目标名称重复：" + name;
        seen.insert(name);
        const auto issue = targetError(row, name, project["lvgl"]);
        if (!issue.isEmpty())
            return issue;
        const auto combo = compressionError(
            row["imageCompression"].toString(project["imageCompression"].toString("none")),
            row["imageAccess"].toString(project["imageAccess"].toString("direct")));
        if (!combo.isEmpty())
            return "导出目标 " + name + "：" + combo;
    }
    return {};
}

QStringList targetNames(const QJsonObject &project) {
    QStringList names;
    for (const auto item : project["targets"].toArray())
        names.append(item.toObject()["name"].toString());
    return names;
}

QJsonObject targetProject(const QJsonObject &project, const QString &name) {
    for (const auto item : project["targets"].toArray()) {
        const auto row = item.toObject();
        if (row["name"].toString() != name)
            continue;
        auto next = project;
        next.remove("targets");
        const int fromW = project["width"].toInt(), fromH = project["height"].toInt();
        for (const auto &field : targetFields())
            if (field.destination == Destination::Project && row.contains(field.key))
                next[field.key] = row[field.key];
        const int toW = next["width"].toInt(), toH = next["height"].toInt();
        if (row["layout"].toString("scale") == "scale" && fromW > 0 && fromH > 0 &&
            (toW != fromW || toH != fromH)) {
            const double sx = double(toW) / fromW, sy = double(toH) / fromH;
            for (const auto key : {"pages", "components"})
                if (next.contains(key))
                    next[key] = scaled(next[key], sx, sy);
        }
        QJsonObject target;
        for (const auto &field : targetFields())
            if (field.destination == Destination::Target && row.contains(field.key))
                target[field.key] = row[field.key];
        next["target"] = target;
        return next;
    }
    return {};
}

const DataPoint *findData(const QList<DataPoint> &points, const QString &id) {
    for (const auto &point : points)
        if (point.id == id)
            return &point;
    return nullptr;
}

QJsonValue acceptedValue(const DataPoint &point, const QJsonValue &value) {
    if (point.type == "text")
        return value.isString() && value.toString().toUtf8().size() <= point.length &&
                       !value.toString().contains(QChar(0))
                   ? value
                   : QJsonValue(QJsonValue::Undefined);
    const double number = value.isBool() ? value.toBool() : value.toDouble();
    const bool flag = point.type == "bool";
    if ((!value.isDouble() && !value.isBool()) || number != std::floor(number) ||
        number < (flag ? 0 : point.minimum) || number > (flag ? 1 : point.maximum))
        return QJsonValue::Undefined;
    return number;
}

QString defaultTextFormat(const QString &dataId) {
    return dataId == "temperature" ? QStringLiteral("{} °C") : QStringLiteral("{}");
}

QJsonObject mappedState(const QJsonArray &map, int value) {
    for (auto item : map) {
        const auto row = item.toObject();
        if (value < row["from"].toInt())
            break;
        if (value <= row["to"].toInt())
            return row;
    }
    return {};
}

QString boundText(const QJsonObject &w, const DataPoint &point, const QJsonValue &value) {
    if (w.contains("textMap"))
        return mappedState(w["textMap"].toArray(), value.toVariant().toInt())["text"].toString(w["text"].toString());
    auto format = w["textFormat"].toString();
    if (format.isEmpty())
        format = defaultTextFormat(point.id);
    QString shown;
    if (point.type == "text") {
        shown = value.toString();
    } else {
        // The same digits as the firmware, which has no floating point here.
        const qint64 number = qint64(value.toDouble());
        const int decimals = w["textDecimals"].toInt();
        shown = QString::number(qAbs(number)).rightJustified(decimals + 1, '0');
        if (decimals)
            shown.insert(shown.size() - decimals, '.');
        if (number < 0)
            shown.prepend('-');
    }
    const auto at = format.indexOf("{}");
    return at < 0 ? format : format.left(at) + shown + format.mid(at + 2);
}

QStringList eventNames(const QJsonObject &resolved) {
    QSet<QString> names;
    for (const auto page : resolved["pages"].toArray())
        for (const auto item : page.toObject()["widgets"].toArray()) {
            const auto name = item.toObject()["event"].toString();
            if (!name.isEmpty())
                names.insert(name);
        }
    auto sorted = names.values();
    sorted.sort();
    return sorted;
}

int anchorOffset(const QString &anchor, int available, int extent) {
    const int delta = available - extent;
    return anchor == "center" ? delta / 2 : anchor == "end" ? delta : 0;
}

namespace {
bool validNumber(const QJsonObject &node, const QString &key, int low, int high) {
    auto v = node[key];
    return v.isUndefined() || (v.isDouble() && v.toInt(low - 1) >= low && v.toInt(low - 1) <= high);
}
bool validGeometry(const QJsonObject &w) {
    return validNumber(w, "x", -32768, 32767) && validNumber(w, "y", -32768, 32767) &&
           validNumber(w, "w", 1, 4096) && validNumber(w, "h", 1, 4096) &&
           validNumber(w, "widthPercent", 0, 100) && validNumber(w, "heightPercent", 0, 100) &&
           validNumber(w, "grow", 0, 100);
}
bool oneOf(const QJsonValue &value, const QStringList &options) {
    return value.isUndefined() || (value.isString() && options.contains(value.toString()));
}

QString textError(const QString &text) {
    // Preserve multiline labels and row/column separators. Other C0/C1
    // control codes must not reach the bitmap font collector as glyphs.
    for (qsizetype i = 0; i < text.size(); ++i) {
        const QChar ch = text.at(i);
        if (ch.category() == QChar::Other_Control && ch != '\n' && ch != '\r' && ch != '\t')
            return QString("文字包含不支持的控制字符 U+%1").arg(ch.unicode(), 4, 16, QChar('0')).toUpper();
        // Half of a surrogate pair, or the U+FFFD left by an invalid byte
        // sequence, would otherwise pass here and only fail at export.
        if (ch.isHighSurrogate() && i + 1 < text.size() && text.at(i + 1).isLowSurrogate()) {
            ++i;
            continue;
        }
        if (ch.isSurrogate() || ch == QChar::ReplacementCharacter)
            return QString("文字包含无法识别的字符 U+%1，请删除后重新输入")
                .arg(ch.unicode(), 4, 16, QChar('0'))
                .toUpper();
    }
    return {};
}

QString controlError(const QJsonObject &w) {
    const QString t = w["type"].toString();
    const auto *type = widgetType(t);
    if (!type)
        return "未知控件类型 " + t;
    const int diameter = qMin(w["w"].toInt(), w["h"].toInt());
    if ((t == "scale" || t == "meter") && (diameter < 8 || diameter > 1024))
        return "刻度盘与仪表布局后的直径须为 8 至 1024 像素";
    if (!type->basic && !type->content && !w["textSignal"].toString().isEmpty())
        return "该控件不支持文字绑定";
    if (!validNumber(w, "min", -32768, 32767) || !validNumber(w, "max", -32768, 32767) ||
        !validNumber(w, "value", -32768, 32767))
        return "数值应为 -32768 至 32767 的整数";
    const int minimum = w["min"].toInt(), maximum = w["max"].toInt(100), value = w["value"].toInt();
    if (minimum >= maximum || (usesRange(t) && (value < minimum || value > maximum)))
        return "需满足最小值 ≤ 当前值 ≤ 最大值，且上下限不同";
    if ((t == "switch" || t == "checkbox") && (value < 0 || value > 1))
        return "开关和复选框的初始状态须为 0 或 1";
    if (t == "keyboard" && (value < 0 || value > 2))
        return "键盘布局可选英文小写、英文大写或数字";
    const auto text = w["text"].toString();
    const int maxRows = type->maxRows;
    if (maxRows) {
        const QStringList lines = text.split('\n');
        if (lines.size() > maxRows || text.trimmed().isEmpty())
            return QString("内容须有 1 至 %1 行").arg(maxRows);
        if (t != "table" && lines.contains(""))
            return "选项不能为空";
        if (t == "table") {
            for (auto &line : lines)
                if (line.count('\t') >= 16)
                    return "表格最多 16 列";
        } else if (value < 0 || value >= lines.size())
            return "选项序号超出范围，从 0 开始";
    }
    if (t == "chart") {
        const auto points = text.split(',');
        if (points.size() < 2 || points.size() > 64)
            return "曲线需要 2 至 64 个逗号分隔的采样值";
        for (auto s : points) {
            bool ok = false;
            auto n = s.toInt(&ok);
            if (!ok || n < 0 || n > 100 || QString::number(n) != s)
                return "采样值须为 0 至 100 的整数，用半角逗号分隔";
        }
    }
    if (t == "spangroup" && (text.count('\t') + text.count('\n') >= 64 || text.trimmed().isEmpty()))
        return "富文本需要 1 至 64 个片段";
    return {};
}

QString stateError(const QJsonObject &w, const QList<DataPoint> &points) {
    const auto type = w["type"].toString();
    auto numeric = [&](const char *key) {
        const auto *p = findData(points, w[key].toString());
        return p && (p->type == "bool" || p->type == "int");
    };
    if (w.contains("enabledSignal")) {
        if (!reportsEvent(type) || type == "list")
            return "该控件不支持可用状态绑定";
        if (!numeric("enabledSignal"))
            return "可用状态须绑定整数或开关数据点";
    }
    if (w.contains("frameSignal")) {
        if (type != "image" || w["frames"].toArray().isEmpty() || !w["videoId"].toString().isEmpty())
            return "换帧绑定需要多帧图片";
        if (!numeric("frameSignal"))
            return "图片帧须绑定整数或开关数据点";
    }
    for (bool text : {true, false}) {
        const auto key = text ? "textMap" : "colorMap";
        if (!w.contains(key) && (text || !w.contains("colorSignal")))
            continue;
        if (!numeric(text ? "textSignal" : "colorSignal"))
            return "状态表须绑定整数或开关数据点";
        if (!isBasicControl(type) && (text || type != "led"))
            return "该控件不支持此状态表";
        if (text && (!w["textFormat"].toString().isEmpty() || w["textDecimals"].toInt()))
            return "文字状态表不能同时使用显示格式或小数位数";
        const auto rows = w[key].toArray();
        if (rows.isEmpty() || rows.size() > 32)
            return "状态表须有 1 至 32 行";
        qint64 previous = qint64(INT32_MIN) - 1;
        for (auto item : rows) {
            const auto row = item.toObject();
            if (!wholeNumber(row["from"], INT32_MIN, INT32_MAX) || !wholeNumber(row["to"], INT32_MIN, INT32_MAX)
                || row["from"].toInt() > row["to"].toInt() || row["from"].toInt() <= previous)
                return "状态区间须为 32 位整数，从小到大排列且不可重叠";
            previous = row["to"].toInt();
            if (text) {
                if (!row["text"].isString())
                    return "文字状态表每行须填写文字";
                if (const auto issue = textError(row["text"].toString()); !issue.isEmpty())
                    return issue;
            } else {
                if (!row.contains("fg") && !row.contains("bg"))
                    return "颜色状态表每行至少填写一种颜色";
                if (type == "led" && row.contains("bg"))
                    return "指示灯仅支持前景色";
                for (auto role : {"fg", "bg"})
                    if (row.contains(role) && !validColor(row[role].toString()))
                        return "状态颜色须为 #RRGGBB";
            }
        }
    }
    return {};
}

// What a widget asks of the data center and the event bus.
QString bindingError(const QJsonObject &w, const QList<DataPoint> &points) {
    const QString t = w["type"].toString();
    if (const auto issue = stateError(w, points); !issue.isEmpty())
        return issue;
    // Reading a missing key of a mutable object leaves a null behind.
    for (const auto key : {"textSignal", "visibleSignal", "valueSignal", "event", "textFormat"})
        if (!w[key].isUndefined() && !w[key].isNull() && !w[key].isString())
            return QString("%1 应为文字").arg(key);
    const auto text = w["textSignal"].toString(), visible = w["visibleSignal"].toString(),
               value = w["valueSignal"].toString(), event = w["event"].toString(),
               format = w["textFormat"].toString();
    if (!text.isEmpty()) {
        const auto *point = findData(points, text);
        if (!point || (point->type == "bool" && !w.contains("textMap")))
            return "显示内容须绑定已定义的整数或文本数据点：" + text.left(40);
        if (point->type == "rows") {
            if (t != "list" || !format.isEmpty() || w["textDecimals"].toInt() || !value.isEmpty())
                return "按需列表数据点仅可绑定列表内容，不能同时设置数值来源或文字格式";
            const auto lines = w["text"].toString().split('\n');
            if (lines.size() > point->maximum)
                return "设计行数超过按需列表上限：" + text;
            for (const auto &line : lines)
                if (line.toUtf8().size() > point->length)
                    return "设计文字超过按需列表单行字节数：" + text;
        } else if (acceptsContent(t) && (point->type != "text" || !format.isEmpty() || w["textDecimals"].toInt()))
            return "列表、表格和图表的内容须绑定文本数据点，不带显示格式：" + text.left(40);
        if (!validNumber(w, "textDecimals", 0, 3) || (point->type == "text" && w["textDecimals"].toInt()))
            return "小数位数须为 0 至 3，且只用于整数数据点";
    }
    if (!format.isEmpty()) {
        if (text.isEmpty())
            return "显示格式需要先绑定显示内容";
        const auto issue = textError(format);
        if (!issue.isEmpty())
            return issue;
        if (format.size() > 64 || format.count("{}") != 1 || format.contains('\n') || format.contains('\r'))
            return "显示格式最多 64 个字符，不换行，并且恰好包含一个 {} 表示数值的位置";
    }
    if (!visible.isEmpty()) {
        const auto *point = findData(points, visible);
        if (!point || point->type == "text" || point->type == "rows")
            return "显隐须绑定已定义的开关或整数数据点：" + visible.left(40);
    }
    if (!value.isEmpty()) {
        if (!acceptsValue(t))
            return "该控件不支持数值绑定";
        const auto *point = findData(points, value);
        if (!point || point->type == "text" || point->type == "rows")
            return "数值须绑定已定义的整数或开关数据点：" + value.left(40);
    }
    if (!event.isEmpty()) {
        if (!reportsEvent(t))
            return "该控件不上报操作事件";
        if (!enumName(event) || event == "count" || event == "rejected" || event == "page_enter" ||
            event == "page_leave")
            return "事件名须以小写字母开头，只含小写字母、数字和下划线，最多 24 个字符：" + event.left(40);
    }
    return {};
}

struct ImageBudget {
    static constexpr qint64 pageLimit = 64 * 1024 * 1024;
    static constexpr qint64 projectLimit = 192 * 1024 * 1024;
    qint64 pageSource = pageLimit, pageResolved = pageLimit;
    qint64 totalSource = projectLimit, totalResolved = projectLimit;

    void beginPage() { pageSource = pageResolved = pageLimit; }
    QString reserve(qint64 source, qint64 resolved) {
        if (source > pageSource)
            return "单页原图像素总量超过 64 MiB（含组件和动图全部帧）";
        if (resolved > pageResolved)
            return "单页布局后图像像素总量超过 64 MiB（含组件和动图全部帧）";
        if (source > totalSource)
            return "工程原图像素总量超过 192 MiB（含组件和动图全部帧）";
        if (resolved > totalResolved)
            return "工程布局后图像像素总量超过 192 MiB（含组件和动图全部帧）";
        pageSource -= source;
        pageResolved -= resolved;
        totalSource -= source;
        totalResolved -= resolved;
        return {};
    }
};

QString prepareImage(QJsonObject &w, ImageBudget &budget, const SceneImageCache::Entry &previous) {
    const int width = w.value("w").toInt(), height = w.value("h").toInt();
    if (width < 1 || height < 1 || width > 2047 || height > 2047 || !validNumber(w, "imageWidth", 1, 4096) ||
        !validNumber(w, "imageHeight", 1, 4096))
        return "原图单边须为 1 至 4096 像素，布局后单边须为 1 至 2047 像素";
    const int srcW = w.value("imageWidth").toInt(width), srcH = w.value("imageHeight").toInt(height);
    const auto extra = w.value("frames");
    const auto frames = extra.toArray();
    if ((!extra.isUndefined() && !extra.isArray()) || frames.size() > 31)
        return "图像除首帧外最多支持 31 帧，请使用帧数组";
    if (frames.isEmpty()) {
        if (!validNumber(w, "frameMs", 0, 0))
            return "静图帧间隔须为 0 或省略";
    } else if (!w.contains("frameMs") || !validNumber(w, "frameMs", 20, 5000)) {
        return "动图帧间隔须为 20 至 5000 毫秒的整数";
    }

    // Reserve the entire sequence before decoding anything. A small thumbnail
    // can have a huge source, and a tiny source can expand to many full frames.
    const qint64 count = 1 + frames.size();
    const int sourceBytes = srcW * srcH * 4;
    const auto issue = budget.reserve(count * sourceBytes, count * width * height * 4);
    if (!issue.isEmpty())
        return issue;
    // Count every instance even on a hit. The input already includes the
    // effective layout and all overrides, including the full frame sequence.
    if (w == previous.input) {
        w = previous.output;
        return {};
    }
    const bool resize = width != srcW || height != srcH;
    QJsonArray scaled;
    for (int index = 0; index < count; ++index) {
        const auto src = index == 0 ? w.value("pixels") : frames.at(index - 1);
        const QString encoded = src.toString();
        if (encoded.isEmpty() || encoded.size() > (sourceBytes + 2) / 3 * 4)
            return QString("图像第 %1 帧的 RGBA 数据长度无效").arg(index + 1);
        const auto rgba = QByteArray::fromBase64(encoded.toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
        if (rgba.size() != sourceBytes)
            return QString("图像第 %1 帧的 RGBA 数据无效").arg(index + 1);
        if (!resize)
            continue;
        QByteArray resized(width * height * 4, Qt::Uninitialized);
        // Average pixels when downsampling, including alpha. Resolve once for
        // both the preview and generated firmware. Preserve pixel art on zoom.
        if (width < srcW || height < srcH) {
            const QImage original(reinterpret_cast<const uchar *>(rgba.constData()), srcW, srcH, srcW * 4,
                                  QImage::Format_RGBA8888);
            const auto filtered =
                original.scaled(width, height, Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                    .convertToFormat(QImage::Format_RGBA8888);
            if (filtered.isNull())
                return QString("图像第 %1 帧缩放失败").arg(index + 1);
            for (int y = 0; y < height; ++y)
                memcpy(resized.data() + y * width * 4, filtered.constScanLine(y), width * 4);
        } else {
            // Qt's accelerated scale can premultiply even for FastTransformation.
            // Keep straight RGBA exact for enlarged, translucent source pixels.
            for (int y = 0; y < height; ++y) {
                const auto row = rgba.constData() + (y * srcH / height) * srcW * 4;
                auto target = resized.data() + y * width * 4;
                for (int x = 0; x < width; ++x)
                    memcpy(target + 4 * x, row + (x * srcW / width) * 4, 4);
            }
        }
        const auto pixels = QString::fromLatin1(resized.toBase64());
        if (index == 0)
            w["pixels"] = pixels;
        else
            scaled.append(pixels);
    }
    if (resize && !frames.isEmpty())
        w["frames"] = scaled;
    w.remove("imageWidth");
    w.remove("imageHeight");
    return {};
}

int axisOffset(QString align, int slack) {
    return align == "center" ? slack / 2 : align == "end" ? slack : 0;
}
int spreadOffset(const QString &justify, int index, int count, int slack) {
    if (justify == "between" && count > 1)
        return int(qint64(index) * slack / (count - 1));
    if (justify == "around")
        return int(qint64(2 * index + 1) * slack / (2 * count));
    if (justify == "evenly")
        return int(qint64(index + 1) * slack / (count + 1));
    return axisOffset(justify, slack);
}
// Integer prefix sums distribute any fractional remainder without cumulative drift.
QVector<QRect> place(const QJsonArray &children, QRect area, const QJsonObject &parent) {
    const int n = children.size(), pad = parent["padding"].toInt(), gap = parent["gap"].toInt();
    const int cols = parent["columns"].toInt(2);
    const QString layout = parent["layout"].toString("absolute");
    const auto align = parent["align"].toString(), justify = parent["justify"].toString();
    const bool horizontal = layout == "row";
    area.adjust(pad, pad, -pad, -pad);
    QVector<QRect> result;
    if (!n)
        return result;
    const int rows = (n + cols - 1) / cols;
    result.reserve(n);
    for (int i = 0; i < n; ++i) {
        const auto w = children.at(i).toObject();
        QRect rect(area.x() + w["x"].toInt(), area.y() + w["y"].toInt(), w["w"].toInt(), w["h"].toInt());
        int pw = w["widthPercent"].toInt(), ph = w["heightPercent"].toInt();
        if (pw)
            rect.setWidth(qMax(1, area.width() * pw / 100));
        if (ph)
            rect.setHeight(qMax(1, area.height() * ph / 100));
        if (layout == "absolute") {
            rect.translate(anchorOffset(w.value("anchorX").toString(), area.width(), rect.width()),
                           anchorOffset(w.value("anchorY").toString(), area.height(), rect.height()));
        } else if (layout == "grid") {
            const int col = i % cols, row = i / cols;
            const int width = area.width() - gap * (cols - 1), height = area.height() - gap * (rows - 1);
            auto track = [](int i, int space, int n) {
                return int(qint64(i) * space / n);
            };
            rect = QRect(area.left() + col * gap + track(col, width, cols),
                         area.top() + row * gap + track(row, height, rows),
                         track(col + 1, width, cols) - track(col, width, cols),
                         track(row + 1, height, rows) - track(row, height, rows));
        }
        result.append(rect);
    }
    if (!horizontal && layout != "column")
        return result;
    const bool wrap = parent["wrap"].toBool(), reverse = parent["reverse"].toBool();
    const int extent = horizontal ? area.width() : area.height();
    int cross = 0;
    // Each wrapped line has its own growth budget. Reverse the main axis
    // without reordering the objects, keyboard targets or event indices.
    for (int begin = 0, end = 0; begin < n; begin = end) {
        int fixed = 0, totalGrow = 0, lineSize = wrap ? 0 : (horizontal ? area.height() : area.width());
        for (; end < n; ++end) {
            const auto &r = result.at(end);
            const int next = fixed + (end > begin ? gap : 0) + (horizontal ? r.width() : r.height());
            if (wrap && end > begin && next > extent)
                break;
            if (wrap)
                lineSize = qMax(lineSize, horizontal ? r.height() : r.width());
            fixed = next;
            totalGrow += children.at(end).toObject().value("grow").toInt();
        }
        const int extra = qMax(0, extent - fixed);
        int cursor = 0, used = 0;
        for (int i = begin; i < end; ++i) {
            auto &r = result[i];
            int grow = children.at(i).toObject().value("grow").toInt();
            int add = totalGrow
                          ? int(qint64(extra) * (used + grow) / totalGrow - qint64(extra) * used / totalGrow)
                          : 0;
            used += grow;
            int offset = cursor + (totalGrow ? 0 : spreadOffset(justify, i - begin, end - begin, extra));
            int size = (horizontal ? r.width() : r.height()) + add;
            if (reverse)
                offset = extent - offset - size;
            cursor += size + gap;
            if (horizontal) {
                if (align == "stretch")
                    r.setHeight(lineSize);
                r.setWidth(size);
                r.moveTo(area.x() + offset, area.y() + cross + axisOffset(align, lineSize - r.height()));
            } else {
                if (align == "stretch")
                    r.setWidth(lineSize);
                r.setHeight(size);
                r.moveTo(area.x() + cross + axisOffset(align, lineSize - r.width()), area.y() + offset);
            }
        }
        cross += lineSize + gap;
    }
    return result;
}

struct Resolver {
    const SceneImageCache::Images *cached = nullptr;
    SceneImageCache::Images prepared;
    QString imageScope;
    QSet<QString> videoIds;
    bool narrow = false;
    QList<DataPoint> points;
    QHash<QString, QJsonObject> definitions;
    QSet<QString> active, used;
    QString error;
    int remaining = 65534;
    ImageBudget imageBudget;
    bool reject(const QString &id, const QString &cause) {
        error = id + " · " + cause;
        return false;
    }
    bool children(const QJsonObject &host, const QRect &area, const QString &base, QJsonArray &out,
                  int depth = 0, QJsonObject overrides = {}) {
        // A page (or a standalone unused definition) starts a fresh local
        // budget. Nested instances consume the same page and project budgets.
        if (depth == 0)
            imageBudget.beginPage();
        if (depth > 16)
            return reject(base, "嵌套不能超过 16 层");
        if (!validNumber(host, "gap", 0, 256) || !validNumber(host, "padding", 0, 256) ||
            !validNumber(host, "columns", 1, 64) ||
            !oneOf(host["layout"], {"absolute", "row", "column", "grid"}) ||
            !oneOf(host["align"], {"start", "center", "end", "stretch"}) ||
            (host.contains("wrap") && !host["wrap"].isBool()) ||
            (host.contains("reverse") && !host["reverse"].isBool()) ||
            !oneOf(host["justify"], {"start", "center", "end", "between", "around", "evenly"}))
            return reject(base, "布局参数无效");
        const auto nodes = host["widgets"].toArray();
        if (!host["widgets"].isArray() || nodes.size() > remaining)
            return reject(base, "缺少控件列表或展开后控件过多");
        remaining -= nodes.size();
        QSet<QString> seen;
        // Bound every operand before constructing a QRect or computing the
        // row's totals. An invalid later sibling also affects earlier nodes.
        for (const auto &item : nodes) {
            const auto w = item.toObject();
            const auto id = w["id"].toString();
            const QString path = base.isEmpty() ? id : base + "/" + id;
            if (id.isEmpty() || id.contains('/') || seen.contains(id))
                return reject(path, "标识无效或重复");
            seen.insert(id);
            if (!validGeometry(w))
                return reject(path, "控件位置、尺寸、百分比或伸展比例无效");
            if (!oneOf(w["anchorX"], {"start", "center", "end"}) ||
                !oneOf(w["anchorY"], {"start", "center", "end"}))
                return reject(path, "控件锚点无效");
        }
        // Bind to siblings in this scope only, but store the index into the
        // final flattened array. Targets can follow the keyboard in z-order.
        QHash<QString, int> inputs;
        QList<int> keyboards;
        auto rects = place(nodes, area, host);
        for (int i = 0; i < nodes.size(); ++i) {
            QJsonObject w = nodes.at(i).toObject();
            const auto id = w["id"].toString(), type = w["type"].toString();
            const QString path = base.isEmpty() ? id : base + "/" + id;
            // Validate the definition even when every instance replaces its text.
            if (const auto issue = textError(w.value("text").toString()); !issue.isEmpty())
                return reject(path, issue);
            // Check authored bindings before an override or a hidden parent
            // masks them. Groups also create a layer, even with no children.
            if (const auto issue = bindingError(w, points); !issue.isEmpty())
                return reject(path, issue);
            if (overrides.contains(id)) {
                auto raw = overrides.take(id);
                if (!raw.isObject())
                    return reject(path, "实例覆写无效");
                const auto patch = raw.toObject();
                static const QSet<QString> allowed{
                    "bg",         "fg",          "text",          "min",     "max",           "value",
                    "fontSize",   "radius",      "opacity",       "inputId", "initialHidden", "canvasVisible",
                    "locked",     "textSignal",  "visibleSignal", "action",  "target",        "pixels",
                    "imageWidth", "imageHeight", "frames",        "frameMs", "videoId",       "valueSignal",
                    "event", "textFormat", "textDecimals", "textMap", "colorSignal", "colorMap",
                    "frameSignal", "enabledSignal"};
                for (auto it = patch.begin(); it != patch.end(); ++it) {
                    if (!allowed.contains(it.key()))
                        return reject(path, "不支持的实例覆写 " + it.key());
                    if (it.key() == "text") {
                        const auto issue = textError(it.value().toString());
                        if (!issue.isEmpty())
                            return reject(path, issue);
                    }
                    if (it.value().isNull() && (it.key().endsWith("Map") || it.key().endsWith("Signal")))
                        w.remove(it.key());
                    else
                        w[it.key()] = it.value();
                }
                if (const auto issue = bindingError(w, points); !issue.isEmpty())
                    return reject(path, issue);
            }
            if (w.value("type") == "list") {
                const auto *p = findData(points, w.value("textSignal").toString());
                if (p && p->type == "rows" && p->maximum > rowLimit(w.value("fontSize").toInt(16), narrow))
                    return reject(path, QString("按需列表超过坐标范围，此字号最多 %1 行")
                                            .arg(rowLimit(w.value("fontSize").toInt(16), narrow)));
            }
            if (w.contains("locked") && !w.value("locked").isBool())
                return reject(path, "图层锁定状态无效");
            const auto r = rects.at(i);
            if (r.x() < -32768 || r.x() > 32767 || r.y() < -32768 || r.y() > 32767 || r.width() < 1 ||
                r.width() > 4096 || r.height() < 1 || r.height() > 4096)
                return reject(path, "布局尺寸无效，请增加容器尺寸或减少内边距、间距");
            if (depth > 0 || host["padding"].toInt() || host["layout"].toString("absolute") != "absolute" ||
                w.contains("widthPercent") || w.contains("heightPercent") || w.contains("anchorX") ||
                w.contains("anchorY")) {
                w["id"] = path;
                w["x"] = r.x();
                w["y"] = r.y();
                w["w"] = r.width();
                w["h"] = r.height();
                if (depth > 0) {
                    if (!host["canvasVisible"].toBool(true))
                        w["canvasVisible"] = false;
                    if (host["locked"].toBool())
                        w["locked"] = true;
                    const auto source = host["visibleSignal"].toString(), own = w["visibleSignal"].toString();
                    const bool hidden = w["initialHidden"].toBool(),
                               parentHidden = host["initialHidden"].toBool();
                    if ((hidden && own.isEmpty()) || (parentHidden && source.isEmpty())) {
                        w["visibleSignal"] = "";
                        w["initialHidden"] = true;
                    } else if (!source.isEmpty()) {
                        if (!own.isEmpty() && source != own)
                            return reject(path, "父子显隐绑定不同，当前不能同时使用");
                        w["visibleSignal"] = source;
                        w["initialHidden"] = hidden || parentHidden;
                    }
                }
            }
            const auto clip = w.value("videoId");
            if (!clip.isUndefined() && (!clip.isString() || type != "image"))
                return reject(path, "视频只能关联图片控件");
            if (!clip.toString().isEmpty() &&
                (!videoIds.contains(clip.toString()) || !w.value("frames").toArray().isEmpty()))
                return reject(path, "视频不存在或与动图冲突");
            if (!isGroup(type)) {
                if (w.contains("nodeKind") || w.contains("widgets"))
                    return reject(path, "基础控件不能包含子项或内部类型字段");
                if (type == "chart") {
                    auto values = w.value("text").toString().split(',');
                    for (auto &v : values)
                        v = v.trimmed();
                    w["text"] = values.join(',');
                }
                const auto err = controlError(w);
                if (!err.isEmpty())
                    return reject(path, err);
                if (type == "image") {
                    const auto key = qMakePair(imageScope, path);
                    auto input = cached ? w : QJsonObject{};
                    const auto imageError =
                        prepareImage(w, imageBudget, cached ? cached->value(key) : SceneImageCache::Entry{});
                    if (!imageError.isEmpty())
                        return reject(path, imageError);
                    if (cached)
                        prepared.insert(key, SceneImageCache::Entry{std::move(input), w});
                }
                if (type == "textarea")
                    inputs.insert(id, out.size());
                if (type == "keyboard")
                    keyboards.append(out.size());
                out.append(w);
                continue;
            }
            auto layer = w;
            layer["nodeKind"] = type;
            layer["type"] = "box";
            layer.remove("widgets");
            layer.remove("overrides");
            out.append(layer);
            QJsonObject nested;
            for (auto key : overrides.keys()) {
                if (key.startsWith(id + "/"))
                    nested[key.mid(id.size() + 1)] = overrides.take(key);
            }
            if (type == "component") {
                const auto ref = w["componentId"].toString();
                if (!definitions.contains(ref) || active.contains(ref))
                    return reject(path, "缺少组件定义或检测到循环引用 " + ref);
                if (w.contains("widgets") || (w.contains("overrides") && !w["overrides"].isObject()))
                    return reject(path, "实例结构无效");
                active.insert(ref);
                used.insert(ref);
                w["widgets"] = definitions.value(ref)["widgets"];
                auto local = w["overrides"].toObject();
                for (auto key : nested.keys()) {
                    auto merged = local.value(key).toObject();
                    const auto patch = nested.value(key).toObject();
                    for (auto it = patch.begin(); it != patch.end(); ++it)
                        merged[it.key()] = it.value();
                    local[key] = merged;
                }
                if (!children(w, r, path, out, depth + 1, local))
                    return false;
                active.remove(ref);
            } else if (!children(w, r, path, out, depth + 1, nested))
                return false;
        }
        for (int index : keyboards) {
            auto keyboard = out.at(index).toObject();
            const auto ref = keyboard.value("inputId");
            const auto target = ref.toString();
            if ((!ref.isUndefined() && !ref.isString()) || (!target.isEmpty() && !inputs.contains(target)))
                return reject(keyboard["id"].toString(), "对应的同级输入框不存在，请先解除键盘关联");
            keyboard["inputIndex"] = target.isEmpty() ? -1 : inputs.value(target);
            out[index] = keyboard;
        }
        return overrides.isEmpty() || reject(base, "覆写目标不存在 " + overrides.keys().first());
    }
};
} // namespace

static bool validId(const QString &id) {
    static const QRegularExpression rx("^[a-zA-Z_][a-zA-Z_0-9]{0,62}\\z");
    return rx.match(id).hasMatch();
}

QString validateAndResolve(const QJsonObject &doc, QJsonObject *expanded, SceneImageCache *images) {
    if (const auto problem = settingsError(doc, Contract::Document); !problem.isEmpty())
        return problem;
    const QJsonArray pages = doc["pages"].toArray();
    if (doc.contains("simulation")) {
        auto config = doc["simulation"].toObject();
        auto groups = config["groups"].toArray();
        if (!wholeNumber(config["interval"], 200, 3600000) || groups.size() < 2 || groups.size() > 64)
            return "轮播间隔需为 200 至 3600000 毫秒，模拟数据需有 2 至 64 组。";
        for (auto group : groups) {
            auto row = group.toObject();
            if (!wholeNumber(row["temperature"], -200, 1000) ||
                (row.contains("alarm") && !row["alarm"].isBool()) ||
                (row.contains("door") && !row["door"].isBool()))
                return "模拟数据中的温度、告警或门状态无效。";
        }
    }
    QSet<QString> pageIds;
    for (const auto &p : pages) {
        auto obj = p.toObject();
        QString id = obj["id"].toString();
        if (!validId(id) || pageIds.contains(id) || !obj["widgets"].isArray() || !validColor(obj["bg"].toString()) ||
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
                !wholeNumber(w["x"], -32768, 32767) || !wholeNumber(w["y"], -32768, 32767) ||
                !wholeNumber(w["w"], 1, 4096) || !wholeNumber(w["h"], 1, 4096) || !wholeNumber(w["fontSize"], 6, 128) ||
                !wholeNumber(w["opacity"], 0, 255) || !wholeNumber(w["radius"], 0, 2048) || !validColor(w["fg"].toString()) ||
                !validColor(w["bg"].toString()) || !w["text"].isString() || w["text"].toString().contains(QChar(0)) ||
                !w["initialHidden"].isBool() || !w["canvasVisible"].isBool() ||
                !validAction(w["type"].toString(), action) ||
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

QJsonObject resolveProject(const QJsonObject &project, QString *error, SceneImageCache *cache) {
    if (error)
        error->clear();
    auto fail = [&](const QString &reason) {
        if (error)
            *error = reason;
        return QJsonObject{};
    };
    Resolver resolver;
    if (cache)
        resolver.cached = &cache->images;
    if (project.contains("videos") && !project["videos"].isArray())
        return fail("视频资源列表无效");
    const auto dataIssue = dataError(project);
    if (!dataIssue.isEmpty())
        return fail(dataIssue);
    const auto targetIssue = targetsError(project);
    if (!targetIssue.isEmpty())
        return fail(targetIssue);
    resolver.points = dataPoints(project);
    resolver.narrow = lvglMajor(project["lvgl"].toString()) == LvglMajor::V8;
    qint64 bytes = 0;
    for (auto item : project["videos"].toArray()) {
        const auto video = item.toObject();
        const auto id = video["id"].toString();
        if (id.isEmpty() || id.size() > 63 || id.front().isDigit() || resolver.videoIds.contains(id))
            return fail("视频标识为空、无效或重复");
        for (auto c : id)
            if (c != '_' && (!c.isLetterOrNumber() || c.unicode() > 127))
                return fail("视频标识无效");
        const auto encoded = video["mp4"].toString();
        if (!video.contains("durationMs") || !validNumber(video, "durationMs", 1, 86399999) ||
            encoded.isEmpty())
            return fail("视频时长或 MP4 数据无效 " + id);
        bytes += encoded.size();
        if (bytes > 128 * 1024 * 1024)
            return fail("内嵌视频总量过大");
        resolver.videoIds.insert(id);
    }
    if (project.contains("components") && !project["components"].isArray())
        return fail("组件定义列表无效");
    for (auto value : project["components"].toArray()) {
        auto def = value.toObject();
        auto id = def["id"].toString();
        if (id.isEmpty() || resolver.definitions.contains(id) || !def["widgets"].isArray())
            return fail("无效或重复的组件定义 " + id);
        if (def.contains("root") && (!def["root"].isObject() || !validGeometry(def["root"].toObject())))
            return fail(id + " 组件根节点的几何参数无效");
        if (def.contains("root")) {
            const auto issue = bindingError(def["root"].toObject(), resolver.points);
            if (!issue.isEmpty())
                return fail(id + " 组件根节点：" + issue);
        }
        resolver.definitions.insert(id, def);
    }
    const int width = project["width"].toInt(), height = project["height"].toInt();
    if (width < 1 || width > 2048 || height < 1 || height > 2048)
        return fail("画布宽高须在 1 至 2048 之间");
    QJsonArray pages;
    for (auto value : project["pages"].toArray()) {
        auto pg = value.toObject();
        QJsonArray out;
        resolver.imageScope = "page/" + pg.value("id").toString();
        if (!resolver.children(pg, {0, 0, width, height}, {}, out))
            return fail(pg["id"].toString() + "/" + resolver.error);
        int videos = 0;
        if (!resolver.videoIds.isEmpty())
            for (auto v : out) {
                if (!v.toObject().value("videoId").toString().isEmpty() && ++videos > 1)
                    return fail(pg["id"].toString() + " 每页只能播放一个视频");
            }
        pg["widgets"] = out;
        pages.append(pg);
    }
    // Traversing one unused definition may visit another. Snapshot reachability
    // before the loop so every unused root is checked irrespective of hash order.
    const auto instantiated = resolver.used;
    for (auto i = resolver.definitions.cbegin(); i != resolver.definitions.cend(); ++i) {
        if (instantiated.contains(i.key()))
            continue;
        auto host = i.value();
        const auto root = host.value("root").toObject();
        for (auto field = root.begin(); field != root.end(); ++field)
            if (field.key() != "widgets")
                host[field.key()] = field.value();
        const QRect area(0, 0, root["w"].toInt(width), root["h"].toInt(height));
        QJsonArray ignored;
        resolver.imageScope = "component/" + i.key();
        if (!resolver.children(host, area, {}, ignored))
            return fail(i.key() + "/" + resolver.error);
    }
    if (cache)
        cache->images = std::move(resolver.prepared);
    auto next = project;
    next["pages"] = pages;
    next.remove("components");
    if (eventNames(next).size() > 255)
        return fail("操作事件最多 255 种");
    return next;
}
} // namespace studio
