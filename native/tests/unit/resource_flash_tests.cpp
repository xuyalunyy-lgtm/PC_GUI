#include "resource_estimate.h"
#include "exporter.h"
#include <QFileInfo>
#include <QJsonArray>
#include <QTemporaryDir>
#include <QtTest>

using namespace studio;

namespace {
QString pixels(const char *rgba) {
    return QString::fromLatin1(QByteArray::fromHex(rgba).repeated(8).toBase64());
}

QJsonObject image(const QString &id, const char *rgba = "ff0000ff") {
    return {{"id", id}, {"type", "image"}, {"w", 4}, {"h", 2}, {"pixels", pixels(rgba)}};
}

QJsonObject page(const QString &id, const QJsonArray &widgets) {
    return {{"id", id}, {"name", id}, {"widgets", widgets}};
}

QJsonObject scene(const QJsonArray &widgets, const QString &version = "9.5.0") {
    return {{"format", 1},  {"lvgl", version}, {"initialPage", "home"},
            {"width", 100}, {"height", 100},   {"pages", QJsonArray{page("home", widgets)}}};
}
} // namespace

class ResourceFlashTests : public QObject {
    Q_OBJECT
private slots:
    void packingAndCache() {
        FlashEstimator estimator;
        auto picture = image("same");
        auto project = scene({picture});
        const auto native = estimator.estimate(project);
        QCOMPARE(native.images, 32);
        project["example"] = "album";
        QCOMPARE(estimator.estimate(project).images, 16);
        project["imageStorage"] = "native";
        QCOMPARE(estimator.estimate(project).images, 32);
        project["imageStorage"] = "rgb565";
        auto compact = estimator.estimate(project);
        QCOMPARE(compact.images, 16);
        QVERIFY(compact.pages.first().widgets.first().advice.contains("12 B"));
        picture["opacity"] = 254;
        project["pages"] = QJsonArray{page("home", {picture})};
        QCOMPARE(estimator.estimate(project).images, 32);
        picture["opacity"] = 255;
        picture["pixels"] = pixels("ff000080");
        project["pages"] = QJsonArray{page("home", {picture})};
        QCOMPARE(estimator.estimate(project).images, 32);
        project["lvgl"] = "8.4.0";
        QCOMPARE(estimator.estimate(project).images, 24);
        picture["pixels"] = pixels("ff0000ff");
        picture["x"] = 10;
        project["pages"] = QJsonArray{page("home", {picture})};
        QCOMPARE(estimator.estimate(project).images, 16);
        picture["pixels"] = "AA==";
        project["pages"] = QJsonArray{page("home", {picture})};
        QVERIFY(!estimator.estimate(project).error.isEmpty());
    }

    void compressedFlash() {
        FlashEstimator estimator;
        auto widget = image("sequence");
        auto color = [](const char *rgba) {
            return QString::fromLatin1(QByteArray::fromHex(rgba).repeated(48 * 32).toBase64());
        };
        widget["pixels"] = color("ff0000ff");
        widget["w"] = 48;
        widget["h"] = 32;
        widget["frames"] = QJsonArray{color("00ff00ff"), color("0000ffff")};
        widget["frameMs"] = 100;
        for (const auto &version : QStringList{"8.4.0", "9.5.0"}) {
            auto project = scene({widget}, version);
            project["imageAccess"] = "read";
            const auto raw = estimator.estimate(project).animations;
            project["imageCompression"] = "lz4";
            const auto report = estimator.estimate(project);
            QVERIFY2(report.error.isEmpty(), qPrintable(report.error));
            QVERIFY(report.animations > 0 && report.animations < raw / 8);
            const auto &item = report.pages.first().widgets.first();
            QCOMPARE(item.media, raw);
            QVERIFY(item.largestStoredFrame > 0 && item.largestStoredFrame < raw / 3);
            QTemporaryDir temp;
            QString error;
            const auto output = temp.filePath("output");
            QVERIFY2(exportSimulatorFirmware(project, output, &error), qPrintable(error));
            QCOMPARE(QFileInfo(output + "/firmware/studio_pixels.bin").size(), report.imageFileBytes());
            QCOMPARE(report.fileOverhead, 16);
            project.remove("imageCompression");
            QCOMPARE(estimator.estimate(project).animations, raw);
        }
    }

