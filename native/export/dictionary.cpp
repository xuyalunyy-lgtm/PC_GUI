#include "dictionary.h"
#include "c_literals.h"
#include "scene.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <limits>

namespace studio::dictionary {
namespace {
// ---- examples/bridge*: a link in front of the dictionary functions ----
const char *const bridgeHeader = R"(/* What the two bridge examples share: bridge_text.c and bridge_binary.c.
 * Each puts a link in front of the data dictionary of studio_ui.h and knows
 * nothing about the link itself: you hand it the bytes that arrive, and it
 * hands you the bytes to send. Use one of them, or both on two links. */
#ifndef STUDIO_BRIDGE_EXAMPLE_H
#define STUDIO_BRIDGE_EXAMPLE_H

#include <stddef.h>
#include "studio_ui.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Hands bytes to the link. It is called in the UI thread while an event is
   handled: queue the bytes and return, do not wait for the link. */
typedef void (*bridge_send_t)(void *context, const uint8_t *bytes, size_t size);

/* Events out. Both start functions register with studio_on_any, which has
   one slot: the bridge started last gets the events. UI thread, before
   studio_start as well. Data in needs no start. */
studio_status_t bridge_text_start(bridge_send_t send, void *context);
studio_status_t bridge_binary_start(bridge_send_t send, void *context);

/* Data in. Takes the bytes as they arrive, in pieces of any size, and
   applies every complete line or frame. Returns how many it refused. For
   one task at a time, under the rules of studio_data_set: see
   studio_port_t.lock. */
unsigned bridge_text_feed(const uint8_t *bytes, size_t size);
unsigned bridge_binary_feed(const uint8_t *bytes, size_t size);

#ifdef __cplusplus
}
#endif
#endif
)";

const char *const bridgeText = R"(/* Bridge example: data points in and events out as lines of text, over any
 * stream of bytes. A UART to another MCU, a BLE characteristic, the body of
 * an HTTP request, a socket: nothing here knows which.
 *
 *   in    name=value          one line per data point
 *   out   event name=value    one line per event
 *
 * A line ends with LF, and CR is ignored. The names are the IDs of the
 * design, listed in studio_dictionary.csv beside the firmware directory. A
 * value is what studio_data_set_from_text takes: a decimal number, also
 * true, false, on or off for a switch, the text itself for a text. A
 * backslash takes the next character as it is, except that \n, \r and \t
 * stand for a line feed, a carriage return and a tab: the rows of a list or
 * a table travel on one line. The text of an event is written the same way.
 * The value of page_enter and page_leave is the number of the page, as
 * studio_dictionary.csv lists it: pages are numbered in the order of the
 * design.
 *
 * A line that does not parse, names no data point or carries a value that
 * its data point refuses is dropped and counted, and the next line is read
 * as usual. An empty line is skipped. A stream that ends without LF, such
 * as the body of an HTTP request, needs one more "\n" fed after it.
 *
 * No malloc and no printf. An example to copy from. Every export writes it
 * again. */
#include "examples/bridge.h"
#include <string.h>

/* The longest line this design can need: the longest name, '=' and the
   longest value. A longer line is dropped as a whole. */
#ifndef BRIDGE_LINE_BYTES
#define BRIDGE_LINE_BYTES @LINE@
#endif

static char text_line[BRIDGE_LINE_BYTES + 1];
static size_t text_length;
static bool text_escape, text_bad;

static bridge_send_t text_send;
static void *text_context;
/* A line of up to this many bytes is sent in one piece. */
static char text_out[64];
static size_t text_used;

/* ---- Data in ---- */

static bool text_apply(char *line)
{
    char *value = strchr(line, '=');
    if (!value) return false;
    *value++ = '\0';
    const studio_data_t id = studio_data_find(line);
    return id != STUDIO_DATA_COUNT && studio_data_set_from_text(id, value) == STUDIO_OK;
}

unsigned bridge_text_feed(const uint8_t *bytes, size_t size)
{
    unsigned refused = 0;
    for (size_t i = 0; i < size; ++i) {
        char c = (char)bytes[i];
        if (c == '\n') {
            text_line[text_length] = '\0';
            if (text_bad || text_escape || (text_length && !text_apply(text_line))) ++refused;
            text_length = 0;
            text_escape = text_bad = false;
            continue;
        }
        if (c == '\r') continue;
        if (text_escape) {
            text_escape = false;
            c = c == 'n' ? '\n' : c == 'r' ? '\r' : c == 't' ? '\t' : c;
        } else if (c == '\\') {
            text_escape = true;
            continue;
        }
        /* A byte that ends a C string, or one more than a line holds. */
        if (!c || text_length == BRIDGE_LINE_BYTES) text_bad = true;
        else text_line[text_length++] = c;
    }
    return refused;
}

