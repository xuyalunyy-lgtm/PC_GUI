#include "scene.h"
#include "lvgl_config.h"
#include <QSet>

// Every dependency below was found by building LVGL with nothing but the
// listed switches, linking the generated code of a project with only that
// widget, and comparing its frames with those of the full configuration.
namespace studio::firmware {
namespace {

struct Needs {
    const char *type;
    QList<const char *> v8, v9;
};

// A widget of LVGL brings its parts: a text area is a label, a slider a bar.
const QList<Needs> &widgetNeeds() {
    static const QList<Needs> table{
        {"line", {"LV_USE_LINE"}, {"LV_USE_LINE"}},
        {"spangroup", {"LV_USE_SPAN"}, {"LV_USE_SPAN"}},
        {"bar", {"LV_USE_BAR"}, {"LV_USE_BAR"}},
        {"led", {"LV_USE_LED"}, {"LV_USE_LED"}},
        {"arc", {"LV_USE_ARC"}, {"LV_USE_ARC"}},
        {"spinner", {"LV_USE_SPINNER", "LV_USE_ARC"}, {"LV_USE_SPINNER", "LV_USE_ARC"}},
        {"scale",
         {"LV_USE_METER"},
         {"LV_USE_SCALE", "LV_USE_LINE", "LV_USE_IMAGE", "LV_USE_LABEL", "LV_USE_ARC"}},
        {"meter", {"LV_USE_METER"}, {"LV_USE_SCALE", "LV_USE_LINE", "LV_USE_IMAGE", "LV_USE_LABEL"}},
        {"switch", {"LV_USE_SWITCH"}, {"LV_USE_SWITCH"}},
        {"checkbox", {"LV_USE_CHECKBOX"}, {"LV_USE_CHECKBOX"}},
        {"slider", {"LV_USE_SLIDER", "LV_USE_BAR"}, {"LV_USE_SLIDER", "LV_USE_BAR"}},
        {"spinbox",
         {"LV_USE_SPINBOX", "LV_USE_TEXTAREA", "LV_USE_LABEL"},
         {"LV_USE_SPINBOX", "LV_USE_TEXTAREA", "LV_USE_LABEL"}},
        {"textarea", {"LV_USE_TEXTAREA", "LV_USE_LABEL"}, {"LV_USE_TEXTAREA", "LV_USE_LABEL"}},
        {"dropdown", {"LV_USE_DROPDOWN", "LV_USE_LABEL"}, {"LV_USE_DROPDOWN", "LV_USE_LABEL"}},
        {"roller", {"LV_USE_ROLLER", "LV_USE_LABEL"}, {"LV_USE_ROLLER", "LV_USE_LABEL"}},
        {"keyboard",
         {"LV_USE_KEYBOARD", "LV_USE_BTNMATRIX", "LV_USE_TEXTAREA", "LV_USE_LABEL"},
         {"LV_USE_KEYBOARD", "LV_USE_BUTTONMATRIX", "LV_USE_TEXTAREA", "LV_USE_LABEL"}},
        {"list",
         {"LV_USE_LIST", "LV_USE_FLEX", "LV_USE_BTN", "LV_USE_LABEL", "LV_USE_IMG"},
         {"LV_USE_LIST", "LV_USE_FLEX", "LV_USE_BUTTON", "LV_USE_LABEL", "LV_USE_IMAGE"}},
        {"table", {"LV_USE_TABLE", "LV_USE_LABEL"}, {"LV_USE_TABLE", "LV_USE_LABEL"}},
        {"chart", {"LV_USE_CHART"}, {"LV_USE_CHART"}},
        {"tabview",
         {"LV_USE_TABVIEW", "LV_USE_FLEX", "LV_USE_BTNMATRIX", "LV_USE_LABEL"},
         {"LV_USE_TABVIEW", "LV_USE_FLEX", "LV_USE_BUTTON", "LV_USE_LABEL"}},
        {"tileview", {"LV_USE_TILEVIEW", "LV_USE_LABEL"}, {"LV_USE_TILEVIEW", "LV_USE_LABEL"}},
    };
    return table;
}

struct Group {
    const char *title;
    QList<const char *> switches;
};

// Everything the file decides, in the order of lv_conf_template.h.
QList<Group> managed(bool v8) {
    if (v8)
        return {{"Widgets",
                 {"LV_USE_ARC",        "LV_USE_BAR",      "LV_USE_BTN",      "LV_USE_BTNMATRIX",
                  "LV_USE_CANVAS",     "LV_USE_CHECKBOX", "LV_USE_DROPDOWN", "LV_USE_IMG",
                  "LV_USE_LABEL",      "LV_USE_LINE",     "LV_USE_ROLLER",   "LV_USE_SLIDER",
                  "LV_USE_SWITCH",     "LV_USE_TEXTAREA", "LV_USE_TABLE",    "LV_USE_ANIMIMG",
                  "LV_USE_CALENDAR",   "LV_USE_CHART",    "LV_USE_COLORWHEEL", "LV_USE_IMGBTN",
                  "LV_USE_KEYBOARD",   "LV_USE_LED",      "LV_USE_LIST",     "LV_USE_MENU",
                  "LV_USE_METER",      "LV_USE_MSGBOX",   "LV_USE_SPAN",     "LV_USE_SPINBOX",
                  "LV_USE_SPINNER",    "LV_USE_TABVIEW",  "LV_USE_TILEVIEW", "LV_USE_WIN"}},
                {"Layouts. The editor has worked every position out", {"LV_USE_FLEX", "LV_USE_GRID"}},
                {"Themes. Every object is styled by the generated code, as in the editor",
                 {"LV_USE_THEME_DEFAULT", "LV_USE_THEME_BASIC", "LV_USE_THEME_MONO"}}};
    return {{"Widgets",
             {"LV_USE_ANIMIMG",  "LV_USE_ARC",      "LV_USE_ARCLABEL", "LV_USE_BAR",      "LV_USE_BUTTON",
              "LV_USE_BUTTONMATRIX", "LV_USE_CALENDAR", "LV_USE_CANVAS", "LV_USE_CHART",  "LV_USE_CHECKBOX",
              "LV_USE_DROPDOWN", "LV_USE_IMAGE",    "LV_USE_IMAGEBUTTON", "LV_USE_KEYBOARD", "LV_USE_LABEL",
              "LV_USE_LED",      "LV_USE_LINE",     "LV_USE_LIST",     "LV_USE_MENU",     "LV_USE_MSGBOX",
              "LV_USE_ROLLER",   "LV_USE_SCALE",    "LV_USE_SLIDER",   "LV_USE_SPAN",     "LV_USE_SPINBOX",
              "LV_USE_SPINNER",  "LV_USE_SWITCH",   "LV_USE_TABLE",    "LV_USE_TABVIEW",  "LV_USE_TEXTAREA",
              "LV_USE_TILEVIEW", "LV_USE_WIN"}},
            {"Layouts. The editor has worked every position out", {"LV_USE_FLEX", "LV_USE_GRID"}},
            {"Themes. Every object is styled by the generated code, as in the editor",
             {"LV_USE_THEME_DEFAULT", "LV_USE_THEME_SIMPLE", "LV_USE_THEME_MONO"}},
            {"Data binding of LVGL. The generated code has its own", {"LV_USE_OBSERVER"}}};
}

} // namespace

QStringList lvglEnabled(const LvglUse &use) {
    const bool v8 = studio::lvglMajor(use.version) == studio::LvglMajor::V8;
    QSet<QString> on;
    const auto add = [&](const QList<const char *> &names) {
        for (auto name : names)
            on.insert(QString::fromLatin1(name));
    };
    if (use.labels)
        add({"LV_USE_LABEL"});
    if (use.buttons)
        add({v8 ? "LV_USE_BTN" : "LV_USE_BUTTON"});
    // An image can also show a symbol, which LVGL draws as a label.
    if (use.images)
        add({v8 ? "LV_USE_IMG" : "LV_USE_IMAGE", "LV_USE_LABEL"});
    for (const auto &needs : widgetNeeds())
        if (use.controls.contains(QString::fromLatin1(needs.type)))
            add(v8 ? needs.v8 : needs.v9);
    auto names = on.values();
    names.sort();
    return names;
}

QByteArray lvglCheck(const LvglUse &use, qint64 largestBlock, int colorDepth) {
    QByteArray out = "/* What this UI needs from the lv_conf.h of the board, checked when the UI is\n"
                     " * compiled: a missing switch stops the build here with its name, instead of\n"
                     " * with an undeclared function somewhere else. Generated by LVGL Studio:\n"
                     " * every export writes it again, so do not edit it. Define\n"
                     " * STUDIO_NO_CONFIG_CHECK to skip the checks. */\n"
                     "#ifndef STUDIO_CHECK_H\n#define STUDIO_CHECK_H\n\n#ifndef STUDIO_NO_CONFIG_CHECK\n";
    for (const auto &name : lvglEnabled(use)) {
        const auto macro = name.toLatin1();
        out += "#if !defined(" + macro + ") || !(" + macro + ")\n#error \"LVGL Studio: this UI needs " + macro +
               " 1 in lv_conf.h.\"\n#endif\n";
    }
    if (colorDepth > 0) {
        const auto depth = QByteArray::number(colorDepth);
        out += "#if LV_COLOR_DEPTH != " + depth + "\n#error \"LVGL Studio: this export target is for a " + depth +
               "-bit display, LV_COLOR_DEPTH says otherwise.\"\n#endif\n";
    }
    if (largestBlock > 0) {
        // Only when LVGL manages its own pool: a heap of the C library or of
        // an RTOS has no size that the preprocessor can see.
        const auto bytes = QByteArray::number(largestBlock);
        out += "/* The largest image of this UI is read into one block of " + bytes +
               " bytes. */\n" +
               (studio::lvglMajor(use.version) == studio::LvglMajor::V8 ? "#if !LV_MEM_CUSTOM && defined(LV_MEM_SIZE)\n"
                                       : "#if LV_USE_STDLIB_MALLOC == LV_STDLIB_BUILTIN && defined(LV_MEM_SIZE)\n") +
               "#if (LV_MEM_SIZE) <= " + bytes +
               "\n#error \"LVGL Studio: LV_MEM_SIZE is smaller than the largest image of this UI.\"\n"
               "#endif\n#endif\n";
    }
    return out + "#endif\n\n#endif\n";
}

QByteArray lvglConfig(const LvglUse &use) {
    const bool v8 = studio::lvglMajor(use.version) == studio::LvglMajor::V8;
    const auto enabled = lvglEnabled(use);
    QByteArray out = "/* LVGL " + use.version.toLatin1() +
                     " switches for the pages of this project. Generated by LVGL Studio:\n"
                     " * every export writes it again, so do not edit it.\n"
                     " *\n"
                     " * It switches off the widgets, layouts, themes and image formats that the\n"
                     " * pages do not use, and that leaves their code out of the firmware. To use\n"
                     " * it, add this as the last line of lv_conf.h, before its closing #endif:\n"
                     " *\n"
                     " *     #include \"core/studio_lv_conf.h\"\n"
                     " *\n"
                     " * The folder of studio_ui.h has to be on the include path of the LVGL\n"
                     " * sources too. Without that line nothing changes. If code of your own\n"
                     " * creates other LVGL objects, switch what it needs on again after the line:\n"
                     " *\n"
                     " *     #undef LV_USE_CHART\n"
                     " *     #define LV_USE_CHART 1\n"
                     " */\n"
                     "#ifndef STUDIO_LV_CONF_H\n#define STUDIO_LV_CONF_H\n";
    const auto set = [&](const char *name, const QByteArray &value) {
        out += QByteArray("#undef ") + name + "\n#define " + name + " " + value + "\n";
    };
    for (const auto &group : managed(v8)) {
        out += QByteArray("\n/* ") + group.title + ". */\n";
        for (auto name : group.switches) {
            const auto key = QString::fromLatin1(name);
            // LVGL itself does not compile without these: 9.1 names the
            // button matrix in lv_api_map_v8.h whatever the switch says, and
            // the spans of 9.4 use the observer. lv_conf.h cannot ask for
            // the version of LVGL, so they stay on for every 9.x.
            const bool needed = !v8 && (key == "LV_USE_BUTTONMATRIX" ||
                                        (key == "LV_USE_OBSERVER" && enabled.contains("LV_USE_SPAN")));
            set(name, enabled.contains(key) || needed ? "1" : "0");
        }
    }
    if (!v8) {
        // Measured on a 16-bit display: drawing itself needs RGB565, a layer
        // (an object with its own opacity, or a rounded bar) ARGB8888, and
        // an image the layout it is stored in. RGB565A8 is drawn as RGB565
        // through a mask. A display of another depth keeps what lv_conf.h says,
        // and so do A8 and the byte-swapped RGB565 a display driver may ask for.
        const bool rgb888 = use.images && use.format.separateOpaque && use.format.opaque == Pixels::Rgb888;
        out += "\n/* Pixel formats of the software renderer, for a 16-bit display. ARGB8888\n"
               "   stays for objects that are drawn through a layer. */\n"
               "#if LV_COLOR_DEPTH == 16\n";
        set("LV_DRAW_SW_SUPPORT_RGB565", "1");
        set("LV_DRAW_SW_SUPPORT_ARGB8888", "1");
        set("LV_DRAW_SW_SUPPORT_RGB888", rgb888 ? "1" : "0");
        for (auto name : {"LV_DRAW_SW_SUPPORT_RGB565A8", "LV_DRAW_SW_SUPPORT_XRGB8888",
                          "LV_DRAW_SW_SUPPORT_ARGB8888_PREMULTIPLIED", "LV_DRAW_SW_SUPPORT_L8",
                          "LV_DRAW_SW_SUPPORT_AL88", "LV_DRAW_SW_SUPPORT_I1"})
            set(name, "0");
        out += "#endif\n";
    }
    return out + "\n#endif\n";
}

} // namespace studio::firmware
