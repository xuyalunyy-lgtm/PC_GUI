#include "catalog.h"
#include "document.h"
#include "scene.h"

#include <QCryptographicHash>
#include <QFile>
#include <QDir>
#include <QJsonDocument>
#include <QTemporaryDir>
#include <QTest>
#include <QtEndian>
#include <limits>

using namespace studio;

namespace {
QRect geometry(const QJsonObject &widget) {
    return {widget["x"].toInt(), widget["y"].toInt(), widget["w"].toInt(), widget["h"].toInt()};
}

QJsonObject instance(const QString &id, const QString &reference) {
    auto result = makeWidget(id, "component", {0, 0, 100, 40});
    result["componentId"] = reference;
    return result;
}

QJsonObject withChildren(QJsonObject project, QJsonArray children) {
    auto page = project["pages"].toArray().first().toObject();
    page["widgets"] = children;
    project["pages"] = QJsonArray{page};
    return project;
}

QString pixels(const QByteArray &rgba) {
    return QString::fromLatin1(rgba.toBase64());
}

QJsonObject animatedImage() {
    auto image = makeWidget("picture", "image", {0, 0, 4, 2});
    image["imageWidth"] = 2;
    image["imageHeight"] = 1;
    image["pixels"] = pixels(QByteArray::fromHex("ff00008000ff0040"));
    image["frames"] = QJsonArray{pixels("abcd1234"), pixels("WXYZ5678")};
    image["frameMs"] = 20;
    return image;
}
} // namespace

class StructureTests : public QObject {
    Q_OBJECT
    QString release;