/* ---- Events out ---- */

static void text_flush(void)
{
    if (text_used && text_send) text_send(text_context, (const uint8_t *)text_out, text_used);
    text_used = 0;
}

static void text_put(char c)
{
    if (text_used == sizeof text_out) text_flush();
    text_out[text_used++] = c;
}

static void text_write(const char *text)
{
    while (*text) text_put(*text++);
}

/* A line break inside the text would end the line. */
static void text_escaped(const char *text)
{
    for (; *text; ++text) {
        const char c = *text;
        const char mark = c == '\n' ? 'n' : c == '\r' ? 'r' : c == '\t' ? 't' : c == '\\' ? '\\' : '\0';
        if (mark) text_put('\\');
        text_put(mark ? mark : c);
    }
}

static void text_number(int32_t value)
{
    char digits[10];
    size_t count = 0;
    /* As an unsigned number: INT32_MIN has no positive counterpart. */
    uint32_t rest = value < 0 ? 0u - (uint32_t)value : (uint32_t)value;
    if (value < 0) text_put('-');
    do {
        digits[count++] = (char)('0' + rest % 10u);
        rest /= 10u;
    } while (rest);
    while (count) text_put(digits[--count]);
}

static void text_event(void *context, const studio_event_t *event)
{
    const char *name = studio_event_name(event->id);
    (void)context;
    /* A slider that is still held reports again when it is let go. Remove
       the test to follow it while it moves. */
    if (!name || event->held) return;
    text_write("event ");
    text_write(name);
    text_put('=');
    if (event->text) text_escaped(event->text);
    else text_number(event->value);
    text_put('\n');
    text_flush();
}

studio_status_t bridge_text_start(bridge_send_t send, void *context)
{
    text_send = send;
    text_context = context;
    return studio_on_any(text_event, NULL);
}
)";

const char *const bridgeBinary = R"(/* Bridge example: data points in and events out as frames of eight bytes,
 * addressed by number. For a link where every byte counts or the other end
 * is a small MCU: a UART, SPI, CAN, a BLE characteristic.
 *
 *   byte 0      0xA5
 *   byte 1, 2   in: the code of a data point. out: the number of an event.
 *               Low byte first.
 *   byte 3-6    the value, a signed 32-bit number, low byte first
 *   byte 7      the low byte of the sum of bytes 0 to 6
 *
 * The codes and the event numbers are in studio_dictionary.h beside the
 * firmware directory. It needs no LVGL: the firmware at the other end can
 * include it. A code stays with its data point when the design changes. An
 * event number does not: rebuild the other end when the events change.
 *
 * A whole number or a switch fits a frame. A text does not: a frame for a
 * text data point is refused, and an entered text is reported by its
 * length. Use bridge_text.c for those, or a frame of your own.
 *
 * A frame with a wrong sum, an unknown code or a value outside the range of
 * its data point is dropped and counted. After a damaged frame the reader
 * goes on from the next 0xA5, and counts that frame once.
 *
 * The value of page_enter and page_leave is the number of the page: a
 * studio_page_t of studio_page_ids.h, which needs no LVGL either. Pages are
 * numbered in the order of the design.
 *
 * No malloc and no printf. An example to copy from. Every export writes it
 * again. */
#include "examples/bridge.h"
#include <string.h>

#define BRIDGE_FRAME_BYTES 8
#define BRIDGE_FRAME_MARK 0xA5

static uint8_t binary_frame[BRIDGE_FRAME_BYTES];
static size_t binary_have;
/* How many of those bytes are of a frame that is counted as refused. */
static size_t binary_counted;
static bridge_send_t binary_send;
static void *binary_context;

static uint8_t binary_sum(const uint8_t *frame)
{
    unsigned sum = 0;
    for (size_t i = 0; i + 1 < BRIDGE_FRAME_BYTES; ++i) sum += frame[i];
    return (uint8_t)(sum & 0xFFu);
}

/* ---- Data in ---- */

