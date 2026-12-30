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
        check(fixtureBytes(dir).contains("IMAGE_ASSET | IMAGE_RGB565") == (version == "8.4.0"),
              "Unexpected default storage format");
        project["example"] = "album";
        check(studio::exportFirmware(project, dir, &error), error);
        check(fixtureBytes(dir).contains("IMAGE_ASSET | IMAGE_RGB565"), "Album not compact");
        project["imageStorage"] = "native";
        check(studio::exportFirmware(project, native, &error), error);
        project.remove("example");
        project["imageStorage"] = "unsupported";
        check(!studio::exportFirmware(project, dir, &error), "Invalid storage setting accepted");
        project["imageStorage"] = "rgb565";
        // The same project for a board that reads its images from storage.
        project["imageAccess"] = "read";
        const auto loaded = QDir(app.arguments()[1] + "-read").filePath(version);
        check(studio::exportFirmware(project, loaded, &error), error);
        check(fixtureBytes(loaded).contains("return (const uint8_t *)(video + 1);") &&
                  QFile::exists(loaded + "/firmware/assets/studio_assets.bin"),
              "Video poster is not read from the asset file");
        project.remove("imageAccess");
        check(studio::exportFirmware(project, dir, &error), error);
        const auto c = fixtureBytes(dir), h = read("firmware/studio_ui.h");
        const auto notes = read("更新清单.md");
        check(h.contains("studio_video_frame_rgb565") && c.contains("IMAGE_ASSET | IMAGE_RGB565") &&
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