    void ownershipAfterQuantization() {
        FlashEstimator estimator;
        auto project = scene({});
        project["pages"] = QJsonArray{page("home", {image("a")}), page("detail", {image("b", "fc0101ff")})};
        QCOMPARE(estimator.estimate(project).images, 64);
        project["imageStorage"] = "rgb565";
        const auto report = estimator.estimate(project);
        QVERIFY2(report.error.isEmpty(), qPrintable(report.error));
        QCOMPARE(report.images, 16);
        QCOMPARE(report.pages.size(), 2);
        const auto &first = report.pages[0].widgets[0];
        const auto &second = report.pages[1].widgets[0];
        QCOMPARE(first.media, 16);
        QCOMPARE(second.media, first.media);
        QCOMPARE(first.bytes - second.bytes, 16);
        QVERIFY(second.detail.contains("首次引用"));
        QVERIFY(first.advice.contains("共享"));
        QCOMPARE(report.pages[0].bytes + report.pages[1].bytes + report.code, report.total());
    }

    void animationsAndPoster() {
        FlashEstimator estimator;
        auto animation = image("motion");
        animation["frames"] = QJsonArray{pixels("00ff00ff"), pixels("0000ffff")};
        animation["frameMs"] = 60;
        auto other = animation;
        other["id"] = "second";
        other["frameMs"] = 100;
        for (const auto &version : QStringList{"8.4.0", "9.5.0"}) {
            auto project = scene({animation, other}, version);
            project["imageStorage"] = "rgb565";
            const auto shared = estimator.estimate(project);
            QCOMPARE(shared.animations, 48);
            QCOMPARE(shared.images, 0);
            QCOMPARE(shared.pages.first().widgets.last().media, 48);
            QTemporaryDir temp;
            QString error;
            const auto output = temp.filePath("output");
            QVERIFY2(exportSimulatorFirmware(project, output, &error), qPrintable(error));
            QCOMPARE(QFileInfo(output + "/firmware/studio_pixels.bin").size(), shared.animations);

            auto poster = image("cover");
            poster["videoId"] = "clip";
            project["videos"] =
                QJsonArray{QJsonObject{{"id", "clip"}, {"durationMs", 5000}, {"mp4", QString(8192, 'A')}}};
            project["pages"] = QJsonArray{page("home", {poster, animation})};
            auto report = estimator.estimate(project);
            QCOMPARE(report.images, 16);
            QCOMPARE(report.animations, 48);
            QVERIFY(report.pages.first().widgets.first().detail.contains("封面"));
            // The poster is already present. Free the whole animation.
            QVERIFY(report.pages.first().widgets.last().advice.contains("48 B"));
            auto changed = animation;
            changed["frames"] = QJsonArray{pixels("00ff00ff"), pixels("0000ff80")};
            project["pages"] = QJsonArray{page("home", {changed})};
            report = estimator.estimate(project);
            QCOMPARE(report.animations, version == "8.4.0" ? 72 : 96);
            // The isolated poster is opaque and can be repacked as RGB565.
            QVERIFY(report.pages.first().widgets.first().advice.contains(
                QString::number(report.animations - 16) + " B"));
        }
    }

    void fontSubsetsAndRecordSize() {
        FlashEstimator estimator;
        QJsonObject title{{"type", "label"}, {"id", "title"}, {"text", "温度"}, {"fontSize", 16}};
        const auto one = estimator.estimate(scene({title}));
        QVERIFY2(one.error.isEmpty(), qPrintable(one.error));
        QVERIFY(one.fonts > 0);
        auto duplicate = title;
        duplicate["id"] = "second";
        const auto two = estimator.estimate(scene({title, duplicate}));
        QCOMPARE(two.fonts, one.fonts);
        QCOMPARE(two.metadata - one.metadata, 36);
        duplicate["fontSize"] = 22;
        QVERIFY(estimator.estimate(scene({title, duplicate})).fonts > one.fonts);
        title["textSignal"] = "temperature";
        const auto dynamic = estimator.estimate(scene({title}));
        title.remove("textSignal");
        title["text"] = "温度-0123456789 °C";
        QCOMPARE(dynamic.fonts, estimator.estimate(scene({title})).fonts);
        const QJsonObject input{{"id", "input"}, {"type", "textarea"}, {"fontSize", 19}};
        QJsonObject keyboard{{"id", "kb"}, {"type", "keyboard"}, {"inputIndex", 0}};
        const auto bound = estimator.estimate(scene({input, keyboard}));
        QVERIFY2(bound.error.isEmpty(), qPrintable(bound.error));
        keyboard["inputIndex"] = -1;
        QVERIFY(bound.fonts > estimator.estimate(scene({input, keyboard})).fonts);
        QCOMPARE(bound.pages.first().bytes + bound.code, bound.total());
        QCOMPARE(bound.metadata, 24 + 5 + 44 * 2 + 1);
        // A binding is one 16-byte row, and a bound text also stores what
        // surrounds the value. The code it needs is counted once.
        QJsonObject gauge{{"id", "gauge"}, {"type", "bar"}};
        const auto plain = estimator.estimate(scene({gauge}));
        gauge["valueSignal"] = "temperature";
        gauge["visibleSignal"] = "alarm";
        const auto driven = estimator.estimate(scene({gauge, gauge}));
        QCOMPARE(driven.metadata - plain.metadata, 44 + 4 * 16);
        QCOMPARE(driven.code - plain.code, 1568);
        QJsonObject knob{{"id", "knob"}, {"type", "slider"}, {"event", "volume"}};
        QCOMPARE(estimator.estimate(scene({gauge, knob})).code - driven.code, 912 + 416);
        QJsonObject reading{{"id", "reading"}, {"type", "label"}, {"text", "x"}};
        const auto fixed = estimator.estimate(scene({reading}));
        reading["textSignal"] = "temperature";
        reading["textFormat"] = "T {} C";
        const auto shown = estimator.estimate(scene({reading}));
        QCOMPARE(shown.metadata - fixed.metadata, 16 + 3 + 3);
        QCOMPARE(shown.code - fixed.code, 464);
        // The log and the counters are code and message texts, only when
        // the project asks for them.
        auto logged = scene({reading});
        logged["diagnostics"] = true;
        QCOMPARE(estimator.estimate(logged).code - shown.code, 6100 + 1270);
        QCOMPARE(estimator.estimate(logged).metadata, shown.metadata);
        logged["diagnostics"] = false;
        QCOMPARE(estimator.estimate(logged).code, shown.code);
    }