static bool binary_apply(const uint8_t *frame)
{
    const uint16_t code = (uint16_t)((unsigned)frame[1] | (unsigned)frame[2] << 8);
    const uint32_t bits = (uint32_t)frame[3] | (uint32_t)frame[4] << 8 | (uint32_t)frame[5] << 16 |
                          (uint32_t)frame[6] << 24;
    /* Two's complement, whatever the compiler makes of a cast. */
    const int32_t value = bits < 0x80000000u ? (int32_t)bits : (int32_t)(bits - 0x80000000u) + INT32_MIN;
    /* What the other end got wrong is refused here: studio_data_set takes an
       unknown data point or a text for a mistake of its caller, and with
       diagnostics reports a fault. A value outside the range is its to refuse. */
    const studio_data_t id = studio_data_from_code(code);
    const studio_data_info_t *info = studio_data_info(id);
    if (!info || info->type == STUDIO_TYPE_TEXT) return false;
    return studio_data_set(id, value) == STUDIO_OK;
}

unsigned bridge_binary_feed(const uint8_t *bytes, size_t size)
{
    unsigned refused = 0;
    for (size_t i = 0; i < size; ++i) {
        binary_frame[binary_have++] = bytes[i];
        /* Skip what comes before a frame. */
        if (binary_frame[0] != BRIDGE_FRAME_MARK) {
            binary_have = 0;
            continue;
        }
        if (binary_have < BRIDGE_FRAME_BYTES) continue;
        if (binary_sum(binary_frame) == binary_frame[BRIDGE_FRAME_BYTES - 1]) {
            if (!binary_apply(binary_frame)) ++refused;
            binary_have = binary_counted = 0;
            continue;
        }
        /* Not a frame, or a damaged one: go on from the next mark in it.
           What starts at a mark inside a counted frame is not one more. */
        if (!binary_counted) {
            ++refused;
            binary_counted = BRIDGE_FRAME_BYTES;
        }
        size_t next = 1;
        while (next < BRIDGE_FRAME_BYTES && binary_frame[next] != BRIDGE_FRAME_MARK) ++next;
        binary_have = BRIDGE_FRAME_BYTES - next;
        binary_counted = binary_counted > next ? binary_counted - next : 0;
        memmove(binary_frame, binary_frame + next, binary_have);
    }
    return refused;
}

/* ---- Events out ---- */

static void binary_event(void *context, const studio_event_t *event)
{
    uint8_t frame[BRIDGE_FRAME_BYTES];
    const unsigned id = (unsigned)event->id;
    const uint32_t bits = (uint32_t)event->value;
    (void)context;
    /* A slider that is still held reports again when it is let go. Remove
       the test to follow it while it moves. */
    if (event->held || !binary_send) return;
    frame[0] = BRIDGE_FRAME_MARK;
    frame[1] = (uint8_t)(id & 0xFFu);
    frame[2] = (uint8_t)(id >> 8 & 0xFFu);
    frame[3] = (uint8_t)(bits & 0xFFu);
    frame[4] = (uint8_t)(bits >> 8 & 0xFFu);
    frame[5] = (uint8_t)(bits >> 16 & 0xFFu);
    frame[6] = (uint8_t)(bits >> 24 & 0xFFu);
    frame[7] = binary_sum(frame);
    binary_send(binary_context, frame, sizeof frame);
}

studio_status_t bridge_binary_start(bridge_send_t send, void *context)
{
    binary_send = send;
    binary_context = context;
    return studio_on_any(binary_event, NULL);
}
)";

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

