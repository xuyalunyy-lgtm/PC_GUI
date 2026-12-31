#include "exporter.h"
#include "fixture.h"

#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <cstdio>
#include <cstdlib>

static void check(bool ok, const QString &message) {
    if (ok)
        return;
    std::fprintf(stderr, "%s\n", qUtf8Printable(message));
    std::exit(1);
}

static QJsonObject image(const QString &id, int x, const char *rgba) {
    return {{"id", id}, {"type", "image"},
            {"x", x},   {"w", 8},
            {"h", 4},   {"pixels", QString::fromLatin1(QByteArray::fromHex(rgba).repeated(32).toBase64())}};
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    check(argc == 2, "Expected fixture directory");
    const auto still = image("still", 0, "ffffffff");
    auto first = image("first", 8, "fd0203ff"), second = image("second", 8, "00ff00ff");
    first["videoId"] = "clip1";
    first["visibleSignal"] = "door";
    second["videoId"] = "clip2";
    auto sibling = image("sibling", 16, "ffffffff");
    // Deliberate opaque placeholders. The generated UI never parses media.
    QJsonArray videos{
        QJsonObject{{"id", "clip1"}, {"name", "长风.mp4"}, {"durationMs", 1234}, {"mp4", "NOT_A_MOVIE"}},
        QJsonObject{{"id", "clip2"},
                    {"name", "private\\story\r\n`cut`.mp4"},
                    {"durationMs", 2345},
                    {"mp4", "HOST_ONLY_MEDIA"}},
        QJsonObject{{"id", "orphan"}, {"durationMs", 1000}, {"mp4", "unused"}}};
    for (const QString &version : {QString("8.4.0"), QString("9.5.0")}) {
        const auto dir = QDir(app.arguments()[1]).filePath(version);
        QJsonObject project{{"format", 1}, {"lvgl", version},       {"width", 24},
                            {"height", 8}, {"initialPage", "home"}, {"videos", videos}};
        QString error;
        auto read = [&](const QString &key) {
            QFile file(dir + "/" + key);
            check(file.open(QIODevice::ReadOnly), file.errorString());
            return file.readAll();
        };
        const auto page = [](const QString &id, QJsonArray widgets) {
            return QJsonObject{{"id", id}, {"widgets", widgets}};
        };
        project["pages"] = QJsonArray{page("home", {still})};
        check(studio::exportFirmware(project, dir, &error), error);
        check(!read("firmware/studio_ui.h").contains("studio_video_"), "API enabled for unused media");
        project["pages"] =
            QJsonArray{page("home", {still, first, sibling}), page("detail", {second}), page("empty", {})};
        const auto native = QDir(app.arguments()[1] + "-native").filePath(version);
        check(studio::exportFirmware(project, dir, &error), error);
        check(fixtureBytes(dir).contains("IMAGE_ASSET | IMAGE_OPAQUE") == (version == "8.4.0"),
              "Unexpected default storage format");
        project["example"] = "album";
        check(studio::exportFirmware(project, dir, &error), error);
        check(fixtureBytes(dir).contains("IMAGE_ASSET | IMAGE_OPAQUE"), "Album not compact");
        project["imageStorage"] = "native";
        check(studio::exportFirmware(project, native, &error), error);
        project.remove("example");
        // The layouts a LVGL 9 project can choose. LVGL 8 has the one of its
        // colour depth, whatever the project asks for.
        {
            auto chosen = project;
            chosen.remove("imageStorage");
            const auto flags = [&](const QString &root) {
                QFile file(root + "/firmware/core/studio_features.h");
                check(file.open(QIODevice::ReadOnly), file.errorString());
                return file.readAll();
            };
            const auto api = [&](const QString &root) {
                QFile file(root + "/firmware/studio_ui.h");
                check(file.open(QIODevice::ReadOnly), file.errorString());
                return file.readAll();
            };
            const bool v8 = version == "8.4.0";
            chosen["imageFormat"] = "rgb565";
            if (v8) {
                const auto swapped = QDir(app.arguments()[1] + "-swap").filePath(version);
                auto board = chosen;
                board["target"] = QJsonObject{{"name", "swapped"}, {"swap16", true}, {"colorDepth", 16}};
                check(studio::exportFirmware(board, swapped, &error), error);
                QFile notes(swapped + "/更新清单.md");
                check(notes.open(QIODevice::ReadOnly), notes.errorString());
                const auto text = notes.readAll();
                check(flags(swapped).contains("#define STUDIO_IMAGE_SWAP16 1\n") &&
                          text.contains("LV_COLOR_16_SWAP 为 1") && text.contains("高字节在前的 RGB565 + A8") &&
                          api(swapped).contains("high byte first + A8") &&
                          api(swapped).contains("Opaque little-endian RGB565 only"),
                      "Swapped target and decoder byte orders disagree");
                for (int depth : {8, 24, 32}) {
                    board["target"] = QJsonObject{{"name", "invalid"}, {"colorDepth", depth}};
                    check(!studio::exportFirmware(board, swapped, &error) && error.contains("colorDepth"),
                          "LVGL 8 accepted a non-16-bit image target");
                }
            }
            const auto planar = QDir(app.arguments()[1] + "-565a8").filePath(version);
            check(studio::exportFirmware(chosen, planar, &error), error);
            check(flags(planar).contains("#define STUDIO_IMAGE_OPAQUE STUDIO_PIXELS_RGB565\n"
                                         "#define STUDIO_IMAGE_ALPHA STUDIO_PIXELS_RGB565A8\n") &&
                      api(planar).contains("#define STUDIO_VIDEO_BYTES_PER_PIXEL 3\n") &&
                      api(planar).contains("#define STUDIO_COMPACT_VIDEO 1\n") &&
                      api(planar).contains(v8 ? "   little-endian RGB565 + A8,\n" : "   RGB565A8 (the whole frame"),
                  "RGB565 + A8 not selected");
            chosen["imageFormat"] = "rgb888";
            const auto wide = QDir(app.arguments()[1] + "-rgb888").filePath(version);
            check(studio::exportFirmware(chosen, wide, &error), error);
            check(flags(wide).contains(v8 ? "#define STUDIO_IMAGE_OPAQUE STUDIO_PIXELS_RGB565\n"
                                            "#define STUDIO_IMAGE_ALPHA STUDIO_PIXELS_RGB565A8\n"
                                          : "#define STUDIO_IMAGE_OPAQUE STUDIO_PIXELS_RGB888\n"
                                            "#define STUDIO_IMAGE_ALPHA STUDIO_PIXELS_ARGB8888\n") &&
                      api(wide).contains(v8 ? "#define STUDIO_VIDEO_BYTES_PER_PIXEL 3\n"
                                            : "#define STUDIO_VIDEO_BYTES_PER_PIXEL 4\n"),
                  "RGB888 not selected");
            // An opaque RGB888 image needs its own blending code in LVGL 9.
            {
                QFile conf(wide + "/firmware/core/studio_lv_conf.h");
                check(conf.open(QIODevice::ReadOnly), conf.errorString());
                check(conf.readAll().contains("#define LV_DRAW_SW_SUPPORT_RGB888 1\n") == !v8,
                      "RGB888 drawing not kept");
            }
            chosen["imageFormat"] = "bgr888";
            check(!studio::exportFirmware(chosen, wide, &error) && error.contains("imageFormat"),
                  "Invalid image format accepted");
        }
        project["imageStorage"] = "unsupported";
        check(!studio::exportFirmware(project, dir, &error), "Invalid storage setting accepted");
        project["imageStorage"] = "rgb565";
        // The same project for a board that reads its images from storage.
        project["imageAccess"] = "read";
        const auto loaded = QDir(app.arguments()[1] + "-read").filePath(version);
        check(studio::exportFirmware(project, loaded, &error), error);
        auto compressed = project;
        compressed["imageCompression"] = "lz4";
        const auto packedDir = QDir(app.arguments()[1] + "-lz4").filePath(version);
        check(studio::exportFirmware(compressed, packedDir, &error), error);
        check(fixtureBytes(loaded).contains("return (const uint8_t *)(video + 1);") &&
                  QFile::exists(loaded + "/firmware/assets/studio_assets.bin"),
              "Video poster is not read from the asset file");
        project.remove("imageAccess");
        check(studio::exportFirmware(project, dir, &error), error);
        const auto c = fixtureBytes(dir), h = read("firmware/studio_ui.h");
        const auto notes = read("更新清单.md");
        check(h.contains("studio_video_frame_rgb565") && c.contains("IMAGE_ASSET | IMAGE_OPAQUE") &&
                  c.contains("clip1") && c.contains("clip2"),
              "Missing video binding");
        check(notes.contains("clip1") && notes.contains("1234 ms") && notes.contains("2345 ms") &&
                  notes.contains("studio_video_get") && notes.contains("studio_video_frame"),
              "Missing integration notes");
        check(notes.contains("`clip1` → `长风.mp4`") && notes.contains("`clip2` → `story  _cut_.mp4`") &&
                  !notes.contains("private") && !c.contains(".mp4") && !h.contains(".mp4"),
              "Unsafe filename mapping");
        for (const auto *payload : {"NOT_A_MOVIE", "HOST_ONLY_MEDIA", "orphan"})
            check(!c.contains(payload) && !h.contains(payload) && !notes.contains(payload), "Leaked media");
        project["pages"] = QJsonArray{page("home", {first, second})};
        check(!studio::exportFirmware(project, dir, &error), "Multiple videos on a page accepted");
        project["videos"] = QJsonArray{};
        project["pages"] = QJsonArray{page("home", {first})};
        check(!studio::exportFirmware(project, dir, &error) && fixtureBytes(dir) == c,
              "Missing reference published");
    }
}
