#include "pipeline.h"
#include "image_export.h"
#include "c_literals.h"
#include <QRegularExpression>

namespace studio::generation {
namespace {
// C11's 4095-byte literal limit applies *after* adjacent literals are joined.
// Keep longer UTF-8 values in one read-only, NUL-terminated array per distinct
// value. Pages point directly at the bytes, just as for an ordinary literal.
class PageStrings {
public:
    QByteArray reference(const QString &value) {
        const auto bytes = value.toUtf8();
        if (bytes.size() <= 4095)
            return literal(bytes);
        const auto found = refs.constFind(bytes);
        if (found != refs.cend())
            return found.value();
        const QByteArray symbol = "studio_text_" + QByteArray::number(refs.size());
        const QByteArray ref = "(const char *)" + symbol;
        refs.insert(bytes, ref);
        declarations += "extern const unsigned char " + symbol + "[];\n";
        definitions += "\nconst unsigned char " + symbol + "[] = {";
        appendByteArray(definitions, bytes + '\0');
        definitions += "};\n";
        return ref;
    }

    void write(Files &files, QByteArray &header) const {
        if (refs.isEmpty())
            return;
        header += declarations + "\n";
        files.insert("firmware/pages/studio_text.c", "#include \"pages/studio_pages.h\"\n" + definitions);
    }

private:
    QHash<QByteArray, QByteArray> refs;
    QByteArray declarations, definitions;
};

QByteArray color(const QJsonValue &input, const QString &fallback) {
    const QString value = input.isUndefined() ? fallback : input.toString();
    if (!validColor(value))
        return {};
    return "0x" + value.mid(1).toLatin1().toLower() + "u";
}

struct Page {
    QString id;
    QJsonArray widgets;
    QSet<QString> seen;
    QByteArray layout, bindings;
    bool needsAssets = false;
};

class PageWriter {
public:
    PageWriter(const Analysis &plan, const QList<QByteArray> &names, Images &images, PageOutput &output)
        : plan(plan), names(names), images(images), output(output), use(output.data), points(plan.points) {}

    bool write(Files &files, QString *error);

private:
    const Analysis &plan;
    const QList<QByteArray> &names;
    Images &images;
    PageOutput &output;
    DataUse &use;
    const QList<DataPoint> &points;
    PageStrings strings;
    // Stable numbering by first use. Row content determines identity, never the driving signal.
    QHash<QByteArray, int> stateTables;
    QByteArray stateRows, stateIndex;

