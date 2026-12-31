#include "exporter.h"
#include "fixture.h"
#include "scene.h"

#include <QGuiApplication>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QRegularExpression>
#include <cstdio>
#include <cstdlib>
#include <limits>

static void check(bool ok, const QString &message) {
    if (ok)
        return;
    std::fprintf(stderr, "%s\n", qUtf8Printable(message));
    std::exit(1);
}

// Data points of every type, each bound property, and each control that
// reports what the user does. data_check.c runs against this project.
static QJsonObject project(const QString &version) {
    auto root = QJsonDocument::fromJson(R"(
    {"format":1,"width":320,"height":240,"initialPage":"home","keepParents":1,
     "data":[
      {"id":"speed","name":"Speed","type":"int","min":0,"max":2000},
      {"id":"level","type":"int","min":0,"max":100},
      {"id":"power","type":"bool"},
      {"id":"title","type":"text","length":12},
      {"id":"mode","type":"int","min":-5,"max":9},
      {"id":"rows","type":"text","length":64},
      {"id":"cells","type":"text","length":64},
      {"id":"series","type":"text","length":40},
      {"id":"text_bytes","type":"int"},
      {"id":"mask_bytes","type":"int"},
      {"id":"offset","type":"int","min":-200,"max":10}
     ],
     "pages":[
      {"id":"home","widgets":[
       {"id":"reading","type":"label","w":200,"h":20,"text":"design","textSignal":"speed",
        "textFormat":"v {} km/h","textDecimals":1},
       {"id":"name","type":"label","w":200,"h":20,"y":20,"text":"","textSignal":"title"},
       {"id":"gauge","type":"bar","w":100,"h":10,"y":40,"value":5,"valueSignal":"level"},
       {"id":"volume","type":"slider","w":100,"h":10,"y":55,"value":6,"valueSignal":"level","event":"volume"},
       {"id":"toggle","type":"switch","w":40,"h":20,"y":70,"valueSignal":"power","event":"power"},
       {"id":"choice","type":"dropdown","w":80,"h":24,"y":95,"text":"A\nB\nC","valueSignal":"mode",
        "event":"mode"},
       {"id":"go","type":"button","w":60,"h":24,"y":125,"text":"go","action":"push","target":"child",
        "event":"go"},
       {"id":"panel","type":"box","w":20,"h":20,"x":200,"visibleSignal":"speed"},
       {"id":"input","type":"textarea","w":100,"h":30,"y":150,"text":"","event":"entered"},
       {"id":"menu","type":"list","w":100,"h":50,"x":210,"y":30,"text":"One\nTwo","event":"picked"},
       {"id":"temp","type":"label","w":100,"h":20,"x":210,"y":90,"text":"--","textSignal":"temperature"},
       {"id":"dial","type":"arc","w":40,"h":40,"x":210,"y":120,"value":7,"valueSignal":"level",
        "event":"volume"},
       {"id":"wheel","type":"roller","w":60,"h":60,"x":255,"y":120,"text":"X\nY\nZ","valueSignal":"mode"},
       {"id":"lamp","type":"led","w":16,"h":16,"x":230,"valueSignal":"level"},
       {"id":"amount","type":"spinbox","w":80,"h":30,"y":185,"value":8,"valueSignal":"level",
        "event":"amount"},
       {"id":"check","type":"checkbox","w":80,"h":20,"x":100,"y":185,"text":"on","valueSignal":"power",
        "event":"power"},
       {"id":"ping","type":"button","w":40,"h":20,"x":100,"y":125,"text":"p","event":"ping"}
      ]},
      {"id":"child","widgets":[
       {"id":"reading","type":"label","w":200,"h":20,"text":"child","textSignal":"speed"},
       {"id":"back","type":"button","w":60,"h":24,"y":30,"text":"back","action":"back"},
       {"id":"shown","type":"box","w":20,"h":20,"x":200,"visibleSignal":"power","initialHidden":true}
      ]},
      {"id":"live","widgets":[
       {"id":"feed","type":"list","w":100,"h":100,"text":"One\nTwo","textSignal":"rows","event":"picked"},
       {"id":"grid","type":"table","w":120,"h":100,"x":100,"text":"a\tb\nc","textSignal":"cells"},
       {"id":"trend","type":"chart","w":100,"h":60,"x":220,"text":"10,20,30","textSignal":"series"},
       {"id":"needle","type":"meter","w":100,"h":100,"y":120,"value":5,"valueSignal":"level"},
       {"id":"ring","type":"scale","w":100,"h":100,"x":110,"y":120,"value":5,"valueSignal":"level"}
      ]}
     ]})")
                    .object();
    check(!root.isEmpty(), "Fixture is not JSON");
    root["lvgl"] = version;
    return root;
}

// ---- The data dictionary ----

static QByteArray fileBytes(const QString &path) {
    QFile file(path);
    check(file.open(QIODevice::ReadOnly), "Missing " + path);
    return file.readAll();
}

// The files of a delivery with their hashes, without the notes: those say
// what an export changed, which depends on the export before it.
static QJsonObject delivered(const QString &dir) {
    auto files =
        QJsonDocument::fromJson(fileBytes(dir + "/.studio-export.json")).object().value("files").toObject();
    check(files.contains("firmware/studio_ui.h") && files.contains("更新清单.md"),
          "Delivery record of " + dir);
    files.remove("更新清单.md");
    return files;
}

