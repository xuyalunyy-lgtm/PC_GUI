#include "integration.h"
#include "integration_notes.h"
#include "templates.h"
#include "scene.h"

#include <QJsonArray>
#include <QSet>
#include <QStringList>

namespace studio {
namespace {
// An identifier inside a C comment: no terminator, trigraph or line break.
QByteArray hint(const QString &id) {
    QByteArray out;
    for (const QChar ch : id.left(96)) {
        const char c = ch.toLatin1();
        const bool plain = ch.unicode() < 128 && ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                                                  (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-');
        out += plain ? c : '_';
    }
    return out;
}

using Files = QMap<QString, QByteArray>;
using firmware::Substitutions;

bool example(Files &files, const QString &name, const Substitutions &parameters, QString *error) {
    return firmware::render("examples/" + name + ".in", parameters, files["firmware/examples/" + name],
                            error);
}

struct Source {
    QString page, widget, type;
    int count = 0;
};

struct Samples {
    QMap<QString, Source> sources;
    QByteArray writes, sampleData, sampleValue;
};

Samples collectSamples(const QJsonObject &project, IntegrationInfo &info) {
    Samples samples;
    QSet<QString> bound;
    for (const auto entry : project["pages"].toArray()) {
        const auto page = entry.toObject();
        const auto id = page["id"].toString();
        for (const auto item : page["widgets"].toArray()) {
            const auto w = item.toObject();
            for (const auto key : {"textSignal", "visibleSignal", "valueSignal", "enabledSignal",
                                   "colorSignal", "frameSignal"})
                bound.insert(w[key].toString());
            if (w["action"] == "confirm")
                ++info.confirms;
            const auto event = w["event"].toString();
            if (!event.isEmpty()) {
                auto &source = samples.sources[event];
                if (!source.count++)
                    source = {id, w["id"].toString(), w["type"].toString(), 1};
            }
        }
    }
    info.events = samples.sources.size();
    // One line per data point the project defines, and per built-in one that
    // a page shows.
    for (const auto &point : dataPoints(project)) {
        if (point.builtin && !bound.contains(point.id))
            continue;
        const QByteArray constant = "STUDIO_DATA_" + point.id.toLatin1().toUpper();
        info.pointNames.append(QString::fromLatin1(constant));
        if (point.type == "text") {
            samples.writes += "    /* Up to " + QByteArray::number(point.length) +
                              " bytes of UTF-8. The text is copied. */\n"
                              "    studio_data_set_text(" +
                              constant + ", step % 2 ? \"\" : \"-\");\n";
            continue;
        }
        const qint64 low = point.type == "bool" ? 0 : point.minimum;
        const qint64 high = point.type == "bool" ? 1 : point.maximum;
        // A value that is always inside the range, and moves when it can.
        const qint64 span = qMin<qint64>(high - low, 100);
        const qint64 base = low <= 0 && high >= span ? 0 : low;
        const QByteArray value = span > 0
                                     ? QByteArray::number(base) + " + step % " + QByteArray::number(span + 1)
                                     : QByteArray::number(base);
        samples.writes += point.type == "bool" ? QByteArray("    /* 0 or 1. */\n")
                          : point.builtin      ? QByteArray()
                                               : "    /* " + QByteArray::number(point.minimum) + " to " +
                                                     QByteArray::number(point.maximum) +
                                                     ". Outside that range: STUDIO_INVALID. */\n";
        samples.writes += "    studio_data_set(" + constant + ", " + value + ");\n";
        if (samples.sampleData.isEmpty()) {
            samples.sampleData = constant;
            samples.sampleValue = QByteArray::number(base);
        }
    }
    if (samples.sampleData.isEmpty()) {
        samples.sampleData = "STUDIO_DATA_TEMPERATURE";
        samples.sampleValue = "0";
    }
    return samples;
}

bool application(Files &files, const Samples &samples, const QJsonArray &pages,
                 const QList<QByteArray> &pageNames, const IntegrationInfo &info, QString *error) {
    QByteArray storage, video;
    if (info.readImages)
        storage = "\n/* storage_stdio.c or storage_fatfs.c: one of the two */\n"
                  "bool storage_open(void *context);\n"
                  "bool storage_read(void *context, uint32_t offset, void *buffer, uint32_t size);\n"
                  "void storage_close(void *context);\n";
    if (info.video)
        video = "\n/* video_pump.c */\nstudio_status_t app_video_step(void);\n";
    if (!example(files, "app_example.h", {{"@STORAGE@", storage}, {"@VIDEO@", video}}, error))
        return false;

    QByteArray handlers, registrations;
    for (auto it = samples.sources.cbegin(); it != samples.sources.cend(); ++it) {
        const auto &type = it->type;
        const char *value =
            type == "button"                         ? "It carries no value."
            : type == "slider" || type == "arc"      ? "event->value is the new value. event->held is true "
                                                       "while the\n   control is still being dragged."
            : type == "switch" || type == "checkbox" ? "event->value is 1 when it is on."
            : type == "spinbox"                      ? "event->value is the new value."
            : type == "textarea" ? "event->text is what was entered. Copy it before returning."
                                 : "event->value is the chosen row, from 0.";
        const auto key = it.key().toLatin1();
        handlers += "\n/* " + type.toLatin1() + " " + hint(it->widget) + " on page " + hint(it->page) +
                    (it->count > 1 ? " and " + QByteArray::number(it->count - 1) + " more" : QByteArray()) +
                    ".\n   " + value + " */\nstatic void on_" + key +
                    "(void *context, const studio_event_t *event)\n{\n    (void)context;\n    (void)event;\n"
                    "    /* TODO */\n}\n";
        registrations += "    studio_on(STUDIO_EVENT_" + key.toUpper() + ", on_" + key + ", NULL);\n";
    }

    QByteArray cases;
    for (int i = 0; i < pages.size() && i < 8; ++i) {
        const QString id = pages.at(i).toObject()["id"].toString();
        cases += "    case " + pageNames.at(i).toUpper() + ":\n        /* TODO: page " + hint(id) +
                 " is shown. */\n        break;\n";
    }
    if (pages.size() > 8)
        cases +=
            "    /* ... and " + QByteArray::number(pages.size() - 8) + " more: see studio_page_ids.h. */\n";
    const auto next = pageNames.at(pages.size() > 1 ? 1 : 0).toUpper();
    return example(files, "app_example.c",
                   {{"@HANDLERS@", handlers},
                    {"@PAGES@", cases},
                    {"@STORAGE_NOTE@", info.readImages ? "\n * for everything but the storage members" : ""},
                    {"@REGISTRATIONS@", registrations},
                    {"@WRITES@", samples.writes},
                    {"@OTHER@", next}},
                   error);
}

bool platforms(Files &files, const Samples &samples, const IntegrationInfo &info, QString *error) {
    QByteArray bareLog, rtosLog, posixLog;
    if (info.diagnostics) {
        if (!firmware::render("examples/log_board.c.in",
                              {{"@LOG_CALLER@", "Called by the main loop only, never by an interrupt."}},
                              bareLog, error) ||
            !firmware::render("examples/log_board.c.in", {{"@LOG_CALLER@", "Called by the UI task only."}},
                              rtosLog, error) ||
            !firmware::render("examples/log_posix.c.in", {}, posixLog, error))
            return false;
        // Separate each optional log function from the port definition.
        bareLog += '\n';
        rtosLog += '\n';
        posixLog += '\n';
    }
    QByteArray rtosFrames, posixFrames;
    if (info.readAhead && (!firmware::render("examples/rtos_frames.c.in", {}, rtosFrames, error) ||
                           !firmware::render("examples/posix_frames.c.in", {}, posixFrames, error)))
        return false;

    const QByteArray storage = info.readImages ? "    .read_asset = storage_read,\n    .asset_open = "
                                                 "storage_open,\n    .asset_close = storage_close,\n"
                                               : "";
    const QByteArray framePort = info.readAhead
                                     ? "    .asset_pending = port_asset_pending,\n    .asset_lock = "
                                       "port_asset_lock,\n    .asset_unlock = port_asset_unlock,\n"
                                     : "";
    const QByteArray logPort = info.diagnostics ? "    .log = port_log,\n" : "";
    Substitutions board{{"@STORAGE@", storage},
                        {"@LOG_PORT@", logPort},
                        {"@LOG@", bareLog},
                        {"@SCREEN@", info.lvgl8 ? "lv_scr_act()" : "lv_screen_active()"},
                        {"@VIDEO@", info.video ? "        app_video_step();\n" : ""},
                        {"@SAMPLE_DATA@", samples.sampleData},
                        {"@SAMPLE_VALUE@", samples.sampleValue}};
    if (!example(files, "port_baremetal.c", board, error))
        return false;

    board["@LOG@"] = rtosLog;
    board["@RTOS_INCLUDE@"] = info.readAhead ? "#include \"semphr.h\"\n" : "";
    board["@RTOS_FRAMES@"] = rtosFrames;
    board["@RTOS_PORT@"] = framePort;
    board["@RTOS_CREATE@"] =
        info.readAhead
            ? "    frame_signal = xSemaphoreCreateBinary();\n"
              "    storage_mutex = xSemaphoreCreateMutex();\n"
              "    xTaskCreate(frame_task_main, \"frames\", 1024, NULL, tskIDLE_PRIORITY + 1, NULL);\n"
            : "";
    if (!example(files, "port_freertos.c", board, error))
        return false;

    const QByteArray start = info.readAhead
                                 ? "    pthread_t frames;\n"
                                   "    if (pthread_create(&frames, NULL, frame_main, NULL) != 0) return 3;\n"
                                 : "";
    const QByteArray stop = info.readAhead ? "    /* A frame may be in the middle of its read. */\n"
                                             "    while (studio_stop() == STUDIO_BUSY) ui_sleep(1);\n"
                                             "    pthread_mutex_lock(&frame_mutex);\n"
                                             "    frames_running = false;\n"
                                             "    pthread_cond_signal(&frame_signal);\n"
                                             "    pthread_mutex_unlock(&frame_mutex);\n"
                                             "    pthread_join(frames, NULL);\n"
                                           : "    studio_stop();\n";
    return example(files, "port_posix.c",
                   {{"@LOG@", posixLog},
                    {"@LOG_PORT@", logPort},
                    {"@STORAGE@", storage},
                    {"@STORAGE_FILE@", info.readImages ? " examples/storage_stdio.c" : ""},
                    {"@POSIX_FRAMES@", posixFrames},
                    {"@POSIX_PORT@", framePort},
                    {"@POSIX_CREATE@", start},
                    {"@POSIX_STOP@", stop}},
                   error);
}
} // namespace

bool emitIntegration(const QJsonObject &project, const QList<QByteArray> &pageNames, bool video,
                     bool readImages, bool readAhead, Files &files, QString &notes, QString *error) {
    const auto pages = project["pages"].toArray();
    if (pageNames.isEmpty() || pageNames.size() != pages.size()) {
        if (error)
            *error = QStringLiteral("示例代码缺少对应的页面枚举。");
        return false;
    }
    const auto settings = readSettings(project);
    IntegrationInfo info{};
    info.video = video;
    info.readImages = readImages;
    info.readAhead = readAhead;
    info.diagnostics = settings.diagnostics;
    info.lvgl8 = settings.lvgl == LvglMajor::V8;
    info.pages = pages.size();
    const auto samples = collectSamples(project, info);
    if (!application(files, samples, pages, pageNames, info, error) ||
        !platforms(files, samples, info, error))
        return false;
    if (readImages &&
        (!example(files, "storage_stdio.c", {}, error) || !example(files, "storage_fatfs.c", {}, error)))
        return false;
    if (video && !example(files, "video_pump.c", {}, error))
        return false;
    notes = integrationNotes(project, info);
    return true;
}
} // namespace studio
