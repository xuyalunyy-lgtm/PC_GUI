#include "pipeline.h"
#include "dictionary.h"
#include "lvgl_config.h"
#include "templates.h"
#include <limits>

namespace studio::generation {
QByteArray pixelMacro(firmware::Pixels pixels) {
    using firmware::Pixels;
    return pixels == Pixels::Rgb565     ? "STUDIO_PIXELS_RGB565"
           : pixels == Pixels::Rgb565A8 ? "STUDIO_PIXELS_RGB565A8"
           : pixels == Pixels::Rgb888   ? "STUDIO_PIXELS_RGB888"
                                        : "STUDIO_PIXELS_ARGB8888";
}

namespace {
bool installTemplate(Files &files, const QString &path, const QString &source, QString *error,
                     const firmware::Substitutions &values = {}) {
    QByteArray bytes;
    if (!firmware::render(source, values, bytes, error))
        return false;
    files.insert("firmware/" + path, bytes);
    return true;
}

QByteArray assetPort(bool readImages, bool readAhead) {
    // Only a project that reads its images gets the storage members, so the
    // port of every other project stays as it was.
    QByteArray port;
    if (readImages) {
        port = "    /* ---- Storage of assets/studio_assets.bin ----\n"
               "       Required. Copy size bytes that start at offset in the file into\n"
               "       buffer. Return false if that failed. */\n"
               "    bool (*read_asset)(void *context, uint32_t offset, void *buffer, uint32_t size);\n"
               "    /* With asset_open the UI opens the file at the first read, checks that\n"
               "       it belongs to this export and keeps it open. After a failed read it\n"
               "       closes the file, opens it again and retries once. Without it,\n"
               "       read_asset is called as it is. asset_close releases what asset_open\n"
               "       took. */\n"
               "    bool (*asset_open)(void *context);\n"
               "    void (*asset_close)(void *context);\n"
               "    /* Longest single read_asset in bytes, 0 for no limit. An image is one\n"
               "       read of up to width * height * 4 bytes. */\n"
               "    uint32_t asset_chunk;\n";
        if (readAhead)
            port += "    /* Needs lock and unlock. UI thread: an animation frame is waiting.\n"
                    "       Wake the task that calls studio_asset_service, and return at once.\n"
                    "       Without it, frames are read by the UI thread. */\n"
                    "    void (*asset_pending)(void *context);\n"
                    "    /* With asset_pending the UI thread and that task both read the file,\n"
                    "       one at a time: a mutex of its own, held for a whole read. Required\n"
                    "       together with asset_open, otherwise serialize inside read_asset. */\n"
                    "    void (*asset_lock)(void *context);\n"
                    "    void (*asset_unlock)(void *context);\n";
        else
            port += "    /* Reserved: leave NULL. */\n"
                    "    void (*asset_lock)(void *context);\n"
                    "    void (*asset_unlock)(void *context);\n";
    }
    return port;
}

bool emitFeatures(const Analysis &plan, const MediaInfo &media, bool labels, const DataUse &data,
                  Files &files, QString *error) {
    const auto &controls = plan.controls;
    const auto &format = media.format;
    const bool buttons = plan.buttons;
    QByteArray flags = "#ifndef STUDIO_FEATURES_H\n#define STUDIO_FEATURES_H\n\n";
    if (buttons)
        flags += "#define STUDIO_HAS_BUTTON 1\n";
    if (data.stateMaps()) {
        flags += "#define STUDIO_HAS_STATE_MAP 1\n";
        if (data.enabled)
            flags += "#define STUDIO_MAP_ENABLED 1\n";
        if (data.frames)
            flags += "#define STUDIO_MAP_FRAME 1\n";
        if (data.colors)
            flags += "#define STUDIO_MAP_COLOR 1\n";
        if (data.mappedText)
            flags += "#define STUDIO_MAP_TEXT 1\n";
        if ((data.enabled || data.colors) &&
            !installTemplate(files, "components/widget_state.h", "widget_state.h", error))
            return false;
    }
    if (data.events)
        flags += "#define STUDIO_HAS_EVENTS 1\n";
    if (data.controls)
        flags += "#define STUDIO_CONTROL_EVENTS 1\n";
    if (data.values)
        flags += "#define STUDIO_HAS_VALUE_BINDING 1\n";
    if (data.textBytes)
        flags += "#define STUDIO_TEXT_STORAGE_BYTES " + QByteArray::number(data.textBytes) + "\n";
    if (data.bindBuffer)
        flags += "#define STUDIO_BIND_BUFFER " + QByteArray::number(data.bindBuffer) + "\n";
    if (data.rows) {
        flags +=
            "#define STUDIO_HAS_ROWS 1\n#define STUDIO_ROWS_COUNT " + QByteArray::number(data.rows) + "\n";
        if (data.rowsWidget)
            flags += "#define STUDIO_HAS_ROWS_WIDGET 1\n";
        if (data.rowsWidget && !installTemplate(files, "components/widget_rows.h", "widget_rows.h", error))
            return false;
    }
    if (data.contents)
        flags += "#define STUDIO_HAS_CONTENT_BINDING 1\n";
    if ((buttons || data.controls || data.values) &&
        !installTemplate(files, "events/studio_events.c", "studio_events.c.in", error))
        return false;
    if (labels)
        flags += "#define STUDIO_HAS_TEXT 1\n";
    // Only a project with 4-bit fonts says so: the file of every other one
    // stays as it was. assets/fonts/studio_fonts.c checks it.
    if (media.glyphBits == 4)
        flags += "#define STUDIO_GLYPH_BITS 4\n";
    if (media.images) {
        if (!installTemplate(files, "components/widget_image.h", "widget_image.h", error))
            return false;
        flags += "#define STUDIO_IMAGE_NATIVE 1\n";
        flags += "#define STUDIO_IMAGE_OPAQUE " + pixelMacro(format.opaque) + "\n";
        flags += "#define STUDIO_IMAGE_ALPHA " + pixelMacro(format.alpha) + "\n";
        if (format.swap16)
            flags += "#define STUDIO_IMAGE_SWAP16 1\n";
        if (media.assetFile)
            flags += "#define STUDIO_IMAGE_READ 1\n";
        if (media.compressed) {
            flags += "#define STUDIO_ASSET_PACKED 1\n";
            if (!installTemplate(files, "components/widget_unpack.h", "widget_unpack.h", error))
                return false;
        }
        if (media.inPlace)
            flags += "#define STUDIO_IMAGE_INPLACE 1\n";
        if (plan.sequences)
            flags += "#define STUDIO_USE_SEQUENCE 1\n";
        if (media.readAhead)
            flags += "#define STUDIO_FRAME_READAHEAD 1\n";
    }
    if (!controls.isEmpty()) {
        for (const QString name : {"widget_kind.h", "widget_factory.h", "widget_advanced.h"})
            if (!installTemplate(files, "components/" + name, name, error))
                return false;
        flags += "#define STUDIO_USE_CONTROLS 1\n";
        for (const auto &kind : controls)
            flags += "#define STUDIO_USE_" + kind.toLatin1().toUpper() + " 1\n";
    }
    // Without the option nothing is written, so a compiler option can still
    // switch the log and the counters on, and with it one can switch them off.
    if (media.diagnostics)
        flags += "#ifndef STUDIO_DIAGNOSTICS\n#define STUDIO_DIAGNOSTICS 1\n#endif\n";
    files.insert("firmware/core/studio_features.h", flags + "\n#endif\n");
    return true;
}

bool emitVideo(const Analysis &plan, const MediaInfo &media, QByteArray &api, Files &files, QString *error) {
    if (!media.videos.isEmpty()) {
        using firmware::Pixels;
        const auto alpha = media.format.alpha;
        const QByteArray format =
            alpha == Pixels::Argb8888 ? "BGRA8888"
            : media.format.swap16     ? "RGB565 with its high byte first + A8"
            : plan.settings.lvgl == LvglMajor::V8
                ? "little-endian RGB565 + A8"
                : "RGB565A8 (the whole frame as little-endian RGB565, then one alpha byte per pixel)";
        const QByteArray compact = media.format.separateOpaque ? "1" : "0";
        if (!firmware::render("video.h.in",
                              {{"@VIDEO_BYTES@", QByteArray::number(firmware::pixelBytes(alpha))},
                               {"@COMPACT_VIDEO@", compact},
                               {"@VIDEO_FORMAT@", format}},
                              api, error) ||
            !installTemplate(files, "core/studio_video.c", "video.c.in", error,
                             {{"@COMPACT_VIDEO@", compact}}))
            return false;
    }
    // Only animations are read ahead. A project without one keeps the plain port.
    if (media.readAhead)
        api += QByteArray(api.isEmpty() ? "" : "\n") +
               "/* For the one task that reads animation frames. Reads the frame that is\n"
               "   waiting through read_asset and returns true. Returns false at once\n"
               "   when none is waiting, or while the UI is stopped: call it in a loop\n"
               "   each time asset_pending has run. studio_stop returns STUDIO_BUSY while\n"
               "   a read is under way. */\n"
               "bool studio_asset_service(void);\n";
    return true;
}

QByteArray dataTypes(const QList<DataPoint> &points, const QStringList &events, DataUse &use) {
    // Data points and events become enumerators. resolveProject has checked
    // that each name is a plain lower-case identifier.
    QByteArray types = "/* Data points: what the application tells the UI. */\ntypedef enum {\n";
    for (const auto &point : points) {
        const auto id = point.id.toLatin1();
        QByteArray range, low = QByteArray::number(point.minimum);
        if (point.minimum == std::numeric_limits<int>::min())
            low = "INT32_MIN";
        if (point.type == "text") {
            range = "text, up to " + QByteArray::number(point.length) + " bytes";
            use.table += "    {" + QByteArray::number(use.textBytes) + ", " +
                         QByteArray::number(point.length) + ", DATA_TEXT}, /* " + id + " */\n";
            use.textBytes += point.length + 1;
        } else if (point.type == "rows") {
            range = "rows: 0 to " + QByteArray::number(point.maximum) + ", " +
                    QByteArray::number(point.length) + " bytes per row";
            use.table += "    {(" + QByteArray::number(use.rows++) + " << 16) | " +
                         QByteArray::number(point.length + 1) + ", " + QByteArray::number(point.maximum) +
                         ", DATA_ROWS}, /* " + id + " */\n";
        } else {
            const bool flag = point.type == "bool";
            range = flag ? QByteArray("0 or 1")
                    : point.minimum == std::numeric_limits<int>::min() &&
                            point.maximum == std::numeric_limits<int>::max()
                        ? QByteArray("whole number")
                        : QByteArray::number(point.minimum) + " to " + QByteArray::number(point.maximum);
            use.table += "    {" + low + ", " + QByteArray::number(point.maximum) + ", " +
                         (flag ? "DATA_BOOL" : "DATA_INT") + "}, /* " + id + " */\n";
        }
        types += "    STUDIO_DATA_" + id.toUpper() + ", /* " + range + " */\n";
    }
    types += "    STUDIO_DATA_COUNT\n} studio_data_t;\n";
    types += "\n/* Events: what the user did and which page is shown, reported to the\n"
             "   functions registered with studio_on. */\n"
             "typedef enum {\n";
    for (const auto &event : events)
        types += "    STUDIO_EVENT_" + event.toLatin1().toUpper() + ",\n";
    types += "    /* value: the studio_page_t that is now shown. After studio_start, and\n"
             "       after every page change. */\n"
             "    STUDIO_EVENT_PAGE_ENTER,\n"
             "    /* value: the studio_page_t that is no longer shown: covered by another\n"
             "       page, closed, or stopped. Sent before the matching PAGE_ENTER. */\n"
             "    STUDIO_EVENT_PAGE_LEAVE,\n"
             "    STUDIO_EVENT_COUNT\n} studio_event_id_t;\n\n"
             "typedef struct {\n"
             "    studio_event_id_t id;\n"
             "    /* A slider, arc or number input: its value. A switch or checkbox: 0 or\n"
             "       1. A dropdown, roller or list: the row, from 0. A text input: the\n"
             "       number of bytes in text. A button: 0. A page event: the page. */\n"
             "    int32_t value;\n"
             "    /* A text input: what was entered, valid until the handler returns.\n"
             "       NULL for every other event. */\n"
             "    const char *text;\n"
             "    /* True while a slider or arc is being dragged: more reports follow,\n"
             "       and the last one has held false. */\n"
             "    bool held;\n"
             "} studio_event_t;\n";
    use.events = !events.isEmpty();
    return types;
}

QByteArray dataApi(const DataUse &use) {
    QByteArray api;
    if (use.rows)
        api += "#define STUDIO_HAS_ROWS 1\n"
               "/* UI thread. Copy one UTF-8 row, including NUL, or return false for a blank row.\n"
               "   Register once, then write the count with studio_data_set even if unchanged.\n"
               "   The source survives studio_stop. Pass NULL to restore the design. */\n"
               "typedef bool (*studio_rows_t)(void *, uint32_t row, char *text, size_t capacity);\n"
               "studio_status_t studio_rows_source(studio_data_t id, studio_rows_t source, void *context);\n";
    if (use.textBytes)
        api += "/* The same for a text data point. The text is copied. Text longer than\n"
               "   the data point holds returns STUDIO_INVALID. */\n"
               "studio_status_t studio_data_set_text(studio_data_t id, const char *text);\n";
    return api;
}
} // namespace

bool emitRuntime(const Analysis &plan, Summary &summary, const PageOutput &pages, Files &files,
                 QString *error) {
    const auto &settings = plan.settings;
    auto data = pages.data;
    const auto types = dataTypes(plan.points, plan.events, data);
    const auto &media = summary.media;
    summary.rows = data.rows != 0;
    summary.stateMaps = data.stateMaps();
    QByteArray videoApi;
    if (!emitVideo(plan, media, videoApi, files, error))
        return false;
    for (const QString path :
         {"core/studio_internal.h", "core/studio_layout.h", "core/studio_runtime.c", "core/studio_message.c",
          "core/studio_page_stack.c", "bindings/studio_bindings.c", "components/studio_widgets.c",
          "port/studio_storage.h"}) {
        if (!installTemplate(files, path, path.section('/', -1) + ".in", error))
            return false;
    }
    if (!installTemplate(files, "port/studio_port.h", "studio_port.h.in", error,
                         {{"@ASSET_PORT@", assetPort(media.assetFile > 0, media.readAhead)}}) ||
        !installTemplate(files, "core/studio_data.c", "studio_data.c.in", error,
                         {{"@DATA_POINTS@", data.table}}) ||
        !emitFeatures(plan, media, pages.labels, data, files, error))
        return false;
    const firmware::LvglUse lvgl{settings.version, plan.controls,           pages.labels, plan.buttons,
                                 media.images,     !media.videos.isEmpty(), media.format};
    files.insert("firmware/core/studio_check.h",
                 firmware::lvglCheck(lvgl, media.largestBlock, settings.colorDepth));
    files.insert("firmware/core/studio_lv_conf.h", firmware::lvglConfig(lvgl));
    if (settings.dictionary &&
        !installTemplate(files, "core/studio_dictionary.c", "studio_dictionary.c.in", error,
                         {{"@DICTIONARY_DATA@", dictionary::dataRows(plan.points)},
                          {"@DICTIONARY_EVENTS@", dictionary::eventRows(plan.events)}}))
        return false;
    const auto dictionaryApi = settings.dictionary ? dictionary::api(data.rows != 0) : QByteArray{};
    return installTemplate(files, "core/studio_lvgl.h", "studio_lvgl.h.in", error,
                           {{"@MAJOR@", settings.version.left(1).toLatin1()}}) &&
           installTemplate(files, "studio_ui.h", "studio_ui.h.in", error,
                           {{"@WIDTH@", QByteArray::number(settings.width)},
                            {"@HEIGHT@", QByteArray::number(settings.height)},
                            {"@KEEP@", QByteArray::number(settings.keepParents)},
                            {"@STACK@", QByteArray::number(qMax(32, settings.keepParents + 1))},
                            {"@VIDEO_API@", videoApi},
                            {"@DATA_TYPES@", types},
                            {"@DATA_API@", dataApi(data)},
                            {"@DICTIONARY_API@", dictionaryApi}});
}
} // namespace studio::generation
