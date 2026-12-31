#include "exporter.h"
#include "fixture.h"
#include "scene.h"
#include "../preview/glyph.h"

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

// ---- Glyphs with 4 bits a pixel ("fontBpp": 4) ----

// Text in three sizes on a dark and a light page, cut by its label and by the
// screen, and a font that holds nothing but a space.
static QJsonObject glyphProject(const QString &version, const QString &large) {
    auto project = QJsonDocument::fromJson(R"(
    {"format":1,"width":320,"height":240,"initialPage":"home",
     "pages":[
      {"id":"home","bg":"#000000","widgets":[
       {"id":"title","type":"label","x":8,"y":6,"w":304,"h":26,"opacity":0,"fg":"#ffffff",
        "text":"字库灰度 4 位 fontBpp"},
       {"id":"large","type":"label","x":8,"y":38,"w":150,"h":36,"opacity":0,"fg":"#ffcc00","fontSize":22},
       {"id":"blank","type":"label","x":170,"y":38,"w":40,"h":36,"opacity":0,"fontSize":30,"text":" "},
       {"id":"panel","type":"box","x":8,"y":84,"w":304,"h":40,"bg":"#e0a050","fg":"#123456",
        "text":"温度 36 °C"},
       {"id":"go","type":"button","x":8,"y":136,"w":140,"h":40,"bg":"#2060c0","fg":"#ffffff","fontSize":19,
        "text":"确认 OK","action":"push","target":"second"},
       {"id":"cut","type":"label","x":-14,"y":226,"w":200,"h":24,"opacity":0,"fg":"#00ff80",
        "text":"gjpqy cut by the label and by two edges of the screen"}
      ]},
      {"id":"second","bg":"#f0f0f0","widgets":[
       {"id":"dark","type":"label","x":10,"y":10,"w":300,"h":25,"opacity":0,"fg":"#202020",
        "text":"The quick brown fox 0123456789"},
       {"id":"side","type":"label","x":292,"y":100,"w":60,"h":25,"bg":"#ffffff","fg":"#c00000","text":"WWMM"}
      ]}
    ]})")
                       .object();
    assert(!project.isEmpty());
    project["lvgl"] = version;
    auto pages = project["pages"].toArray();
    auto home = pages.at(0).toObject();
    auto widgets = home["widgets"].toArray();
    auto widget = widgets.at(1).toObject();
    widget["text"] = large;
    widgets[1] = widget;
    home["widgets"] = widgets;
    pages[0] = home;
    project["pages"] = pages;
    return project;
}

// Every file of an export by its name below the output directory.
static QMap<QString, QByteArray> exportedFiles(const QString &dir) {
    QMap<QString, QByteArray> files;
    QDirIterator entries(dir, QDir::Files | QDir::Hidden, QDirIterator::Subdirectories);
    while (entries.hasNext()) {
        const auto path = entries.next();
        files.insert(QDir(dir).relativeFilePath(path), readFile(path));
    }
    return files;
}

struct StoredGlyph {
    uint codepoint = 0;
    qsizetype offset = 0;
    int width = 0, height = 0;
    QByteArray metrics; // the row from the width on
};
struct StoredFont {
    QByteArray pixels, rest; // rest: what follows the table of glyphs
    QList<StoredGlyph> glyphs;
};
// One studio_font_<size>.c as the firmware sees it.
static StoredFont storedFont(const QByteArray &source) {
    StoredFont font;
    const auto open = source.indexOf("[] = {"), close = source.indexOf("};", open);
    assert(open > 0 && close > open);
    for (const auto &item : source.mid(open + 6, close - open - 6).split(',')) {
        if (item.trimmed().isEmpty())
            continue;
        bool ok = false;
        font.pixels.append(char(item.trimmed().toInt(&ok, 0)));
        assert(ok);
    }
    const auto table = source.indexOf("[] = {\n", close), end = source.indexOf("};", table);
    assert(table > close && end > table);
    for (const auto &line : source.mid(table + 7, end - table - 7).split('\n')) {
        const auto fields = line.trimmed().split(',');
        if (fields.size() < 7)
            continue;
        StoredGlyph glyph;
        glyph.codepoint = fields[0].mid(1).toUInt();
        glyph.offset = fields[1].trimmed().toInt();
        glyph.width = fields[2].trimmed().toInt();
        glyph.height = fields[3].trimmed().toInt();
        glyph.metrics = fields.mid(2).join(',');
        font.glyphs.append(glyph);
    }
    font.rest = source.mid(end);
    return font;
}

