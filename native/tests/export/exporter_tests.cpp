#include "exporter.h"
#include "fixture.h"
#include "scene.h"

#include <QGuiApplication>
#include <QDir>
#include <QDateTime>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTemporaryDir>
#include <QUuid>
#ifdef Q_OS_WIN
#include <qt_windows.h>
#endif

#undef NDEBUG
#include <cassert>
#include <cstdio>

static QByteArray readFile(const QString &name) {
    QFile f(name);
    assert(f.open(QIODevice::ReadOnly));
    return f.readAll();
}

#ifdef Q_OS_WIN
static QByteArray accessList(const QString &path) {
    const auto filename = QDir::toNativeSeparators(path).toStdWString();
    DWORD bytes = 0;
    GetFileSecurityW(filename.c_str(), DACL_SECURITY_INFORMATION, nullptr, 0, &bytes);
    if (!bytes)
        return {};
    QByteArray descriptor(bytes, 0);
    if (!GetFileSecurityW(filename.c_str(), DACL_SECURITY_INFORMATION, descriptor.data(), bytes, &bytes))
        return {};
    return descriptor;
}
#endif

// A published file should have the same access rules as an ordinary file
// created in its directory. Owner-only temporary-file ACLs break shared builds.
static bool inheritsAccess(const QString &path) {
    QFile target(path);
    if (!target.open(QIODevice::ReadWrite | QIODevice::ExistingOnly))
        return false;
    QFile probe(path + QUuid::createUuid().toString(QUuid::WithoutBraces));
    if (!probe.open(QIODevice::WriteOnly | QIODevice::NewOnly))
        return false;
    probe.close();
#ifdef Q_OS_WIN
    const auto expected = accessList(probe.fileName());
    const bool same = !expected.isEmpty() && accessList(path) == expected;
#else
    const bool same = probe.permissions() == target.permissions();
#endif
    return probe.remove() && same;
}

static QJsonObject example() {
    return QJsonDocument::fromJson(R"(
    {"format":1,"lvgl":"9.5.0","width":320,"height":240,"initialPage":"home","keepParents":1,
     "pages":[
      {"id":"home","widgets":[
       {"id":"current","type":"label","w":200,"h":25,"text":"温度 \"A\" \\ 36 °C","textSignal":"temperature"},
       {"id":"badge","type":"box","w":100,"h":20,"y":30,"bg":"#123456","visibleSignal":"alarm"},
       {"id":"push","type":"button","w":280,"h":32,"y":55,"action":"push","target":"detail"}
      ]},
      {"id":"detail","widgets":[
       {"id":"warning","type":"box","w":140,"h":25,"text":"高温告警","visibleSignal":"alarm","initialHidden":true},
       {"id":"ack","type":"button","w":80,"h":30,"y":65,"text":"确认","fontSize":22,"action":"confirm"},
       {"id":"back","type":"button","w":80,"h":30,"y":120,"action":"back"},
       {"id":"door","type":"box","w":80,"h":30,"y":150,"visibleSignal":"door","initialHidden":true}
      ]},
      {"id":"more","widgets":[]}
    ]})")
        .object();
}

