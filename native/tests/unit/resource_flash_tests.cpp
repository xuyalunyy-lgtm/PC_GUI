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
    }
};

QTEST_MAIN(ResourceFlashTests)
#include "resource_flash_tests.moc"