// What a glyph takes with 4 bits a pixel, written out a second time: 16
// levels, rounded; two pixels a byte, the first one in the high half; the
// rows follow each other without padding.
static QByteArray halfBytes(const QByteArray &mask) {
    QByteArray packed;
    for (qsizetype i = 0; i < mask.size(); i += 2) {
        const int first = (uchar(mask.at(i)) * 15 + 127) / 255;
        const int second = i + 1 < mask.size() ? (uchar(mask.at(i + 1)) * 15 + 127) / 255 : 0;
        packed.append(char(first << 4 | second));
    }
    return packed;
}

static void checkGlyphDepth(const QString &version, const QString &font, const QString &tmp,
                            const QString &fixtures) {
    // Three by three pixels with a value on each side of a rounding step:
    // five bytes, and the half byte that is left over is 0.
    const auto steps = QByteArray::fromHex("00ff08097f80f6f711");
    assert(packGlyph(steps) == QByteArray::fromHex("0f0178ef10") && halfBytes(steps) == packGlyph(steps));
    auto shown = steps;
    quantizeGlyph(shown);
    assert(shown == QByteArray::fromHex("00ff00117788eeff11") && packGlyph({}).isEmpty());

    // The last glyph of the 22 px font has an odd number of pixels, so its
    // last byte is half used. Which character has, depends on the rasteriser.
    QRawFont raw(font, 16, QFont::PreferNoHinting);
    assert(raw.isValid());
    raw.setPixelSize(22);
    QString odd;
    for (const QChar ch : QString::fromUtf8("确认温度告警字库灰级半页面校验图片导出固件预览")) {
        Glyph glyph;
        if (odd.isEmpty() && rasterizeGlyph(raw, ch.unicode(), glyph) && glyph.width % 2 && glyph.height % 2)
            odd = ch;
    }
    assert(!odd.isEmpty());
    auto project = glyphProject(version, "i" + odd);
    QString error;
    const auto plain = tmp + "/glyphs-plain-" + version, stated = tmp + "/glyphs-stated-" + version;
    const auto half = fixtures.isEmpty() ? tmp + "/glyphs-half-" + version : fixtures + "/" + version;
    assert(studio::exportFirmware(project, plain, &error, font));
    // Saying 8 is saying nothing: not a byte of the export changes.
    project["fontBpp"] = 8;
    assert(studio::exportFirmware(project, stated, &error, font));
    const auto files8 = exportedFiles(plain);
    assert(files8.size() > 20 && exportedFiles(stated) == files8);
    project["fontBpp"] = 4;
    if (!studio::exportFirmware(project, half, &error, font)) {
        std::fprintf(stderr, "Export of 4-bit glyphs failed [%s] %s\n", qUtf8Printable(half),
                     qUtf8Printable(error));
        std::exit(1);
    }
    const auto files4 = exportedFiles(half);
    // The fonts, the switch that names their format and the two files that
    // describe the delivery: nothing else knows about the choice.
    const QString fonts = "firmware/assets/fonts/", features = "firmware/core/studio_features.h";
    QStringList changed;
    assert(files4.keys() == files8.keys());
    for (auto it = files8.cbegin(); it != files8.cend(); ++it)
        if (files4.value(it.key()) != it.value())
            changed.append(it.key());
    // A font of spaces has no pixels in either format where the rasteriser
    // gives a space none: the one byte that keeps the array valid C. Only
    // the name of the font tells the two files apart then.
    const auto blank = storedFont(files4.value(fonts + "studio_font_30.c"));
    assert(blank.glyphs.size() == 1 && blank.glyphs.at(0).codepoint == 32);
    const auto renamed = QByteArray(files8.value(fonts + "studio_font_30.c")).replace("face_", "face4_");
    if (blank.glyphs.at(0).width * blank.glyphs.at(0).height == 0)
        assert(blank.pixels == QByteArray(1, '\0') && files4.value(fonts + "studio_font_30.c") == renamed);
    assert(changed ==
           QStringList({".studio-export.json", fonts + "studio_font_16.c", fonts + "studio_font_19.c",
                        fonts + "studio_font_22.c", fonts + "studio_font_30.c", fonts + "studio_fonts.c",
                        features, "更新清单.md"}));
    assert(!files8.value(features).contains("STUDIO_GLYPH_BITS"));
    assert(files4.value(features) ==
           QByteArray(files8.value(features))
               .replace("#define STUDIO_HAS_TEXT 1\n",
                        "#define STUDIO_HAS_TEXT 1\n#define STUDIO_GLYPH_BITS 4\n"));
    // Neither kind of project carries the code of the other.
    const auto code8 = files8.value(fonts + "studio_fonts.c"), code4 = files4.value(fonts + "studio_fonts.c");
    assert(code8.contains("LV_FONT_GLYPH_FORMAT_A8") && code8.contains("out->bpp = 8;") &&
           code8.contains("memcpy(") && !code8.contains("LV_FONT_GLYPH_FORMAT_A4") &&
           !code8.contains("out->bpp = 4;") && !code8.contains("STUDIO_GLYPH_BITS"));
    assert(code4.contains("LV_FONT_GLYPH_FORMAT_A4") && code4.contains("out->bpp = 4;") &&
           code4.contains("STUDIO_GLYPH_BITS != 4") && !code4.contains("LV_FONT_GLYPH_FORMAT_A8") &&
           !code4.contains("out->bpp = 8;") && !code4.contains("memcpy("));
    assert(code4.contains("SIL OPEN FONT LICENSE"));
    // The fonts of the two kinds have different names, in the files that
    // define them and in the one that hands them out: a font file left from
    // an export of the other kind fails to link, where its bytes would be
    // read in the wrong layout (and, from 4-bit data, past their end).
    assert(code8.count("studio_face_") == 8 && !code8.contains("studio_face4_"));
    assert(code4.count("extern const lv_font_t studio_face4_") == 4 &&
           code4.count("return &studio_face4_") == 4 &&
           !code4.contains("extern const lv_font_t studio_face_") && !code4.contains("&studio_face_"));
    for (const int size : {16, 19, 22, 30}) {
        const auto name = fonts + QString("studio_font_%1.c").arg(size);
        const auto face = QByteArray::number(size) + " = {\n";
        assert(files8.value(name).contains("const lv_font_t studio_face_" + face) &&
               !files8.value(name).contains("studio_face4_"));
        assert(files4.value(name).contains("const lv_font_t studio_face4_" + face) &&
               !files4.value(name).contains("studio_face_"));
        assert(code8.contains("extern const lv_font_t studio_face_" + QByteArray::number(size) + ";\n") &&
               code4.contains("extern const lv_font_t studio_face4_" + QByteArray::number(size) + ";\n"));
    }
    assert(files4.value(fonts + "studio_glyphs.h") == files8.value(fonts + "studio_glyphs.h"));
    // Only the notes of a 4-bit project speak of the format.
    assert(QString::fromUtf8(files4.value("更新清单.md")).contains("字库按 4 位灰度导出") &&
           !QString::fromUtf8(files8.value("更新清单.md")).contains("位灰度"));

    qsizetype oddWidths = 0;
    for (const int size : {16, 19, 22}) {
        const auto name = fonts + QString("studio_font_%1.c").arg(size);
        const auto font8 = storedFont(files8.value(name)), font4 = storedFont(files4.value(name));
        assert(!font8.glyphs.isEmpty() && font4.glyphs.size() == font8.glyphs.size() &&
               font4.rest == QByteArray(font8.rest).replace("studio_face_", "studio_face4_"));
        raw.setPixelSize(size);
        qsizetype at8 = 0, at4 = 0;
        for (qsizetype i = 0; i < font8.glyphs.size(); ++i) {
            const auto &glyph8 = font8.glyphs.at(i), &glyph4 = font4.glyphs.at(i);
            Glyph glyph;
            assert(rasterizeGlyph(raw, glyph8.codepoint, glyph));
            assert(glyph4.codepoint == glyph8.codepoint && glyph4.metrics == glyph8.metrics);
            assert(glyph8.width == glyph.width && glyph8.height == glyph.height);
            // A byte a pixel as it always was, and half a byte a pixel:
            // (width * height * 4 + 7) / 8 bytes, each glyph from a whole byte.
            const qsizetype area = qsizetype(glyph.width) * glyph.height, bytes = (area * 4 + 7) / 8;
            assert(glyph8.offset == at8 && font8.pixels.mid(at8, area) == glyph.mask);
            assert(glyph4.offset == at4 && font4.pixels.mid(at4, bytes) == halfBytes(glyph.mask));
            at8 += area;
            at4 += bytes;
            oddWidths += glyph.width % 2;
        }
        // The last glyph ends where the array ends.
        assert(at8 == font8.pixels.size() && at4 == font4.pixels.size());
        assert(at4 * 2 >= at8 && at4 * 2 <= at8 + font8.glyphs.size());
        // The file shrinks by what the bytes took: "0xNN," each.
        assert(files8.value(name).size() - files4.value(name).size() >= (at8 - at4) * 5);
        if (size == 22) {
            const auto &last = font4.glyphs.constLast();
            assert(font4.glyphs.size() == 2 && last.codepoint == odd.at(0).unicode());
            assert(last.width % 2 && last.height % 2 && !(uchar(font4.pixels.back()) & 0x0f));
        }
    }
    assert(oddWidths > 5);

    // What is neither 4 nor 8 is refused, and the export stays as it was.
    for (const QJsonValue &bad : {QJsonValue(2), QJsonValue(16), QJsonValue(4.5), QJsonValue("4"),
                                  QJsonValue(true), QJsonValue(QJsonValue::Null)}) {
        project["fontBpp"] = bad;
        assert(!studio::exportFirmware(project, half, &error, font) && error.contains("fontBpp"));
    }
    assert(exportedFiles(half) == files4);

    // An export target chooses for itself, or follows the project.
    project["fontBpp"] = 4;
    project["targets"] =
        QJsonArray{QJsonObject{{"name", "fine"}, {"fontBpp", 8}}, QJsonObject{{"name", "same"}}};
    assert(studio::targetsError(project).isEmpty());
    const auto fine = studio::targetProject(project, "fine");
    assert(fine["fontBpp"] == 8 && !fine["target"].toObject().contains("fontBpp"));
    assert(studio::targetProject(project, "same")["fontBpp"] == 4);
    const auto targets = tmp + "/glyphs-targets-" + version;
    assert(studio::exportTargets(project, targets, &error, font));
    const QString notes = "更新清单.md";
    auto fine8 = exportedFiles(targets + "/fine"), same4 = exportedFiles(targets + "/same");
    assert(QString::fromUtf8(same4.value(notes)).contains("字库按 4 位灰度导出") &&
           !QString::fromUtf8(fine8.value(notes)).contains("位灰度"));
    // The notes of the project send the user to the page properties, and
    // name the verification as the editor does. The notes of a target send
    // him to the dialog of the targets first: the target may have chosen 4
    // bits itself, which the editor shows while that target is viewed.
    const QString toPage = "要改回 8 位，在页面属性的“字库灰度”里选择。",
                  toTarget = "要改回 8 位，在“导出目标…”里这个目标的“字库灰度”列选择；",
                  sameLevels = "编辑器的预览和逐页核对按同样的 16 级显示",
                  ownLevels = "在编辑器的工具栏选中这个目标查看时，画布、预览和逐页核对按同样的 16 级显示";
    const auto notes4 = QString::fromUtf8(files4.value(notes));
    assert(notes4.contains(toPage) && notes4.contains(sameLevels) && !notes4.contains("导出目标…") &&
           !notes4.contains(ownLevels) && !notes4.contains("页面校验"));
    const auto sameNotes = QString::fromUtf8(same4.value(notes));
    assert(sameNotes.contains(toTarget) && sameNotes.contains(ownLevels) && !sameNotes.contains(toPage) &&
           !sameNotes.contains(sameLevels));
    // The notes name the target, and the record of the export holds their
    // digest: every other file is the one of a project that says the same.
    auto expected8 = files8, expected4 = files4;
    for (auto *files : {&fine8, &same4, &expected8, &expected4})
        assert(files->remove(notes) == 1 && files->remove(".studio-export.json") == 1);
    assert(fine8 == expected8 && same4 == expected4);
    project.remove("fontBpp");
    project["targets"] = QJsonArray{QJsonObject{{"name", "small"}, {"fontBpp", 4}}};
    assert(studio::targetsError(project).isEmpty() &&
           studio::targetProject(project, "small")["fontBpp"] == 4);
    // A target that chose 4 bits on its own, in a project with 8: the same
    // files as a project with 4, and notes that do not claim the editor shows
    // 16 levels or that the page properties hold the setting.
    const auto alone = tmp + "/glyphs-alone-" + version;
    assert(studio::exportTargets(project, alone, &error, font));
    auto small4 = exportedFiles(alone + "/small");
    const auto smallNotes = QString::fromUtf8(small4.value(notes));
    assert(smallNotes.contains("字库按 4 位灰度导出") && smallNotes.contains(toTarget) &&
           smallNotes.contains(ownLevels) && !smallNotes.contains(toPage) &&
           !smallNotes.contains(sameLevels));
    assert(small4.remove(notes) == 1 && small4.remove(".studio-export.json") == 1 && small4 == expected4);
    for (const QJsonValue &bad : {QJsonValue(2), QJsonValue("8"), QJsonValue(true)}) {
        project["targets"] = QJsonArray{QJsonObject{{"name", "small"}, {"fontBpp", bad}}};
        QString reason;
        assert(studio::targetsError(project).contains("fontBpp"));
        assert(studio::resolveProject(project, &reason).isEmpty() && reason.contains("fontBpp"));
    }
    // What a target chose stands at the top of its project, not under "target".
    auto inner = fine;
    inner["target"] = QJsonObject{{"name", "fine"}, {"fontBpp", 4}};
    assert(!studio::targetsError(inner).isEmpty());

    // A project that exports no glyph has nothing to store in either format:
    // choosing 4 bits changes no file of it, and its notes say nothing of fonts.
    auto bare = QJsonDocument::fromJson(R"(
    {"format":1,"width":160,"height":80,"initialPage":"home",
     "pages":[{"id":"home","bg":"#000000","widgets":[
       {"id":"level","type":"bar","x":10,"y":30,"w":140,"h":16,"value":40}]}]})")
                    .object();
    assert(!bare.isEmpty());
    bare["lvgl"] = version;
    const auto bare8 = tmp + "/glyphs-bare8-" + version, bare4 = tmp + "/glyphs-bare4-" + version;
    assert(studio::exportFirmware(bare, bare8, &error, font));
    bare["fontBpp"] = 4;
    assert(studio::exportFirmware(bare, bare4, &error, font));
    const auto bareFiles = exportedFiles(bare8);
    assert(bareFiles.contains(fonts + "studio_fonts.c") && !bareFiles.contains(fonts + "studio_glyphs.h") &&
           !bareFiles.contains(fonts + "studio_font_16.c"));
    assert(!bareFiles.value(features).contains("STUDIO_GLYPH_BITS") &&
           !QString::fromUtf8(bareFiles.value(notes)).contains("位灰度"));
    assert(exportedFiles(bare4) == bareFiles);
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
        const auto simulator = tmp.filePath(version + "/output");
        assert(!studio::exportSimulatorFirmware(catalog(project), simulator, &error, tmp.filePath("absent.otf")));
        assert(error.contains("无法载入项目字体"));
        assert(!QFile::exists(simulator + "/firmware/studio_pixels.bin"));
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
        // The same checks for glyphs with 4 bits a pixel, and their fixture.
        checkGlyphDepth(version, font, tmp.path(), argc == 2 ? app.arguments().at(1) + "-font4" : QString());
    }
}