QByteArray api() {
    return "\n/* ---- Data dictionary -----------------------------------------------------\n"
           "   For a link that names a data point or gives its number: a serial line,\n"
           "   BLE, HTTP, another MCU. The enumerators of studio_data_t follow the order\n"
           "   of the design and move when it is edited. A code is given to a data\n"
           "   point in the editor and stays with it: send names or codes, never\n"
           "   enumerators. The tables are constant. The four lookups work in any\n"
           "   thread, before studio_start as well. */\n"
           "enum { STUDIO_TYPE_INT, STUDIO_TYPE_BOOL, STUDIO_TYPE_TEXT };\n"
           "typedef struct {\n"
           "    const char *name; /* the ID of the design */\n"
           "    uint16_t code;    /* 1 to 65535, or 0: the design gives it none */\n"
           "    uint8_t type;     /* STUDIO_TYPE_INT, _BOOL or _TEXT */\n"
           "    /* A whole number: its range, both ends included. A switch: 0 and 1.\n"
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

QString emitFiles(const QJsonObject &project, QMap<QString, QByteArray> &files) {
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
                  (text   ? "text"
                   : point.type == "rows" ? "row count"
                   : flag ? "0 or 1"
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
                           text   ? QStringLiteral("文本")
                           : point.type == "rows" ? QStringLiteral("按需列表")
                           : flag ? QStringLiteral("开关")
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
    files.insert("firmware/examples/bridge.h", bridgeHeader);
    files.insert("firmware/examples/bridge_text.c",
                 QByteArray(bridgeText).replace("@LINE@", QByteArray::number(line)));
    files.insert("firmware/examples/bridge_binary.c", bridgeBinary);

    QString notes = QStringLiteral(
        "\n## 数据字典\n\n"
        "本工程开启了“导出数据字典”。数据从哪条链路来都用同一组函数，按标识或编号找到数据点，"
        "不需要知道枚举值：\n\n"
        "- studio_data_find(\"标识\") 和 studio_data_from_code(编号) 返回数据点，找不到时返回 "
        "STUDIO_DATA_COUNT。studio_data_info 给出标识、编号、类型和范围，studio_event_name 给出事件名称。\n"
        "- studio_data_set_from_text(数据点, \"文本\") 把以文本形式收到的值写入：整数和开关是十进制数，"
        "开关另可用 true、false、on、off，文本数据点原样写入。格式不对或超出范围返回 STUDIO_INVALID。\n"
        "- 枚举值跟随设计里的顺序，增删或移动数据点后会变。编号在“管理数据点…”里填写，"
        "不改就不会变：链路上只传标识或编号。\n\n"
        "与 firmware 目录并列的三个文件交给链路另一端，不加入本机固件：\n\n"
        "- studio_dictionary.csv：数据点、事件和页面清单，可用表格软件打开。\n"
        "- studio_dictionary.json：同样的内容，供脚本和上位机程序读取。\n"
        "- studio_dictionary.h：不依赖 LVGL 的头文件，另一颗 MCU 的固件可以直接包含。"
        "STUDIO_CODE_<标识> 是编号，STUDIO_MIN_、STUDIO_MAX_ 是整数的范围，STUDIO_BYTES_ "
        "是文本的字节数，STUDIO_EVENTID_<事件> 是事件序号。\n\n");
    notes += QStringLiteral("本工程有 %1 个数据点带编号。").arg(coded);
    if (!bare.isEmpty())
        notes += QStringLiteral("没有编号的 %1 个只能按标识访问：%2%3。")
                     .arg(bare.size())
                     .arg(bare.mid(0, 8).join(QStringLiteral("、")),
                          bare.size() > 8 ? QStringLiteral(" 等") : QString());
    notes += QStringLiteral(
        "temperature、alarm、door 三个内置数据点没有编号。事件序号按事件名称排序，"
        "增删事件后会变，链路另一端要用新的 studio_dictionary.h 重新编译。"
        "page_enter、page_leave 两个事件的值是页面序号，按设计里的页面顺序排列，增删或移动页面后会变："
        "清单里列出了每个页面的序号，对端固件可以直接包含 firmware/studio_page_ids.h，它同样不依赖 LVGL。\n\n"
        "examples/bridge_text.c（文本行）和 examples/bridge_binary.c（8 字节定长帧）是与链路无关的示例，"
        "声明在 examples/bridge.h，不在 ui_sources 里：用哪一个，就把那个 .c 文件加入固件工程。"
        "把收到的字节交给 bridge_text_feed 或 bridge_binary_feed，"
        "事件经 bridge_text_start 或 bridge_binary_start 登记的发送函数送出：\n\n"
        "- HTTP：在请求处理函数里把请求体交给 bridge_text_feed，每行一条“标识=值”，末尾补一个换行。"
        "返回值是被拒绝的行数，可据此回 200 或 400。事件行在发送函数里先存起来，"
        "等客户端来取，或经 WebSocket、SSE 推送。\n"
        "- BLE：在写特征值的回调里把收到的字节交给 bridge_binary_feed，在发送函数里用通知发出事件帧。"
        "一帧 8 字节，默认 MTU 下不用分包。也可以用 bridge_text_feed 收发文本行。\n"
        "- 串口（另一颗 MCU）：在接收任务里把收到的字节交给 bridge_binary_feed 或 "
        "bridge_text_feed，发送函数把字节放进发送队列。对端固件包含 studio_dictionary.h，"
        "用 STUDIO_CODE_ 填帧。\n"
        "- 同一颗芯片上的代码不需要字典，直接调用 studio_data_set(STUDIO_DATA_<标识>, 值)。\n\n"
        "feed 函数同一时间只由一个任务调用，并遵守 studio_data_set 的线程规则："
        "studio_port_t.lock 用关中断实现时才可以在接收中断里调用。"
        "发送函数在 UI 线程里被调用，只做入队，不要等待链路。"
        "三个字典文件每次导出都会重写，请不要直接修改。\n");
    return notes;
}
} // namespace studio::dictionary
