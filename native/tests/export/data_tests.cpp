#include "exporter.h"
#include "fixture.h"
#include "scene.h"

#include <QGuiApplication>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <cstdio>
#include <cstdlib>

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
       {"id":"grid","type":"table","w":120,"h":100,"x":100,"text":"a\tb\nc\td","textSignal":"cells"},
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

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    check(argc == 2, "Expected fixture directory");
    const QString font = STUDIO_TEST_FONT;
    for (const QString &version : {QString("8.4.0"), QString("9.5.0")}) {
        const auto dir = QDir(app.arguments()[1]).filePath(version);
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
    }
    return 0;
}