// Codes in no order and with gaps, data points without one, and data points
// named after what the dictionary adds: its functions, its constants and the
// macros of studio_dictionary.h. dictionary_check.c runs against the export.
// Returns the project that was exported with the dictionary.
static QJsonObject dictionaryChecks(const QJsonObject &base, const QString &root, const QString &font) {
    const QHash<QString, int> codes{{"speed", 10}, {"level", 11},     {"power", 12},
                                    {"title", 20}, {"mode", 65535},   {"rows", 300},
                                    {"series", 7}, {"mask_bytes", 1}, {"offset", 2}};
    QJsonArray coded, uncoded;
    for (const auto item : base["data"].toArray()) {
        auto row = item.toObject();
        uncoded.append(row);
        const auto code = codes.constFind(row.value("id").toString());
        if (code != codes.cend())
            row["code"] = code.value();
        coded.append(row);
    }
    // The titles: what a spreadsheet would split, or take for a formula.
    const QList<QJsonObject> extras{
        {{"id", "info"}, {"type", "int"}, {"code", 100}, {"name", "信息, \"引号\""}},
        {{"id", "find"}, {"type", "bool"}, {"code", 101}, {"name", "=1+1"}},
        {{"id", "from_code"}, {"type", "text"}, {"length", 8}, {"code", 102}},
        {{"id", "set_from_text"},
         {"type", "int"},
         {"min", std::numeric_limits<int>::min()},
         {"max", std::numeric_limits<int>::max()},
         {"code", 103}},
        {{"id", "code"}, {"type", "int"}, {"code", 104}},
        {{"id", "min"}, {"type", "int"}},
        {{"id", "max"}, {"type", "int"}},
        {{"id", "bytes"}, {"type", "text"}, {"length", 5}},
        {{"id", "type_int"}, {"type", "bool"}}};
    for (auto row : extras) {
        coded.append(row);
        row.remove("code");
        uncoded.append(row);
    }
    const QString on = root, off = root + "-off";
    QString error;

    // Without the switch a code changes nothing: not one byte of any file.
    auto project = base;
    project["data"] = uncoded;
    // Titles of two pages, for the lists: no file of the firmware has them.
    {
        auto pages = project["pages"].toArray();
        auto first = pages.at(0).toObject(), last = pages.at(2).toObject();
        first["name"] = "首页";
        last["name"] = "实时, \"数据\"";
        pages[0] = first;
        pages[2] = last;
        project["pages"] = pages;
    }
    check(studio::exportFirmware(project, off, &error, font), error);
    const auto plain = delivered(off);
    project["data"] = coded;
    project["dictionary"] = false;
    check(studio::exportFirmware(project, off, &error, font), error);
    check(delivered(off) == plain, "Codes changed the export of a project without the dictionary");
    for (const auto &name : plain.keys())
        check(!name.contains("dictionary") && !name.contains("bridge"),
              "Delivered without the switch: " + name);
    const QStringList beside{"studio_dictionary.csv", "studio_dictionary.h", "studio_dictionary.json"};
    for (const auto &name : beside)
        check(!QFile::exists(off + "/" + name), "Written without the switch: " + name);
    check(!fileBytes(off + "/更新清单.md").contains("字典"), "Notes of a project without the dictionary");

    // With it: seven files more, and four that differ.
    project["dictionary"] = true;
    check(studio::exportFirmware(project, on, &error, font), error);
    const auto named = delivered(on);
    QStringList added, changed;
    for (auto it = named.begin(); it != named.end(); ++it) {
        if (!plain.contains(it.key()))
            added.append(it.key());
        else if (plain.value(it.key()) != it.value())
            changed.append(it.key());
    }
    for (const auto &name : plain.keys())
        check(named.contains(name), "The dictionary removed " + name);
    QStringList more{"firmware/core/studio_dictionary.c",
                     "firmware/examples/bridge.h",
                     "firmware/examples/bridge_binary.c",
                     "firmware/examples/bridge_text.c",
                     "studio_dictionary.csv",
                     "studio_dictionary.h",
                     "studio_dictionary.json"};
    QStringList other{"firmware/studio_ui.h", "firmware/studio_ui_all.c", "firmware/ui_sources.cmake",
                      "firmware/ui_sources.txt"};
    added.sort();
    changed.sort();
    more.sort();
    other.sort();
    check(added == more, "Files the dictionary adds: " + added.join(' '));
    check(changed == other, "Files the dictionary changes: " + changed.join(' '));
    check(studio::exportFirmware(project, on, &error, font), "Second export with the dictionary: " + error);
    check(delivered(on) == named, "The dictionary is not the same on the second export");

    // studio_ui.h gains one block of declarations and nothing else.
    const auto header = fileBytes(on + "/firmware/studio_ui.h");
    const auto from = header.indexOf("\n/* ---- Data dictionary"),
               to = header.indexOf("/* ---- UI thread only.");
    check(from > 0 && to > from &&
              header.left(from) + "\n" + header.mid(to) == fileBytes(off + "/firmware/studio_ui.h"),
          "studio_ui.h differs by more than the dictionary");
    for (const auto *declaration :
         {"enum { STUDIO_TYPE_INT, STUDIO_TYPE_BOOL, STUDIO_TYPE_TEXT };\n", "} studio_data_info_t;\n",
          "const studio_data_info_t *studio_data_info(studio_data_t id);\n",
          "studio_data_t studio_data_find(const char *name);\n",
          "studio_data_t studio_data_from_code(uint16_t code);\n",
          "const char *studio_event_name(studio_event_id_t id);\n",
          "studio_status_t studio_data_set_from_text(studio_data_t id, const char *text);\n"})
        check(header.mid(from, to - from).contains(declaration), QString("Not declared: ") + declaration);
    // The tables: every data point and every event, in the order of the enumerators.
    const auto sources = fixtureBytes(on);
    check(sources.contains("static const studio_data_info_t dictionary_data[STUDIO_DATA_COUNT] = {\n"
                           "    {\"temperature\", 0, STUDIO_TYPE_INT, INT32_MIN, 2147483647},\n"
                           "    {\"alarm\", 0, STUDIO_TYPE_BOOL, 0, 1},\n"
                           "    {\"door\", 0, STUDIO_TYPE_BOOL, 0, 1},\n"
                           "    {\"speed\", 10, STUDIO_TYPE_INT, 0, 2000},\n"
                           "    {\"level\", 11, STUDIO_TYPE_INT, 0, 100},\n"
                           "    {\"power\", 12, STUDIO_TYPE_BOOL, 0, 1},\n"
                           "    {\"title\", 20, STUDIO_TYPE_TEXT, 0, 12},\n"
                           "    {\"mode\", 65535, STUDIO_TYPE_INT, -5, 9},\n"
                           "    {\"rows\", 300, STUDIO_TYPE_TEXT, 0, 64},\n"
                           "    {\"cells\", 0, STUDIO_TYPE_TEXT, 0, 64},\n") &&
              sources.contains("    {\"set_from_text\", 103, STUDIO_TYPE_INT, INT32_MIN, 2147483647},\n") &&
              sources.contains("    {\"type_int\", 0, STUDIO_TYPE_BOOL, 0, 1},\n};\n"),
          "Table of the data points");
    check(sources.contains("static const char *const dictionary_events[STUDIO_EVENT_COUNT] = {\n"
                           "    \"amount\",\n    \"entered\",\n    \"go\",\n    \"mode\",\n    \"picked\",\n"
                           "    \"ping\",\n    \"power\",\n    \"volume\",\n    \"page_enter\",\n"
                           "    \"page_leave\",\n};\n"),
          "Table of the events");
    const auto unity = fileBytes(on + "/firmware/studio_ui_all.c");
    check(unity.contains("#include \"core/studio_dictionary.c\"\n") && !unity.contains("bridge") &&
              !fileBytes(on + "/firmware/ui_sources.txt").contains("bridge"),
          "The dictionary is in the build lists and the examples are not");
    // The longest line: "cells=" and its 64 bytes.
    check(fileBytes(on + "/firmware/examples/bridge_text.c").contains("#define BRIDGE_LINE_BYTES 70\n"),
          "Line buffer of the text bridge");

    // The header for the other end: the codes of the project and nothing of LVGL.
    const auto codeHeader = fileBytes(on + "/studio_dictionary.h");
    check(codeHeader.contains(
              "#ifndef STUDIO_DICTIONARY_H\n#define STUDIO_DICTIONARY_H\n\n"
              "/* temperature: whole number. No code: by name only */\n"
              "#define STUDIO_MIN_TEMPERATURE (-2147483647 - 1)\n"
              "#define STUDIO_MAX_TEMPERATURE 2147483647\n"
              "/* alarm: 0 or 1. No code: by name only */\n"
              "/* door: 0 or 1. No code: by name only */\n"
              "/* speed: whole number */\n"
              "#define STUDIO_CODE_SPEED 10\n#define STUDIO_MIN_SPEED 0\n#define STUDIO_MAX_SPEED 2000\n") &&
              codeHeader.contains(
                  "/* power: 0 or 1 */\n#define STUDIO_CODE_POWER 12\n"
                  "/* title: text */\n#define STUDIO_CODE_TITLE 20\n#define STUDIO_BYTES_TITLE 12\n"
                  "/* mode: whole number */\n#define STUDIO_CODE_MODE 65535\n"
                  "#define STUDIO_MIN_MODE (-5)\n#define STUDIO_MAX_MODE 9\n") &&
              codeHeader.contains(
                  "/* cells: text. No code: by name only */\n#define STUDIO_BYTES_CELLS 64\n") &&
              codeHeader.contains(
                  "\n/* Events */\n#define STUDIO_EVENTID_AMOUNT 0\n#define STUDIO_EVENTID_ENTERED 1\n") &&
              codeHeader.endsWith("#define STUDIO_EVENTID_VOLUME 7\n#define STUDIO_EVENTID_PAGE_ENTER 8\n"
                                  "#define STUDIO_EVENTID_PAGE_LEAVE 9\n\n#endif\n") &&
              codeHeader.contains("a\n   studio_page_t of firmware/studio_page_ids.h") &&
              !codeHeader.contains("#include") && !codeHeader.toLower().contains("lv_"),
          "studio_dictionary.h\n" + codeHeader);
    // Every macro there is a prefix of the dictionary and the name of a data
    // point or an event of the project, and no name is defined twice.
    QSet<QString> ids{"temperature", "alarm", "door", "page_enter", "page_leave"}, defined;
    for (const auto row : coded)
        ids.insert(row.toObject().value("id").toString());
    for (const auto &event : studio::eventNames(studio::resolveProject(project, &error)))
        ids.insert(event);
    static const QRegularExpression define("^#define (\\w+)", QRegularExpression::MultilineOption);
    static const QRegularExpression user("\\ASTUDIO_(CODE|MIN|MAX|BYTES|EVENTID)_(\\w+)\\z");
    auto defines = define.globalMatch(QString::fromUtf8(codeHeader));
    while (defines.hasNext()) {
        const auto name = defines.next().captured(1);
        const auto match = user.match(name);
        check(!defined.contains(name) &&
                  (name == "STUDIO_DICTIONARY_H" || ids.contains(match.captured(2).toLower())),
              "Macro of studio_dictionary.h: " + name);
        defined.insert(name);
    }
    // The guard, 14 codes, the ranges of 12 whole numbers, 6 texts, 10 events.
    check(defined.size() == 1 + 14 + 2 * 12 + 6 + 10, "Macros of studio_dictionary.h");
    // No other generated file and no template uses these prefixes: they
    // belong to the names of the project.
    static const QRegularExpression reserved("STUDIO_(CODE|MIN|MAX|BYTES|EVENTID)_");
    QDirIterator generated(on + "/firmware", QDir::Files, QDirIterator::Subdirectories);
    while (generated.hasNext()) {
        const auto path = generated.next();
        check(!reserved.match(QString::fromUtf8(fileBytes(path))).hasMatch(),
              "A name of the dictionary in " + path);
    }
    int templates = 0;
    QDirIterator resources(":/studio/export", QDir::Files, QDirIterator::Subdirectories);
    while (resources.hasNext()) {
        const auto path = resources.next();
        ++templates;
        check(!reserved.match(QString::fromUtf8(fileBytes(path))).hasMatch(),
              "A name of the dictionary in " + path);
    }
    check(templates > 20, "The templates were not looked at");

    // The list for people: one line per data point and per event.
    // The mark in front tells a spreadsheet that the file is UTF-8.
    const auto csv = fileBytes(on + "/studio_dictionary.csv");
    check(csv.startsWith("\xEF\xBB\xBF"
                         "类别,标识,编号,枚举值,类型,最小值,最大值,文本字节数,名称\n"
                         "数据点,temperature,,0,整数,-2147483648,2147483647,,温度\n"
                         "数据点,alarm,,1,开关,0,1,,高温告警\n") &&
              csv.contains("\n数据点,speed,10,3,整数,0,2000,,Speed\n数据点,level,11,4,整数,0,100,,\n"
                           "数据点,power,12,5,开关,0,1,,\n数据点,title,20,6,文本,,,12,\n"
                           "数据点,mode,65535,7,整数,-5,9,,\n") &&
              csv.contains("\n数据点,cells,,9,文本,,,64,\n") &&
              csv.contains("\n数据点,info,100,14,整数,0,100,,\"信息, \"\"引号\"\"\"\n"
                           "数据点,find,101,15,开关,0,1,,'=1+1\n") &&
              csv.contains("\n事件,amount,,0,,,,,\n事件,entered,,1,,,,,\n事件,go,,2,,,,,\n事件,mode,,3,,,,,\n"
                           "事件,picked,,4,,,,,\n事件,ping,,5,,,,,\n事件,power,,6,,,,,\n事件,volume,,7,,,,,\n"
                           "事件,page_enter,,8,,,,,\n事件,page_leave,,9,,,,,\n页面,") &&
              // What page_enter and page_leave carry: the pages in the order of the design.
              csv.endsWith("\n页面,home,,0,,,,,首页\n页面,child,,1,,,,,\n"
                           "页面,live,,2,,,,,\"实时, \"\"数据\"\"\"\n") &&
              csv.count('\n') == 1 + 23 + 10 + 3 && !csv.contains('\r'),
          "studio_dictionary.csv\n" + csv);
    // The same for programs.
    const auto json = QJsonDocument::fromJson(fileBytes(on + "/studio_dictionary.json")).object();
    const auto data = json.value("data").toArray(), events = json.value("events").toArray();
    check(json.value("pages") ==
              QJsonArray{QJsonObject{{"name", "home"}, {"index", 0}, {"title", "首页"}},
                         QJsonObject{{"name", "child"}, {"index", 1}, {"title", ""}},
                         QJsonObject{{"name", "live"}, {"index", 2}, {"title", "实时, \"数据\""}}},
          "Pages of studio_dictionary.json\n" + fileBytes(on + "/studio_dictionary.json"));
    check(json.value("format") == 1 && json.size() == 4 && data.size() == 23 && events.size() == 10 &&
              data.at(3) == QJsonObject{{"name", "speed"},
                                        {"code", 10},
                                        {"index", 3},
                                        {"type", "int"},
                                        {"minimum", 0},
                                        {"maximum", 2000},
                                        {"title", "Speed"}} &&
              data.at(5) == QJsonObject{{"name", "power"},
                                        {"code", 12},
                                        {"index", 5},
                                        {"type", "bool"},
                                        {"minimum", 0},
                                        {"maximum", 1},
                                        {"title", ""}} &&
              data.at(9) ==
                  QJsonObject{
                      {"name", "cells"}, {"index", 9}, {"type", "text"}, {"bytes", 64}, {"title", ""}} &&
              data.at(0) == QJsonObject{{"name", "temperature"},
                                        {"index", 0},
                                        {"type", "int"},
                                        {"minimum", std::numeric_limits<int>::min()},
                                        {"maximum", std::numeric_limits<int>::max()},
                                        {"title", "温度"}} &&
              data.at(14).toObject().value("title") == "信息, \"引号\"" &&
              events.at(0) == QJsonObject{{"name", "amount"}, {"index", 0}} &&
              events.at(9) == QJsonObject{{"name", "page_leave"}, {"index", 9}},
          "studio_dictionary.json\n" + fileBytes(on + "/studio_dictionary.json"));
    // The notes say what the files are for and how each kind of link uses them.
    const auto notes = QString::fromUtf8(fileBytes(on + "/更新清单.md"));
    for (const auto *expected :
         {"\n## 数据字典\n", "  studio_dictionary.csv\n", "  studio_dictionary.h\n",
          "  studio_dictionary.json\n", "  firmware/core/studio_dictionary.c\n",
          "  firmware/examples/bridge_text.c\n",
          "本工程有 14 个数据点带编号。没有编号的 6 "
          "个只能按标识访问：cells、text_bytes、min、max、bytes、type_int。",
          "\n- HTTP：", "\n- BLE：", "\n- 串口", "studio_data_set_from_text", "bridge_binary_feed",
          "声明在 examples/bridge.h", "按标识或编号找到数据点",
          "page_enter、page_leave 两个事件的值是页面序号", "firmware/studio_page_ids.h"})
        check(notes.contains(expected), QString("The notes do not say: ") + expected + "\n" + notes);

    // What a project may not ask for.
    auto reject = [&](const QString &what, const QJsonObject &bad, const QString &word) {
        QString reason;
        check(studio::resolveProject(bad, &reason).isEmpty() && reason.contains(word),
              "Accepted " + what + ": " + reason);
    };
    auto withCode = [&](const QJsonValue &code) {
        auto bad = project;
        auto rows = coded;
        rows.append(QJsonObject{{"id", "late"}, {"type", "bool"}, {"code", code}});
        bad["data"] = rows;
        return bad;
    };
    reject("a code used twice", withCode(300), "数据点 rows 和 late 的编号重复：300");
    reject("the code 0", withCode(0), "编号须为 1 至 65535 的整数");
    reject("the code 65536", withCode(65536), "编号须为 1 至 65535 的整数");
    reject("a negative code", withCode(-1), "编号须为 1 至 65535 的整数");
    reject("a fraction as a code", withCode(1.5), "编号须为 1 至 65535 的整数");
    reject("a text as a code", withCode("7"), "编号须为 1 至 65535 的整数");
    reject("an empty code", withCode(QJsonValue::Null), "编号须为 1 至 65535 的整数");
    check(!studio::resolveProject(withCode(65534), &error).isEmpty(), error);
    for (const auto &value : {QJsonValue(1), QJsonValue("true"), QJsonValue(QJsonValue::Null)}) {
        auto bad = project;
        bad["dictionary"] = value;
        reject("a switch that is no switch", bad, "数据字典开关");
    }
    // The same code is refused whether or not the dictionary is exported.
    auto quiet = withCode(300);
    quiet.remove("dictionary");
    reject("a code used twice without the dictionary", quiet, "编号重复");

    // A project with nothing but the built-in data points: no text, no event
    // of a control. Switching the dictionary on and off adds and removes its
    // files, in the firmware directory and beside it.
    QJsonObject bare{
        {"format", 1},
        {"lvgl", base["lvgl"]},
        {"width", 320},
        {"height", 240},
        {"initialPage", "home"},
        {"pages",
         QJsonArray{QJsonObject{
             {"id", "home"},
             {"widgets", QJsonArray{QJsonObject{
                             {"id", "a"}, {"type", "label"}, {"w", 10}, {"h", 10}, {"text", "a"}}}}}}}};
    // A page ID is free text for the exporter: the lists quote it like a title.
    {
        auto pages = bare["pages"].toArray();
        auto second = pages.at(0).toObject();
        second["id"] = "=Menu, 2";
        second["name"] = "菜单";
        pages.append(second);
        bare["pages"] = pages;
    }
    const auto small = root + "-bare";
    auto present = [&](bool expected) {
        for (const auto &name :
             beside + QStringList{"firmware/core/studio_dictionary.c", "firmware/examples/bridge.h",
                                  "firmware/examples/bridge_text.c", "firmware/examples/bridge_binary.c"})
            check(QFile::exists(small + "/" + name) == expected,
                  (expected ? "Missing " : "Left behind: ") + name);
    };
    // What a run of this test that stopped half way may have left there.
    for (const auto &name : beside)
        QFile::remove(small + "/" + name);
    check(studio::exportFirmware(bare, small, &error, font), error);
    present(false);
    bare["dictionary"] = true;
    check(studio::exportFirmware(bare, small, &error, font), error);
    present(true);
    auto listing = QString::fromUtf8(fileBytes(small + "/更新清单.md"));
    check(
        listing.contains("- 新增  studio_dictionary.csv\n") &&
            listing.contains("- 新增  studio_dictionary.h\n") &&
            listing.contains("- 新增  studio_dictionary.json\n") &&
            listing.contains("- 新增  firmware/core/studio_dictionary.c\n") &&
            listing.contains("本工程有 0 个数据点带编号。temperature、alarm、door 三个内置数据点没有编号。"),
        "Notes of the first export with the dictionary\n" + listing);
    check(
        fileBytes(small + "/firmware/core/studio_dictionary.c")
                .contains("    {\"door\", 0, STUDIO_TYPE_BOOL, 0, 1},\n};\n\n"
                          "static const char *const dictionary_events[STUDIO_EVENT_COUNT] = {\n"
                          "    \"page_enter\",\n    \"page_leave\",\n};\n") &&
            fileBytes(small + "/firmware/examples/bridge_text.c").contains("#define BRIDGE_LINE_BYTES 23\n"),
        "Dictionary of a project without data points of its own");
    check(fileBytes(small + "/studio_dictionary.csv")
                  .endsWith("\n事件,page_enter,,0,,,,,\n事件,page_leave,,1,,,,,\n页面,home,,0,,,,,\n"
                            "页面,\"'=Menu, 2\",,1,,,,,菜单\n") &&
              QJsonDocument::fromJson(fileBytes(small + "/studio_dictionary.json"))
                      .object()
                      .value("pages")
                      .toArray()
                      .at(1) == QJsonObject{{"name", "=Menu, 2"}, {"index", 1}, {"title", "菜单"}},
          "Pages of a project with a free ID\n" + fileBytes(small + "/studio_dictionary.csv"));
    bare.remove("dictionary");
    check(studio::exportFirmware(bare, small, &error, font), error);
    present(false);
    listing = QString::fromUtf8(fileBytes(small + "/更新清单.md"));
    check(listing.contains("- 移除  studio_dictionary.csv\n") &&
              listing.contains("- 移除  studio_dictionary.h\n") &&
              listing.contains("- 移除  studio_dictionary.json\n") &&
              listing.contains("- 移除  firmware/core/studio_dictionary.c（请同步移出固件编译列表）\n") &&
              !listing.contains("## 数据字典"),
          "Notes of the export that drops the dictionary\n" + listing);
    // A file of that name which no export wrote belongs to somebody else.
    bare["dictionary"] = true;
    for (const auto &name : beside) {
        QFile foreign(small + "/" + name);
        check(foreign.open(QIODevice::WriteOnly) && foreign.write("mine") == 4, "Could not write " + name);
        foreign.close();
        check(!studio::exportFirmware(bare, small, &error, font) && error.contains("数据字典文件归属未知") &&
                  error.contains(name) && fileBytes(small + "/" + name) == "mine",
              "Wrote over a foreign " + name + ": " + error);
        check(!QFile::exists(small + "/firmware/core/studio_dictionary.c"),
              "A refused export delivered files");
        check(foreign.remove(), "Could not remove " + name);
    }
    // And one that an export wrote and somebody changed stops the next export.
    check(studio::exportFirmware(bare, small, &error, font), error);
    present(true);
    {
        QFile edited(small + "/studio_dictionary.csv");
        check(edited.open(QIODevice::Append) && edited.write("x") == 1, "Could not change the list");
        edited.close();
        check(!studio::exportFirmware(bare, small, &error, font) && error.contains("studio_dictionary.csv"),
              "Wrote over a changed list: " + error);
        check(edited.remove(), "Could not remove the list");
    }
    check(studio::exportFirmware(bare, small, &error, font), error);
    present(true);

    // Every export target is a delivery of its own, with the dictionary beside
    // its firmware directory. It is the same one: a target changes the screen
    // and the LVGL release, and no data point.
    auto several = bare;
    several["targets"] =
        QJsonArray{QJsonObject{{"name", "half"}, {"width", 160}, {"height", 120}, {"layout", "keep"}},
                   QJsonObject{{"name", "other-lvgl"},
                               {"lvgl", base["lvgl"].toString() == "8.4.0" ? "9.5.0" : "8.4.0"}}};
    const auto each = root + "-targets";
    check(studio::exportTargets(several, each, &error, font), error);
    check(QDir(each).entryList(QDir::Files | QDir::Hidden).isEmpty(), "A dictionary beside the targets");
    for (const auto &target : {"half", "other-lvgl"})
        for (const auto &name :
             beside + QStringList{"firmware/core/studio_dictionary.c", "firmware/examples/bridge_text.c"})
            check(fileBytes(each + "/" + target + "/" + name) == fileBytes(small + "/" + name),
                  QString("Dictionary of target ") + target + ": " + name);
    check(studio::exportTargets(several, each, &error, font), "Second export of the targets: " + error);
    return project;
}

