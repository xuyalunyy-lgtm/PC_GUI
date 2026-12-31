#include "dictionary.h"
#include "c_literals.h"
#include "scene.h"
#include "integration_notes.h"
#include "templates.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <limits>

namespace studio::dictionary {
namespace {
QByteArray macro(const QString &id) {
    return id.toLatin1().toUpper();
}

// A whole number as a C constant that also reads right where int has 16 bits.
QByteArray constant(int value) {
    if (value == std::numeric_limits<int>::min())
        return "(-2147483647 - 1)";
    return value < 0 ? "(" + QByteArray::number(value) + ")" : QByteArray::number(value);
}

// RFC 4180. A spreadsheet takes a cell that starts with one of these for a
// formula, and the name may come from a project someone else wrote.
QString cell(QString text) {
    if (!text.isEmpty() && QStringLiteral("=+-@\t\r").contains(text.front()))
        text.prepend('\'');
    if (text.contains(',') || text.contains('"') || text.contains('\n') || text.contains('\r'))
        text = '"' + text.replace('"', QStringLiteral("\"\"")) + '"';
    return text;
}
} // namespace

QStringList fileNames() {
    return {QStringLiteral("studio_dictionary.csv"), QStringLiteral("studio_dictionary.h"),
            QStringLiteral("studio_dictionary.json")};
}

QByteArray api(bool rows) {
    QByteArray api = "\n/* ---- Data dictionary -----------------------------------------------------\n"
                     "   For a link that names a data point or gives its number: a serial line,\n"
                     "   BLE, HTTP, another MCU. The enumerators of studio_data_t follow the order\n"
                     "   of the design and move when it is edited. A code is given to a data\n"
                     "   point in the editor and stays with it: send names or codes, never\n"
                     "   enumerators. The tables are constant. The four lookups work in any\n"
                     "   thread, before studio_start as well. */\n"
                     "enum { STUDIO_TYPE_INT, STUDIO_TYPE_BOOL, STUDIO_TYPE_TEXT";
    api += rows ? ", STUDIO_TYPE_ROWS };\n" : " };\n";
    api += "typedef struct {\n"
           "    const char *name; /* the ID of the design */\n"
           "    uint16_t code;    /* 1 to 65535, or 0: the design gives it none */\n"
           "    uint8_t type;     /* STUDIO_TYPE_INT, ";
    api += rows ? "_BOOL, _TEXT or _ROWS (row count) */\n" : "_BOOL or _TEXT */\n";
    api += "    /* A whole number: its range, both ends included. A switch: 0 and 1.\n"
           "       A text: 0, and the bytes it holds without the terminator. */\n"
           "    int32_t minimum, maximum;\n"
           "} studio_data_info_t;\n"
           "/* NULL if id is not a data point. */\n"
           "const studio_data_info_t *studio_data_info(studio_data_t id);\n"
           "/* The data point of that name or code, or STUDIO_DATA_COUNT. */\n"
           "studio_data_t studio_data_find(const char *name);\n"
           "studio_data_t studio_data_from_code(uint16_t code);\n"
           "/* The name of the design, \"page_enter\" or \"page_leave\". NULL if id is not\n"
           "   an event. */\n"
           "const char *studio_event_name(studio_event_id_t id);\n"
           "/* Writes a value that arrived as text, with studio_data_set or\n"
           "   studio_data_set_text and under their rules. A whole number and a switch\n"
           "   take decimal digits, with '-' in front for a negative number, and\n"
           "   nothing else: no '+', no space, no fraction. A switch also takes true,\n"
           "   on, false and off, in small or capital letters. A text data point takes\n"
           "   the text as it is, an empty one too. STUDIO_INVALID for a NULL text, a\n"
           "   number without digits, outside the range of its data point or outside\n"
           "   32 bits, and for anything else. */\n"
           "/* With STUDIO_DIAGNOSTICS, a value that it refuses itself is one more in\n"
           "   data_rejected of studio_stats, like one that studio_data_set refuses. */\n"
           "studio_status_t studio_data_set_from_text(studio_data_t id, const char *text);\n";
    return api;
}

QByteArray dataRows(const QList<DataPoint> &points) {
    QByteArray rows;
    for (const auto &point : points) {
        const bool text = point.type == "text";
        const QByteArray low = text ? QByteArray("0")
                               : point.minimum == std::numeric_limits<int>::min()
                                   ? QByteArray("INT32_MIN")
                                   : QByteArray::number(point.minimum);
        rows += "    {" + literal(point.id.toLatin1()) + ", " + QByteArray::number(point.code) + ", " +
                (text                   ? "STUDIO_TYPE_TEXT"
                 : point.type == "rows" ? "STUDIO_TYPE_ROWS"
                 : point.type == "bool" ? "STUDIO_TYPE_BOOL"
                                        : "STUDIO_TYPE_INT") +
                ", " + low + ", " + QByteArray::number(text ? point.length : point.maximum) + "},\n";
    }
    return rows;
}

QByteArray eventRows(const QStringList &events) {
    QByteArray rows;
    for (const auto &event : events)
        rows += "    " + literal(event.toLatin1()) + ",\n";
    return rows + "    \"page_enter\",\n    \"page_leave\",\n";
}

bool emitFiles(const QJsonObject &project, QMap<QString, QByteArray> &files, QString &notes, QString *error) {
    const auto points = dataPoints(project);
    auto events = eventNames(project);
    events << QStringLiteral("page_enter") << QStringLiteral("page_leave");
    QByteArray header = "/* The data points and events of this UI, for the firmware at the other end\n"
                        "   of the link. It needs no LVGL and nothing else of the export: copy it\n"
                        "   there. Every export writes it again.\n"
                        "\n"
                        "   STUDIO_CODE_<ID>    the number a link uses for a data point. It stays the\n"
                        "                       same when data points are added, removed or moved.\n"
                        "   STUDIO_MIN_<ID>, STUDIO_MAX_<ID>\n"
                        "                       the range of a whole number, both ends included.\n"
                        "   STUDIO_BYTES_<ID>   the bytes of UTF-8 a text holds, without a terminator.\n"
                        "   STUDIO_EVENTID_<NAME>\n"
                        "                       the number of an event. Events are numbered in the\n"
                        "                       order of their names, so these numbers change when\n"
                        "                       an event is added, removed or renamed.\n"
                        "\n"
                        "   The value of page_enter and page_leave is the number of the page: a\n"
                        "   studio_page_t of firmware/studio_page_ids.h, which needs no LVGL either.\n"
                        "   Pages are numbered in the order of the design. */\n"
                        "#ifndef STUDIO_DICTIONARY_H\n#define STUDIO_DICTIONARY_H\n\n";
    // A spreadsheet takes the file for the local code page without the mark.
    QString csv = QStringLiteral("\uFEFF类别,标识,编号,枚举值,类型,最小值,最大值,文本字节数,名称\n");
    QJsonArray data, reports;
    QStringList bare;
    int coded = 0, line = 0;
    for (int index = 0; index < points.size(); ++index) {
        const auto &point = points.at(index);
        const auto id = macro(point.id);
        const bool text = point.type == "text", flag = point.type == "bool";
        QJsonObject row{{"name", point.id}, {"index", index}, {"type", point.type}, {"title", point.name}};
        header += "/* " + point.id.toLatin1() + ": " +
                  (text                   ? "text"
                   : point.type == "rows" ? "row count"
                   : flag                 ? "0 or 1"
                                          : "whole number") +
                  (point.code ? "" : ". No code: by name only") + " */\n";
        if (point.code) {
            header += "#define STUDIO_CODE_" + id + " " + QByteArray::number(point.code) + "\n";
            row["code"] = point.code;
            ++coded;
        } else if (!point.builtin) {
            bare.append(point.id);
        }
        if (text) {
            header += "#define STUDIO_BYTES_" + id + " " + QByteArray::number(point.length) + "\n";
            row["bytes"] = point.length;
        } else {
            if (!flag)
                header += "#define STUDIO_MIN_" + id + " " + constant(point.minimum) +
                          "\n#define STUDIO_MAX_" + id + " " + constant(point.maximum) + "\n";
            if (point.type == "rows") {
                row["bytes"] = point.length;
                header += "#define STUDIO_ROW_BYTES_" + id + " " + QByteArray::number(point.length) + "\n";
            }
            row["minimum"] = point.minimum;
            row["maximum"] = point.maximum;
        }
        csv += QStringList{QStringLiteral("数据点"),
                           point.id,
                           point.code ? QString::number(point.code) : QString(),
                           QString::number(index),
                           text                   ? QStringLiteral("文本")
                           : point.type == "rows" ? QStringLiteral("按需列表")
                           : flag                 ? QStringLiteral("开关")
                                                  : QStringLiteral("整数"),
                           text ? QString() : QString::number(point.minimum),
                           text ? QString() : QString::number(point.maximum),
                           text || point.type == "rows" ? QString::number(point.length) : QString(),
                           cell(point.name)}
                   .join(',') +
               '\n';
        data.append(row);
        // "-2147483648" is the longest number.
        line = qMax(line, int(point.id.size()) + 1 + (text ? point.length : 11));
    }
    header += "\n/* Events */\n";
    for (int index = 0; index < events.size(); ++index) {
        const auto &name = events.at(index);
        header += "#define STUDIO_EVENTID_" + macro(name) + " " + QByteArray::number(index) + "\n";
        csv += QStringLiteral("事件,") + name + ",," + QString::number(index) + QStringLiteral(",,,,,\n");
        reports.append(QJsonObject{{"name", name}, {"index", index}});
    }
    // What page_enter and page_leave carry: the place of a page in the design.
    // A page ID is free text.
    QJsonArray pages;
    const auto designed = project["pages"].toArray();
    for (int index = 0; index < designed.size(); ++index) {
        const auto page = designed.at(index).toObject();
        const auto id = page["id"].toString(), title = page["name"].toString();
        csv += QStringLiteral("页面,") + cell(id) + ",," + QString::number(index) + QStringLiteral(",,,,,") +
               cell(title) + '\n';
        pages.append(QJsonObject{{"name", id}, {"index", index}, {"title", title}});
    }
    const auto names = fileNames();
    files.insert(names.at(0), csv.toUtf8());
    files.insert(names.at(1), header + "\n#endif\n");
    files.insert(
        names.at(2),
        QJsonDocument(QJsonObject{{"format", 1}, {"data", data}, {"events", reports}, {"pages", pages}})
            .toJson());
    if (!firmware::render("examples/bridge.h.in", {}, files["firmware/examples/bridge.h"], error) ||
        !firmware::render("examples/bridge_text.c.in", {{"@LINE@", QByteArray::number(line)}},
                          files["firmware/examples/bridge_text.c"], error) ||
        !firmware::render("examples/bridge_binary.c.in", {}, files["firmware/examples/bridge_binary.c"],
                          error))
        return false;
    notes = dictionaryNotes(coded, bare);
    return true;
}
} // namespace studio::dictionary
