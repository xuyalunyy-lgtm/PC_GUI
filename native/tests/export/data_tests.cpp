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
      {"id":"mode","type":"int","min":-5,"max":9}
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
                  "    STUDIO_DATA_MODE, /* -5 to 9 */\n    STUDIO_DATA_COUNT\n"),
              "Data points are not listed in project order");
        check(header.contains("    STUDIO_EVENT_AMOUNT,\n    STUDIO_EVENT_ENTERED,\n    STUDIO_EVENT_GO,\n"
                              "    STUDIO_EVENT_MODE,\n    STUDIO_EVENT_PICKED,\n    STUDIO_EVENT_PING,\n"
                              "    STUDIO_EVENT_POWER,\n    STUDIO_EVENT_VOLUME,\n    STUDIO_EVENT_COUNT\n"),
              "Events are not sorted and merged by name");
        check(header.contains("studio_data_set_text(") && port.contains("(*on_event)"),
              "Text or event entry point is missing");
        check(bytes.contains("{0, 2000, 0, 0, DATA_INT}, /* speed */") &&
                  bytes.contains("{0, 0, 0, 12, DATA_TEXT}, /* title */") &&
                  bytes.contains("{INT32_MIN, 2147483647, 0, 0, DATA_INT}, /* temperature */"),
              "Data point table is wrong");
        check(bytes.contains("#define STUDIO_DATA_TEXT_BYTES 13\n") &&
                  bytes.contains("#define STUDIO_BIND_BUFFER 20\n") &&
                  bytes.contains("#define STUDIO_HAS_VALUE_BINDING 1\n") &&
                  bytes.contains("#define STUDIO_CONTROL_EVENTS 1\n"),
              "Feature switches do not match the project");
        check(bytes.contains(".data = 3 /* speed */, .property = BIND_TEXT,\n     .prefix = \"v \", "
                             ".suffix = \" km/h\", .decimals = 1}") &&
                  bytes.contains("{.widget = 7, .data = 3 /* speed */, .property = BIND_VISIBLE}") &&
                  bytes.contains("{.widget = 3, .data = 4 /* level */, .property = BIND_VALUE}"),
              "Binding rows are wrong");
        const auto starter = read("port/studio_app_template.c"), api = read("port/studio_app_template.h");
        check(api.contains("studio_status_t studio_app_set_speed(int32_t value);") &&
                  api.contains("studio_status_t studio_app_set_power(bool value);") &&
                  api.contains("studio_status_t studio_app_set_title(const char *text);") &&
                  api.contains("studio_status_t studio_app_set_temperature(int32_t celsius);") &&
                  !api.contains("studio_app_set_alarm"),
              "Starter does not offer one function per data point in use");
        check(starter.contains(
                  "case STUDIO_EVENT_VOLUME:\n        /* TODO: slider volume on page home and 1 more.") &&
                  starter.contains(".on_event = app_on_event,") &&
                  starter.contains("return studio_data_set_text(STUDIO_DATA_TITLE, text);"),
              "Starter does not hand events and text to the application");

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
        reject("a long text", withData({{"id", "x"}, {"type", "text"}, {"length", 121}}));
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
