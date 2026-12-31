#include "exporter.h"
#include "fixture.h"
#include "image_storage.h"
#include "../../firmware/shared/widget_unpack.h"

#include <QBuffer>
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QImageReader>
#include <QJsonArray>
#include <QTemporaryDir>
#include <QtEndian>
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

static void mixedFrames() {
    QByteArray pixels(4096, 'A');
    quint32 rng = 42;
    for (int i = 0; i < 4096; ++i) {
        rng = 1664525u * rng + 1013904223u;
        pixels.append(char(rng >> 24));
    }
    const auto saved = studio::firmware::storeFrames(pixels, 2);
    check(saved.offsets.size() == 3 && saved.offsets[0] == 0 && saved.offsets[1] <= 3584 &&
              saved.offsets[2] == saved.offsets[1] + 4096 && saved.bytes.mid(saved.offsets[1]) == pixels.mid(4096),
          "Mixed compressed and raw frames");
    const auto *block = reinterpret_cast<const uint8_t *>(saved.bytes.constData());
    QByteArray frame(4096, 0);
    check(studio_unpack(block, saved.offsets[1], reinterpret_cast<uint8_t *>(frame.data()), 4096,
                        saved.margin, nullptr) && frame == pixels.left(4096), "Decompressed frame");
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    mixedFrames();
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
        check(!read().contains("IMAGE_ASSET | IMAGE_OPAQUE"), "Discarded alpha or object opacity");
        check(generate({fast, slow, still}), error);
        const auto initial = read();
        check(initial.contains("#define STUDIO_USE_SEQUENCE 1") &&
                  initial.count("IMAGE_ASSET | IMAGE_OPAQUE") == 2 &&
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
        // A board that cannot address its image storage gets one binary file
        // with the same packed pixels, and pages that hold offsets into it.
        const auto loaded = QDir(app.arguments()[1] + "-read").filePath(version);
        auto binary = [&](const QString &path) {
            QFile f(path);
            check(f.open(QIODevice::ReadOnly), f.errorString());
            return f.readAll();
        };
        project["imageAccess"] = "mapped";
        check(!studio::exportFirmware(project, loaded, &error), "Invalid access setting accepted");
        project["imageAccess"] = "read";
        check(studio::exportFirmware(project, loaded, &error), error);
        const auto reading = fixtureBytes(loaded);
        const auto assetFile = binary(loaded + "/firmware/assets/studio_assets.bin");
        for (const QString &suffix : {QString("-lz4"), QString("-lz4-inplace"), QString("-lz4-ahead")}) {
            auto compressed = project;
            compressed["imageCompression"] = "lz4";
            compressed["imageAccess"] = suffix.endsWith("ahead") ? "readahead" : "read";
            compressed["imageSwap"] = suffix.endsWith("inplace") ? "inplace" : "staged";
            const auto dest = QDir(app.arguments()[1] + suffix).filePath(version);
            check(studio::exportFirmware(compressed, dest, &error), error);
            const auto compact = binary(dest + "/firmware/assets/studio_assets.bin");
            check(compact.startsWith("LVSTUD02") && compact.size() * 8 < assetFile.size() &&
                      qFromLittleEndian<quint32>(compact.constData() + 8) == quint32(compact.size()),
                  "Unexpected compressed file");
            QTemporaryDir sim;
            check(sim.isValid() && studio::exportSimulatorFirmware(compressed, sim.filePath("output"), &error), error);
            check(binary(sim.filePath("output/firmware/studio_pixels.bin")) == compact, "Simulator pixels differ");
            compressed["imageAccess"] = "direct";
            check(!studio::exportFirmware(compressed, dest, &error) && error.contains("LZ4"),
                  "Direct access cannot decompress");
        }
        const auto assetHeader = binary(loaded + "/firmware/assets/studio_assets.h");
        check(reading.contains("#define STUDIO_IMAGE_READ 1") && reading.count(".data = &studio_seq_") == 2 &&
                  reading.count(".data = &studio_img_") == 1 && !reading.contains("uint64_t") &&
                  !QDir(loaded + "/firmware/assets/images").exists() &&
                  !QDir(loaded + "/firmware/assets/animations").exists(),
              "Pixels of a reading project are still compiled in");
        check(assetFile.size() == 16 + bytes.size() && assetFile.startsWith("LVSTUDIO") &&
                  qFromLittleEndian<quint32>(assetFile.constData() + 8) == quint32(assetFile.size()) &&
                  assetFile.mid(16) == bytes &&
                  assetHeader.contains("#define STUDIO_ASSET_BYTES " + QByteArray::number(assetFile.size()) +
                                       "u\n") &&
                  reading.contains(" = 16u;") &&
                  reading.contains(" = " + QByteArray::number(16 + offset) + "u;"),
              "Asset file layout mismatch");
        check(binary(loaded + "/firmware/port/studio_port.h").contains("(*read_asset)(") &&
                  !binary(dir + "/firmware/port/studio_port.h").contains("asset") &&
                  binary(loaded + "/firmware/port/studio_port.h").contains("(*asset_open)(") &&
                  binary(loaded + "/firmware/examples/port_freertos.c")
                      .contains("    .read_asset = storage_read,\n    .asset_open = storage_open,\n") &&
                  binary(loaded + "/firmware/examples/storage_fatfs.c").contains("f_lseek(") &&
                  binary(loaded + "/firmware/examples/storage_stdio.c").contains("fseek(") &&
                  !QFile::exists(dir + "/firmware/examples/storage_stdio.c") &&
                  QString::fromUtf8(binary(loaded + "/更新清单.md"))
                      .contains("## 放在 SD 卡或外部 Flash 的图片"),
              "Missing read callback or its instructions");
        // A read image is one block of the LVGL heap: checked against LV_MEM_SIZE.
        check(binary(loaded + "/firmware/core/studio_check.h").contains("#if (LV_MEM_SIZE) <= ") &&
                  !binary(dir + "/firmware/core/studio_check.h").contains("LV_MEM_SIZE"),
              "Heap check is missing or misplaced");
        // Reading in place is one switch in the same files. It is not set
        // for pixels that are never read.
        {
            QTemporaryDir bare;
            check(bare.isValid(), bare.errorString());
            project["imageSwap"] = "overwrite";
            check(!studio::exportFirmware(project, bare.path(), &error), "Invalid swap setting accepted");
            project["imageSwap"] = "inplace";
            check(studio::exportFirmware(project, bare.path(), &error), error);
            const auto inPlace = fixtureBytes(bare.path());
            const auto notes = QString::fromUtf8(binary(bare.path() + "/更新清单.md"));
            check(inPlace.contains("#define STUDIO_IMAGE_INPLACE 1") &&
                      !reading.contains("#define STUDIO_IMAGE_INPLACE") &&
                      binary(bare.path() + "/firmware/assets/studio_assets.bin") == assetFile &&
                      notes.contains("原地读取") &&
                      !QString::fromUtf8(binary(loaded + "/更新清单.md")).contains("原地读取"),
                  "Reading in place is not exported as chosen");
            auto mapped = project;
            mapped.remove("imageAccess");
            QTemporaryDir direct;
            check(direct.isValid() && studio::exportFirmware(mapped, direct.path(), &error), error);
            check(!fixtureBytes(direct.path()).contains("#define STUDIO_IMAGE_INPLACE"),
                  "Reading in place set for compiled-in pixels");
            project.remove("imageSwap");
        }
        // Reading ahead only adds the reader's entry points. The pixels and
        // every page stay as they are.
        const auto ahead = QDir(app.arguments()[1] + "-ahead").filePath(version);
        project["imageAccess"] = "readahead";
        check(studio::exportFirmware(project, ahead, &error), error);
        const auto aheadCode = fixtureBytes(ahead);
        const auto aheadRtos = binary(ahead + "/firmware/examples/port_freertos.c");
        const auto aheadPosix = binary(ahead + "/firmware/examples/port_posix.c");
        check(aheadCode.contains("#define STUDIO_FRAME_READAHEAD 1") &&
                  !reading.contains("STUDIO_FRAME_READAHEAD 1") &&
                  binary(ahead + "/firmware/assets/studio_assets.bin") == assetFile &&
                  binary(ahead + "/firmware/port/studio_port.h").contains("(*asset_pending)(") &&
                  !binary(loaded + "/firmware/port/studio_port.h").contains("asset_pending") &&
                  binary(ahead + "/firmware/studio_ui.h").contains("bool studio_asset_service(void);") &&
                  !binary(loaded + "/firmware/studio_ui.h").contains("studio_asset_service"),
              "Missing or misplaced frame reader interface");
        check(aheadRtos.contains("    .asset_pending = port_asset_pending,\n") &&
                  aheadRtos.contains("while (studio_asset_service()) {}") &&
                  aheadPosix.contains("    .asset_lock = port_asset_lock,\n") &&
                  aheadPosix.contains("while (studio_stop() == STUDIO_BUSY)") &&
                  !binary(loaded + "/firmware/examples/port_freertos.c").contains("asset_pending") &&
                  !binary(loaded + "/firmware/examples/port_posix.c").contains("@") &&
                  !aheadRtos.contains("@") && !aheadPosix.contains("@") &&
                  QString::fromUtf8(binary(ahead + "/更新清单.md")).contains("studio_asset_service"),
              "Missing frame task in the platform examples");
        // A project without an animation has nothing to read ahead.
        {
            QTemporaryDir plain;
            check(plain.isValid(), plain.errorString());
            auto stillOnly = project;
            auto pages = stillOnly["pages"].toArray();
            for (qsizetype p = 0; p < pages.size(); ++p) {
                auto page = pages[p].toObject();
                auto widgets = page["widgets"].toArray();
                for (qsizetype i = 0; i < widgets.size(); ++i) {
                    auto w = widgets[i].toObject();
                    w.remove("frames");
                    w.remove("frameMs");
                    widgets[i] = w;
                }
                page["widgets"] = widgets;
                pages[p] = page;
            }
            stillOnly["pages"] = pages;
            check(studio::exportFirmware(stillOnly, plain.path(), &error), error);
            check(fixtureBytes(plain.path()).contains("#define STUDIO_IMAGE_READ 1") &&
                      !fixtureBytes(plain.path()).contains("STUDIO_FRAME_READAHEAD 1") &&
                      !binary(plain.path() + "/firmware/port/studio_port.h").contains("asset_pending") &&
                      !binary(plain.path() + "/firmware/studio_ui.h").contains("studio_asset_service"),
                  "Frame reader in a project without animations");
        }
        project["imageAccess"] = "read";
        // The simulator links the very same file.
        QTemporaryDir second;
        check(second.isValid(), second.errorString());
        check(studio::exportSimulatorFirmware(project, second.filePath("output"), &error), error);
        check(binary(second.filePath("output/firmware/studio_pixels.bin")) == assetFile &&
                  fixtureBytes(second.filePath("output")).contains("#define STUDIO_IMAGE_READ 1"),
              "Simulator does not read the delivered asset file");
        // Going back to compiled-in pixels removes the binary file again.
        const auto switched = second.filePath("switched");
        check(studio::exportFirmware(project, switched, &error), error);
        project.remove("imageAccess");
        check(studio::exportFirmware(project, switched, &error), error);
        check(!QFile::exists(switched + "/firmware/assets/studio_assets.bin") &&
                  !QFile::exists(switched + "/firmware/assets/studio_assets.c") &&
                  fixtureBytes(switched) == initial,
              "Leftover asset file");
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