    QJsonObject project(bool gallery = false) const {
        auto result = gallery ? galleryProject() : blankProject();
        result["lvgl"] = release;
        return result;
    }

private slots:
    void initTestCase_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("LVGL 8.4") << QString("8.4.0");
        QTest::newRow("LVGL 9.5") << QString("9.5.0");
    }

    void init() {
        QFETCH_GLOBAL(QString, version);
        release = version;
    }

    void compressionSettings() {
        auto p = project();
        QCOMPARE(readSettings(p).imageCompression, "none");
        p["imageCompression"] = "zlib";
        QCOMPARE(validate(p), "图片压缩 imageCompression 应为 none 或 lz4。");
        p["imageCompression"] = "lz4";
        QCOMPARE(validate(p), "LZ4 图片压缩需要读入 RAM 或后台预读，直接寻址 Flash 无法解压。");
        QCOMPARE(settingsError(p, Contract::Export), validate(p));
        p["imageAccess"] = "read";
        QCOMPARE(validate(p), QString());
        QJsonObject row{{"name", "board"}, {"imageAccess", "direct"}};
        p["targets"] = QJsonArray{row};
        QVERIFY(validate(p).contains("LZ4"));
        row["imageCompression"] = "none";
        p["targets"] = QJsonArray{row};
        QCOMPARE(validate(p), QString());
    }

    void settingsDefaults() {
        auto p = project();
        p.remove("keepParents");
        const auto s = readSettings(p);
        QCOMPARE(s.keepParents, 1);
        QCOMPARE(s.imageAccess, "direct");
        QCOMPARE(s.imageSwap, "staged");
        QCOMPARE(s.fontBpp, 8);
        QVERIFY(settingsError(p, Contract::Export).isEmpty());
        QVERIFY(!settingsError(p, Contract::Document).isEmpty());
        QCOMPARE(s.lvgl, release == "8.4.0" ? LvglMajor::V8 : LvglMajor::V9);
    }

    void settingsContract() {
        auto p = project();
        const auto original = p;
        p["format"] = 2;
        p["width"] = 0;
        p["imageFormat"] = "unknown";
        p["imageAccess"] = "unknown";
        p["imageSwap"] = false;
        p["fontBpp"] = 2;
        p["diagnostics"] = 1;
        p["initialPage"] = "absent";
        QCOMPARE(validate(p), "请选择原生版格式 1 的 LVGL 8.4.0 或 9.5.0 工程。");
        p["format"] = 1;
        QCOMPARE(validate(p), "屏幕尺寸或父页保留深度无效。");
        p["width"] = 2048;
        QCOMPARE(validate(p), "图片读取方式 imageAccess 应为 direct、read 或 readahead。");
        p.remove("imageAccess");
        QCOMPARE(validate(p), "图片格式 imageFormat 应为 rgb565、rgb565-argb8888、rgb888 或 argb8888。");
        p.remove("imageFormat");
        QCOMPARE(validate(p), "换帧方式 imageSwap 应为 staged 或 inplace。");
        p.remove("imageSwap");
        QCOMPARE(validate(p), "诊断信息 diagnostics 应为 true 或 false。");
        p.remove("diagnostics");
        QCOMPARE(validate(p), "字库灰度 fontBpp 应为 4 或 8。");
        p.remove("fontBpp");
        QCOMPARE(validate(p), "找不到起始页。");
        for (const auto key : {"width", "height", "keepParents"}) {
            auto missing = original;
            missing.remove(key);
            QCOMPARE(validate(missing), "屏幕尺寸或父页保留深度无效。");
        }
        p = original;
        p["imageStorage"] = "legacy";
        QCOMPARE(validate(p), QString());
        p["targets"] = QJsonArray{QJsonObject{{"name","small"}, {"imageAccess","invalid"}, {"colorDepth", 1}}};
        QCOMPARE(validate(p), "导出目标 small 的 imageAccess 应为 direct、read、readahead");
        p["target"] = QJsonObject{{"imageSwap", "inplace"}};
        QCOMPARE(validate(p), "导出目标 target 无效");
    }

    void controlCharacters() {
        Document doc;
        auto label = makeWidget("title", "label", {0, 0, 200, 40}, "第一行\r\n第二行\t标题");
        const auto valid = withChildren(project(), {label});
        QString why;
        QVERIFY2(doc.load(valid, &why), qPrintable(why));
        for (int code : {0, 1, 11, 27, 31, 127, 133, 159}) {
            label["text"] = QString("文本") + QChar(code);
            const auto bad = withChildren(project(), {label});
            const auto tag = QString("U+%1").arg(code, 4, 16, QChar('0')).toUpper();
            QVERIFY(!doc.load(bad, &why));
            QVERIFY2(why.contains("title") && why.contains("控制字符") && why.contains(tag), qPrintable(why));
            QCOMPARE(doc.project(), valid);
            QVERIFY(resolveProject(bad, &why).isEmpty());
            QVERIFY(why.contains(tag));
        }
        QVERIFY(doc.select("title"));
        QVERIFY(!doc.changeWidget({{"text", label["text"]}}));
        QCOMPARE(doc.project(), valid);
        QVERIFY(doc.undo.isClean());
        auto badInstance = instance("card", "template");
        badInstance["overrides"] = QJsonObject{{"title", QJsonObject{{"text", label["text"]}}}};
        label["text"] = "标题";
        auto sample = withChildren(project(), {badInstance});
        sample["components"] =
            QJsonArray{QJsonObject{{"id", "template"}, {"name", "卡片"}, {"widgets", QJsonArray{label}}}};
        QVERIFY(!doc.load(sample, &why));
        QVERIFY2(why.contains("card/title") && why.contains("U+009F"), qPrintable(why));
    }

    void videoReferences() {
        Document doc;
        auto node = animatedImage();
        node["videoId"] = "clip1";
        auto data = project();
        const QJsonObject clip{{"id", "clip1"}, {"durationMs", 32000}, {"mp4", "AA=="}};
        data["videos"] = QJsonArray{clip};
        QVERIFY(!doc.load(withChildren(data, {node})));
        node.remove("frames");
        node.remove("frameMs");
        QVERIFY(!doc.load(withChildren(project(), {node})));
        QVERIFY(doc.load(withChildren(data, {node})));
        auto second = node;
        second["id"] = "other";
        QVERIFY(!doc.load(withChildren(data, {node, second})));
        data["videos"] = QJsonArray{clip, clip};
        QVERIFY(!doc.load(withChildren(data, {node})));
    }

    void portableProjectPreservesMediaAndExtensions() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto json = dir.filePath("原始工程.JSON");
        const auto compact = dir.filePath("独立工程.lvgs");
        const auto restored = dir.filePath("还原工程.json");
        const auto film = QByteArray::fromHex("000000186674797069736f6d00ffffff").repeated(32);
        const auto opaque = QByteArray::fromHex("fa12f3ff").repeated(128 * 128);
        auto changed = opaque;
        changed[5] = 0;
        auto clear = changed;
        clear[3] = 0; // RGB content of a fully transparent pixel is still significant.
        auto animation = makeWidget("picture", "image", {0, 0, 128, 128});
        animation["pixels"] = pixels(opaque);
        animation["frames"] = QJsonArray{pixels(changed), pixels(changed), pixels(clear), pixels(opaque)};
        animation["frameMs"] = 87;
        auto copy = instance("copy", "badge");
        copy["overrides"] = QJsonObject{{"picture", QJsonObject{{"pixels", pixels(clear)}}}};
        auto video = makeWidget("video", "image", {0, 0, 1, 1});
        video["videoId"] = "clip";
        video["pixels"] = pixels("abcd");
        auto input = withChildren(project(), {copy, video});
        input["components"] =
            QJsonArray{QJsonObject{{"id", "badge"}, {"name", "图标"}, {"widgets", QJsonArray{animation}}}};
        input["videos"] = QJsonArray{
            QJsonObject{{"id", "clip"}, {"name", "视频.mp4"}, {"durationMs", 4321}, {"mp4", pixels(film)}}};
        input["extension"] =
            QJsonObject{{"note", "@0"}, {"pixels", "@1"}, {"frames", QJsonArray{"test", 42}}};
        QString error;
        Document doc;
        QVERIFY2(doc.load(input, &error), qPrintable(error));
        QVERIFY2(doc.save(json, &error), qPrintable(error));
        Document old;
        QVERIFY2(old.open(json, &error), qPrintable(error));
        QVERIFY2(old.save(compact, &error), qPrintable(error));
        QFile container(compact);
        QVERIFY(container.open(QIODevice::ReadOnly));
        const auto bytes = container.readAll();
        container.close();
        QVERIFY(bytes.startsWith("LVGS"));
        QVERIFY(bytes.contains(film)); // The video stream is stored without transcoding.
        // The JSON stores only hashes. Two repeated frames and an instance
        // override reuse their bytes, even across different image fields.
        QCOMPARE(QDir(json + ".assets").entryList({"*.rgba"}, QDir::Files).size(), 4);
        // Only unreferenced, content-addressed images are removed on save.
        const QDir assets(json + ".assets");
        const QString stale = QString(64, QChar('0')) + ".rgba";
        for (const auto &name : {stale, QString("notes.rgba"), QString("keep.txt")}) {
            QFile extra(assets.filePath(name));
            QVERIFY(extra.open(QIODevice::WriteOnly));
            QCOMPARE(extra.write("data"), 4);
        }
        QVERIFY2(doc.save(json, &error), qPrintable(error));
        QVERIFY(!assets.exists(stale));
        QVERIFY(assets.exists("notes.rgba") && assets.exists("keep.txt"));
        QCOMPARE(assets.entryList({"*.rgba"}, QDir::Files).size(), 5);
        QVERIFY(QFile::remove(assets.filePath("notes.rgba")) && QFile::remove(assets.filePath("keep.txt")));
        QVERIFY(QFileInfo(json).size() < opaque.size());
        QVERIFY(bytes.size() < opaque.size());
        QCOMPARE(bytes.at(4), char(2));
        QVERIFY(QFile::remove(json)); // No dependency on the source file.
        Document reopened;
        QVERIFY2(reopened.open(compact, &error), qPrintable(error));
        QCOMPARE(reopened.project(), input);
        QCOMPARE(reopened.renderList(), doc.renderList());
        QVERIFY2(reopened.save(compact, &error), qPrintable(error));
        QVERIFY2(reopened.save(restored, &error), qPrintable(error));
        QFile plain(restored);
        QVERIFY(plain.open(QIODevice::ReadOnly));
        const auto refs = plain.readAll();
        QVERIFY(refs.contains("$rgba"));
        QVERIFY(!refs.contains(opaque.toBase64()));
        Document roundtrip;
        QVERIFY2(roundtrip.open(restored, &error), qPrintable(error));
        QCOMPARE(roundtrip.project(), input);

        const auto digest = QCryptographicHash::hash(opaque, QCryptographicHash::Sha256).toHex();
        QFile asset(restored + ".assets/" + QString::fromLatin1(digest) + ".rgba");
        QVERIFY(asset.open(QIODevice::WriteOnly));
        QCOMPARE(asset.write("fake"), 4);
        asset.close();
        const auto previous = roundtrip.project();
        QVERIFY(!roundtrip.open(restored, &error));
        QVERIFY(error.contains(".rgba"));
        QCOMPARE(roundtrip.project(), previous);
        QVERIFY(!roundtrip.save(restored, &error));
        QCOMPARE(QFileInfo(asset).size(), 4);
        QVERIFY2(reopened.open(compact, &error), qPrintable(error));
        QCOMPARE(reopened.project(), input);
    }

    void corruptPortableProjectCannotReplaceCurrentWork() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto path = dir.filePath("损坏工程.lvgs");
        Document doc;
        QString error;
        QVERIFY(doc.load(withChildren(project(), {animatedImage()})));
        QVERIFY2(doc.save(path, &error), qPrintable(error));
        QFile file(path);
        QVERIFY(file.open(QIODevice::ReadOnly));
        const auto valid = file.readAll();
        file.close();
        QVERIFY(doc.addPage());
        const auto original = doc.project();
        const auto revision = doc.revision();
        QList<QByteArray> invalid{valid.first(7), valid.chopped(1), valid + "extra"};
        auto damaged = valid;
        damaged[17] ^= 1;
        invalid.append(damaged);
        auto future = valid;
        future[4] = 77;
        invalid.append(future);
        // Exercise structural limits independently of accidental corruption.
        for (qsizetype offset : {qsizetype(9), qsizetype(13), valid.size() - 40, valid.size() - 36}) {
            auto oversized = valid.chopped(32);
            qToLittleEndian<quint32>(0xffffffffu, oversized.data() + offset);
            oversized.append(QCryptographicHash::hash(oversized, QCryptographicHash::Sha256));
            invalid.append(oversized);
        }
        for (const auto &bad : invalid) {
            QVERIFY(file.open(QIODevice::WriteOnly));
            QCOMPARE(file.write(bad), bad.size());
            file.close();
            QVERIFY(!doc.open(path, &error));
            QVERIFY(!error.isEmpty());
            QCOMPARE(doc.project(), original);
            QCOMPARE(doc.revision(), revision);
            QVERIFY(doc.dirty());
            QVERIFY(!doc.save(path, &error));
            QVERIFY(!Document().save(path, &error));
            QVERIFY(file.open(QIODevice::ReadOnly));
            QCOMPARE(file.readAll(), bad);
            file.close();
        }
    }

    void anchorsKeepOffsetsAcrossResolutionChanges() {
        Document doc;
        auto node = makeWidget("corner", "button", {195, 185, 100, 35});
        QVERIFY(doc.load(withChildren(project(), {node})));
        QVERIFY(doc.select("corner"));
        QVERIFY(doc.setAnchor("end", "end"));
        QCOMPARE(geometry(doc.selectedWidget()), QRect(195, 185, 100, 35));
        QCOMPARE(geometry(doc.sourceWidget("corner")), QRect(-25, -20, 100, 35));
        QVERIFY(doc.configurePage("首页", "#ffffff", true, {480, 320}));
        QCOMPARE(geometry(doc.selectedWidget()), QRect(355, 265, 100, 35));
        QVERIFY(doc.resizeSelection({338, 260, 117, 40}));
        QCOMPARE(geometry(doc.sourceWidget("corner")), QRect(-25, -20, 117, 40));
        QVERIFY(doc.setAnchor("center", "center"));
        QCOMPARE(geometry(doc.selectedWidget()), QRect(338, 260, 117, 40));
        QVERIFY(doc.groupSelection("absolute"));
        QCOMPARE(geometry(doc.widgetById(doc.selection() + "/corner")), QRect(338, 260, 117, 40));
        QVERIFY(doc.setPageLayout({{"padding", 10}}));
        QVERIFY(doc.setAnchor("end", "end"));
        QVERIFY(doc.changeWidget({{"widthPercent", 50}}));
        QCOMPARE(geometry(doc.selectedWidget()), QRect(235, 270, 230, 40));
        QVERIFY(!doc.setAnchor("invalid", "start"));
    }

    void demandRows() {
        Document doc;
        auto list = makeWidget("tracks", "list", {0, 0, 160, 106}, "One\nTwo");
        list["textSignal"] = "songs";
        list["fontSize"] = 16;
        auto p = project();
        auto source = QJsonObject{{"id", "songs"}, {"type", "rows"}, {"length", 16}, {"max", 911}};
        p["data"] = QJsonArray{source};
        QCOMPARE(doc.load(withChildren(p, {list})), release == "9.5.0");
        source["max"] = 910;
        source["length"] = 2;
        p["data"] = QJsonArray{source};
        QVERIFY(!doc.load(withChildren(p, {list})));
        source["length"] = 16;
        p["data"] = QJsonArray{source};
        list["visibleSignal"] = "songs";
        QVERIFY(!doc.load(withChildren(p, {list})));
        list.remove("visibleSignal");
        auto label = makeWidget("caption", "label", {0, 0, 100, 24}, "Test");
        label["textSignal"] = "songs";
        QVERIFY(!doc.load(withChildren(p, {label})));
        QVERIFY(doc.load(withChildren(p, {list})));
        QVERIFY(doc.select("tracks"));
        const auto bound = doc.project();
        QVERIFY(doc.changeWidget({{"textSignal", ""}}));
        const auto unbound = doc.project();
        QVERIFY(bound != unbound);
        doc.undo.undo();
        QCOMPARE(doc.project(), bound);
        doc.undo.redo();
        QCOMPARE(doc.project(), unbound);
        doc.undo.undo();
        doc.run();
        QVERIFY(!doc.renderList().first().toObject().contains("rowCount"));
        Sample v;
        for (int count : {0, 1, 3, 4, 910}) {
            v.custom["songs"] = count;
            doc.setSample(v);
            QCOMPARE(doc.renderList().first().toObject()["rowCount"].toInt(-1), count);
        }
    }

    void stateBindings() {
        Document doc;
        auto label = makeWidget("title", "label", {0, 0, 180, 30}, "Idle");
        label["textSignal"] = "door";
        const QJsonObject row{{"from", 1}, {"to", 1}, {"text", "Open"}};
        label["textMap"] = QJsonArray{row, row};
        QVERIFY(!doc.load(withChildren(project(), {label})));
        label["textMap"] = QJsonArray{row};
        label["textFormat"] = "{}";
        QVERIFY(!doc.load(withChildren(project(), {label})));
        label.remove("textFormat");
        label["colorSignal"] = "temperature";
        label["colorMap"] = QJsonArray{QJsonObject{{"from", 36}, {"to", 50}, {"fg", "#ff0000"}}};
        auto image = animatedImage();
        image["frameSignal"] = "temperature";
        auto button = makeWidget("submit", "button", {0, 40, 80, 30}, "OK");
        button["action"] = "confirm";
        button["enabledSignal"] = "door";
        QVERIFY(doc.load(withChildren(project(), {label, image, button})));
        for (const auto &id : {"title", "picture", "submit"}) {
            QVERIFY(doc.select(id));
            const auto bound = doc.project();
            QJsonObject clear;
            for (const auto &key : {"textMap", "colorMap", "colorSignal", "frameSignal", "enabledSignal"})
                if (doc.selectedWidget().contains(key))
                    clear[key] = QJsonValue::Null;
            if (clear.contains("textMap"))
                clear["textSignal"] = "";
            QVERIFY(doc.changeWidget(clear));
            const auto unbound = doc.project();
            QVERIFY(bound != unbound);
            doc.undo.undo();
            QCOMPARE(doc.project(), bound);
            doc.undo.redo();
            QCOMPARE(doc.project(), unbound);
            doc.undo.undo();
        }
        doc.run();
        Sample v;
        v.door = true;
        doc.setSample(v);
        auto list = doc.renderList();
        QCOMPARE(list.at(0).toObject()["text"].toString(), "Open");
        QCOMPARE(list.at(0).toObject()["fg"].toString(), "#ff0000");
        QCOMPARE(list.at(1).toObject()["frameIndex"].toInt(-1), 0);
        v.temperature = 2;
        v.door = false;
        doc.setSample(v);
        list = doc.renderList();
        QCOMPARE(list.at(0).toObject()["text"].toString(), "Idle");
        QCOMPARE(list.at(1).toObject()["frameIndex"].toInt(), 2);
        QVERIFY(list.at(2).toObject()["disabled"].toBool());
    }

    void controlContracts() {
        const QStringList types{
            "label", "button", "box", "image", "line", "led", "bar", "slider", "arc", "switch",
            "checkbox", "dropdown", "roller", "textarea", "spinbox", "spinner", "keyboard", "list",
            "table", "chart", "tabview", "tileview", "spangroup", "scale", "meter"};
        QCOMPARE(controlTypes(), types);
        const QSet<QString> ranges{"bar", "slider", "arc", "spinbox", "scale", "meter", "led"};
        const auto values = ranges | QSet<QString>{"switch", "checkbox", "dropdown", "roller"};
        const QSet<QString> content{"list", "table", "chart"};
        const QSet<QString> events{"button", "slider", "arc", "switch", "checkbox", "spinbox",
                                   "dropdown", "roller", "list", "textarea"};
        const QHash<QString, int> limits{{"list", 128}, {"dropdown", 64}, {"roller", 64},
                                         {"table", 64}, {"tabview", 16}, {"tileview", 16}};
        for (const auto &type : types + QStringList{"container", "custom_container", "component", "unknown"}) {
            QCOMPARE(usesRange(type), ranges.contains(type));
            QCOMPARE(acceptsValue(type), values.contains(type));
            QCOMPARE(acceptsContent(type), content.contains(type));
            QCOMPARE(reportsEvent(type), events.contains(type));
            QCOMPARE(controlRowLimit(type), limits.value(type));
        }
        QStringList order;
        for (const auto &entry : catalog())
            order << entry.type;
        QCOMPARE(order.join(' '),
                 QString("label button box line image spangroup bar led arc spinner scale meter "
                         "switch checkbox slider dropdown roller spinbox textarea keyboard list table "
                         "chart tabview tileview container custom_container"));
    }

    void controlDiagnostics() {
        auto check = [&](QString type, const QJsonObject &fields, QString message) {
            auto w = makeWidget("item", type, {0, 0, 60, 30});
            for (auto it = fields.begin(); it != fields.end(); ++it)
                w[it.key()] = it.value();
            QString error;
            const auto result = resolveProject(withChildren(project(), {w}), &error);
            QCOMPARE(error, "home/item · " + message);
            QVERIFY(result.isEmpty());
        };
        check("other", {}, "未知控件类型 other");
        check("meter", {{"w", 7}}, "刻度盘与仪表布局后的直径须为 8 至 1024 像素");
        check("slider", {{"textSignal", "temperature"}, {"min", 40000}}, "该控件不支持文字绑定");
        check("slider", {{"min", 40000}}, "数值应为 -32768 至 32767 的整数");
        check("bar", {{"value", 101}}, "需满足最小值 ≤ 当前值 ≤ 最大值，且上下限不同");
        check("switch", {{"value", 2}}, "开关和复选框的初始状态须为 0 或 1");
        check("keyboard", {{"value", 3}}, "键盘布局可选英文小写、英文大写或数字");
        check("list", {}, "内容须有 1 至 128 行");
        check("dropdown", {}, "内容须有 1 至 64 行");
        check("tileview", {}, "内容须有 1 至 16 行");
        check("list", {{"text", "A\n"}, {"value", 8}}, "选项不能为空");
        check("table", {{"text", QString(16, '\t') + "a"}}, "表格最多 16 列");
        check("roller", {{"text", "a"}, {"value", 1}}, "选项序号超出范围，从 0 开始");
        check("chart", {{"text", "1"}}, "曲线需要 2 至 64 个逗号分隔的采样值");
        check("chart", {{"text", "1,101"}}, "采样值须为 0 至 100 的整数，用半角逗号分隔");
        check("spangroup", {}, "富文本需要 1 至 64 个片段");
        for (const auto &key : {"textSignal", "visibleSignal", "valueSignal", "event", "textFormat"})
            check("label", {{key, 1}}, QString(key) + " 应为文字");
        check("label", {{"textSignal", "door"}}, "显示内容须绑定已定义的整数或文本数据点：door");
        check("table", {{"textSignal", "temperature"}},
              "列表、表格和图表的内容须绑定文本数据点，不带显示格式：temperature");
        check("label", {{"textSignal", "temperature"}, {"textDecimals", 4}},
              "小数位数须为 0 至 3，且只用于整数数据点");
        check("label", {{"textFormat", "{}"}}, "显示格式需要先绑定显示内容");
        check("label", {{"textSignal", "temperature"}, {"textFormat", "{}\x01"}},
              "文字包含不支持的控制字符 U+0001");
        check("label", {{"textSignal", "temperature"}, {"textFormat", "{}{}"}},
              "显示格式最多 64 个字符，不换行，并且恰好包含一个 {} 表示数值的位置");
        check("label", {{"visibleSignal", "missing"}, {"event", "bad"}},
              "显隐须绑定已定义的开关或整数数据点：missing");
        check("label", {{"valueSignal", "missing"}}, "该控件不支持数值绑定");
        check("bar", {{"valueSignal", "missing"}}, "数值须绑定已定义的整数或开关数据点：missing");
        check("bar", {{"event", "tap"}}, "该控件不上报操作事件");
        check("button", {{"event", "page_enter"}},
              "事件名须以小写字母开头，只含小写字母、数字和下划线，最多 24 个字符：page_enter");
    }

    void catalogRoundTrip() {
        Document doc;
        QString error;
        QVERIFY2(doc.load(project(), &error), qPrintable(error));
        QSet<QString> types;
        QStringList ids;
        for (const auto &entry : catalog()) {
            QVERIFY(!types.contains(entry.type));
            types.insert(entry.type);
            QVERIFY(doc.select(QString()));
            QVERIFY2(doc.addWidget(entry.type), qPrintable(entry.type));
            const auto id = doc.selection();
            QVERIFY(!id.isEmpty() && !id.contains('/') && !ids.contains(id));
            ids.append(id);
            QCOMPARE(kindOf(doc.selectedWidget()), entry.type);
            QCOMPARE(doc.sourceWidget(id)["type"].toString(), entry.type);
            QVERIFY(doc.changeWidget({{"opacity", 173}}));
            QCOMPARE(doc.widgetById(id)["opacity"].toInt(), 173);
        }
        // Compare against a fixed set so an accidentally removed palette entry fails.
        const QSet<QString> expected{
            "label",  "button",  "box",      "line",     "image",     "spangroup",       "bar",
            "led",    "arc",     "spinner",  "scale",    "meter",     "switch",          "checkbox",
            "slider", "spinbox", "textarea", "dropdown", "roller",    "keyboard",        "list",
            "table",  "chart",   "tabview",  "tileview", "container", "custom_container"};
        QCOMPARE(types, expected);
        QCOMPARE(doc.widgets().size(), ids.size());
        QVERIFY(!doc.addWidget("unknown"));
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const QString path = dir.filePath("全部控件 " + release + ".json");
        QVERIFY2(doc.save(path, &error), qPrintable(error));
        Document reopened;
        QVERIFY2(reopened.open(path, &error), qPrintable(error));
        QCOMPARE(reopened.version(), release);
        QCOMPARE(reopened.project(), doc.project());
        QCOMPARE(reopened.renderList(), doc.renderList());
        QVERIFY(!reopened.dirty());
        for (const auto &id : ids) {
            QVERIFY(reopened.select(id));
            QVERIFY(reopened.removeWidget());
            QVERIFY(reopened.widgetById(id).isEmpty());
        }
        QVERIFY(reopened.widgets().isEmpty());
        while (reopened.undo.canUndo())
            reopened.undo.undo();
        QCOMPARE(reopened.project(), doc.project());
        QVERIFY(!reopened.dirty());
    }

    void cachedImageMatchesUncachedResolutionAcrossEdits() {
        auto image = animatedImage();
        auto input = withChildren(project(), {image});
        auto other = image;
        other["pixels"] = pixels("1234abcd");
        auto second = input.value("pages").toArray().first().toObject();
        second["id"] = "detail";
        second["widgets"] = QJsonArray{other};
        auto pages = input.value("pages").toArray();
        pages.append(second);
        input["pages"] = pages;
        // Same scope id and local path as the first page, but unused.
        input["components"] =
            QJsonArray{QJsonObject{{"id", "home"}, {"name", "未使用"}, {"widgets", QJsonArray{other}}}};
        Document doc;
        QString error;
        QVERIFY2(doc.load(input, &error), qPrintable(error));
        QVERIFY(doc.select("picture"));
        const auto original = doc.selectedWidget();
        QVERIFY(doc.changeProject({{"keepParents", 2}}));
        QCOMPARE(doc.selectedWidget(), original);
        QCOMPARE(doc.resolvedProject(), resolveProject(doc.project(), &error));
        QVERIFY(doc.changeWidget({{"pixels", pixels("ZZZZ1234")}}));
        QVERIFY(doc.selectedWidget().value("pixels") != original.value("pixels"));
        const QJsonArray frames{pixels("WXYZ5678"), pixels("abcd1234")};
        QVERIFY(doc.changeWidget({{"frames", frames}}));
        QVERIFY(doc.selectedWidget().value("frames") != original.value("frames"));
        QVERIFY(doc.changeWidget({{"widthPercent", 50}}));
        QVERIFY(doc.changeProject({{"width", 100}}));
        QCOMPARE(doc.selectedWidget().value("w").toInt(), 50);
        QCOMPARE(doc.resolvedProject(), resolveProject(doc.project(), &error));
        const auto valid = doc.resolvedProject();
        QVERIFY(!doc.changeWidget({{"pixels", "invalid"}}));
        QVERIFY(!doc.changeWidget({{"frames", QJsonArray{"invalid"}}}));
        QVERIFY(!doc.changeWidget({{"frameMs", 0}}));
        QVERIFY(!doc.changeWidget({{"imageHeight", 2}}));
        QCOMPARE(doc.resolvedProject(), valid);
        doc.undo.undo();
        QVERIFY(doc.changeProject({{"keepParents", 3}}));
        QCOMPARE(doc.resolvedProject(), resolveProject(doc.project(), &error));
        QVERIFY(doc.load(withChildren(project(), {other})));
        QVERIFY(doc.changeProject({{"keepParents", 2}}));
        QVERIFY(doc.widgetById("picture").value("pixels") != original.value("pixels"));
        QCOMPARE(doc.resolvedProject(), resolveProject(doc.project(), &error));
    }

    void imageSequenceScalesAllFramesAndPreservesSource() {
        Document doc;
        QString error;
        const auto source = animatedImage();
        QVERIFY2(doc.load(withChildren(project(), {source}), &error), qPrintable(error));
        QVERIFY(doc.select("picture"));
        const auto output = doc.selectedWidget();
        const auto row = QByteArray::fromHex("ff000080ff00008000ff004000ff0040");
        QCOMPARE(output["pixels"].toString(), pixels(row.repeated(2)));
        const QJsonArray expected{pixels(QByteArray("abcdabcd12341234").repeated(2)),
                                  pixels(QByteArray("WXYZWXYZ56785678").repeated(2))};
        QCOMPARE(output["frames"].toArray(), expected);
        QCOMPARE(output["frameMs"].toInt(), 20);
        QVERIFY(!output.contains("imageWidth") && !output.contains("imageHeight"));
        QCOMPARE(doc.sourceWidget("picture"), source);
        QVERIFY(doc.changeWidget({{"w", 1}, {"h", 1}}));
        // The two pixels have 128 and 64 alpha, respectively. Area sampling
        // must combine both colours in premultiplied space.
        const auto reduced = QByteArray::fromBase64(doc.selectedWidget()["pixels"].toString().toLatin1());
        QCOMPARE(reduced.size(), 4);
        QVERIFY(qAbs(uchar(reduced[0]) - 170) <= 3);
        QVERIFY(qAbs(uchar(reduced[1]) - 85) <= 3);
        QVERIFY(qAbs(uchar(reduced[3]) - 96) <= 1);
        const auto sampled = doc.selectedWidget()["frames"].toArray();
        QCOMPARE(sampled.size(), 2);
        QVERIFY(sampled.at(0) != pixels("abcd"));
        QVERIFY(sampled.at(1) != pixels("WXYZ"));
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto file = dir.filePath("动图.json");
        QVERIFY2(doc.save(file, &error), qPrintable(error));
        Document reopened;
        QVERIFY2(reopened.open(file, &error), qPrintable(error));
        QCOMPARE(reopened.sourceWidget("picture")["frames"].toArray(), source["frames"].toArray());
        QCOMPARE(reopened.renderList(), doc.renderList());
    }

    void imageInstanceCanReplaceAnimationWithStaticAndUndo() {
        auto input = withChildren(project(), {instance("left", "badge"), instance("right", "badge")});
        const QJsonObject def{{"id", "badge"}, {"name", "图标"}, {"widgets", QJsonArray{animatedImage()}}};
        input["components"] = QJsonArray{def};
        Document doc;
        QString error;
        QVERIFY2(doc.load(input, &error), qPrintable(error));
        const auto left = doc.widgetById("left/picture");
        QVERIFY(doc.select("right/picture"));
        const auto animated = doc.selectedWidget();
        QVERIFY(doc.changeWidget({{"pixels", pixels("1234")},
                                  {"imageWidth", 1},
                                  {"imageHeight", 1},
                                  {"frames", QJsonArray{}},
                                  {"frameMs", 0}}));
        QCOMPARE(doc.selectedWidget()["pixels"].toString(), pixels(QByteArray("1234").repeated(8)));
        QVERIFY(doc.selectedWidget()["frames"].toArray().isEmpty());
        QCOMPARE(doc.selectedWidget()["frameMs"].toInt(-1), 0);
        QCOMPARE(doc.widgetById("left/picture"), left);
        QCOMPARE(doc.project()["components"].toArray().first().toObject(), def);
        doc.undo.undo();
        QCOMPARE(doc.selectedWidget(), animated);
        doc.undo.redo();
        QVERIFY(doc.changeWidget({{"frames", QJsonArray{pixels("5678")}}, {"frameMs", 5000}}));
        QCOMPARE(doc.selectedWidget()["frames"].toArray().first().toString(),
                 pixels(QByteArray("5678").repeated(8)));
        QCOMPARE(doc.selectedWidget()["frameMs"].toInt(), 5000);
        QCOMPARE(doc.widgetById("left/picture"), left);
    }

    void imageFrameValidationIsAtomic() {
        auto image = makeWidget("still", "image", {0, 0, 1, 1});
        image["pixels"] = pixels(QByteArray::fromHex("ff000080"));
        Document doc;
        QVERIFY(doc.load(withChildren(project(), {image})));
        QVERIFY(doc.select("still"));
        QCOMPARE(doc.selectedWidget(), image);
        QVERIFY(!doc.changeWidget({{"frameMs", 50}}));
        QJsonArray frames;
        for (int i = 0; i < 31; ++i)
            frames.append(pixels(QByteArray(4, char(i))));
        QVERIFY(!doc.changeWidget({{"frames", frames}}));
        QVERIFY(doc.changeWidget({{"frames", frames}, {"frameMs", 20}}));
        QCOMPARE(doc.selectedWidget()["frames"].toArray(), frames);
        const auto before = doc.project();
        const auto revision = doc.revision();
        frames.append(pixels("RGBA"));
        QVERIFY(!doc.changeWidget({{"frames", frames}}));
        QVERIFY(!doc.changeWidget({{"frames", "not an array"}}));
        QVERIFY(!doc.changeWidget({{"frames", QJsonArray{12}}}));
        QVERIFY(!doc.changeWidget({{"frames", QJsonArray{pixels("RGBA"), "invalid!"}}}));
        QVERIFY(!doc.changeWidget({{"frames", QJsonArray{pixels("RGB")}}}));
        QVERIFY(!doc.changeWidget({{"pixels", pixels("short")}}));
        QVERIFY(!doc.changeWidget({{"imageWidth", 1.5}}));
        QVERIFY(!doc.changeWidget({{"imageHeight", 4097}}));
        for (const auto &duration : QJsonArray{0, 19, 20.5, 5001, true, "30"})
            QVERIFY(!doc.changeWidget({{"frameMs", duration}}));
        QCOMPARE(doc.revision(), revision);
        QCOMPARE(doc.project(), before);
    }

    void imageBudgetIncludesSourceAndScaledFramesBeforeAllocation() {
        auto icon = makeWidget("icon", "image", {0, 0, 1, 1});
        icon["pixels"] = pixels("RGBA");
        auto sequence = icon;
        sequence["id"] = "sequence";
        QJsonArray frames;
        for (int i = 0; i < 15; ++i)
            frames.append(icon.value("pixels"));
        sequence["frames"] = frames;
        sequence["frameMs"] = 50;
        // Sixteen 1024 x 1024 frames would consume exactly 64 MiB. The
        // preceding icon pushes either budget over by one RGBA pixel.
        QString error;
        SceneImageCache cache;
        QVERIFY(!resolveProject(withChildren(project(), {icon}), &error, &cache).isEmpty());
        sequence["imageWidth"] = 1024;
        sequence["imageHeight"] = 1024;
        QVERIFY(resolveProject(withChildren(project(), {icon, sequence}), &error, &cache).isEmpty());
        QVERIFY2(error.contains("原图") && error.contains("64 MiB"), qPrintable(error));
        sequence["imageWidth"] = 1;
        sequence["imageHeight"] = 1;
        sequence["w"] = 1024;
        sequence["h"] = 1024;
        QVERIFY(resolveProject(withChildren(project(), {icon, sequence}), &error, &cache).isEmpty());
        QVERIFY2(error.contains("布局后") && error.contains("64 MiB"), qPrintable(error));
    }

    void imageBudgetCountsComponentFramesAcrossPages() {
        // Share the encoded fixture between instances. Four 256-square RGBA
        // frames account for exactly 1 MiB each time the component is expanded.
        auto image = makeWidget("image", "image", {0, 0, 256, 256});
        const auto frame = pixels(QByteArray(256 * 256 * 4, 'x'));
        image["pixels"] = frame;
        image["frames"] = QJsonArray{frame, frame, frame};
        image["frameMs"] = 50;
        auto input = project();
        input["components"] =
            QJsonArray{QJsonObject{{"id", "tile"}, {"name", "动图"}, {"widgets", QJsonArray{image}}}};
        QJsonArray instances;
        for (int i = 0; i < 64; ++i)
            instances.append(instance("tile" + QString::number(i), "tile"));
        auto page = input["pages"].toArray().first().toObject();
        page["widgets"] = instances;
        QJsonArray pages{page};
        page["id"] = "second";
        pages.append(page);
        page["id"] = "third";
        instances.removeLast();
        page["widgets"] = instances;
        pages.append(page);
        // 191 MiB so far. The fourth page can still use exactly one MiB.
        auto check = [&](const QJsonObject &last, QString *error) {
            auto tail = page;
            tail["id"] = "last";
            tail["widgets"] = QJsonArray{last};
            auto all = pages;
            all.append(tail);
            input["pages"] = all;
            return !resolveProject(input, error).isEmpty();
        };
        QString error;
        QVERIFY2(check(instance("final", "tile"), &error), qPrintable(error));
        // Check both size budgets before decoding or allocating the final frame.
        auto extra = makeWidget("extra", "image", {0, 0, 1, 1});
        extra["pixels"] = pixels("RGBA");
        extra["imageWidth"] = 1024;
        extra["imageHeight"] = 257;
        QVERIFY(!check(extra, &error));
        QVERIFY2(error.contains("工程原图") && error.contains("192 MiB"), qPrintable(error));
        extra["imageWidth"] = 1;
        extra["imageHeight"] = 1;
        extra["w"] = 1024;
        extra["h"] = 257;
        QVERIFY(!check(extra, &error));
        QVERIFY2(error.contains("工程布局后") && error.contains("192 MiB"), qPrintable(error));
    }

    void nestedSelectionMovesExactlyOnce() {
        Document doc;
        QVERIFY(doc.load(project()));
        QVERIFY(doc.addWidget("container"));
        const auto outer = doc.selection();
        QVERIFY(doc.addWidget("custom_container"));
        const auto inner = doc.selection();
        QVERIFY(doc.addWidget("label"));
        const auto label = doc.selection();
        QVERIFY(inner.startsWith(outer + "/") && label.startsWith(inner + "/"));
        const auto before = doc.project();
        const auto local = doc.sourceWidget(label);
        QHash<QString, QRect> original;
        const QStringList ids{label, outer, inner};
        for (const auto &id : ids)
            original[id] = geometry(doc.widgetById(id));
        QVERIFY(doc.selectMany({label, outer, inner, label}));
        QCOMPARE(doc.selections(), ids);
        const int commands = doc.undo.count();
        const QPoint delta(-4, 7);
        QVERIFY(doc.moveSelection(delta));
        QCOMPARE(doc.undo.count(), commands + 1);
        for (const auto &id : ids)
            QCOMPARE(geometry(doc.widgetById(id)), original[id].translated(delta));
        QCOMPARE(doc.sourceWidget(label), local);
        doc.undo.undo();
        QCOMPARE(doc.project(), before);
        QCOMPARE(doc.selections(), ids);
        QVERIFY(doc.removeWidget());
        QVERIFY(doc.widgets().isEmpty());
        doc.undo.undo();
        QCOMPARE(doc.project(), before);
        QVERIFY(doc.select(label));
        const auto resized = original[label].adjusted(2, 1, 8, 4);
        QVERIFY(doc.resizeSelection(resized));
        QCOMPARE(geometry(doc.selectedWidget()), resized);
        QCOMPARE(geometry(doc.widgetById(inner)), original[inner]);
    }

    void componentPublishAndDetach() {
        Document doc;
        QString error;
        QVERIFY2(doc.load(project(true), &error), qPrintable(error));
        QVERIFY(doc.switchPage("layout"));
        const QString first = "channels/first/caption", second = "channels/second/caption";
        QCOMPARE(doc.componentUsers("channel").size(), 2);
        QCOMPARE(doc.instanceParent(second), QString("channels/second"));
        const auto original = doc.project();
        const auto sibling = doc.widgetById(second);
        QVERIFY(doc.select(first));
        QVERIFY(!doc.moveSelection({4, 5}));
        QVERIFY(!doc.removeWidget());
        QVERIFY(doc.changeWidget({{"text", "已发布"}}));
        const auto local = doc.project();
        QCOMPARE(local["components"], original["components"]);
        QCOMPARE(doc.widgetById(second), sibling);
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("已发布"));
        QVERIFY(doc.publishOverride());
        QVERIFY(doc.project()["components"] != original["components"]);
        QCOMPARE(doc.widgetById(second), sibling); // This instance already owns its own caption.
        QVERIFY(!doc.publishOverride());
        doc.undo.undo();
        QCOMPARE(doc.project(), local);
        doc.undo.redo();
        QVERIFY(doc.select(second));
        QVERIFY(doc.clearOverride());
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("已发布"));
        doc.undo.undo();
        QCOMPARE(doc.widgetById(second), sibling);
        QVERIFY(doc.select("channels/second"));
        const auto linked = doc.project();
        QVERIFY(doc.detachComponent());
        QCOMPARE(doc.componentUsers("channel").size(), 1);
        const auto detached = doc.sourceWidget("channels/second");
        QCOMPARE(detached["type"].toString(), QString("container"));
        QVERIFY(!detached.contains("componentId") && !detached.contains("overrides"));
        QCOMPARE(doc.widgetById(second), sibling);
        doc.undo.undo();
        QCOMPARE(doc.project(), linked);
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto path = dir.filePath("组件.json");
        QVERIFY2(doc.save(path, &error), qPrintable(error));
        Document reopened;
        QVERIFY2(reopened.open(path, &error), qPrintable(error));
        QVERIFY(reopened.switchPage("layout"));
        QCOMPARE(reopened.renderList(), doc.renderList());
        QCOMPARE(reopened.project(), linked);
    }

    void createAndReuseComponent() {
        Document doc;
        QVERIFY(doc.load(project()));
        QVERIFY(doc.addWidget("label"));
        const auto label = doc.selection();
        QVERIFY(doc.addWidget("button"));
        const auto before = doc.project();
        QVERIFY(doc.selectMany({label, doc.selection()}));
        QVERIFY(doc.groupSelection("absolute", "可复用面板"));
        const auto first = doc.selection();
        const auto key = doc.selectedWidget()["componentId"].toString();
        QVERIFY(!key.isEmpty());
        doc.undo.undo();
        QCOMPARE(doc.project(), before);
        doc.undo.redo();
        QVERIFY(doc.addPage());
        const auto secondPage = doc.pageId();
        QVERIFY(doc.insertComponent(key));
        const auto second = doc.selection();
        QCOMPARE(doc.componentUsers(key).size(), 2);
        QVERIFY(doc.select(second + "/" + label));
        QVERIFY(doc.changeWidget({{"text", "本地值"}}));
        QVERIFY(doc.switchPage("home"));
        QVERIFY(doc.widgetById(first + "/" + label)["text"] != "本地值");
        QVERIFY(doc.switchPage(secondPage));
        QVERIFY(doc.select(second + "/" + label));
        QVERIFY(doc.publishOverride());
        QVERIFY(doc.switchPage("home"));
        QCOMPARE(doc.widgetById(first + "/" + label)["text"].toString(), QString("本地值"));
        doc.undo.undo();
        QCOMPARE(doc.pageId(), secondPage);
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("本地值"));
        QVERIFY(doc.switchPage("home"));
        QVERIFY(doc.widgetById(first + "/" + label)["text"] != "本地值");
    }

    void cyclicAndMissingDefinitions() {
        Document doc;
        QVERIFY(doc.load(project()));
        QVERIFY(doc.addWidget("button"));
        const auto original = doc.project();
        const auto revision = doc.revision();
        for (auto reference : {"a", "b", "absent"}) {
            auto invalid = withChildren(project(), {instance("outer", "a")});
            invalid["components"] = QJsonArray{
                QJsonObject{{"id", "a"}, {"name", "A"}, {"widgets", QJsonArray{instance("next", reference)}}},
                QJsonObject{{"id", "b"}, {"name", "B"}, {"widgets", QJsonArray{instance("next", "a")}}}};
            QString error;
            QVERIFY(!doc.load(invalid, &error));
            QVERIFY(!error.isEmpty());
            QCOMPARE(doc.project(), original);
            QCOMPARE(doc.revision(), revision);
            QVERIFY(doc.dirty() && doc.undo.canUndo());
        }
    }

    void layoutRoundingAndResize() {
        QJsonArray children;
        for (int i = 0; i < 3; ++i) {
            auto node = makeWidget("w" + QString::number(i), "label", {1, 2, 20, 10});
            node["grow"] = i == 2 ? 0 : i + 1;
            children.append(node);
        }
        auto input = withChildren(project(), children);
        input["width"] = 113;
        input["height"] = 87;
        Document doc;
        QVERIFY(doc.load(input));
        auto rect = [&](int n) {
            return geometry(doc.widgetById("w" + QString::number(n)));
        };
        QVERIFY(doc.setPageLayout({{"padding", 5}, {"gap", 2}, {"layout", "row"}, {"align", "stretch"}}));
        QCOMPARE(rect(0), QRect(5, 5, 33, 77));
        QCOMPARE(rect(1), QRect(40, 5, 46, 77));
        QCOMPARE(rect(2), QRect(88, 5, 20, 77));
        QVERIFY(doc.select("w1"));
        QVERIFY(!doc.moveSelection({1, 2}));
        QVERIFY(!doc.resizeSelection({4, 5, 20, 10}));
        QVERIFY(doc.setPageLayout({{"layout", "column"}}));
        QCOMPARE(rect(0), QRect(5, 5, 103, 24));
        QCOMPARE(rect(1), QRect(5, 31, 103, 39));
        QCOMPARE(rect(2), QRect(5, 72, 103, 10));
        QVERIFY(doc.setPageLayout({{"layout", "grid"}, {"columns", 2}}));
        QCOMPARE(rect(0), QRect(5, 5, 50, 37));
        QCOMPARE(rect(1), QRect(57, 5, 51, 37));
        QCOMPARE(rect(2), QRect(5, 44, 50, 38));
        QVERIFY(doc.changeProject({{"width", 114}, {"height", 88}}));
        QCOMPARE(rect(2), QRect(5, 45, 51, 38));
        QCOMPARE(doc.page()["widgets"].toArray(), children);
        QVERIFY(doc.setPageLayout({{"layout", "absolute"}}));
        QVERIFY(doc.changeWidget({{"widthPercent", 50}, {"heightPercent", 50}}));
        QCOMPARE(rect(0), QRect(6, 7, 20, 10));
        QCOMPARE(rect(1), QRect(6, 7, 52, 39));
    }

    void wrappedFlex() {
        auto a = makeWidget("a", "button", {0, 0, 40, 18});
        auto b = makeWidget("b", "button", {0, 0, 40, 20});
        auto c = makeWidget("c", "button", {0, 0, 55, 20});
        auto p = withChildren(project(), {a, b, c});
        p["width"] = 100;
        p["height"] = 45;
        Document doc;
        QVERIFY(doc.load(p));
        QVERIFY(doc.setPageLayout(
            {{"layout", "row"}, {"gap", 4}, {"wrap", true}, {"align", "stretch"}, {"justify", "evenly"}}));
        QCOMPARE(geometry(doc.widgetById("a")), QRect(5, 0, 40, 20));
        QCOMPARE(geometry(doc.widgetById("b")), QRect(54, 0, 40, 20));
        QCOMPARE(geometry(doc.widgetById("c")), QRect(22, 24, 55, 20));
        QVERIFY(doc.setPageLayout({{"reverse", true}, {"justify", "around"}}));
        QCOMPARE(geometry(doc.widgetById("a")), QRect(56, 0, 40, 20));
        QCOMPARE(geometry(doc.widgetById("b")), QRect(4, 0, 40, 20));
        QVERIFY(doc.select("c"));
        QVERIFY(doc.changeWidget({{"grow", 1}}));
        QCOMPARE(geometry(doc.widgetById("c")), QRect(0, 24, 100, 20));
        QVERIFY(doc.setPageLayout({{"layout", "column"}, {"justify", "start"}}));
        QCOMPARE(geometry(doc.widgetById("a")), QRect(0, 27, 40, 18));
        QCOMPARE(geometry(doc.widgetById("b")), QRect(0, 3, 40, 20));
        QCOMPARE(geometry(doc.widgetById("c")), QRect(44, 0, 55, 45));
        QCOMPARE(doc.widgets().first().toObject()["id"].toString(), QString("a"));
        QVERIFY(!doc.setPageLayout({{"wrap", 1}}));
    }

    void gaugeRangeAfterLayout() {
        for (const auto &kind : {"scale", "meter"}) {
            Document doc;
            QVERIFY(doc.load(project()));
            QVERIFY(doc.addWidget(kind));
            QVERIFY(
                doc.changeWidget({{"min", -32768}, {"max", 32767}, {"value", -32768}, {"w", 8}, {"h", 8}}));
            QVERIFY(doc.changeWidget({{"w", 1024}, {"h", 1024}, {"value", 32767}}));
            const auto before = doc.project();
            QVERIFY(!doc.changeWidget({{"widthPercent", 1}})); // 320 × 1% gives three pixels.
            QVERIFY(!doc.setPageLayout({{"layout", "grid"}, {"columns", 64}})); // Five pixels.
            QCOMPARE(doc.project(), before);
            QVERIFY(doc.changeWidget({{"w", 2048}})); // The diameter is still 1024.
        }
    }

    void copyAcrossPages() {
        auto input = project();
        auto keyboard = newControl("keyboard", "keyboard1");
        keyboard["inputId"] = "textarea1";
        const auto field = newControl("textarea", "textarea1");
        input = withChildren(input, {keyboard, field});
        auto pages = input["pages"].toArray();
        auto target = pages.first().toObject();
        target["id"] = "target";
        target["name"] = "目标";
        pages.append(target);
        input["pages"] = pages;
        Document doc;
        QVERIFY(doc.load(input));
        QVERIFY(doc.selectMany({"textarea1", "keyboard1"}));
        QVERIFY(doc.copySelection());
        QVERIFY(doc.switchPage("target"));
        QVERIFY(doc.pasteSelection());
        const auto pasted = doc.selections();
        QCOMPARE(pasted.size(), 2);
        QVERIFY(!pasted.contains("keyboard1"));
        QVERIFY(!pasted.contains("textarea1"));
        QCOMPARE(doc.sourceWidget(pasted.first())["inputId"].toString(), pasted.last());
        QCOMPARE(doc.widgetById(pasted.first())["inputIndex"].toInt(-1), 3);
        QCOMPARE(doc.widgetById("keyboard1")["inputIndex"].toInt(-1), 1);
        QCOMPARE(doc.undo.count(), 1);
        doc.undo.undo();
        QCOMPARE(doc.project(), input);
        QVERIFY(doc.selections().isEmpty());
        doc.undo.redo();
        QCOMPARE(doc.selections(), pasted);
        QVERIFY(doc.select("keyboard1"));
        QVERIFY(doc.copySelection());
        QVERIFY(doc.switchPage("home"));
        QVERIFY(doc.pasteSelection());
        // An unrelated textarea with the same name must not become a target.
        QCOMPARE(doc.selectedWidget()["inputIndex"].toInt(), -1);
        QVERIFY(doc.load(input));
        QVERIFY(!doc.pasteSelection());
        QVERIFY(!doc.dirty());
    }

    void duplicatePreservesSourceAndClipboard() {
        Document doc;
        const auto original = project(true);
        QVERIFY(doc.load(original));
        QVERIFY(doc.select("next"));
        QVERIFY(doc.copySelection());
        QVERIFY(doc.switchPage("layout"));
        QVERIFY(doc.selectMany({"channels/second/level", "channels"}));
        QVERIFY(doc.duplicateSelection());
        QCOMPARE(doc.selections().size(), 1);
        const auto copy = doc.selection();
        QVERIFY(copy != "channels");
        QCOMPARE(geometry(doc.selectedWidget()), geometry(doc.widgetById("channels")));
        QCOMPARE(doc.widgetById(copy + "/second/level")["value"].toInt(), 28);
        QCOMPARE(doc.project()["components"], original["components"]);
        QVERIFY(doc.switchPage("data"));
        QVERIFY(doc.pasteSelection());
        QCOMPARE(doc.selectedWidget()["target"].toString(), QString("input"));
        QCOMPARE(doc.selectedWidget()["anchorX"].toString(), QString("end"));
        doc.undo.setIndex(0);
        QCOMPARE(doc.project(), original);
        doc.run();
        QVERIFY(!doc.pasteSelection());
        QVERIFY(!doc.dropControl("label", {1, 1}));
        doc.pause();
        QVERIFY(doc.pasteSelection());
    }

    void dropAndProtectLayer() {
        Document doc;
        QVERIFY(doc.load(project()));
        QVERIFY(doc.dropControl("container", {20, 10}));
        const auto parent = doc.selection();
        QVERIFY(doc.dropControl("label", {40, 30}));
        const auto child = doc.selection();
        QVERIFY(child.startsWith(parent + "/"));
        QCOMPARE(geometry(doc.selectedWidget()).topLeft(), QPoint(40, 30));
        QVERIFY(doc.toggleLayer(parent, "canvasVisible"));
        QVERIFY(!doc.selectedWidget()["canvasVisible"].toBool());
        QVERIFY(!doc.selectedWidget()["initialHidden"].toBool());
        QVERIFY(doc.toggleLayer(parent, "canvasVisible"));
        QVERIFY(doc.toggleLayer(parent, "locked"));
        QVERIFY(!doc.canMove(child));
        QVERIFY(!doc.changeWidget({{"text", "不可改"}}));
        QVERIFY(!doc.removeWidget());
        QVERIFY(!doc.toggleLayer(child, "locked"));
        QVERIFY(doc.toggleLayer(parent, "locked"));
        QVERIFY(doc.canMove(child));
        QVERIFY(doc.toggleLayer(child, "locked"));
        QVERIFY(doc.select(parent));
        QVERIFY(!doc.removeWidget());
        doc.undo.undo();
        QVERIFY(doc.removeWidget());
        QVERIFY(!doc.dropControl("noSuchType", {1, 1}));
        QVERIFY(!doc.dropControl("label", {-1, 1}));
    }

    void keyboardFollowsSiblingAfterReorder() {
        Document doc;
        QVERIFY(doc.load(project()));
        QVERIFY(doc.addWidget("container"));
        QVERIFY(doc.addWidget("textarea"));
        const auto input = doc.selection();
        QVERIFY(doc.addWidget("keyboard"));
        const auto keyboard = doc.selection();
        QVERIFY(!doc.changeWidget({{"inputId", input}})); // A path cannot cross the local scope.
        QVERIFY(doc.changeWidget({{"inputId", input.section('/', -1)}}));
        QCOMPARE(doc.selectedWidget()["inputIndex"].toInt(-1), 1); // container, input, keyboard
        QVERIFY(!doc.sourceWidget(keyboard).contains("inputIndex"));
        QVERIFY(doc.reorder(-1));
        QCOMPARE(doc.selectedWidget()["inputIndex"].toInt(-1), 2); // container, keyboard, input
        QVERIFY(doc.select(input));
        const auto linked = doc.project();
        QVERIFY(!doc.removeWidget());
        QCOMPARE(doc.project(), linked);
        QVERIFY(doc.select(keyboard));
        QVERIFY(doc.changeWidget({{"inputId", ""}}));
        QCOMPARE(doc.selectedWidget()["inputIndex"].toInt(), -1);
        QVERIFY(doc.select(input));
        QVERIFY(doc.removeWidget());
    }

    void externalGeometryIsCheckedBeforeLayout() {
        const auto valid = newControl("label", "first");
        auto parent = newControl("container", "parent");
        parent["layout"] = "row";
        for (const auto &key : {"x", "y", "w", "h", "widthPercent", "heightPercent", "grow"}) {
            for (const int invalid : {std::numeric_limits<int>::min(), std::numeric_limits<int>::max()}) {
                auto last = newControl("label", "last");
                last[key] = invalid;
                parent["widgets"] = QJsonArray{valid, last};
                QString error;
                QVERIFY(resolveProject(withChildren(project(), {parent}), &error).isEmpty());
                QVERIFY2(error.contains("parent/last"), qPrintable(error));
            }
        }
    }

    void dormantComponentUsesRootLayout() {
        auto scale = newControl("scale", "dial");
        auto label = newControl("label", "caption");
        auto root = QJsonObject{{"layout", "grid"}, {"columns", 2}, {"w", 18}, {"h", 16}, {"gap", 2}};
        auto def = QJsonObject{{"id", "panel"}, {"name", "面板"}, {"widgets", QJsonArray{scale, label}}};
        auto input = project();
        QString error;
        const auto valid = [&] {
            input["components"] = QJsonArray{def};
            return !resolveProject(input, &error).isEmpty();
        };
        def["root"] = root;
        QVERIFY2(valid(), qPrintable(error)); // (18 - 2) / 2 = 8
        root["gap"] = 3;
        def["root"] = root;
        QVERIFY(!valid()); // The first grid track shrinks to seven pixels.
        QVERIFY(error.contains("panel/dial"));
        root["w"] = std::numeric_limits<int>::max();
        def["root"] = root;
        QVERIFY(!valid());
        def.remove("root");
        scale["widthPercent"] = 50;
        def["widgets"] = QJsonArray{scale};
        input["width"] = 16;
        QVERIFY2(valid(), qPrintable(error));
        input["width"] = 15;
        QVERIFY(!valid());
    }

    void keyboardScopesIncludeUnusedDefinitions() {
        const auto field = newControl("textarea", "field");
        auto keyboard = newControl("keyboard", "keyboard");
        keyboard["inputId"] = "field";
        auto def = QJsonObject{{"id", "panel"}, {"name", "面板"}, {"widgets", QJsonArray{keyboard}}};
        auto other = QJsonObject{{"id", "other"}, {"name", "其他"}, {"widgets", QJsonArray{field}}};
        auto input = withChildren(project(), {field});
        input["components"] = QJsonArray{other, def};
        QString error;
        // A page and another definition both provide a field, neither is a sibling.
        QVERIFY(resolveProject(input, &error).isEmpty());
        QVERIFY2(error.contains("panel/keyboard"), qPrintable(error));
        def["widgets"] = QJsonArray{keyboard, field};
        input["components"] = QJsonArray{other, def};
        QVERIFY2(!resolveProject(input, &error).isEmpty(), qPrintable(error));
        input = withChildren(input, {field, instance("left", "panel"), instance("right", "panel")});
        Document doc;
        QVERIFY2(doc.load(input, &error), qPrintable(error));
        QCOMPARE(doc.widgetById("left/keyboard")["inputIndex"].toInt(-1), 3);
        QCOMPARE(doc.widgetById("right/keyboard")["inputIndex"].toInt(-1), 6);
        QVERIFY(doc.select("right/keyboard"));
        QVERIFY(!doc.changeWidget({{"inputId", "left/field"}}));
        QVERIFY(doc.changeWidget({{"inputId", ""}}));
        QCOMPARE(doc.widgetById("left/keyboard")["inputIndex"].toInt(-1), 3);
        QCOMPARE(doc.widgetById("right/keyboard")["inputIndex"].toInt(), -1);
    }

    void rejectBadEdits_data() {
        QTest::addColumn<QString>("kind");
        QTest::addColumn<QJsonObject>("patch");
        QTest::newRow("identity") << QString("label") << QJsonObject{{"id", "renamed"}};
        QTest::newRow("bad child") << QString("container") << QJsonObject{{"widgets", 5}};
        QTest::newRow("grid zero") << QString("container") << QJsonObject{{"columns", 0}};
        QTest::newRow("percent") << QString("label") << QJsonObject{{"widthPercent", 101}};
        QTest::newRow("negative growth") << QString("button") << QJsonObject{{"grow", -1}};
        QTest::newRow("empty range") << QString("meter") << QJsonObject{{"min", 100}, {"max", 100}};
        QTest::newRow("outside range") << QString("scale") << QJsonObject{{"value", 101}};
        QTest::newRow("tiny scale") << QString("scale") << QJsonObject{{"w", 7}};
        QTest::newRow("tiny meter") << QString("meter") << QJsonObject{{"h", 7}};
        QTest::newRow("oversized gauge") << QString("meter") << QJsonObject{{"w", 1025}, {"h", 1025}};
        QTest::newRow("fractional") << QString("bar") << QJsonObject{{"value", 12.5}};
        QTest::newRow("chart range") << QString("chart") << QJsonObject{{"text", "0,101"}};
        QTest::newRow("chart count") << QString("chart") << QJsonObject{{"text", "1"}};
        QTest::newRow("bad table") << QString("table")
                                   << QJsonObject{{"text", QString("0\t").repeated(16) + "0"}};
        QTest::newRow("bad list") << QString("list") << QJsonObject{{"text", "A\n\nB"}};
        QTest::newRow("too many spans")
            << QString("spangroup") << QJsonObject{{"text", QString("a\t").repeated(64)}};
        QTest::newRow("missing tab") << QString("tabview") << QJsonObject{{"value", 3}};
        QTest::newRow("empty tile") << QString("tileview") << QJsonObject{{"text", ""}};
        QTest::newRow("bad keyboard") << QString("keyboard") << QJsonObject{{"value", 3}};
        QTest::newRow("broken image") << QString("image") << QJsonObject{{"pixels", "not-base64"}};
        QTest::newRow("bad target") << QString("button")
                                    << QJsonObject{{"action", "push"}, {"target", "gone"}};
    }

    void rejectBadEdits() {
        QFETCH(QString, kind);
        QFETCH(QJsonObject, patch);
        Document doc;
        QVERIFY(doc.load(project()));
        QVERIFY(doc.addWidget(kind));
        const auto before = doc.project();
        const auto revision = doc.revision();
        const int commands = doc.undo.count();
        QVERIFY(!doc.changeWidget(patch));
        QVERIFY(!doc.setPageLayout({{"layout", "invalid"}}));
        QVERIFY(!doc.insertComponent("missing"));
        QCOMPARE(doc.project(), before);
        QCOMPARE(doc.revision(), revision);
        QCOMPARE(doc.undo.count(), commands);
    }

    void validateGroupBindingsBeforeSaving() {
        Document doc;
        QString why;
        auto data = project();
        data["data"] = QJsonArray{QJsonObject{{"id", "ready"}, {"type", "bool"}}};
        auto group = makeWidget("panel", "container", {0, 0, 100, 40});
        group["widgets"] = QJsonArray{};
        group["visibleSignal"] = "ready";
        const auto good = withChildren(data, {group});
        QVERIFY2(doc.load(good, &why), qPrintable(why));
        QString issue;
        connect(&doc, &Document::message, this, [&](const QString &message) { issue = message; });
        QVERIFY(!doc.changeProject({{"data", QJsonValue::Null}}));
        QVERIFY2(issue.contains("panel") && issue.contains("ready"), qPrintable(issue));
        QVERIFY(!doc.changeProject({{"data", QJsonArray{QJsonObject{{"id", "ready"}, {"type", "text"}}}}}));
        QCOMPARE(doc.project(), good);
        QVERIFY(doc.undo.isClean());

        auto card = instance("card", "template");
        auto definition = QJsonObject{{"id", "template"}, {"name", "模板"}, {"widgets", QJsonArray{group}}};
        data["components"] = QJsonArray{definition};
        card["overrides"] = QJsonObject{{"panel", QJsonObject{{"visibleSignal", "unknown"}}}};
        QVERIFY(!doc.load(withChildren(data, {card}), &why));
        QVERIFY2(why.contains("card/panel") && why.contains("unknown"), qPrintable(why));
        card["overrides"] = QJsonObject{{"panel", QJsonObject{{"visibleSignal", "alarm"}}}};
        QVERIFY2(doc.load(withChildren(data, {card}), &why), qPrintable(why));
        // The override must not let the definition lose its data point.
        QVERIFY(!doc.changeProject({{"data", QJsonValue::Null}}));
        group.remove("widgets");
        group["visibleSignal"] = "unknown";
        definition["root"] = group;
        data["components"] = QJsonArray{definition};
        QVERIFY(!doc.load(withChildren(data, {}), &why));
        QVERIFY2(why.contains("template") && why.contains("unknown"), qPrintable(why));
    }

    // The design preview follows the same rules as the firmware bindings.
    void dataPointsDriveThePreview() {
        auto data = project();
        data["data"] = QJsonArray{QJsonObject{{"id", "speed"}, {"type", "int"}, {"min", -500}, {"max", 3000}},
                                  QJsonObject{{"id", "title"}, {"type", "text"}, {"length", 12}},
                                  QJsonObject{{"id", "ready"}, {"type", "bool"}}};
        auto reading = makeWidget("reading", "label", {0, 0, 200, 40}, "--");
        reading["textSignal"] = "speed";
        reading["textFormat"] = "{} km/h";
        reading["textDecimals"] = 1;
        auto name = makeWidget("name", "label", {0, 40, 200, 40}, "未命名");
        name["textSignal"] = "title";
        auto level = makeWidget("level", "slider", {0, 80, 200, 30});
        level["valueSignal"] = "speed";
        level["value"] = 40;
        level["event"] = "level_set";
        auto lamp = makeWidget("lamp", "led", {0, 120, 30, 30});
        lamp["visibleSignal"] = "ready";
        lamp["initialHidden"] = true;
        Document doc;
        QString why;
        QVERIFY2(doc.load(withChildren(data, {reading, name, level, lamp}), &why), qPrintable(why));
        QStringList ids;
        for (const auto &point : doc.dataPoints())
            ids.append(point.id);
        QCOMPARE(ids, QStringList({"temperature", "alarm", "door", "speed", "title", "ready"}));
        auto shown = [&](int row, const char *key) -> QJsonValue {
            return doc.renderList().at(row).toObject().value(QLatin1String(key));
        };
        Sample sample;
        sample.custom = QJsonObject{{"speed", 235}, {"title", "厨房"}, {"ready", true}};
        doc.setSample(sample);
        QCOMPARE(shown(0, "text").toString(), QString("--")); // design mode shows the design
        doc.run();
        QCOMPARE(shown(0, "text").toString(), QString("23.5 km/h"));
        QCOMPARE(shown(1, "text").toString(), QString("厨房"));
        QCOMPARE(shown(2, "value").toInt(), 100); // clamped to the range of the slider
        QVERIFY(shown(3, "visible").toBool());
        sample.custom = QJsonObject{{"speed", -5}, {"ready", false}};
        doc.setSample(sample);
        QCOMPARE(shown(0, "text").toString(), QString("-0.5 km/h"));
        QCOMPARE(shown(1, "text").toString(), QString("未命名")); // not sent yet
        QCOMPARE(shown(2, "value").toInt(), 0);
        QVERIFY(!shown(3, "visible").toBool());
        // A value the data point would reject counts as not sent.
        sample.custom = QJsonObject{{"speed", 3001}, {"title", "十三个字节的文本"}, {"ready", 2}};
        doc.setSample(sample);
        QCOMPARE(shown(0, "text").toString(), QString("--"));
        QCOMPARE(shown(1, "text").toString(), QString("未命名"));
        QCOMPARE(shown(2, "value").toInt(), 40);
        QVERIFY(!shown(3, "visible").toBool());
        QStringList said;
        connect(&doc, &Document::message, this, [&said](const QString &text) { said.append(text); });
        doc.click("level");
        QVERIFY2(said.contains("上报事件 STUDIO_EVENT_LEVEL_SET"), qPrintable(said.join('|')));
        doc.stop(false);

        const auto before = doc.project();
        auto rejected = [&](const QString &id, const QJsonObject &fields) {
            return doc.select(id) && !doc.changeWidget(fields) && doc.project() == before;
        };
        QVERIFY(rejected("reading", {{"textSignal", "ready"}})); // a switch has no text
        QVERIFY(rejected("reading", {{"textSignal", "missing"}}));
        QVERIFY(rejected("reading", {{"textFormat", "km/h"}})); // no place for the value
        QVERIFY(rejected("reading", {{"textFormat", "{}{}"}}));
        QVERIFY(rejected("reading", {{"textDecimals", 4}}));
        QVERIFY(rejected("name", {{"textDecimals", 1}}));      // text has no decimals
        QVERIFY(rejected("name", {{"valueSignal", "speed"}})); // a label takes no value
        QVERIFY(rejected("name", {{"event", "pressed"}}));     // and reports nothing
        QVERIFY(rejected("level", {{"valueSignal", "title"}}));
        QVERIFY(rejected("level", {{"event", "Level Set"}}));
        QVERIFY(rejected("level", {{"event", "count"}}));
        QVERIFY(rejected("lamp", {{"visibleSignal", "title"}}));
        // A data point that widgets still use cannot be renamed or removed.
        auto fewer = data["data"].toArray();
        fewer.removeAt(0);
        QVERIFY(!doc.changeProject({{"data", fewer}}));
        for (const auto &bad :
             {QJsonObject{{"id", "speed"}, {"type", "int"}},  // twice
              QJsonObject{{"id", "alarm"}, {"type", "bool"}}, // built in
              QJsonObject{{"id", "Speed2"}, {"type", "int"}}, QJsonObject{{"id", "other"}, {"type", "float"}},
              QJsonObject{{"id", "other"}, {"type", "int"}, {"min", 5}, {"max", 5}},
              QJsonObject{{"id", "other"}, {"type", "text"}, {"length", 1025}}}) {
            auto more = data["data"].toArray();
            more.append(bad);
            QVERIFY2(!doc.changeProject({{"data", more}}), qPrintable(bad["id"].toString()));
        }
        QCOMPARE(doc.project(), before);
        // Without its users the data point goes, and with the last one the key.
        QVERIFY(doc.select("lamp") && doc.changeWidget({{"visibleSignal", ""}}));
        auto others = data["data"].toArray();
        others.removeLast();
        QVERIFY(doc.changeProject({{"data", others}}));
        QCOMPARE(doc.dataPoints().size(), 5);
        QVERIFY(doc.select("reading") &&
                doc.changeWidget({{"textSignal", ""}, {"textFormat", ""}, {"textDecimals", 0}}));
        QVERIFY(doc.select("name") && doc.changeWidget({{"textSignal", ""}}));
        QVERIFY(doc.select("level") && doc.changeWidget({{"valueSignal", ""}}));
        QVERIFY(doc.changeProject({{"data", QJsonValue::Null}}));
        QVERIFY(!doc.project().contains("data"));
        QCOMPARE(doc.dataPoints().size(), 3);
    }
};

QTEST_MAIN(StructureTests)
#include "structure_tests.moc"