    int dataIndex(const QString &id) const {
        for (int i = 0; i < points.size(); ++i)
            if (points.at(i).id == id)
                return i;
        return -1;
    }
    int internMap(const QJsonArray &rows, bool text);
    void appendBindings(const QJsonObject &w, qsizetype row, int shown, int written, int driven, bool content,
                        bool demand, QByteArray &bindings);
    bool appendWidget(Page &page, qsizetype row, QString *error);
    bool writePage(Files &files, int pi, QString *error);
};

int PageWriter::internMap(const QJsonArray &rows, bool text) {
    QByteArray body;
    for (auto item : rows) {
        const auto r = item.toObject();
        auto number = [&](const char *key) {
            int value = r[key].toInt();
            return value == INT32_MIN ? QByteArray("INT32_MIN") : QByteArray::number(value);
        };
        body += "    {" + number("from") + ", " + number("to") + ", ";
        if (text)
            body += "{.text = " + strings.reference(r["text"].toString()) + "}";
        else {
            auto rgb = [&](const char *key) {
                return r.contains(key) ? color(r[key], {}) : QByteArray("UINT32_MAX");
            };
            body += "{.colors = {" + rgb("bg") + ", " + rgb("fg") + "}}";
        }
        body += "},\n";
    }
    if (stateTables.contains(body))
        return stateTables.value(body);
    const int index = int(stateTables.size());
    stateTables.insert(body, index);
    const QByteArray symbol = "studio_map_" + QByteArray::number(index);
    stateRows += "static const studio_state_row_t " + symbol + "[] = {\n" + body + "};\n";
    stateIndex += "    {" + symbol + ", " + QByteArray::number(rows.size()) + "},\n";
    return index;
}

void PageWriter::appendBindings(const QJsonObject &w, qsizetype row, int shown, int written, int driven,
                                bool content, bool demand, QByteArray &bindings) {
    // One row per bound property, in the order the runtime applies them.
    auto bind = [&](int data, const char *property, const QByteArray &extra = {}) {
        bindings += "    {.widget = " + QByteArray::number(row) + ", .data = " + QByteArray::number(data) +
                    " /* " + points.at(data).id.toLatin1() + " */, .property = " + property + extra + "},\n";
    };
    if (shown >= 0)
        bind(shown, "BIND_VISIBLE");
    auto bindMap = [&](int id, const char *property, const char *key, bool textMap) {
        const int tableIndex = internMap(w[key].toArray(), textMap);
        bind(id, property, ", .decimals = " + QByteArray::number(tableIndex));
    };
    if (w.contains("enabledSignal")) {
        bind(dataIndex(w["enabledSignal"].toString()), "BIND_ENABLED");
        use.enabled = true;
    }
    if (w.contains("frameSignal")) {
        bind(dataIndex(w["frameSignal"].toString()), "BIND_FRAME");
        use.frames = true;
    }
    if (w.contains("colorMap")) {
        bindMap(dataIndex(w["colorSignal"].toString()), "BIND_COLOR", "colorMap", false);
        use.colors = true;
    }
    if (w.contains("textMap")) {
        bindMap(written, "BIND_TEXT_MAP", "textMap", true);
        use.mappedText = true;
    } else if (demand) {
        bind(written, "BIND_ROWS");
    } else if (content) {
        bind(written, "BIND_CONTENT");
        use.contents = true;
    } else if (written >= 0) {
        const auto &point = points.at(written);
        auto format = w["textFormat"].toString();
        if (format.isEmpty())
            format = defaultTextFormat(point.id);
        const auto at = format.indexOf("{}");
        const auto prefix = format.left(at), suffix = format.mid(at + 2);
        const int decimals = w["textDecimals"].toInt();
        // "-2147483648" with a decimal point, or the longest text.
        const int longest = point.type == "text" ? point.length : 12;
        use.bindBuffer =
            qMax(use.bindBuffer, int(prefix.toUtf8().size() + suffix.toUtf8().size()) + longest + 1);
        bind(written, "BIND_TEXT",
             ",\n     .prefix = " + strings.reference(prefix) + ", .suffix = " + strings.reference(suffix) +
                 (decimals ? ", .decimals = " + QByteArray::number(decimals) : QByteArray()));
    }
    if (driven >= 0) {
        bind(driven, "BIND_VALUE");
        use.values = true;
    }
}

bool PageWriter::appendWidget(Page &page, qsizetype row, QString *error) {
    const auto &widgets = page.widgets;
    auto &layout = page.layout;
    const auto w = widgets.at(row).toObject();
    const auto name = w["id"].toString(), type = w["type"].toString();
    const auto text = w["text"].toString(), action = w["action"].toString();
    const auto signal = w["visibleSignal"].toString(), binding = w["textSignal"].toString();
    const auto source = w["valueSignal"].toString(), event = w["event"].toString();
    const int shown = dataIndex(signal), written = dataIndex(binding), driven = dataIndex(source);
    const int reported = plan.events.indexOf(event);
    const auto background = color(w["bg"], "#ffffff"), foreground = color(w["fg"], "#18283d");
    const int x = w["x"].toInt(), y = w["y"].toInt();
    const int ww = w["w"].toInt(), wh = w["h"].toInt();
    const int opacity = w["opacity"].toInt(255), radius = w["radius"].toInt();
    const int size = w["fontSize"].toInt(16);
    const bool button = type == "button", image = type == "image", control = plan.controls.contains(type);
    // Control-specific ranges and option counts were checked by resolveProject.
    const int value = w["value"].toInt(), minimum = w["min"].toInt(), maximum = w["max"].toInt(100);
    int target = action == "push" ? plan.indices.value(w["target"].toString(), -1) : 0;
    if (type == "keyboard") {
        const int input = w["inputIndex"].toInt(-1);
        target = input < 0 ? UINT16_MAX : input;
        if (input >= 0) {
            if (input >= widgets.size() || widgets.at(input).toObject()["type"] != "textarea")
                return fail(error, QStringLiteral("键盘 %1 关联的输入框无效。").arg(name));
        }
    }
    if (name.isEmpty() || name.contains(QChar::Null) || page.seen.contains(name) ||
        text.contains(QChar::Null) || x < -32768 || x > 32767 || y < -32768 || y > 32767 || ww < 1 ||
        ww > 32767 || wh < 1 || wh > 32767 || opacity < 0 || opacity > 255 || radius < 0 || radius > 65535 ||
        size < 1 || size > 128 || background.isEmpty() || foreground.isEmpty() ||
        (!signal.isEmpty() && shown < 0) ||
        (!binding.isEmpty() && (written < 0 || (control && !acceptsContent(type)) || image)) ||
        (!source.isEmpty() && (driven < 0 || !acceptsValue(type))) ||
        (!event.isEmpty() && (reported < 0 || !reportsEvent(type))) || target < 0 ||
        !validAction(type, action))
        return fail(error, QStringLiteral("页面 %1 的控件 %2 包含无效属性、绑定或动作。").arg(page.id, name));
    page.seen.insert(name);
    const auto picture = image ? images.add(w) : Images::Reference{};
    const auto payload = image ? picture.payload : strings.reference(text);
    if (payload.isEmpty())
        return fail(error, QStringLiteral("页面 %1 的图片 %2 缺少有效 RGBA 像素。").arg(page.id, name));
    if (!image && !control && (!text.isEmpty() || !binding.isEmpty()))
        output.labels = true;
    firmware::collectGlyphs(w, widgets, points, output.glyphs);
    QByteArray flags = button ? "BUTTON" : image ? "IMAGE_ASSET" : "0";
    if (picture.opaque)
        flags += " | IMAGE_OPAQUE";
    if (w["initialHidden"].toBool())
        flags += " | INITIAL_HIDDEN";
    // The rows of a list or a table and the values of a chart are a
    // text data point in the format of the designed text.
    const bool content = !binding.isEmpty() && acceptsContent(type);
    const bool demand = content && points.at(written).type == "rows";
    if (demand) {
        flags = flags == "0" ? QByteArray("ROWS") : flags + " | ROWS";
        use.rowsWidget = true;
        target = written;
    }
    if (!binding.isEmpty() && !content)
        flags += " | BOUND_TEXT";
    if (!source.isEmpty())
        flags += " | BOUND_VALUE";
    appendBindings(w, row, shown, written, driven, content, demand, page.bindings);
    if (!event.isEmpty() && !button)
        use.controls = true;
    const auto key = image ? w["videoId"].toString() : action == "confirm" ? name : QString{};
    page.needsAssets |= image;
    // Human-readable annotations stay out of the binary. The comment
    // accepts no line breaks, comment terminators or trigraphs.
    auto hint = name.left(96);
    hint.replace(QRegularExpression("[^a-zA-Z0-9_./-]"), "_");
    layout += "    /* " + hint.toLatin1() + " (" + type.toLatin1() +
              ") */\n    {\n"
              "        .data = " +
              payload + ",";
    if (!key.isEmpty())
        layout += " .intent_id = " + strings.reference(key) + ",";
    layout += "\n        .x = " + QByteArray::number(x) + ", .y = " + QByteArray::number(y) +
              ", .width = " + QByteArray::number(ww) + ", .height = " + QByteArray::number(wh) + ",\n";
    if (!image)
        layout += "        .bg = " + background + ", .fg = " + foreground +
                  ", .radius = " + QByteArray::number(radius) + ",\n";
    layout += "        .opacity = " + QByteArray::number(opacity) + ", .flags = " + flags + ",\n";
    if (image && !w["frames"].toArray().isEmpty()) {
        layout += "        .target = " + QByteArray::number(w["frames"].toArray().size() + 1) +
                  " /* frames */, .pixels = " +
                  QByteArray::number(w.contains("frameSignal") ? 0 : w["frameMs"].toInt()) +
                  " /* ms per frame */,\n";
    } else if (!image) {
        layout += "        .pixels = " + QByteArray::number(size) + ",\n";
        if (action == "push")
            layout += "        .target = " + names.at(target).toUpper() + ",\n";
        if (type == "keyboard" || demand)
            layout += "        .target = " + QByteArray::number(target) + ",\n";
    }
    if (control) {
        layout += "        .kind = STUDIO_WIDGET_" + type.toLatin1().toUpper() +
                  ", .value = " + QByteArray::number(value) + ", .minimum = " + QByteArray::number(minimum) +
                  ", .maximum = " + QByteArray::number(maximum) + ",\n";
    }
    if (!event.isEmpty())
        layout += "        .event = " + QByteArray::number(reported + 1) + ", /* STUDIO_EVENT_" +
                  event.toLatin1().toUpper() + " */\n";
    if (!action.isEmpty())
        layout += action == "push"   ? "        .action = PUSH_PAGE,\n"
                  : action == "back" ? "        .action = GO_BACK,\n"
                                     : "        .action = CONFIRM,\n";
    layout += "    },\n";
    return true;
}

bool PageWriter::writePage(Files &files, int pi, QString *error) {
    const auto page = plan.pages.at(pi).toObject();
    Page state;
    state.id = page["id"].toString();
    state.widgets = page["widgets"].toArray();
    const auto &id = state.id;
    const auto &widgets = state.widgets;
    auto &layout = state.layout;
    const auto &bindings = state.bindings;
    const auto bg = color(page["bg"], "#ffffff");
    if (bg.isEmpty() || !page["widgets"].isArray() || widgets.size() >= 65535)
        return fail(error, QStringLiteral("页面 %1 的背景色或控件列表无效。").arg(id));
    layout = "#include \"core/studio_layout.h\"\n#include \"pages/studio_pages.h\"\n";
    // In the single-file build, a page called home_widgets must not
    // collide with the private widget array of the page called home.
    const auto &symbol = names.at(pi);
    const auto widgetArray = "widgets_" + symbol;
    const auto bindingArray = "bindings_" + symbol;
    if (!widgets.isEmpty())
        layout += "\nstatic const widget_t " + widgetArray + "[] = {\n";
    for (qsizetype row = 0; row < widgets.size(); ++row)
        if (!appendWidget(state, row, error))
            return false;
    if (state.needsAssets)
        layout.prepend("#include \"assets/studio_assets.h\"\n");
    if (!widgets.isEmpty())
        layout += "};\n";
    if (!bindings.isEmpty())
        layout += "\nstatic const binding_t " + bindingArray + "[] = {\n" + bindings + "};\n";
    layout +=
        "\nconst page_t " + symbol + " = {\n    .id = " + strings.reference(id) + ", .bg = " + bg + ",\n";
    if (!widgets.isEmpty())
        layout += "    .widgets = " + widgetArray + ", .count = sizeof(" + widgetArray + ") / sizeof(" +
                  widgetArray + "[0]),\n";
    if (!bindings.isEmpty())
        layout += "    .bindings = " + bindingArray + ", .binding_count = sizeof(" + bindingArray +
                  ") / sizeof(" + bindingArray + "[0]),\n";
    layout += "};\n";
    files.insert("firmware/pages/" + QString::fromLatin1(symbol) + ".c", layout);
    return true;
}

bool PageWriter::write(Files &files, QString *error) {
    QByteArray registry = "#include \"core/studio_layout.h\"\n#include \"pages/studio_pages.h\"\n\n";
    QByteArray table = "const page_t *const studio_pages[] = {\n";
    QByteArray ids = "#ifndef STUDIO_PAGES_H\n#define STUDIO_PAGES_H\n\n#include \"studio_page_ids.h\"\n\n";
    QByteArray pageIds = "#ifndef STUDIO_PAGE_IDS_H\n#define STUDIO_PAGE_IDS_H\n\n"
                         "/* The pages of this project, in the order of the design. A page keeps\n"
                         "   its name for as long as it keeps its ID. */\n"
                         "typedef enum {\n";
    for (int i = 0; i < plan.pages.size(); ++i) {
        const auto id = plan.pages.at(i).toObject()["id"].toString();
        const auto &name = names.at(i);
        pageIds += "    " + name.toUpper() + ", /* " + pageComment(id) + " */\n";
        registry += "extern const page_t " + name + ";\n";
        table += "    &" + name + ",\n";
    }
    ids += "#define INITIAL_PAGE " + names.at(plan.initial).toUpper() + "\n\n";
    files.insert("firmware/studio_page_ids.h",
                 pageIds + "    STUDIO_PAGE_COUNT\n} studio_page_t;\n\n#endif\n");
    files.insert("firmware/pages/studio_pages.c", registry + "\n" + table + "};\n");
    for (int pi = 0; pi < plan.pages.size(); ++pi)
        if (!writePage(files, pi, error))
            return false;
    if (stateTables.size() > 256)
        return fail(error, QStringLiteral("去重后状态表不能超过 256 张。"));
    if (!stateTables.isEmpty())
        files.insert("firmware/pages/studio_maps.c",
                     "#include \"core/studio_layout.h\"\n#include \"pages/studio_pages.h\"\n\n" + stateRows +
                         "const studio_state_table_t studio_state_tables[] = {\n" + stateIndex + "};\n");
    strings.write(files, ids);
    files.insert("firmware/pages/studio_pages.h", ids + "#endif\n");
    return true;
}
} // namespace

bool emitPages(const Analysis &plan, const QList<QByteArray> &names, Images &images, PageOutput &output,
               Files &files, QString *error) {
    return PageWriter(plan, names, images, output).write(files, error);
}
} // namespace studio::generation