// ---- Every option at once ----

// The project of the dictionary checks with the log, the counters and 4-bit
// glyphs as well. Each option changes the files it changes alone and no
// other, so the three do not get in each other's way. dictionary_check.c runs
// against this export too, there with the part that needs diagnostics, as
// separate files and as the single file studio_ui_all.c.
static void allOptionsChecks(QJsonObject project, const QString &named, const QString &root,
                             const QString &font) {
    QString error;
    project["diagnostics"] = true;
    project["fontBpp"] = 4;
    check(studio::exportFirmware(project, root, &error, font), error);
    const auto features = fileBytes(root + "/firmware/core/studio_features.h");
    check(features.contains("#define STUDIO_GLYPH_BITS 4\n") &&
              features.contains("#ifndef STUDIO_DIAGNOSTICS\n#define STUDIO_DIAGNOSTICS 1\n#endif\n") &&
              !fileBytes(named + "/firmware/core/studio_features.h").contains("STUDIO_GLYPH_BITS"),
          "Switches of the export with every option\n" + features);
    // Against the export with the dictionary alone: the same files, and other
    // bytes only where the diagnostics and the fonts write them.
    const auto all = delivered(root), plain = delivered(named);
    check(all.keys() == plain.keys(), "Files of the export with every option: " + all.keys().join(' '));
    static const QRegularExpression theirs(
        "\\Afirmware/(core/studio_features\\.h|examples/port_(baremetal|freertos|posix)\\.c|"
        "assets/fonts/studio_fonts\\.c|assets/fonts/studio_font_\\d+\\.c)\\z");
    int fonts = 0;
    for (auto it = all.begin(); it != all.end(); ++it) {
        const bool differs = it.value() != plain.value(it.key());
        check(differs == theirs.match(it.key()).hasMatch(),
              "The options together changed, or did not change, " + it.key());
        fonts += it.key().contains("/studio_font_");
    }
    check(fonts > 0, "The project has no font");
    // The glyphs take half the bytes, and the callbacks are the 4-bit ones.
    const auto face = QDir(root + "/firmware/assets/fonts").entryList({"studio_font_*.c"}).value(0);
    const auto half = fileBytes(root + "/firmware/assets/fonts/" + face).count("0x"),
               full = fileBytes(named + "/firmware/assets/fonts/" + face).count("0x");
    check(half * 2 >= full && half * 2 < full + full / 10, "Glyph bytes of " + face);
    check(fileBytes(root + "/firmware/assets/fonts/studio_fonts.c").contains("STUDIO_GLYPH_BITS"),
          "Callbacks of the 4-bit fonts");
    // The dictionary is there as a whole, and the notes say all three.
    for (const auto &name : {"studio_dictionary.csv", "studio_dictionary.h", "studio_dictionary.json",
                             "firmware/core/studio_dictionary.c", "firmware/examples/bridge_text.c",
                             "firmware/examples/bridge_binary.c"})
        check(all.contains(name), QString("Missing with every option: ") + name);
    for (const auto &name :
         {"examples/port_baremetal.c", "examples/port_freertos.c", "examples/port_posix.c"})
        check(fileBytes(root + "/firmware/" + name).contains("    .log = port_log,\n};\n"),
              QString("Log function of ") + name);
    const auto notes = QString::fromUtf8(fileBytes(root + "/更新清单.md"));
    for (const auto *expected : {"\n## 数据字典\n", "\n## 诊断信息\n", "本工程的字库按 4 位灰度导出"})
        check(notes.contains(expected), QString("The notes do not say: ") + expected + "\n" + notes);
    check(studio::exportFirmware(project, root, &error, font), "Second export with every option: " + error);
    check(delivered(root) == all, "The export with every option is not the same the second time");
}

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    check(argc == 2, "Expected fixture directory");
    const QString font = STUDIO_TEST_FONT;
    for (const QString &version : {QString("8.4.0"), QString("9.5.0")}) {
        const auto dir = QDir(app.arguments()[1]).filePath(version);
        {
            auto draft = project(version);
            draft.remove("keepParents");
            draft["format"] = 2;
            draft["imageStorage"] = "unsupported";
            draft["imageAccess"] = "unknown";
            draft["imageFormat"] = "bad";
            draft["fontBpp"] = 6;
            draft["diagnostics"] = 1;
            auto refused = [&](const char *key, const QString &reason) {
                QString message;
                check(!studio::exportFirmware(draft, dir, &message, font) && message == reason,
                      QString("Unexpected error at %1: %2").arg(key, message));
                draft.remove(key);
            };
            refused("format", "仅支持格式 1 和 LVGL 8.4.0 或 9.5.0。");
            draft["format"] = 1;
            refused("imageStorage", "图片存储格式 imageStorage 应为 native 或 rgb565。");
            refused("imageFormat", "图片格式 imageFormat 应为 rgb565、rgb565-argb8888、rgb888 或 argb8888。");
            refused("imageAccess", "图片读取方式 imageAccess 应为 direct、read 或 readahead。");
            refused("fontBpp", "字库灰度 fontBpp 应为 4 或 8。");
            refused("diagnostics", "诊断信息 diagnostics 应为 true 或 false。");
            draft["initialPage"] = "missing";
            refused("initialPage", "起始页面不存在。");
        }
        auto demand = QJsonDocument::fromJson(R"({
          "format":1,"width":320,"height":240,"initialPage":"home","keepParents":1,
          "dictionary":true,"diagnostics":true,
          "data":[{"id":"songs","type":"rows","length":31,"max":910,"chars":"歌曲"}],
          "pages":[{"id":"home","widgets":[
           {"id":"tracks","type":"list","w":140,"h":106,"text":"One\nTwo\nThree\nFour",
            "fontSize":16,"textSignal":"songs","event":"pick"},
           {"id":"reference","type":"list","x":160,"w":140,"h":106,"fontSize":16,
            "text":"One\nTwo\nThree\nFour"}
          ]}]})").object();
        demand["lvgl"] = version;
        if (version == "9.5.0") {
            auto source = demand["data"].toArray().first().toObject();
            source["max"] = 10000;
            demand["data"] = QJsonArray{source};
        }
        QString rowError;
        const auto rowDir = app.arguments()[1] + "-rows/" + version;
        check(studio::exportFirmware(demand, rowDir, &rowError, font), rowError);
        auto states = QJsonDocument::fromJson(R"({
          "format":1,"width":320,"height":240,"initialPage":"home","keepParents":1,
          "data":[{"id":"mode","type":"int","min":-5,"max":100}],
          "pages":[{"id":"home","widgets":[
           {"id":"state","type":"button","w":120,"h":30,"text":"Idle","action":"push","target":"child",
            "textSignal":"mode","textMap":[{"from":2,"to":4,"text":"运行"}],
            "colorSignal":"mode","colorMap":[{"from":2,"to":4,"bg":"#ff0000","fg":"#ffffff"}],
            "enabledSignal":"door"},
           {"id":"copy","type":"label","w":120,"h":30,"y":35,"text":"Idle",
            "textSignal":"mode","textMap":[{"from":2,"to":4,"text":"运行"}]},
           {"id":"level","type":"slider","w":120,"h":20,"y":70,"valueSignal":"temperature","enabledSignal":"door"},
           {"id":"symbol","type":"image","x":140,"w":16,"h":16,"imageWidth":1,"imageHeight":1,
            "pixels":"/wAA/w==","frames":["AP8A/w=="],"frameMs":30,"frameSignal":"mode"},
           {"id":"light","type":"led","x":200,"w":32,"h":32,"colorSignal":"mode",
            "colorMap":[{"from":1,"to":4,"fg":"#00ff00"}]}
          ]},{"id":"child","widgets":[]}]})").object();
        states["lvgl"] = version;
        QString stateError;
        const auto stateDir = app.arguments()[1] + "-states/" + version;
        check(studio::exportFirmware(states, stateDir, &stateError, font), stateError);
        const auto maps = fileBytes(stateDir + "/firmware/pages/studio_maps.c");
        check(maps.count("static const studio_state_row_t") == 3, "Map sharing failed");
        const auto base = project(version);
        QString error;
        check(studio::exportFirmware(base, dir, &error, font), error);
        const auto bytes = fixtureBytes(dir);
        auto read = [&](const QString &name) {
            QFile file(dir + "/firmware/" + name);
            check(file.open(QIODevice::ReadOnly), "Missing " + name);
            return file.readAll();
        };
        const auto header = read("studio_ui.h"), port = read("port/studio_port.h");
        // The IDs are the order of the project, after the three built-in ones.
        check(header.contains(
                  "STUDIO_DATA_TEMPERATURE, /* whole number */\n    STUDIO_DATA_ALARM, /* 0 or 1 */\n"
                  "    STUDIO_DATA_DOOR, /* 0 or 1 */\n    STUDIO_DATA_SPEED, /* 0 to 2000 */\n"
                  "    STUDIO_DATA_LEVEL, /* 0 to 100 */\n    STUDIO_DATA_POWER, /* 0 or 1 */\n"
                  "    STUDIO_DATA_TITLE, /* text, up to 12 bytes */\n"
                  "    STUDIO_DATA_MODE, /* -5 to 9 */\n    STUDIO_DATA_ROWS, /* text, up to 64 bytes */\n"),
              "Data points are not listed in project order");
        check(header.contains("    STUDIO_EVENT_AMOUNT,\n    STUDIO_EVENT_ENTERED,\n    STUDIO_EVENT_GO,\n"
                              "    STUDIO_EVENT_MODE,\n    STUDIO_EVENT_PICKED,\n    STUDIO_EVENT_PING,\n"
                              "    STUDIO_EVENT_POWER,\n    STUDIO_EVENT_VOLUME,\n    /* value: the studio_page_t") &&
                  header.contains("    STUDIO_EVENT_PAGE_LEAVE,\n    STUDIO_EVENT_COUNT\n"),
              "Events are not sorted and merged by name");
        check(header.contains("studio_data_set_text(") && !port.contains("on_event") &&
                  header.contains("studio_status_t studio_on_any(studio_handler_t handler, void *context);"),
              "Text or event entry point is missing");
        check(bytes.contains("{0, 2000, DATA_INT}, /* speed */") &&
                  bytes.contains("{0, 12, DATA_TEXT}, /* title */") &&
                  bytes.contains("{13, 64, DATA_TEXT}, /* rows */") &&
                  bytes.contains("{INT32_MIN, 2147483647, DATA_INT}, /* temperature */"),
              "Data point table is wrong");
        check(bytes.contains("#define STUDIO_TEXT_STORAGE_BYTES 184\n") &&
                  bytes.contains("#define STUDIO_HAS_CONTENT_BINDING 1\n") &&
                  bytes.contains("{.widget = 0, .data = 8 /* rows */, .property = BIND_CONTENT}") &&
                  bytes.contains("{.widget = 2, .data = 10 /* series */, .property = BIND_CONTENT}") &&
                  bytes.contains("{.widget = 3, .data = 4 /* level */, .property = BIND_VALUE}") &&
                  bytes.contains("#define STUDIO_BIND_BUFFER 20\n") &&
                  bytes.contains("#define STUDIO_HAS_VALUE_BINDING 1\n") &&
                  bytes.contains("#define STUDIO_CONTROL_EVENTS 1\n"),
              "Feature switches do not match the project");
        check(bytes.contains(".data = 3 /* speed */, .property = BIND_TEXT,\n     .prefix = \"v \", "
                             ".suffix = \" km/h\", .decimals = 1}") &&
                  bytes.contains("{.widget = 7, .data = 3 /* speed */, .property = BIND_VISIBLE}") &&
                  bytes.contains("{.widget = 3, .data = 4 /* level */, .property = BIND_VALUE}"),
              "Binding rows are wrong");
        const auto example = read("examples/app_example.c");
        check(example.contains("    /* 0 to 2000. Outside that range: STUDIO_INVALID. */\n"
                               "    studio_data_set(STUDIO_DATA_SPEED, 0 + step % 101);\n") &&
                  example.contains("    studio_data_set(STUDIO_DATA_POWER, 0 + step % 2);\n") &&
                  example.contains("    studio_data_set(STUDIO_DATA_MODE, -5 + step % 15);\n") &&
                  example.contains("    studio_data_set(STUDIO_DATA_OFFSET, -200 + step % 101);\n") &&
                  example.contains("    studio_data_set_text(STUDIO_DATA_TITLE, step % 2 ? \"\" : \"-\");\n") &&
                  example.contains("studio_data_set(STUDIO_DATA_TEMPERATURE,") &&
                  !example.contains("STUDIO_DATA_ALARM"),
              "Example does not write each data point in use");
        check(example.contains("/* slider volume on page home and 1 more.\n") &&
                  example.contains("static void on_volume(void *context, const studio_event_t *event)\n") &&
                  example.contains("    studio_on(STUDIO_EVENT_VOLUME, on_volume, NULL);\n") &&
                  example.contains("    case STUDIO_PAGE_CHILD:\n"),
              "Example does not register one handler per event");
        check(!read("port/studio_port.h").contains("on_event") &&
                  read("studio_ui.h").contains("    STUDIO_EVENT_VOLUME,\n    /* value: the studio_page_t"),
              "Events are not reported through studio_on");

        // A project without data points or events keeps the plain port.
        auto plain = base;
        plain.remove("data");
        plain["pages"] = QJsonArray{QJsonObject{
            {"id", "home"},
            {"widgets",
             QJsonArray{QJsonObject{{"id", "a"}, {"type", "label"}, {"w", 10}, {"h", 10}, {"text", "a"}}}}}};
        const auto other = dir + "-plain";
        check(studio::exportFirmware(plain, other, &error, font), error);
        QFile plainPort(other + "/firmware/port/studio_port.h");
        check(plainPort.open(QIODevice::ReadOnly) && !plainPort.readAll().contains("on_event"),
              "Port of a project without events changed");
        check(!QFile::exists(other + "/firmware/events/studio_events.c") &&
                  !fixtureBytes(other).contains("#define STUDIO_HAS_EVENTS"),
              "Unused event code was delivered");

        // A mixed gallery can hide warnings in the per-kind feature guards.
        // Compile these projects individually against each real LVGL SDK.
        for (const auto &kind : {QString("list"), QString("textarea"), QString("table")}) {
            auto single = plain;
            QJsonObject widget{{"id", "only"}, {"type", kind}, {"w", 140}, {"h", 80}, {"text", "A\nB"}};
            if (kind == "list")
                widget["event"] = "picked";
            single["pages"] = QJsonArray{QJsonObject{{"id", "home"}, {"widgets", QJsonArray{widget}}}};
            check(studio::exportFirmware(single, dir + "-" + kind, &error, font), error);
        }

        // A single binding must also work without any of the other optional features.
        for (const QString &kind : {QString("text_map"), QString("color_map"), QString("enabled"),
                                    QString("frame_map"), QString("rows")}) {
            const bool rows = kind == "rows";
            auto single = rows ? demand : states;
            single.remove("dictionary");
            single.remove("diagnostics");
            const auto widgets = single["pages"].toArray().first().toObject()["widgets"].toArray();
            auto widget = widgets.at(kind == "frame_map" ? 3 : rows ? 0 : kind == "enabled" ? 2 : 1).toObject();
            widget.remove("event");
            widget.remove("valueSignal");
            if (kind == "color_map") {
                widget.remove("textMap");
                widget.remove("textSignal");
                widget["colorSignal"] = "mode";
                widget["colorMap"] = widgets.first().toObject()["colorMap"];
            }
            single["pages"] = QJsonArray{QJsonObject{{"id", "home"}, {"widgets", QJsonArray{widget}}}};
            check(studio::exportFirmware(single, dir + "-" + kind, &error, font), error);
        }

        // One design for several boards: each target is a delivery of its
        // own, at its own screen size and with its own image settings.
        {
            auto multi = plain;
            // Two pixels, red and green.
            const auto rgba = QString::fromLatin1(QByteArray::fromHex("ff0000ff00ff00ff").toBase64());
            multi["pages"] = QJsonArray{QJsonObject{
                {"id", "home"},
                {"widgets",
                 QJsonArray{QJsonObject{{"id", "a"}, {"type", "label"}, {"x", 100}, {"y", 60}, {"w", 101},
                                        {"h", 40}, {"fontSize", 20}, {"text", "a"}},
                            QJsonObject{{"id", "dot"}, {"type", "image"}, {"w", 2}, {"h", 1},
                                        {"imageWidth", 2}, {"imageHeight", 1}, {"pixels", rgba}}}}}};
            const bool v8 = version == "8.4.0";
            QJsonObject panel{{"name", "panel"}, {"layout", "keep"}, {"colorDepth", v8 ? 16 : 32}};
            if (v8)
                panel["swap16"] = true;
            else
                panel["imageFormat"] = "argb8888";
            multi["targets"] = QJsonArray{
                QJsonObject{{"name", "small"}, {"width", 160}, {"height", 180}}, panel,
                QJsonObject{{"name", "other-lvgl"}, {"lvgl", v8 ? "9.5.0" : "8.4.0"}, {"imageAccess", "read"}}};
            const auto root = dir + "-targets";
            check(studio::exportTargets(multi, root, &error, font), error);
            auto text = [&](const QString &name) {
                QFile file(root + "/" + name);
                check(file.open(QIODevice::ReadOnly), "Missing " + name);
                return file.readAll();
            };
            check(!QFile::exists(root + "/firmware") && QDir(root).entryList(QDir::Files).isEmpty(),
                  "Targets were not kept apart");
            // Half as wide, three quarters as high: both edges are placed,
            // the text follows the smaller factor.
            const auto small = text("small/firmware/pages/studio_page_home.c");
            check(small.contains(".x = 50, .y = 45, .width = 51, .height = 30") && small.contains(".pixels = 10,"),
                  "Layout of a smaller target\n" + small);
            check(text("small/firmware/studio_ui.h").contains("#define STUDIO_WIDTH 160"),
                  "Screen size of a target");
            const auto kept = text("panel/firmware/pages/studio_page_home.c");
            check(kept.contains(".x = 100, .y = 60, .width = 101, .height = 40"), "Layout of an equal target");
            const auto depth = text("panel/firmware/core/studio_check.h");
            check(depth.contains(v8 ? "#if LV_COLOR_DEPTH != 16" : "#if LV_COLOR_DEPTH != 32"),
                  "Colour depth check of a target");
            const auto images = QDir(root + "/panel/firmware/assets/images").entryList({"*.c"}, QDir::Files);
            check(images.size() == 1, "Images of a target");
            const auto dot = text("panel/firmware/assets/images/" + images.value(0));
            const auto flags = text("panel/firmware/core/studio_features.h");
            if (v8)
                check(dot.contains("0x00000000e00700f8ULL") && flags.contains("#define STUDIO_IMAGE_SWAP16 1"),
                      "Swapped RGB565\n" + dot);
            else
                check(dot.contains("0xff00ff00ffff0000ULL"), "Image format of a target\n" + dot);
            check(text("other-lvgl/firmware/core/studio_lvgl.h")
                          .contains(v8 ? "#define STUDIO_LVGL_MAJOR 9" : "#define STUDIO_LVGL_MAJOR 8") &&
                      text("other-lvgl/firmware/port/studio_port.h").contains("read_asset"),
                  "LVGL version and image storage of a target");
            check(studio::exportTargets(multi, root, &error, font), "Second export of the targets: " + error);
            QFile stray(root + "/note.txt");
            check(stray.open(QIODevice::WriteOnly), "Could not write");
            stray.close();
            check(!studio::exportTargets(multi, root, &error, font) && !error.isEmpty(),
                  "Exported targets beside foreign files");
            stray.remove();
            auto broken = multi;
            auto rows = broken["targets"].toArray();
            rows[2] = QJsonObject{{"name", "tiny"}, {"imageFormat", "rgb888"}, {"lvgl", "7.0.0"}};
            broken["targets"] = rows;
            check(!studio::exportTargets(broken, root + "-bad", &error, font) && error.contains("tiny") &&
                      !QFile::exists(root + "-bad"),
                  "Accepted a bad target");
            for (const auto &bad :
                 {QJsonObject{{"name", "Bad"}}, QJsonObject{{"name", "a"}, {"width", 0}},
                  QJsonObject{{"name", "a"}, {"colorDepth", 12}}, QJsonObject{{"name", "a"}, {"layout", "fit"}},
                  QJsonObject{{"name", "a"}, {"swap16", true}, {"lvgl", "9.5.0"}},
                  QJsonObject{{"name", "a"}, {"swap16", true}, {"lvgl", "8.4.0"}, {"colorDepth", 32}},
                  QJsonObject{{"name", "a"}, {"rotate", 90}}, QJsonObject{{"name", "small"}}}) {
                auto wrong = multi;
                auto list = wrong["targets"].toArray();
                list.append(bad);
                wrong["targets"] = list;
                QString reason;
                check(studio::resolveProject(wrong, &reason).isEmpty() && !reason.isEmpty(),
                      "Accepted target " + QJsonDocument(bad).toJson(QJsonDocument::Compact));
            }
        }

        // Diagnostics: one switch of the project. With it the feature header
        // defines STUDIO_DIAGNOSTICS and the port examples have a log
        // function. Without it the export is the one above, file by file.
        // diagnostics_check.c runs against this export.
        {
            auto logged = base;
            logged["diagnostics"] = true;
            const auto on = QDir(app.arguments()[1] + "-diagnostics").filePath(version);
            check(studio::exportFirmware(logged, on, &error, font), error);
            auto text = [&](const QString &name) {
                QFile file(name);
                check(file.open(QIODevice::ReadOnly), "Missing " + name);
                return file.readAll();
            };
            const QByteArray flag = "#ifndef STUDIO_DIAGNOSTICS\n#define STUDIO_DIAGNOSTICS 1\n#endif\n";
            check(text(on + "/firmware/core/studio_features.h").contains(flag) &&
                      !text(dir + "/firmware/core/studio_features.h").contains("STUDIO_DIAGNOSTICS"),
                  "The feature header does not follow the diagnostics option");
            // The log function of the port and studio_stats are there either way.
            check(
                port.contains(
                    "    void (*log)(void *context, studio_log_level_t level, const char *message);\n"
                    "} studio_port_t;\n") &&
                    port.contains("STUDIO_LOG_FAULT, STUDIO_LOG_ERROR, STUDIO_LOG_WARN, STUDIO_LOG_INFO\n") &&
                    header.contains("bool studio_stats(studio_stats_t *out);\n"),
                "The port or the public header lacks the diagnostics");
            const QStringList examples{"examples/port_baremetal.c", "examples/port_freertos.c",
                                       "examples/port_posix.c"};
            int compared = 0;
            QDirIterator entries(on + "/firmware", QDir::Files, QDirIterator::Subdirectories);
            while (entries.hasNext()) {
                const auto path = entries.next();
                const auto name = path.mid(on.size() + 10); // below firmware/
                const bool differs = text(path) != text(dir + "/firmware/" + name);
                check(differs == (name == "core/studio_features.h" || examples.contains(name)),
                      "The diagnostics option changed, or did not change, " + name);
                ++compared;
            }
            check(compared > 20, "Nothing was compared");
            for (const auto &name : examples) {
                const auto with = text(on + "/firmware/" + name);
                check(with.contains("static void port_log(void *context, studio_log_level_t level, "
                                    "const char *message)\n") &&
                          with.contains("    .log = port_log,\n};\n") &&
                          !text(dir + "/firmware/" + name).contains("port_log"),
                      "Log function of " + name);
            }
            const auto notes = QString::fromUtf8(text(on + "/更新清单.md"));
            check(notes.contains("## 诊断信息") && notes.contains("STUDIO_LOG_FAULT") &&
                      notes.contains("longest_process_ms") && notes.contains("-DSTUDIO_DIAGNOSTICS=0") &&
                      !QString::fromUtf8(text(dir + "/更新清单.md")).contains("诊断"),
                  "Notes of the diagnostics option");
            // A switch, and nothing else.
            logged["diagnostics"] = "yes";
            check(!studio::exportFirmware(logged, on + "-bad", &error, font) &&
                      error.contains("diagnostics") && !QFile::exists(on + "-bad"),
                  "Accepted a diagnostics option that is no switch");
            // Every target of the project is exported with it. A target has
            // no switch of its own.
            auto boards = plain;
            boards["diagnostics"] = true;
            boards["targets"] =
                QJsonArray{QJsonObject{{"name", "one"}}, QJsonObject{{"name", "two"}, {"width", 200}}};
            check(studio::exportTargets(boards, on + "-targets", &error, font), error);
            for (const QString name : {"one", "two"})
                check(text(on + "-targets/" + name + "/firmware/core/studio_features.h").contains(flag),
                      "Target " + name + " lost the diagnostics option");
            boards["targets"] = QJsonArray{QJsonObject{{"name", "one"}, {"diagnostics", false}}};
            QString refused;
            check(studio::resolveProject(boards, &refused).isEmpty() && refused.contains("diagnostics"),
                  "A target has its own diagnostics option");
        }

        // What the project may not ask for.
        auto reject = [&](const QString &what, const QJsonObject &bad) {
            QString reason;
            check(studio::resolveProject(bad, &reason).isEmpty() && !reason.isEmpty(), "Accepted " + what);
        };
        auto withData = [&](const QJsonObject &row) {
            auto bad = base;
            auto data = bad["data"].toArray();
            data.append(row);
            bad["data"] = data;
            return bad;
        };
        auto withWidget = [&](const QJsonObject &fields) {
            auto bad = base;
            auto pages = bad["pages"].toArray();
            auto page = pages[1].toObject();
            auto widgets = page["widgets"].toArray();
            QJsonObject w{{"id", "extra"}, {"type", "slider"}, {"w", 50}, {"h", 10}, {"y", 200}};
            for (auto it = fields.begin(); it != fields.end(); ++it)
                w[it.key()] = it.value();
            widgets.append(w);
            page["widgets"] = widgets;
            pages[1] = page;
            bad["pages"] = pages;
            return bad;
        };
        reject("a duplicate data point", withData({{"id", "speed"}, {"type", "bool"}}));
        reject("a built-in name", withData({{"id", "alarm"}, {"type", "bool"}}));
        reject("an upper-case name", withData({{"id", "Speed2"}, {"type", "bool"}}));
        reject("the name count", withData({{"id", "count"}, {"type", "bool"}}));
        reject("an unknown type", withData({{"id", "x"}, {"type", "float"}}));
        reject("an empty range", withData({{"id", "x"}, {"type", "int"}, {"min", 5}, {"max", 5}}));
        reject("a fractional limit", withData({{"id", "x"}, {"type", "int"}, {"min", 0.5}}));
        reject("a long text", withData({{"id", "x"}, {"type", "text"}, {"length", 1025}}));
        reject("the event page_enter", withWidget({{"event", "page_enter"}}));
        reject("a number as the rows of a list",
               withWidget({{"type", "list"}, {"text", "A"}, {"textSignal", "speed"}}));
        reject("a format on the rows of a table",
               withWidget({{"type", "table"}, {"text", "A"}, {"textSignal", "title"}, {"textFormat", "{}!"}}));
        reject("a text on a bar", withWidget({{"type", "bar"}, {"textSignal", "title"}}));
        reject("an unknown value source", withWidget({{"valueSignal", "absent"}}));
        reject("a text value source", withWidget({{"valueSignal", "title"}}));
        reject("a value on a label", withWidget({{"type", "label"}, {"valueSignal", "level"}}));
        reject("a flag shown as text", withWidget({{"type", "label"}, {"textSignal", "power"}}));
        reject("a text that shows or hides", withWidget({{"visibleSignal", "title"}}));
        reject("a format without a place",
               withWidget({{"type", "label"}, {"textSignal", "speed"}, {"textFormat", "x"}}));
        reject("a format with two places",
               withWidget({{"type", "label"}, {"textSignal", "speed"}, {"textFormat", "{}{}"}}));
        reject("decimals of a text",
               withWidget({{"type", "label"}, {"textSignal", "title"}, {"textDecimals", 1}}));
        reject("an event of a bar", withWidget({{"type", "bar"}, {"event", "x"}}));
        reject("an upper-case event", withWidget({{"event", "Volume"}}));
        reject("the event rejected", withWidget({{"event", "rejected"}}));
        QString reason;
        check(!studio::resolveProject(withWidget({{"event", "volume"}, {"valueSignal", "power"}}), &reason)
                   .isEmpty(),
              reason);
        const auto named = QDir(app.arguments()[1] + "-dictionary").filePath(version);
        allOptionsChecks(dictionaryChecks(base, named, font), named,
                         QDir(app.arguments()[1] + "-all").filePath(version), font);
    }
    return 0;
}