    // The data dictionary costs Flash only: its functions, and a row and a
    // name for every data point and every event.
    void dataDictionary() {
        FlashEstimator estimator;
        const QJsonObject knob{{"id", "knob"}, {"type", "slider"}, {"event", "volume"}};
        auto project = scene({knob});
        project["data"] = QJsonArray{QJsonObject{{"id", "speed"}, {"type", "int"}, {"code", 7}},
                                     QJsonObject{{"id", "title"}, {"type", "text"}}};
        const auto plain = estimator.estimate(project);
        QVERIFY2(plain.error.isEmpty(), qPrintable(plain.error));
        project["dictionary"] = false;
        QCOMPARE(estimator.estimate(project).code, plain.code);
        project["dictionary"] = true;
        const auto named = estimator.estimate(project);
        QVERIFY2(named.error.isEmpty(), qPrintable(named.error));
        // temperature, alarm, door, speed and title. volume, page_enter and page_leave.
        QCOMPARE(named.code - plain.code, 896 + 5 * 16 + (12 + 6 + 5 + 6 + 6) + 3 * 4 + (7 + 11 + 11));
        QCOMPARE(named.metadata, plain.metadata);
        QCOMPARE(named.total() - plain.total(), named.code - plain.code);
    }

    // The three options of a project add up. Only the dictionary and the
    // diagnostics meet: what the dictionary refuses is reported and counted.
    void optionsTogether() {
        FlashEstimator estimator;
        const QJsonObject title{{"id", "title"}, {"type", "label"}, {"text", "Options 123"}};
        for (const auto version : {"8.4.0", "9.5.0"}) {
            auto project = scene({title});
            project["lvgl"] = version;
            const auto plain = estimator.estimate(project);
            QVERIFY2(plain.error.isEmpty(), qPrintable(plain.error));
            const auto with = [&](const QStringList &options) {
                auto changed = project;
                for (const auto &option : options)
                    changed[option] = option == "fontBpp" ? QJsonValue(4) : QJsonValue(true);
                return estimator.estimate(changed);
            };
            const auto logged = with({"diagnostics"}), named = with({"dictionary"}), half = with({"fontBpp"});
            const auto all = with({"diagnostics", "dictionary", "fontBpp"});
            QVERIFY2(all.error.isEmpty(), qPrintable(all.error));
            QVERIFY(half.fonts < plain.fonts);
            QCOMPARE(all.fonts, half.fonts);
            QCOMPARE(all.metadata, plain.metadata);
            QCOMPARE(all.images + all.animations, plain.images + plain.animations);
            QCOMPARE(all.code - plain.code,
                     (logged.code - plain.code) + (named.code - plain.code) + (half.code - plain.code) + 590);
            QCOMPARE(with({"diagnostics", "dictionary"}).code - logged.code, named.code - plain.code + 590);
            // The other pairs do not know of each other.
            QCOMPARE(with({"diagnostics", "fontBpp"}).total() - half.total(), logged.total() - plain.total());
            QCOMPARE(with({"dictionary", "fontBpp"}).total() - half.total(), named.total() - plain.total());
            QVERIFY(all.note.contains("4 位"));
        }
    }
};

QTEST_MAIN(ResourceFlashTests)
#include "resource_flash_tests.moc"