static QJsonObject catalog(QJsonObject project) {
    QJsonArray pages = project["pages"].toArray();
    for (const auto &kind : studio::controlTypes()) {
        if (kind == "button" || kind == "box" || kind == "label")
            continue;
        QJsonObject item{{"id", "example"}, {"type", kind}, {"w", 220},        {"h", 100},
                         {"x", 8},          {"y", 10},      {"fg", "#0080ff"}, {"bg", "#e0e0e0"}};
        if (studio::usesRange(kind)) {
            item["min"] = -50;
            item["max"] = 80;
            item["value"] = 38;
        } else
            item["value"] = 1;
        if (kind == "dropdown" || kind == "roller" || kind == "list" || kind == "tabview" ||
            kind == "tileview")
            item["text"] = "A\nB\nC";
        if (kind == "checkbox" || kind == "spangroup" || kind == "textarea")
            item["text"] = "Active";
        if (kind == "table")
            item["text"] = "A\tB\n1\t2";
        if (kind == "chart")
            item["text"] = "20,40,30,50";
        if (kind == "dropdown")
            item["visibleSignal"] = "door";
        if (kind == "keyboard")
            item["inputId"] = "input";
        if (kind == "image") {
            item["w"] = 2;
            item["h"] = 1;
            item["pixels"] = QString::fromLatin1(QByteArray::fromHex("ff0000ff00ff0080").toBase64());
        }
        QJsonArray widgets{item};
        if (kind == "keyboard") {
            widgets.append(QJsonObject{{"id", "input"},
                                       {"type", "textarea"},
                                       {"x", 8},
                                       {"y", 125},
                                       {"w", 220},
                                       {"h", 40},
                                       {"fontSize", 17}});
            item["id"] = "unbound";
            item["initialHidden"] = true;
            item.remove("inputId");
            widgets.append(item);
        }
        if (kind == "image") {
            item["id"] = "duplicate";
            item["x"] = 12;
            widgets.append(item);
        }
        pages.append(QJsonObject{{"id", "sample_" + kind}, {"widgets", widgets}});
    }
    const auto badge = QJsonDocument::fromJson(R"({
        "id":"badge","name":"状态","widgets":[
         {"id":"bar","type":"bar","w":60,"h":18,"value":80},
         {"id":"ack","type":"button","w":60,"h":18,"action":"confirm"}
        ]})")
                           .object();
    const auto instance = QJsonDocument::fromJson(R"({
        "id":"status","type":"component","componentId":"badge","w":160,"h":36,
        "layout":"row","gap":6,"padding":4,"overrides":{"bar":{"value":30}}
    })")
                              .object();
    pages.append(QJsonObject{{"id", "sample_component"}, {"widgets", QJsonArray{instance}}});
    // Use hidden labels so the independent image fixtures stay blank. Include
    // both sides of the C11 limit and reuse the 4200-byte value across pages.
    const QString longText(1400, QChar(0x6e29));
    const auto boundary = longText.left(1365);
    const auto hiddenLabel = [](const QString &text) {
        return QJsonObject{{"id", "caption"}, {"type", "label"},       {"w", 200},
                           {"h", 25},         {"initialHidden", true}, {"text", text}};
    };
    // Public API names, a runtime filename, case variants and a suffix collision.
    for (const QString id : {"index", "index_2", "INDEX", "stack", "count", "invalid", "ids_h", "t",
                             "sequences", "home_widgets", "home_bindings"}) {
        QJsonArray items;
        if (id == "index" || id == "stack")
            items.append(hiddenLabel(longText));
        if (id == "index_2")
            items.append(hiddenLabel(boundary));
        if (id == "INDEX")
            items.append(hiddenLabel(boundary + "A"));
        pages.append(QJsonObject{{"id", id}, {"widgets", items}});
    }
    project["components"] = QJsonArray{badge};
    project["pages"] = pages;
    return project;
}

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    const QString font = STUDIO_TEST_FONT;
    QTemporaryDir tmp;
    assert(tmp.isValid());
    for (const QString &version : {QString("8.4.0"), QString("9.5.0")}) {
        auto project = example();
        project["lvgl"] = version;
        QString error;
        const auto out = tmp.filePath("交付 test " + version);
        const auto source = out + "/firmware/pages/studio_page_detail.c";
        const auto header = out + "/firmware/studio_ui.h";
        assert(!studio::exportFirmware(project, out, &error, tmp.filePath("absent.otf")));
        assert(!error.isEmpty() && !QFile::exists(source));
        auto target = project;
        target["target"] = QJsonObject{{"name", "display"}, {"colorDepth", 24}};
        if (version == "8.4.0") {
            assert(!studio::exportFirmware(target, out, &error, font));
            assert(error.contains("colorDepth") && !QFile::exists(source));
            target["target"] = QJsonObject{{"name", "display"}, {"colorDepth", 32}};
        }
        assert(studio::exportFirmware(target, tmp.filePath("display-" + version), &error, font));
        assert(studio::exportFirmware(project, out, &error, font));
        const auto c = readFile(source), h = readFile(header);
        assert(c.contains("INITIAL_HIDDEN") && !c.contains("@LAYOUT@"));
        assert(!c.contains("#define STUDIO_USE_CONTROLS") && !c.contains("#define STUDIO_IMAGE_NATIVE"));
        assert(!h.contains("@MAJOR@") && h.contains("STUDIO_KEEP_PARENTS 1"));
        assert(h.contains("STUDIO_STACK_CAPACITY 32"));
        assert(!QFile::exists(out + "/firmware/studio_ui.c"));
        assert(!QFile::exists(out + "/firmware/pages/studio_text.c"));
        const auto before = fixtureBytes(out);
        assert(before.contains("studio_page_more") && before.contains("studio_enqueue"));
        assert(!c.contains("lv_obj_") && !c.contains("glyphs_") && c.contains(".action = CONFIRM"));
        // The examples follow this project. Nothing of the UI needs them, and
        // nothing is left to copy and edit.
        const auto example = readFile(out + "/firmware/examples/app_example.c");
        assert(!QFile::exists(out + "/firmware/port/studio_app_template.c"));
        assert(example.contains("studio_on(STUDIO_EVENT_PAGE_ENTER, on_page_enter, NULL);") &&
               example.contains("    case STUDIO_PAGE_DETAIL:\n") && !example.contains("@"));
        assert(example.contains("studio_data_set(STUDIO_DATA_TEMPERATURE, 0 + step % 101);") &&
               example.contains("studio_data_set(STUDIO_DATA_ALARM, 0 + step % 2);") &&
               example.contains("studio_data_set(STUDIO_DATA_DOOR,") &&
               example.contains("studio_post(STUDIO_PUSH, STUDIO_PAGE_DETAIL);"));
        for (const auto name : {"port_baremetal.c", "port_freertos.c", "port_posix.c"}) {
            const auto port = readFile(out + "/firmware/examples/" + name);
            assert(!port.contains("@") && port.contains(".lock = port_lock,") &&
                   !port.contains("read_asset"));
            assert(port.contains(version == "8.4.0" ? "lv_scr_act()" : "lv_screen_active()") ||
                   QString(name) == "port_posix.c");
        }
        const auto pageIds = readFile(out + "/firmware/studio_page_ids.h");
        assert(pageIds.contains("    STUDIO_PAGE_HOME, /* \"home\" */\n    STUDIO_PAGE_DETAIL, /* \"detail\" */\n"
                                "    STUDIO_PAGE_MORE, /* \"more\" */\n    STUDIO_PAGE_COUNT\n} studio_page_t;"));
        assert(h.contains("    STUDIO_EVENT_PAGE_ENTER,\n") && h.contains("    STUDIO_EVENT_PAGE_LEAVE,\n") &&
               h.contains("studio_status_t studio_on(studio_event_id_t id, studio_handler_t handler, void *context);"));
        const auto portApi = readFile(out + "/firmware/port/studio_port.h");
        assert(!portApi.contains("on_event") && !portApi.contains("@") && !portApi.contains("read_asset"));
        // The same sources as one file, and the examples in neither list.
        const auto sourceList = readFile(out + "/firmware/ui_sources.txt");
        const auto unity = readFile(out + "/firmware/studio_ui_all.c");
        assert(!sourceList.contains("examples/") && !sourceList.contains("studio_ui_all") &&
               !unity.contains("examples/"));
        for (const auto &line : sourceList.split('\n'))
            assert(line.isEmpty() || unity.contains("#include \"" + line + "\"\n"));
        assert(readFile(out + "/更新清单.md").contains("## 接入方式"));
        // The same needs as a compile-time check of the board's lv_conf.h.
        const auto selfCheck = readFile(out + "/firmware/core/studio_check.h");
        const QByteArray buttonSwitch = version == "8.4.0" ? "LV_USE_BTN" : "LV_USE_BUTTON";
        assert(selfCheck.contains("#if !defined(LV_USE_LABEL) || !(LV_USE_LABEL)\n"
                                  "#error \"LVGL Studio: this UI needs LV_USE_LABEL 1 in lv_conf.h.\"\n") &&
               selfCheck.contains("#if !defined(" + buttonSwitch + ") || !(" + buttonSwitch + ")\n") &&
               !selfCheck.contains("LV_USE_ARC") && !selfCheck.contains("LV_MEM_SIZE") &&
               selfCheck.contains("#ifndef STUDIO_NO_CONFIG_CHECK\n"));
        assert(readFile(out + "/firmware/core/studio_internal.h").contains("#include \"core/studio_check.h\"\n"));
        // The LVGL switches of a project with labels and buttons only.
        const auto conf = readFile(out + "/firmware/core/studio_lv_conf.h");
        const auto button = version == "8.4.0" ? "LV_USE_BTN" : "LV_USE_BUTTON";
        const auto set = [&](const QByteArray &name, int value) {
            return conf.contains("#undef " + name + "\n#define " + name + " " + QByteArray::number(value) + "\n");
        };
        assert(set("LV_USE_LABEL", 1) && set(button, 1) && set("LV_USE_ARC", 0) && set("LV_USE_CHART", 0));
        assert(set(version == "8.4.0" ? "LV_USE_IMG" : "LV_USE_IMAGE", 0) && set("LV_USE_FLEX", 0) &&
               set("LV_USE_GRID", 0) && set("LV_USE_THEME_DEFAULT", 0));
        // The two switches and the one in the comment. LVGL 9 also keeps the
        // two pixel formats that drawing on a 16-bit display needs, and the
        // button matrix that LVGL 9.1 does not compile without.
        assert(conf.count(" 1\n") == (version == "8.4.0" ? 3 : 6));
        assert(version == "8.4.0" || (set("LV_USE_BUTTONMATRIX", 1) && set("LV_USE_OBSERVER", 0)));
        const auto compat = readFile(out + "/firmware/core/studio_lvgl.h");
        assert(compat.contains(version == "8.4.0" ? "#define STUDIO_LVGL_MAJOR 8\n" : "#define STUDIO_LVGL_MAJOR 9\n") &&
               compat.contains("STUDIO_LVGL_UNCHECKED") && !compat.contains("@"));
        assert(readFile(header).contains("#include \"core/studio_lvgl.h\"") &&
               !readFile(header).contains("This layout targets"));
        assert(conf.contains("#if LV_COLOR_DEPTH == 16\n") == (version != "8.4.0"));
        if (version != "8.4.0")
            assert(set("LV_DRAW_SW_SUPPORT_RGB565", 1) && set("LV_DRAW_SW_SUPPORT_ARGB8888", 1) &&
                   set("LV_DRAW_SW_SUPPORT_RGB888", 0) && set("LV_DRAW_SW_SUPPORT_L8", 0) &&
                   !conf.contains("LV_DRAW_SW_SUPPORT_A8") && !conf.contains("RGB565_SWAPPED"));
        assert(conf.contains(version == "8.4.0" ? "LV_USE_THEME_BASIC" : "LV_USE_THEME_SIMPLE") &&
               conf.contains("LV_USE_OBSERVER") == (version != "8.4.0"));
        assert(readFile(out + "/更新清单.md").contains("#include \"core/studio_lv_conf.h\""));
        const auto homePath = out + "/firmware/pages/studio_page_home.c";
        const auto runtime = out + "/firmware/core/studio_runtime.c";
        assert(!readFile(runtime).contains("static const widget_t"));
        const auto originalHome = readFile(homePath);
        const auto originalTime = QFileInfo(homePath).lastModified();
        auto edited = project;
        auto list = edited["pages"].toArray();
        auto detail = list[1].toObject();
        detail["bg"] = "#102030";
        list[1] = detail;
        list.removeLast();
        edited["pages"] = list;
        assert(studio::exportFirmware(edited, out, &error, font));
        assert(!QFile::exists(out + "/firmware/pages/studio_page_more.c"));
        assert(readFile(source) != c && readFile(homePath) == originalHome);
        assert(originalTime == QFileInfo(homePath).lastModified());
        assert(readFile(out + "/更新清单.md").contains("移除  firmware/pages/studio_page_more.c"));
        assert(studio::exportFirmware(project, out, &error, font));
        assert(fixtureBytes(out) == before);
        auto pages = project["pages"].toArray();
        auto home = pages.at(0).toObject();
        auto widgets = home["widgets"].toArray();
        auto widget = widgets.at(0).toObject();
        widget["canvasVisible"] = false;
        widget["simulator_data"] = "DEMO_ONLY 猫";
        widgets[0] = widget;
        home["widgets"] = widgets;
        pages[0] = home;
        project["pages"] = pages;
        assert(studio::exportFirmware(project, out, &error, font));
        assert(readFile(source) == c && readFile(header) == h && fixtureBytes(out) == before);
        auto invalid = project;
        invalid["initialPage"] = "missing";
        assert(!studio::exportFirmware(invalid, out, &error, font));
        assert(!error.isEmpty() && readFile(source) == c);
        for (const auto &bad : {QJsonObject{{"type", "component"}, {"componentId", "absent"}},
                                QJsonObject{{"type", "keyboard"}, {"inputId", "missing"}},
                                QJsonObject{{"type", "image"}, {"pixels", "AAAA"}},
                                QJsonObject{{"type", "chart"}, {"text", "12,101"}},
                                QJsonObject{{"type", "slider"}, {"value", 101}}}) {
            auto item = bad;
            item["id"] = "invalid";
            item["w"] = 32;
            item["h"] = 16;
            invalid = project;
            invalid["pages"] = QJsonArray{QJsonObject{{"id", "home"}, {"widgets", QJsonArray{item}}}};
            assert(!studio::exportFirmware(invalid, out, &error, font));
            assert(!error.isEmpty() && readFile(source) == c && readFile(header) == h);
        }
        QFile extra(out + "/firmware/own.c");
        assert(extra.open(QIODevice::NewOnly | QIODevice::WriteOnly));
        extra.close();
        assert(!studio::exportFirmware(project, out, &error, font));
        assert(extra.exists() && extra.remove());
        QFile userFile(header);
        assert(userFile.open(QIODevice::Append) && userFile.write("local") == 5);
        userFile.close();
        assert(!studio::exportFirmware(project, out, &error, font));
        assert(readFile(header) == h + "local" && readFile(source) == c);
        {
            const auto dir =
                argc == 2 ? QDir(app.arguments().at(1)).filePath(version) : tmp.filePath(version);
            if (!studio::exportFirmware(catalog(project), dir, &error, font)) {
                std::fprintf(stderr, "Export fixture failed [%s] %s\n", qUtf8Printable(dir),
                             qUtf8Printable(error));
                return 1;
            }
            const auto gallery = fixtureBytes(dir);
            const auto strings = readFile(dir + "/firmware/pages/studio_text.c");
            assert(strings.count("const unsigned char studio_text_") == 2);
            for (const auto &line : strings.split('\n'))
                assert(line.size() < 4095);
            assert(!gallery.contains("const page_t studio_page_index "));
            assert(!gallery.contains("const page_t studio_page_stack "));
            assert(gallery.contains("#define STUDIO_USE_TABLE 1") && gallery.contains("status/ack"));
            assert(!gallery.contains("#include \"widget_advanced.h\""));
            // Pixels are words: aligned for LVGL without any compiler extension.
            assert(gallery.count("const uint64_t studio_img_") == 1 && !gallery.contains("_Alignas") &&
                   !gallery.contains("_Static_assert"));
            assert(gallery.contains(version.startsWith("8") ? "    0x00008007e0fff800ULL,\n"
                                                            : "    0x8000ff00ffff0000ULL,\n"));
            for (const auto *name : {"firmware/core/studio_runtime.c", "firmware/studio_ui.h", "更新清单.md",
                                     ".studio-export.json"}) {
                const QString path = QDir(dir).filePath(name);
                if (!inheritsAccess(path)) {
                    std::fprintf(stderr, "Incorrect output permissions [%s]\n", qUtf8Printable(path));
                    return 1;
                }
            }
        }
    }
}
