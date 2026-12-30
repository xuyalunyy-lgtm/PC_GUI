#include "exporter.h"
#include "fixture.h"

#include <QBuffer>
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QImageReader>
#include <QJsonArray>
#include <QTemporaryDir>
#include <cstdio>
#include <cstdlib>

static void check(bool ok, const QString &message) {
    if (ok)
        return;
    std::fprintf(stderr, "%s\n", qUtf8Printable(message));
    std::exit(1);
}

// Self-contained GIF89a, one red, one green and one blue pixel, 80 ms each.
static QJsonObject animation() {
    auto data = QByteArray::fromHex("47494638396101000100810000ff000000ff000000ff000000"
                                    "21f90400080000002c0000000001000100000202440100"
                                    "21f90400080000002c00000000010001000002024c0100"
                                    "21f90400080000002c00000000010001000002025401003b");
    QBuffer stream(&data);
    check(stream.open(QIODevice::ReadOnly), stream.errorString());
    QImageReader gif(&stream, "gif");
    QJsonArray frames;
    for (int i = 0; i < 3; ++i) {
        const auto image = gif.read().convertToFormat(QImage::Format_RGBA8888);
        check(image.size() == QSize(1, 1) && gif.nextImageDelay() == 80, gif.errorString());
        QByteArray bytes(reinterpret_cast<const char *>(image.constBits()), 4);
        frames.append(QString::fromLatin1(bytes.toBase64()));
    }
    const auto first = frames.takeAt(0);
    return {{"type", "image"},  {"id", "fast"},    {"w", 41},          {"h", 17},      {"imageWidth", 1},
            {"imageHeight", 1}, {"pixels", first}, {"frames", frames}, {"frameMs", 80}};
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    check(argc == 2, "Expected fixture directory");
    auto fast = animation(), slow = fast;
    slow["id"] = "slow";
    slow["x"] = 41;
    slow["frameMs"] = 160;
    // Exact multiple of a storage row; animated payloads have a short tail.
    QByteArray raw(32 * 48 * 4, Qt::Uninitialized);
    for (int i = 0; i < raw.size(); ++i)
        raw[i] = char(i & 255);
    const QJsonObject still{{"type", "image"}, {"id", "still"},
                            {"x", 82},         {"w", 32},
                            {"h", 48},         {"pixels", QString::fromLatin1(raw.toBase64())}};
    for (const QString &version : {QString("8.4.0"), QString("9.5.0")}) {
        const auto dir = QDir(app.arguments()[1]).filePath(version);
        QJsonObject project{{"format", 1},     {"lvgl", version}, {"initialPage", "home"},
                            {"width", 116},    {"height", 48},    {"imageStorage", "rgb565"},
                            {"keepParents", 1}};
        QString error;
        auto generate = [&](const QJsonArray &items) {
            project["pages"] = QJsonArray{QJsonObject{{"id", "home"}, {"widgets", items}},
                                          QJsonObject{{"id", "child"}, {"widgets", QJsonArray{}}}};
            return studio::exportFirmware(project, dir, &error);
        };
        auto read = [&] {
            return fixtureBytes(dir);
        };
        check(generate({still}), error);
        check(!read().contains("#define STUDIO_USE_SEQUENCE 1"), "Static image enabled animation");
        // A single translucent pixel in a *later* frame must keep the entire
        // sequence in the alpha format. Object-level opacity also opts out.
        auto mixed = fast;
        auto later = mixed["frames"].toArray();
        later[1] = QString::fromLatin1(QByteArray::fromHex("ed139c7f").toBase64());
        mixed["frames"] = later;
        auto faded = slow;
        faded["opacity"] = 148;
        check(generate({mixed, faded}), error);
        check(!read().contains("IMAGE_ASSET | IMAGE_RGB565"), "Discarded alpha or object opacity");
        check(generate({fast, slow, still}), error);
        const auto initial = read();
        check(initial.contains("#define STUDIO_USE_SEQUENCE 1") &&
                  initial.count("IMAGE_ASSET | IMAGE_RGB565") == 2 &&
                  initial.count("const uint64_t studio_img_") == 1 &&
                  initial.count("const uint64_t studio_seq_") == 1 && !initial.contains(".incbin"),
              "Frame storage not deduplicated or non-portable");
        QTemporaryDir temporary;
        check(temporary.isValid(), temporary.errorString());
        auto output = temporary.filePath("output");
        check(studio::exportSimulatorFirmware(project, output, &error), error);
        QFile pixels(output + "/firmware/studio_pixels.bin");
        check(pixels.open(QIODevice::ReadOnly), pixels.errorString());
        const auto bytes = pixels.readAll();
        const bool v8 = version == "8.4.0";
        const int frame = 41 * 17 * 2;
        const int offset = (frame * 3 + 3) & ~3;
        check(bytes.size() == offset + 32 * 48 * (v8 ? 3 : 4) &&
                  bytes.startsWith(QByteArray::fromHex("00f8")) &&
                  bytes.mid(frame, 2) == QByteArray::fromHex("e007") &&
                  bytes.mid(frame * 2, 2) == QByteArray::fromHex("1f00"),
              "Simulator image data, frame format, or deduplication mismatch");
        const auto code = fixtureBytes(output);
        QFile refs(output + "/firmware/assets/studio_assets.h");
        check(refs.open(QIODevice::ReadOnly), refs.errorString());
        check(code.contains(".incbin") &&
                  refs.readAll().contains("studio_sim_pixels + " + QByteArray::number(offset) + ")") &&
                  !code.contains("const uint64_t studio_seq_"),
              "Simulator pixel storage mismatch");
        check(!studio::exportSimulatorFirmware(project, output, &error),
              "Simulator replaced an existing build");
        auto bad = fast;
        bad.remove("frameMs");
        check(!generate({bad}), "Missing period accepted");
        for (int period : {0, 19, 5001}) {
            bad["frameMs"] = period;
            check(!generate({bad}), "Invalid period accepted");
        }
        bad = fast;
        bad["frames"] = QJsonArray{"AA=="};
        check(!generate({bad}), "Invalid frame length accepted");
        QJsonArray tooMany;
        for (int i = 0; i < 32; ++i)
            tooMany.append(fast.value("pixels"));
        bad["frames"] = tooMany;
        check(!generate({bad}) && read() == initial, "Invalid sequence replaced previous export");
    }
}
