#include "exporter.h"
#include "image_storage.h"
#include "c_literals.h"
#include "dictionary.h"
#include "font_export.h"
#include "integration.h"
#include "lvgl_config.h"
#include "publish.h"
#include "firmware_assets.h"
#include "scene.h"

#include <QCryptographicHash>
#include <QDir>
#include <QtEndian>
#include <QFile>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLockFile>
#include <QMap>
#include <QRegularExpression>
#include <QSet>
#include <limits>

// The templates live in a static library, so explicitly retain its resources.
static void registerTemplates() {
    Q_INIT_RESOURCE(templates);
}

namespace studio {
namespace {
using delivery::digest;
using delivery::Files;
const QString manifest = QStringLiteral(".studio-export.json");
const QString checklist = QStringLiteral("更新清单.md");
const QString headerName = QStringLiteral("firmware/studio_ui.h");

bool fail(QString *error, const QString &reason) {
    if (error)
        *error = reason;
    return false;
}

// C11's 4095-byte literal limit applies *after* adjacent literals are joined.
// Keep longer UTF-8 values in one read-only, NUL-terminated array per distinct
// value. Pages point directly at the bytes, just as for an ordinary literal.
class PageStrings {
public:
    QByteArray reference(const QString &value) {
        const auto bytes = value.toUtf8();
        if (bytes.size() <= 4095)
            return literal(bytes);
        const auto found = refs.constFind(bytes);
        if (found != refs.cend())
            return found.value();
        const QByteArray symbol = "studio_text_" + QByteArray::number(refs.size());
        const QByteArray ref = "(const char *)" + symbol;
        refs.insert(bytes, ref);
        declarations += "extern const unsigned char " + symbol + "[];\n";
        definitions += "\nconst unsigned char " + symbol + "[] = {";
        appendByteArray(definitions, bytes + '\0');
        definitions += "};\n";
        return ref;
    }

    void write(Files &files, QByteArray &header) const {
        if (refs.isEmpty())
            return;
        header += declarations + "\n";
        files.insert("firmware/pages/studio_text.c", "#include \"pages/studio_pages.h\"\n" + definitions);
    }

private:
    QHash<QByteArray, QByteArray> refs;
    QByteArray declarations, definitions;
};

QByteArray color(const QJsonValue &input, const QString &fallback) {
    const QString value = input.isUndefined() ? fallback : input.toString();
    if (!validColor(value))
        return {};
    return "0x" + value.mid(1).toLatin1().toLower() + "u";
}

QByteArray load(const QString &name) {
    QFile f(QStringLiteral(":/studio/export/runtime/") + name);
    if (!f.open(QIODevice::ReadOnly))
        return {};
    return f.readAll().replace("\r\n", "\n");
}

bool installTemplate(Files &files, const QString &path, const QString &source, QString *error) {
    const auto bytes = load(source);
    if (bytes.isEmpty())
        return fail(error, QStringLiteral("缺少固件模板 %1。").arg(source));
    files.insert("firmware/" + path, bytes);
    return true;
}

// What the data center, the bindings and the event bus of one project need.
struct DataUse {
    QByteArray table;      // rows of studio_points
    int textBytes = 0;     // RAM for the text data points
    int bindBuffer = 0;    // longest bound text and its terminator
    bool enabled = false, frames = false, colors = false, mappedText = false;
    int rows = 0;
    bool rowsWidget = false;
    bool contents = false; // a list, a table or a chart shows a text data point
    bool values = false;   // a data point writes the value of a control
    bool events = false;   // a widget reports what the user did
    bool controls = false; // one of them is not a plain button
};

QByteArray pixelMacro(firmware::Pixels pixels) {
    using firmware::Pixels;
    return pixels == Pixels::Rgb565     ? "STUDIO_PIXELS_RGB565"
           : pixels == Pixels::Rgb565A8 ? "STUDIO_PIXELS_RGB565A8"
           : pixels == Pixels::Rgb888   ? "STUDIO_PIXELS_RGB888"
                                        : "STUDIO_PIXELS_ARGB8888";
}

// How the update notes describe the bytes of one layout.
QString pixelLayout(firmware::Pixels pixels, const firmware::ImageFormat &format) {
    using firmware::Pixels;
    switch (pixels) {
    case Pixels::Rgb565:
        return format.swap16 ? QStringLiteral("高字节在前的 RGB565") : QStringLiteral("小端 RGB565");
    case Pixels::Rgb565A8:
        if (format.v8)
            return pixelLayout(Pixels::Rgb565, format) + QStringLiteral(" + A8（每个像素后跟 1 字节透明度）");
        return QStringLiteral("RGB565A8（先是整帧小端 RGB565，后面是整帧透明度，每像素 1 字节）");
    case Pixels::Rgb888:
        return QStringLiteral("RGB888（字节顺序 B、G、R）");
    case Pixels::Argb8888:
        break;
    }
    return QStringLiteral("BGRA8888");
}

bool emitRuntime(Files &files, const QStringList &controls, bool buttons, bool labels, bool images,
                 bool sequences, bool readImages, bool readAhead, bool inPlace, bool compressed, bool diagnostics,
                 const DataUse &data, const QByteArray &video, const firmware::ImageFormat &format,
                 int glyphBits, QString *error) {
    for (const QString path :
         {"core/studio_internal.h", "core/studio_layout.h", "core/studio_runtime.c", "core/studio_message.c",
          "core/studio_page_stack.c", "core/studio_data.c", "bindings/studio_bindings.c",
          "components/studio_widgets.c", "port/studio_port.h", "port/studio_storage.h"}) {
        if (!installTemplate(files, path, path.section('/', -1) + ".in", error))
            return false;
    }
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
    files["firmware/port/studio_port.h"].replace("@ASSET_PORT@", port);
    files["firmware/core/studio_data.c"].replace("@DATA_POINTS@", data.table);
    QByteArray flags = "#ifndef STUDIO_FEATURES_H\n#define STUDIO_FEATURES_H\n\n";
    if (buttons)
        flags += "#define STUDIO_HAS_BUTTON 1\n";
    if (data.enabled || data.frames || data.colors || data.mappedText) {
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
        flags += "#define STUDIO_HAS_ROWS 1\n#define STUDIO_ROWS_COUNT " + QByteArray::number(data.rows) + "\n";
        if (data.rowsWidget)
            flags += "#define STUDIO_HAS_ROWS_WIDGET 1\n";
        if (data.rowsWidget &&
            !installTemplate(files, "components/widget_rows.h", "widget_rows.h", error))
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
    if (glyphBits == 4)
        flags += "#define STUDIO_GLYPH_BITS 4\n";
    if (images) {
        if (!installTemplate(files, "components/widget_image.h", "widget_image.h", error))
            return false;
        flags += "#define STUDIO_IMAGE_NATIVE 1\n";
        flags += "#define STUDIO_IMAGE_OPAQUE " + pixelMacro(format.opaque) + "\n";
        flags += "#define STUDIO_IMAGE_ALPHA " + pixelMacro(format.alpha) + "\n";
        if (format.swap16)
            flags += "#define STUDIO_IMAGE_SWAP16 1\n";
        if (readImages)
            flags += "#define STUDIO_IMAGE_READ 1\n";
        if (readImages && compressed) {
            flags += "#define STUDIO_ASSET_PACKED 1\n";
            if (!installTemplate(files, "components/widget_unpack.h", "widget_unpack.h", error))
                return false;
        }
        if (readImages && inPlace)
            flags += "#define STUDIO_IMAGE_INPLACE 1\n";
        if (sequences)
            flags += "#define STUDIO_USE_SEQUENCE 1\n";
        if (readAhead)
            flags += "#define STUDIO_FRAME_READAHEAD 1\n";
        if (!video.isEmpty())
            files.insert("firmware/core/studio_video.c", video);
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
    if (diagnostics)
        flags += "#ifndef STUDIO_DIAGNOSTICS\n#define STUDIO_DIAGNOSTICS 1\n#endif\n";
    files.insert("firmware/core/studio_features.h", flags + "\n#endif\n");
    return true;
}

void emitSourceList(Files &files) {
    QByteArray paths;
    QByteArray cmake = "set(STUDIO_UI_INCLUDE_DIR \"${CMAKE_CURRENT_LIST_DIR}\")\nset(STUDIO_UI_SOURCES\n";
    // The same sources as one translation unit, for an IDE project that
    // lists files by hand: one file and one include path.
    QByteArray unity = "/* Every source file of this UI in one. Add either this file alone to your\n"
                       "   project, or the files of ui_sources.txt, never both. The include path is\n"
                       "   the directory of this file. */\n";
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        // The examples are for reading: nothing in the UI needs them.
        if (!it.key().endsWith(".c") || it.key().startsWith("firmware/examples/") ||
            it.key() == "firmware/studio_ui_all.c")
            continue;
        const auto path = it.key().mid(9).toLatin1(); // relative to firmware/
        paths += path + "\n";
        cmake += "    \"${CMAKE_CURRENT_LIST_DIR}/" + path + "\"\n";
        unity += "#include \"" + path + "\"\n";
    }
    files.insert("firmware/ui_sources.txt", paths);
    files.insert("firmware/ui_sources.cmake", cmake + ")\n");
    files.insert("firmware/studio_ui_all.c", unity);
}

// A sequence uses one descriptor and a single stride. If any frame has alpha
// we must keep the original channels for *all* frames, including earlier ones.
QByteArray imagePixels(const QJsonObject &w, int count, firmware::Pixels pixels, bool planar,
                       bool swap16 = false) {
    using firmware::Pixels;
    const auto frames = w["frames"].toArray();
    const int size = firmware::pixelBytes(pixels);
    const bool opaque = pixels == Pixels::Rgb565 || pixels == Pixels::Rgb888;
    const bool narrow = pixels == Pixels::Rgb565 || pixels == Pixels::Rgb565A8;
    QByteArray packed(count * size * (frames.size() + 1), Qt::Uninitialized);
    auto *out = reinterpret_cast<uchar *>(packed.data());
    // Decode one frame at a time directly into the contiguous native array.
    for (qsizetype frame = 0; frame <= frames.size(); ++frame) {
        const auto value = frame == 0 ? w["pixels"] : frames.at(frame - 1);
        const auto bytes = QByteArray::fromBase64Encoding(value.toString().toLatin1(),
                                                          QByteArray::AbortOnBase64DecodingErrors);
        if (!bytes || bytes.decoded.size() != count * 4)
            return {};
        const auto *src = reinterpret_cast<const uchar *>(bytes.decoded.constData());
        // LVGL 9 reads the alpha of RGB565A8 after all the colours of a frame.
        auto *alpha = planar ? out + count * 2 : nullptr;
        for (int i = 0; i < count; ++i, src += 4) {
            if (opaque && src[3] != 255)
                return {};
            if (narrow) {
                const uchar low = ((src[1] & 28u) << 3) | (src[2] >> 3), high = (src[0] & 248u) | (src[1] >> 5);
                *out++ = swap16 ? high : low;
                *out++ = swap16 ? low : high;
            } else {
                *out++ = src[2];
                *out++ = src[1];
                *out++ = src[0];
            }
            if (alpha)
                *alpha++ = src[3];
            else if (!opaque)
                *out++ = src[3];
        }
        if (alpha)
            out = alpha;
    }
    return packed;
}

} // namespace

QString firmware::pixelName(Pixels pixels) {
    switch (pixels) {
    case Pixels::Rgb565:
        return "RGB565";
    case Pixels::Rgb565A8:
        return "RGB565 + A8";
    case Pixels::Rgb888:
        return "RGB888";
    case Pixels::Argb8888:
        break;
    }
    return "ARGB8888";
}

QList<firmware::ImageFormat> firmware::imageFormats(const QString &lvgl) {
    // LVGL 8 has one true-colour layout, the one of LV_COLOR_DEPTH.
    if (lvglMajor(lvgl) == LvglMajor::V8)
        return {{"rgb565", "RGB565（透明图加 A8）", true, true, Pixels::Rgb565, Pixels::Rgb565A8}};
    return {{"rgb565", "RGB565（透明图加 A8，最省）", false, true, Pixels::Rgb565, Pixels::Rgb565A8},
            {"rgb565-argb8888", "RGB565（透明图用 ARGB8888）", false, true, Pixels::Rgb565, Pixels::Argb8888},
            {"rgb888", "RGB888（透明图用 ARGB8888）", false, true, Pixels::Rgb888, Pixels::Argb8888},
            {"argb8888", "ARGB8888（全部 4 字节）", false, false, Pixels::Argb8888, Pixels::Argb8888}};
}

namespace {
firmware::ImageFormat chosenFormat(const QJsonObject &project) {
    using firmware::Pixels;
    using firmware::imageFormats;
    const auto choices = imageFormats(project["lvgl"].toString());
    auto id = readSettings(project).imageFormat;
    if (id.isEmpty()) {
        // Before the option: LVGL 9 kept full precision unless the project
        // had opted in, and either version kept every alpha channel on request.
        const auto storage = project["imageStorage"];
        if (choices.size() == 1 && storage == "native")
            return {"rgb565a8", "RGB565 + A8（全部 3 字节）", true, false, Pixels::Rgb565A8, Pixels::Rgb565A8};
        const bool compact = storage.isUndefined() ? project["example"] == "album" : storage == "rgb565";
        id = compact ? "rgb565-argb8888" : "argb8888";
    }
    for (const auto &choice : choices)
        if (choice.id == id)
            return choice;
    return choices.first(); // LVGL 8 has no other one
}
} // namespace

firmware::ImageFormat firmware::imageFormat(const QJsonObject &project) {
    auto format = chosenFormat(project);
    format.swap16 = format.v8 && readSettings(project).swap16;
    return format;
}

firmware::PackedImage firmware::packImage(const QJsonObject &w, const ImageFormat &format) {
    const int width = w["w"].toInt(), height = w["h"].toInt();
    if (width < 1 || height < 1 || width > 2047 || height > 2047)
        return {};
    const auto count = width * height;
    if (format.separateOpaque && w["opacity"].toInt(255) == 255) {
        auto packed = imagePixels(w, count, format.opaque, false, format.swap16);
        if (!packed.isEmpty())
            return {packed, true};
    }
    return {imagePixels(w, count, format.alpha, format.planarAlpha(), format.swap16), false};
}

void firmware::collectGlyphs(const QJsonObject &w, const QJsonArray &siblings, const QList<DataPoint> &points,
                             CharacterSets &sets) {
    const auto type = w["type"].toString();
    if (type == "image")
        return;
    const int size = w["fontSize"].toInt(16);
    auto displayed = w["text"].toString();
    if (w.contains("textMap")) {
        for (auto item : w["textMap"].toArray())
            displayed += item.toObject()["text"].toString();
    } else if (const auto *point = findData(points, w["textSignal"].toString())) {
        // Everything the label may show once the application writes the value.
        auto format = w["textFormat"].toString();
        if (format.isEmpty())
            format = defaultTextFormat(point->id);
        displayed += format.remove(QStringLiteral("{}"));
        if (point->type == "text" || point->type == "rows") {
            if (point->type == "rows")
                displayed += QStringLiteral("第行");
            displayed += point->chars;
            for (uint cp = 32; cp <= 126; ++cp)
                sets[size].insert(cp);
        } else {
            displayed += QStringLiteral("-0123456789");
            if (w["textDecimals"].toInt())
                displayed += '.';
        }
    }
    if (type == "spinbox" || type == "scale" || type == "meter" || type == "chart")
        displayed += QStringLiteral("+-0123456789. ");
    for (uint cp : displayed.toUcs4())
        if (cp >= 32)
            sets[size].insert(cp);
    const int input = w["inputIndex"].toInt(-1);
    if (type == "keyboard" && input >= 0 && input < siblings.size()) {
        // Keyboard input is drawn with the target textarea's font.
        const int pixels = siblings.at(input).toObject()["fontSize"].toInt(16);
        for (uint cp = 32; cp <= 126; ++cp)
            sets[pixels].insert(cp);
    }
}

namespace {
// Keep readable names for ordinary IDs. Bound external C identifiers and
// disambiguate mixed case, punctuation and Unicode even on case-folding disks.
QByteArray pageName(const QString &id, QSet<QByteArray> &used) {
    static const QRegularExpression simple(QStringLiteral("\\A[a-z0-9_]{1,18}\\z"));
    QByteArray key =
        simple.match(id).hasMatch()
            ? id.toLatin1()
            : "p_" + QCryptographicHash::hash(id.toUtf8(), QCryptographicHash::Sha256).toHex().left(16);
    const auto base = key;
    for (int i = 2; used.contains(key); ++i)
        key = base.left(12) + "_" + QByteArray::number(i);
    used.insert(key);
    return "studio_page_" + key;
}

struct Asset {
    QByteArray symbol, bytes;
    bool animation;
    QList<quint32> offsets;
};

class Images {
public:
    // Read mode: the pixels are not addressable on the board. They go into
    // one binary file, and a page refers to an image by its offset there.
    explicit Images(const ProjectSettings &s) : read(s.readsImages()), compressed(s.imageCompression == "lz4") {}

    // The expression a page stores in widget_t.data.
    QByteArray intern(const QByteArray &packed, int frames) {
        const bool animation = frames > 1;
        const auto key = qMakePair(packed, compressed ? frames : 0);
        if (packed.isEmpty())
            return {};
        const auto existing = index.constFind(key);
        if (existing != index.cend())
            return reference(data.at(existing.value()).symbol);
        const auto digest = QCryptographicHash::hash(packed, QCryptographicHash::Sha256).toHex();
        const QByteArray base = (animation ? "studio_seq_" : "studio_img_") + digest.left(16);
        QByteArray symbol = base;
        for (int i = 2; symbols.contains(symbol); ++i)
            symbol = base + "_" + QByteArray::number(i);
        symbols.insert(symbol);
        index.insert(key, data.size());
        if (compressed) {
            auto stored = firmware::storeFrames(packed, frames);
            if (stored.bytes.isEmpty())
                return {};
            margin = qMax(margin, stored.margin);
            data.append({symbol, stored.bytes, animation, stored.offsets});
        } else {
            data.append({symbol, packed, animation, {}});
        }
        return reference(symbol);
    }

    quint32 frameMargin() const { return margin; }
    qint64 fileBytes() const { return read && !data.isEmpty() ? layout().size : 0; }

    // Both builds use identical packed pixels. The interactive simulator alone
    // uses a private object section to skip textual conversion of large arrays.
    bool write(Files &files, QFile *simulator, QString *error) const {
        if (data.isEmpty())
            return true;
        QByteArray header = "#ifndef STUDIO_ASSETS_H\n#define STUDIO_ASSETS_H\n#include <stdint.h>\n\n";
        if (simulator && !simulator->open(QIODevice::WriteOnly | QIODevice::NewOnly))
            return fail(error, simulator->errorString());
        if (read) {
            const auto plan = layout();
            if (plan.size > maxFileBytes)
                return fail(error, QStringLiteral("图片资源文件超过 2 GiB，无法导出。"));
            QByteArray file = fileHeader(plan.size);
            QByteArray offsets = "#include \"assets/studio_assets.h\"\n\n";
            header += "/* The pixels are in assets/studio_assets.bin. Store that file where\n"
                      "   studio_port_t.read_asset reads it. */\n"
                      "#define STUDIO_ASSET_BYTES " +
                      QByteArray::number(plan.size) +
                      "u\n/* The first 16 bytes of the file. studio_start compares them. */\n"
                      "#define STUDIO_ASSET_HEADER {";
            for (int i = 0; i < file.size(); ++i)
                header += (i ? ", " : "") + QByteArray::number(uchar(file.at(i)));
            header += "}\n\n/* Offset of each image in the file. */\n";
            if (compressed)
                header += "#define STUDIO_ASSET_MARGIN " + QByteArray::number(margin) + "u\n";
            // The simulator links the same file into its own image, so the
            // code that runs on the board runs there too.
            auto put = [&](const QByteArray &bytes) {
                if (simulator)
                    return simulator->write(bytes) == bytes.size();
                file += bytes;
                return true;
            };
            qint64 written = file.size();
            if (simulator && !put(file))
                return fail(error, simulator->errorString());
            if (!simulator)
                file.reserve(plan.size);
            for (qsizetype i = 0; i < data.size(); ++i) {
                const auto &asset = data.at(i);
                const auto offset = plan.offsets.at(i);
                if (compressed) {
                    header += "extern const uint32_t " + asset.symbol + "[];\n";
                    offsets += "const uint32_t " + asset.symbol + "[] = {";
                    for (const auto at : asset.offsets)
                        offsets += QByteArray::number(offset + at) + "u, ";
                    offsets += "};\n";
                } else {
                    header += "extern const uint32_t " + asset.symbol + ";\n";
                    offsets += "const uint32_t " + asset.symbol + " = " + QByteArray::number(offset) + "u;\n";
                }
                if (!put(QByteArray(offset - written, '\0')) || !put(asset.bytes))
                    return fail(error, simulator->errorString());
                written = offset + asset.bytes.size();
            }
            if (!simulator)
                files.insert("firmware/assets/studio_assets.bin", file);
            files.insert("firmware/assets/studio_assets.c", offsets);
        } else if (simulator) {
            header += "extern const uint8_t studio_sim_pixels[];\n";
        }
        for (const auto &asset : data) {
            const auto &bytes = asset.bytes;
            if (read)
                break; // already in the file
            if (simulator) {
                const qint64 pad = (4 - simulator->pos() % 4) % 4;
                if (pad && simulator->write("\0\0\0", pad) != pad)
                    return fail(error, simulator->errorString());
                header += "#define " + asset.symbol + " (studio_sim_pixels + " +
                          QByteArray::number(simulator->pos()) + ")\n";
                if (simulator->write(bytes) != bytes.size())
                    return fail(error, simulator->errorString());
            } else {
                const QString folder = asset.animation ? "animations/" : "images/";
                header += "extern const " + imageElement(bytes.size()) + " " + asset.symbol + "[];\n";
                files.insert("firmware/assets/" + folder + QString::fromLatin1(asset.symbol) + ".c",
                             imageSource(asset.symbol, bytes));
            }
        }
        if (simulator) {
            const auto length = QByteArray::number(simulator->pos());
            if (!simulator->flush())
                return fail(error, simulator->errorString());
            simulator->close();
            files.insert("firmware/assets/studio_pixels.c",
                         "#include \"studio_assets.h\"\n"
                         "__asm__(\".section .rdata,\\\"dr\\\"\\n\"\n"
                         "        \".balign 4\\n\"\n"
                         "        \".globl studio_sim_pixels\\n\"\n"
                         "        \"studio_sim_pixels:\\n\"\n"
                         "        \".incbin \\\"output/firmware/studio_pixels.bin\\\"\\n\"\n"
                         "        \".if (. - studio_sim_pixels) != " +
                             length +
                             "\\n\"\n"
                             "        \".error \\\"Invalid simulator image size\\\"\\n\"\n"
                             "        \".endif\\n\"\n"
                             "        \".text\\n\");\n");
        }
        files.insert("firmware/assets/studio_assets.h", header + "\n#endif\n");
        return true;
    }

private:
    static constexpr qint64 maxFileBytes = 0x7fffffff;
    static constexpr int headerBytes = 16;
    struct Layout {
        QList<qint64> offsets;
        qint64 size = 0;
    };

    QByteArray reference(const QByteArray &symbol) const { return read && !compressed ? "&" + symbol : symbol; }

    // Every image starts on a 4-byte boundary after the file header.
    Layout layout() const {
        Layout plan;
        plan.size = headerBytes;
        for (const auto &asset : data) {
            plan.size = (plan.size + 3) & ~qint64(3);
            plan.offsets.append(plan.size);
            plan.size += asset.bytes.size();
        }
        return plan;
    }

    // "LVSTUDIO", the file size and four bytes of a digest of all pixels,
    // both little-endian. A file of another export fails the comparison.
    QByteArray fileHeader(qint64 size) const {
        QCryptographicHash pixels(QCryptographicHash::Sha256);
        for (const auto &asset : data) {
            for (const auto at : asset.offsets) {
                const auto little = qToLittleEndian(at);
                pixels.addData(QByteArrayView(reinterpret_cast<const char *>(&little), sizeof little));
            }
            pixels.addData(asset.bytes);
        }
        QByteArray out(compressed ? "LVSTUD02" : "LVSTUDIO");
        out.resize(headerBytes);
        qToLittleEndian(quint32(size), out.data() + 8);
        std::memcpy(out.data() + 12, pixels.result().constData(), 4);
        return out;
    }

    const bool read, compressed;
    quint32 margin = 0;
    QHash<QPair<QByteArray, int>, int> index;
    QSet<QByteArray> symbols;
    QList<Asset> data;
};

struct VideoInfo {
    QString name;
    int durationMs = 0;
};

// Names are display-only metadata in the handoff notes. Never treat a name
// as a path, C identifier, Markdown link or instruction to read a file.
QString displayFilename(QString value) {
    value = value.replace('\\', '/').section('/', -1).left(255);
    QString result;
    for (const auto cp : value.toUcs4()) {
        if (QChar::isSpace(cp))
            result += ' ';
        else if (!QChar::isPrint(cp) || cp == '`' || cp == '<' || cp == '>')
            result += '_';
        else
            result += QChar::fromUcs4(cp);
    }
    result = result.trimmed();
    return result.isEmpty() ? QStringLiteral("未提供文件名") : result;
}

struct MediaInfo {
    bool images = false;
    firmware::ImageFormat format;
    bool compressed = false;
    quint32 margin = 0;
    qint64 assetFile = 0;   // size of the image file of a project that reads its images
    bool readAhead = false; // its animations have their next frame read by another task
    bool inPlace = false;   // frames are read over the pixels on screen, with no staging buffer
    bool diagnostics = false; // the UI is compiled with its log and its counters
    qint64 largestBlock = 0; // biggest pixel buffer taken from the LVGL heap: a read image or a video frame
    QMap<QString, VideoInfo> videos;
    int glyphBits = 0; // 8 or 4 bits a pixel of the exported fonts, 0 without fonts
};

bool emitLayout(const QJsonObject &project, Files &files, const QString &fontPath, MediaInfo &media,
                QString *error, QFile *simulatorAssets = nullptr) {
    static const bool ready = (registerTemplates(), true);
    Q_UNUSED(ready);
    if (const auto issue = settingsError(project, Contract::Export); !issue.isEmpty())
        return fail(error, issue);
    const auto settings = readSettings(project);
    const auto &version = settings.version;
    const auto &access = settings.imageAccess;
    const bool inPlace = settings.imageSwap == "inplace";
    media.diagnostics = settings.diagnostics;
    media.format = firmware::imageFormat(project);
    const int width = settings.width, height = settings.height, keep = settings.keepParents;
    const QJsonArray pages = project["pages"].toArray();

    QMap<QString, int> indices;
    QSet<QString> used;
    bool sequences = false;
    for (int i = 0; i < pages.size(); ++i) {
        const auto page = pages.at(i).toObject();
        const auto id = page["id"].toString();
        if (id.isEmpty() || id.contains(QChar::Null) || indices.contains(id))
            return fail(error, QStringLiteral("页面标识无效或重复。"));
        indices.insert(id, i);
        for (auto item : page["widgets"].toArray()) {
            const auto widget = item.toObject();
            const auto type = widget["type"].toString();
            if (!widgetType(type))
                return fail(error, QStringLiteral("页面 %1 包含不支持的控件 %2。").arg(id, type));
            used.insert(type);
            if (type == "image") {
                const auto frames = widget["frames"];
                const auto count = frames.toArray().size();
                const auto period = widget["frameMs"].isUndefined() ? 0 : widget["frameMs"].toInt(-1);
                if ((!frames.isUndefined() && !frames.isArray()) || count > 31 ||
                    (count ? period < 20 || period > 5000 : period != 0))
                    return fail(error, QStringLiteral("页面 %1 的图片帧数或播放间隔无效。").arg(id));
                sequences |= count > 0;
                const auto clip = widget["videoId"].toString();
                if (!clip.isEmpty())
                    media.videos.insert(clip, VideoInfo{});
            }
        }
    }
    media.images = used.remove("image");
    const int colorDepth = settings.colorDepth;
    if (const auto issue = displayError(settings, media.images); !issue.isEmpty())
        return fail(error, issue);
    const bool buttons = used.contains("button");
    for (const auto &type : widgetTypes())
        if (type.basic)
            used.remove(type.name);
    auto controls = used.values();
    controls.sort();
    const int initial = indices.value(project["initialPage"].toString(), -1);
    if (initial < 0)
        return fail(error, QStringLiteral("起始页面不存在。"));

    QByteArray header = load("studio_ui.h.in");
    if (header.isEmpty())
        return fail(error, QStringLiteral("缺少固件代码模板。"));
    header.replace("@MAJOR@", version.left(1).toLatin1())
        .replace("@MINOR@", version.mid(2, 1).toLatin1())
        .replace("@WIDTH@", QByteArray::number(width))
        .replace("@HEIGHT@", QByteArray::number(height))
        .replace("@PAGE_COUNT@", QByteArray::number(pages.size()))
        .replace("@KEEP@", QByteArray::number(keep))
        .replace("@STACK@", QByteArray::number(qMax(32, keep + 1)));
    QByteArray api, video;
    if (!media.videos.isEmpty()) {
        // resolveProject validates references. Never decode or emit mp4 here.
        for (const auto &entry : project["videos"].toArray()) {
            const auto asset = entry.toObject();
            auto it = media.videos.find(asset["id"].toString());
            if (it != media.videos.end())
                it.value() = {displayFilename(asset["name"].toString()), asset["durationMs"].toInt()};
        }
        api = load("video.h.in");
        video = load("video.c.in");
        if (api.isEmpty() || video.isEmpty())
            return fail(error, QStringLiteral("缺少视频接口模板。"));
        using firmware::Pixels;
        const auto alpha = media.format.alpha;
        api.replace("@VIDEO_BYTES@", QByteArray::number(firmware::pixelBytes(alpha)))
            .replace("@COMPACT_VIDEO@", media.format.separateOpaque ? "1" : "0")
            .replace("@VIDEO_FORMAT@",
                     alpha == Pixels::Argb8888 ? "BGRA8888"
                     : media.format.swap16     ? "RGB565 with its high byte first + A8"
                     : settings.lvgl == LvglMajor::V8      ? "little-endian RGB565 + A8"
                                               : "RGB565A8 (the whole frame as little-endian RGB565, "
                                                 "then one alpha byte per pixel)");
        video.replace("@COMPACT_VIDEO@", media.format.separateOpaque ? "1" : "0");
    }
    // Only animations are read ahead. A project without one keeps the plain port.
    const bool readAhead = sequences && access == "readahead";
    if (readAhead)
        api += QByteArray(api.isEmpty() ? "" : "\n") +
               "/* For the one task that reads animation frames. Reads the frame that is\n"
               "   waiting through read_asset and returns true. Returns false at once\n"
               "   when none is waiting, or while the UI is stopped: call it in a loop\n"
               "   each time asset_pending has run. studio_stop returns STUDIO_BUSY while\n"
               "   a read is under way. */\n"
               "bool studio_asset_service(void);\n";
    header.replace("@VIDEO_API@", api);
    // Data points and events become enumerators. resolveProject has checked
    // that each name is a plain lower-case identifier.
    const auto points = dataPoints(project);
    const auto events = eventNames(project);
    DataUse use;
    QByteArray types = "/* Data points: what the application tells the UI. */\ntypedef enum {\n";
    for (const auto &point : points) {
        const auto id = point.id.toLatin1();
        QByteArray range, low = QByteArray::number(point.minimum);
        if (point.minimum == std::numeric_limits<int>::min())
            low = "INT32_MIN";
        if (point.type == "text") {
            range = "text, up to " + QByteArray::number(point.length) + " bytes";
            use.table += "    {" + QByteArray::number(use.textBytes) + ", " + QByteArray::number(point.length) +
                         ", DATA_TEXT}, /* " + id + " */\n";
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
    header.replace("@DATA_TYPES@", types);
    if (use.rows)
        header.replace("@DATA_API@",
                       "#define STUDIO_HAS_ROWS 1\n"
                       "/* UI thread. Copy one UTF-8 row, including NUL, or return false for a blank row.\n"
                       "   Register once, then write the count with studio_data_set even if unchanged.\n"
                       "   The source survives studio_stop. Pass NULL to restore the design. */\n"
                       "typedef bool (*studio_rows_t)(void *, uint32_t row, char *text, size_t capacity);\n"
                       "studio_status_t studio_rows_source(studio_data_t id, studio_rows_t source, void *context);\n"
                       "@DATA_API@");
    header.replace("@DATA_API@",
                   use.textBytes
                       ? "/* The same for a text data point. The text is copied. Text longer than\n"
                         "   the data point holds returns STUDIO_INVALID. */\n"
                         "studio_status_t studio_data_set_text(studio_data_t id, const char *text);\n"
                       : "");
    auto dataIndex = [&](const QString &id) {
        for (int i = 0; i < points.size(); ++i)
            if (points.at(i).id == id)
                return i;
        return -1;
    };
    Images images(settings);
    bool labels = false;
    CharacterSets sets;
    // Reserve public identifiers, the page ID header guard, runtime symbols
    // and the object basename of core/studio_page_stack.c.
    QSet<QByteArray> taken{"count", "invalid", "ids_h", "t", "index", "sequences", "stack"};
    QList<QByteArray> names;
    QByteArray registry = "#include \"core/studio_layout.h\"\n#include \"pages/studio_pages.h\"\n\n";
    QByteArray table = "const page_t *const studio_pages[] = {\n";
    QByteArray ids = "#ifndef STUDIO_PAGES_H\n#define STUDIO_PAGES_H\n\n#include \"studio_page_ids.h\"\n\n";
    QByteArray pageIds = "#ifndef STUDIO_PAGE_IDS_H\n#define STUDIO_PAGE_IDS_H\n\n"
                         "/* The pages of this project, in the order of the design. A page keeps\n"
                         "   its name for as long as it keeps its ID. */\n"
                         "typedef enum {\n";
    for (const auto &page : pages) {
        const auto id = page.toObject()["id"].toString();
        auto name = pageName(id, taken);
        pageIds += "    " + name.toUpper() + ", /* " + pageComment(id) + " */\n";
        registry += "extern const page_t " + name + ";\n";
        table += "    &" + name + ",\n";
        names.append(name);
    }
    ids += "#define INITIAL_PAGE " + names.at(initial).toUpper() + "\n\n";
    files.insert("firmware/studio_page_ids.h", pageIds + "    STUDIO_PAGE_COUNT\n} studio_page_t;\n\n#endif\n");
    PageStrings strings;
    // Stable numbering by first use. Row content determines identity, never the driving signal.
    QHash<QByteArray, int> stateTables;
    QByteArray stateRows, stateIndex;
    auto internMap = [&](const QJsonArray &rows, bool text) {
        QByteArray body;
        for (auto item : rows) {
            const auto r = item.toObject();
            auto number = [&](const char *key) {
                int value = r[key].toInt();
                return value == INT32_MIN ? QByteArray("INT32_MIN") : QByteArray::number(value);
            };
            body += "    {" + number("from") + ", " + number("to") + ", ";
            if (text)
                body += "{.text = " + strings.reference(r["text"].toString()) + "}";
            else {
                auto rgb = [&](const char *key) {
                    return r.contains(key) ? color(r[key], {}) : QByteArray("UINT32_MAX");
                };
                body += "{.colors = {" + rgb("bg") + ", " + rgb("fg") + "}}";
            }
            body += "},\n";
        }
        if (stateTables.contains(body))
            return stateTables.value(body);
        const int index = int(stateTables.size());
        stateTables.insert(body, index);
        const QByteArray symbol = "studio_map_" + QByteArray::number(index);
        stateRows += "static const studio_state_row_t " + symbol + "[] = {\n" + body + "};\n";
        stateIndex += "    {" + symbol + ", " + QByteArray::number(rows.size()) + "},\n";
        return index;
    };
    files.insert("firmware/pages/studio_pages.c", registry + "\n" + table + "};\n");
    for (int pi = 0; pi < pages.size(); ++pi) {
        const auto page = pages.at(pi).toObject();
        const auto id = page["id"].toString();
        const auto bg = color(page["bg"], "#ffffff");
        const auto widgets = page["widgets"].toArray();
        if (bg.isEmpty() || !page["widgets"].isArray() || widgets.size() >= 65535)
            return fail(error, QStringLiteral("页面 %1 的背景色或控件列表无效。").arg(id));
        QByteArray layout = "#include \"core/studio_layout.h\"\n#include \"pages/studio_pages.h\"\n";
        // In the single-file build, a page called home_widgets must not
        // collide with the private widget array of the page called home.
        const auto &symbol = names.at(pi);
        const auto widgetArray = "widgets_" + symbol;
        const auto bindingArray = "bindings_" + symbol;
        bool needsAssets = false;
        if (!widgets.isEmpty())
            layout += "\nstatic const widget_t " + widgetArray + "[] = {\n";
        QSet<QString> seen;
        QByteArray bindings;
        for (qsizetype row = 0; row < widgets.size(); ++row) {
            const auto w = widgets.at(row).toObject();
            const auto name = w["id"].toString(), type = w["type"].toString();
            const auto text = w["text"].toString(), action = w["action"].toString();
            const auto signal = w["visibleSignal"].toString(), binding = w["textSignal"].toString();
            const auto source = w["valueSignal"].toString(), event = w["event"].toString();
            const int shown = dataIndex(signal), written = dataIndex(binding), driven = dataIndex(source);
            const int reported = events.indexOf(event);
            const auto background = color(w["bg"], "#ffffff"), foreground = color(w["fg"], "#18283d");
            const int x = w["x"].toInt(), y = w["y"].toInt();
            const int ww = w["w"].toInt(), wh = w["h"].toInt();
            const int opacity = w["opacity"].toInt(255), radius = w["radius"].toInt();
            const int size = w["fontSize"].toInt(16);
            const bool button = type == "button", image = type == "image", control = used.contains(type);
            // Control-specific ranges and option counts were checked by resolveProject.
            const int value = w["value"].toInt(), minimum = w["min"].toInt(), maximum = w["max"].toInt(100);
            int target = action == "push" ? indices.value(w["target"].toString(), -1) : 0;
            if (type == "keyboard") {
                const int input = w["inputIndex"].toInt(-1);
                target = input < 0 ? UINT16_MAX : input;
                if (input >= 0) {
                    if (input >= widgets.size() || widgets.at(input).toObject()["type"] != "textarea")
                        return fail(error, QStringLiteral("键盘 %1 关联的输入框无效。").arg(name));
                }
            }
            if (name.isEmpty() || name.contains(QChar::Null) || seen.contains(name) ||
                text.contains(QChar::Null) || x < -32768 || x > 32767 || y < -32768 || y > 32767 || ww < 1 ||
                ww > 32767 || wh < 1 || wh > 32767 || opacity < 0 || opacity > 255 || radius < 0 ||
                radius > 65535 || size < 1 || size > 128 || background.isEmpty() || foreground.isEmpty() ||
                (!signal.isEmpty() && shown < 0) ||
                (!binding.isEmpty() && (written < 0 || (control && !acceptsContent(type)) || image)) ||
                (!source.isEmpty() && (driven < 0 || !acceptsValue(type))) ||
                (!event.isEmpty() && (reported < 0 || !reportsEvent(type))) || target < 0 ||
                !validAction(type, action))
                return fail(error,
                            QStringLiteral("页面 %1 的控件 %2 包含无效属性、绑定或动作。").arg(id, name));
            seen.insert(name);
            const auto packed =
                image ? firmware::packImage(w, media.format) : firmware::PackedImage{};
            if (image && (settings.readsImages() || !w["videoId"].toString().isEmpty()))
                media.largestBlock =
                    qMax(media.largestBlock, qint64(packed.bytes.size() / (w["frames"].toArray().size() + 1)));
            const auto payload = image ? images.intern(packed.bytes, 1 + int(w["frames"].toArray().size()))
                                       : strings.reference(text);
            if (payload.isEmpty())
                return fail(error, QStringLiteral("页面 %1 的图片 %2 缺少有效 RGBA 像素。").arg(id, name));
            if (!image && !control && (!text.isEmpty() || !binding.isEmpty()))
                labels = true;
            firmware::collectGlyphs(w, widgets, points, sets);
            QByteArray flags = button ? "BUTTON" : image ? "IMAGE_ASSET" : "0";
            if (packed.opaque)
                flags += " | IMAGE_OPAQUE";
            if (w["initialHidden"].toBool())
                flags += " | INITIAL_HIDDEN";
            // The rows of a list or a table and the values of a chart are a
            // text data point in the format of the designed text.
            const bool content = !binding.isEmpty() && acceptsContent(type);
            const bool demand = content && points.at(written).type == "rows";
            if (demand) {
                flags = flags == "0" ? QByteArray("ROWS") : flags + " | ROWS";
                use.rowsWidget = true;
                target = written;
            }
            if (!binding.isEmpty() && !content)
                flags += " | BOUND_TEXT";
            if (!source.isEmpty())
                flags += " | BOUND_VALUE";
            // One row per bound property, in the order the runtime applies them.
            auto bind = [&](int data, const char *property, const QByteArray &extra = {}) {
                bindings += "    {.widget = " + QByteArray::number(row) +
                            ", .data = " + QByteArray::number(data) + " /* " + points.at(data).id.toLatin1() +
                            " */, .property = " + property + extra + "},\n";
            };
            if (!signal.isEmpty())
                bind(shown, "BIND_VISIBLE");
            auto bindMap = [&](int id, const char *property, const char *key, bool textMap) {
                const int tableIndex = internMap(w[key].toArray(), textMap);
                bind(id, property, ", .decimals = " + QByteArray::number(tableIndex));
            };
            if (w.contains("enabledSignal")) {
                bind(dataIndex(w["enabledSignal"].toString()), "BIND_ENABLED");
                use.enabled = true;
            }
            if (w.contains("frameSignal")) {
                bind(dataIndex(w["frameSignal"].toString()), "BIND_FRAME");
                use.frames = true;
            }
            if (w.contains("colorMap")) {
                bindMap(dataIndex(w["colorSignal"].toString()), "BIND_COLOR", "colorMap", false);
                use.colors = true;
            }
            if (w.contains("textMap")) {
                bindMap(written, "BIND_TEXT_MAP", "textMap", true);
                use.mappedText = true;
            } else if (demand) {
                bind(written, "BIND_ROWS");
            } else if (content) {
                bind(written, "BIND_CONTENT");
                use.contents = true;
            } else if (!binding.isEmpty()) {
                const auto &point = points.at(written);
                auto format = w["textFormat"].toString();
                if (format.isEmpty())
                    format = defaultTextFormat(point.id);
                const auto at = format.indexOf("{}");
                const auto prefix = format.left(at), suffix = format.mid(at + 2);
                const int decimals = w["textDecimals"].toInt();
                // "-2147483648" with a decimal point, or the longest text.
                const int longest = point.type == "text" ? point.length : 12;
                use.bindBuffer =
                    qMax(use.bindBuffer, int(prefix.toUtf8().size() + suffix.toUtf8().size()) + longest + 1);
                bind(written, "BIND_TEXT",
                     ",\n     .prefix = " + strings.reference(prefix) +
                         ", .suffix = " + strings.reference(suffix) +
                         (decimals ? ", .decimals = " + QByteArray::number(decimals) : QByteArray()));
            }
            if (!source.isEmpty()) {
                bind(driven, "BIND_VALUE");
                use.values = true;
            }
            if (!event.isEmpty() && !button)
                use.controls = true;
            const auto key = image ? w["videoId"].toString() : action == "confirm" ? name : QString{};
            needsAssets |= image;
            // Human-readable annotations stay out of the binary. The comment
            // accepts no line breaks, comment terminators or trigraphs.
            auto hint = name.left(96);
            hint.replace(QRegularExpression("[^a-zA-Z0-9_./-]"), "_");
            layout += "    /* " + hint.toLatin1() + " (" + type.toLatin1() +
                      ") */\n    {\n"
                      "        .data = " +
                      payload + ",";
            if (!key.isEmpty())
                layout += " .intent_id = " + strings.reference(key) + ",";
            layout += "\n        .x = " + QByteArray::number(x) + ", .y = " + QByteArray::number(y) +
                      ", .width = " + QByteArray::number(ww) + ", .height = " + QByteArray::number(wh) +
                      ",\n";
            if (!image)
                layout += "        .bg = " + background + ", .fg = " + foreground +
                          ", .radius = " + QByteArray::number(radius) + ",\n";
            layout += "        .opacity = " + QByteArray::number(opacity) + ", .flags = " + flags + ",\n";
            if (image && !w["frames"].toArray().isEmpty()) {
                layout += "        .target = " + QByteArray::number(w["frames"].toArray().size() + 1) +
                          " /* frames */, .pixels = " + QByteArray::number(w.contains("frameSignal") ? 0 : w["frameMs"].toInt()) +
                          " /* ms per frame */,\n";
            } else if (!image) {
                layout += "        .pixels = " + QByteArray::number(size) + ",\n";
                if (action == "push")
                    layout += "        .target = " + names.at(target).toUpper() + ",\n";
                if (type == "keyboard" || demand)
                    layout += "        .target = " + QByteArray::number(target) + ",\n";
            }
            if (control) {
                layout += "        .kind = STUDIO_WIDGET_" + type.toLatin1().toUpper() +
                          ", .value = " + QByteArray::number(value) +
                          ", .minimum = " + QByteArray::number(minimum) +
                          ", .maximum = " + QByteArray::number(maximum) + ",\n";
            }
            if (!event.isEmpty())
                layout += "        .event = " + QByteArray::number(reported + 1) + ", /* STUDIO_EVENT_" +
                          event.toLatin1().toUpper() + " */\n";
            if (!action.isEmpty())
                layout += action == "push"   ? "        .action = PUSH_PAGE,\n"
                          : action == "back" ? "        .action = GO_BACK,\n"
                                             : "        .action = CONFIRM,\n";
            layout += "    },\n";
        }
        if (needsAssets)
            layout.prepend("#include \"assets/studio_assets.h\"\n");
        if (!widgets.isEmpty())
            layout += "};\n";
        if (!bindings.isEmpty())
            layout += "\nstatic const binding_t " + bindingArray + "[] = {\n" + bindings + "};\n";
        layout +=
            "\nconst page_t " + symbol + " = {\n    .id = " + strings.reference(id) + ", .bg = " + bg + ",\n";
        if (!widgets.isEmpty())
            layout += "    .widgets = " + widgetArray + ", .count = sizeof(" + widgetArray + ") / sizeof(" +
                      widgetArray + "[0]),\n";
        if (!bindings.isEmpty())
            layout += "    .bindings = " + bindingArray + ", .binding_count = sizeof(" + bindingArray +
                      ") / sizeof(" + bindingArray + "[0]),\n";
        layout += "};\n";
        files.insert("firmware/pages/" + QString::fromLatin1(symbol) + ".c", layout);
    }
    if (stateTables.size() > 256)
        return fail(error, QStringLiteral("去重后状态表不能超过 256 张。"));
    if (!stateTables.isEmpty())
        files.insert("firmware/pages/studio_maps.c",
                     "#include \"core/studio_layout.h\"\n#include \"pages/studio_pages.h\"\n\n" +
                         stateRows + "const studio_state_table_t studio_state_tables[] = {\n" +
                         stateIndex + "};\n");
    strings.write(files, ids);
    files.insert("firmware/pages/studio_pages.h", ids + "#endif\n");
    media.assetFile = images.fileBytes();
    media.compressed = media.assetFile > 0 && settings.imageCompression == "lz4";
    media.margin = images.frameMargin();
    media.largestBlock += media.margin;
    media.readAhead = readAhead && media.assetFile > 0;
    media.inPlace = inPlace && media.assetFile > 0;
    // Text of any kind needs the project font. Where no glyph is exported
    // there is nothing to store in either format: such a project draws its
    // text, if it has any, with LVGL's default font.
    const bool fonts = labels || !controls.isEmpty();
    media.glyphBits = fonts && !sets.isEmpty() ? firmware::glyphBits(project) : 0;
    if (!emitRuntime(files, controls, buttons, labels, media.images, sequences, media.assetFile > 0,
                     media.readAhead, inPlace, media.compressed, media.diagnostics, use, video, media.format, media.glyphBits,
                     error))
        return false;
    auto compat = load("studio_lvgl.h.in");
    if (compat.isEmpty())
        return fail(error, QStringLiteral("缺少固件代码模板。"));
    files.insert("firmware/core/studio_lvgl.h", compat.replace("@MAJOR@", version.left(1).toLatin1()));
    files.insert("firmware/core/studio_check.h",
                 firmware::lvglCheck({version, controls, labels, buttons, media.images, !media.videos.isEmpty(),
                                      media.format},
                                     media.largestBlock, colorDepth));
    files.insert("firmware/core/studio_lv_conf.h",
                 firmware::lvglConfig({version, controls, labels, buttons, media.images,
                                       !media.videos.isEmpty(), media.format}));
    if (fonts && !emitFonts(sets, fontPath, files, error, media.glyphBits))
        return false;
    if (!images.write(files, simulatorAssets, error))
        return false;
    // The data dictionary. A project without the switch gets none of it, and
    // its header keeps the empty line the placeholder stands on.
    const bool named = project["dictionary"].toBool();
    header.replace("@DICTIONARY_API@", named ? dictionary::api() : QByteArray());
    if (named && use.rows) {
        header.replace("STUDIO_TYPE_BOOL, STUDIO_TYPE_TEXT };",
                       "STUDIO_TYPE_BOOL, STUDIO_TYPE_TEXT, STUDIO_TYPE_ROWS };");
        header.replace("_BOOL or _TEXT */", "_BOOL, _TEXT or _ROWS (row count) */");
    }
    if (named) {
        if (!installTemplate(files, "core/studio_dictionary.c", "studio_dictionary.c.in", error))
            return false;
        files["firmware/core/studio_dictionary.c"]
            .replace("@DICTIONARY_DATA@", dictionary::dataRows(points))
            .replace("@DICTIONARY_EVENTS@", dictionary::eventRows(events));
    }
    files.insert(headerName, header);
    emitSourceList(files);
    return true;
}
} // namespace

bool exportSimulatorFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                             const QString &fontPath) {
    if (error)
        error->clear();
    const QDir out(outputDir);
    if (out.dirName() != "output" || !out.mkpath(".") || !out.mkdir("firmware"))
        return fail(error, QStringLiteral("模拟器需要全新的临时目录 output/firmware。"));
    QString reason;
    const auto expanded = resolveProject(project, &reason);
    if (expanded.isEmpty() || !reason.isEmpty())
        return fail(error, reason.isEmpty() ? QStringLiteral("无法展开工程。") : reason);
    Files files;
    MediaInfo media;
    QFile assets(out.filePath("firmware/studio_pixels.bin"));
    if (!emitLayout(expanded, files, fontPath, media, error, &assets))
        return false;
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        QFile file(out.filePath(it.key()));
        if (!out.mkpath(QFileInfo(file).path()) || !file.open(QIODevice::WriteOnly | QIODevice::NewOnly) ||
            file.write(it.value()) != it.value().size() || !file.flush())
            return fail(error, QStringLiteral("写入模拟器代码失败。") + file.errorString());
    }
    return true;
}

bool exportTargets(const QJsonObject &project, const QString &outputDir, QString *error,
                   const QString &fontPath) {
    const auto names = targetNames(project);
    if (names.isEmpty())
        return exportFirmware(project, outputDir, error, fontPath);
    if (error)
        error->clear();
    if (outputDir.trimmed().isEmpty())
        return fail(error, QStringLiteral("请选择独立的导出目录。"));
    const auto issue = targetsError(project);
    if (!issue.isEmpty())
        return fail(error, issue);
    // Each target is a delivery of its own in a folder of its own. Files
    // beside them would be mistaken for part of one, or lost track of.
    QDir out(outputDir);
    if (out.exists() && !out.entryList(QDir::Files | QDir::Hidden | QDir::System).isEmpty())
        return fail(error, QStringLiteral("有多个导出目标时，导出目录里只能有各目标的子目录。请选择空目录。"));
    QStringList done;
    for (const auto &name : names) {
        QString reason;
        if (exportFirmware(targetProject(project, name), out.filePath(name), &reason, fontPath)) {
            done.append(name);
            continue;
        }
        reason = QStringLiteral("导出目标 ") + name + QStringLiteral("：") + reason;
        if (!done.isEmpty())
            reason += QStringLiteral("\n已写出的目标：") + done.join(QStringLiteral("、"));
        return fail(error, reason);
    }
    return true;
}

bool exportFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                    const QString &fontPath) {
    if (error)
        error->clear();
    if (outputDir.trimmed().isEmpty())
        return fail(error, QStringLiteral("请选择独立的导出目录。"));
    Files files;
    QString reason;
    const auto expanded = resolveProject(project, &reason);
    if (expanded.isEmpty() || !reason.isEmpty())
        return fail(error, reason.isEmpty() ? QStringLiteral("无法展开工程。") : reason);
    MediaInfo media;
    if (!emitLayout(expanded, files, fontPath, media, error))
        return false;
    QDir out(outputDir);
    if (!out.mkpath("."))
        return fail(error, QStringLiteral("无法创建导出目录。"));
    QLockFile lock(out.filePath(".studio-export.lock"));
    lock.setStaleLockTime(0); // A large export may outlast the default stale interval.
    if (!lock.tryLock())
        return fail(error, QStringLiteral("无法锁定导出目录。"));
    const QString integration =
        emitIntegration(expanded, !media.videos.isEmpty(), media.assetFile > 0, media.readAhead, files);
    // Beside firmware/: what the other end of a link needs to know.
    const QString dictionaryNotes =
        expanded["dictionary"].toBool() ? dictionary::emitFiles(expanded, files) : QString();
    if (files.value("firmware/core/studio_features.h").contains("STUDIO_HAS_ROWS"))
        files.insert("firmware/examples/rows.md",
                     "# 按需列表\n\n在 UI 线程注册回调，替换下方 SONGS 为对应数据点。回调不要等待 I/O。\n"
                     "    static bool row(void *ctx, uint32_t index, char *text, size_t capacity) {\n"
                     "        (void)ctx;\n"
                     "        int n = snprintf(text, capacity, \"%lu\", (unsigned long)index + 1);\n"
                     "        return n >= 0 && (size_t)n < capacity;\n"
                     "    }\n\n"
                     "启动后调用 studio_rows_source(STUDIO_DATA_SONGS, row, NULL)，"
                     "再用 studio_data_set(STUDIO_DATA_SONGS, 100) 写入总行数。"
                     "数据更新时重复写入，即使总数没变。返回 false 时该行留空。行索引从 0 开始。\n");
    if (files.value("firmware/core/studio_features.h").contains("STUDIO_HAS_STATE_MAP"))
        files.insert("firmware/examples/state.md",
                     "# 状态映射\n\n启动后用 studio_data_set 写入数据点，再由 UI 线程调用 studio_process。"
                     "文字、颜色按闭区间匹配，未命中恢复设计值。可用状态为零时禁用，图片帧越界显示首帧。\n");
    emitSourceList(files);
    files.insert(checklist, {});
    QJsonObject previous;
    if (!delivery::ownedFiles(out, files, previous, error))
        return false;
    QString notes =
        QStringLiteral(
            "# LVGL %1 交付清单\n\n将 firmware 目录内的文件复制到独立 UI 目录。"
            "请将 firmware 加入头文件搜索路径，按 ui_sources.txt 逐项编译所有 C 文件，或者只编译 studio_ui_all.c 这一个文件（二选一）。代码是标准 C99，不依赖编译器扩展。\n"
            "CMake 可 include(firmware/ui_sources.cmake)，使用 STUDIO_UI_SOURCES 与 STUDIO_UI_INCLUDE_DIR。\n"
            "从旧版升级时从工程移除单文件 studio_ui.c，保留 studio_ui.h 调用方式。不要同时编译两个版本。\n"
            "平台同步、业务逻辑与手写代码放在生成目录之外。需要映射到外部 Flash 时可由构建系统定义 "
            "STUDIO_ASSET_STORAGE。\n\n")
            .arg(project["lvgl"].toString());
    QJsonObject hashes;
    for (const auto &name : files.keys()) {
        if (name == checklist)
            continue;
        const auto hash = digest(files[name]);
        const auto change =
            !QFile::exists(out.filePath(name))
                ? QStringLiteral("新增")
                : (previous[name].toString() == hash ? QStringLiteral("未变") : QStringLiteral("更新"));
        notes += QStringLiteral("- %1  %2\n").arg(change, name);
        hashes.insert(name, hash);
    }
    for (const auto &old : previous.keys())
        if (old.startsWith("firmware/") && !files.contains(old))
            notes += QStringLiteral("- 移除  %1（请同步移出固件编译列表）\n").arg(old);
    // The dictionary files are in no build list.
    for (const auto &old : dictionary::fileNames())
        if (previous.contains(old) && !files.contains(old))
            notes += QStringLiteral("- 移除  %1\n").arg(old);
    if (media.images) {
        const auto &format = media.format;
        const auto bytes = [](firmware::Pixels pixels) { return QString::number(firmware::pixelBytes(pixels)); };
        if (format.separateOpaque)
            notes += QStringLiteral("\n全不透明的图片和动图使用%1，每像素 %2 字节。"
                                    "含透明像素或控件透明度低于 255 时使用%3，每像素 %4 字节。")
                         .arg(pixelLayout(format.opaque, format), bytes(format.opaque),
                              pixelLayout(format.alpha, format), bytes(format.alpha));
        else
            notes += QStringLiteral("\n本工程的所有图片、动图和常规接口提交的视频帧都使用%1，每像素 %2 字节。")
                         .arg(pixelLayout(format.alpha, format), bytes(format.alpha));
        if (format.v8) {
            notes += QStringLiteral("请在 lv_conf.h 设置 LV_COLOR_DEPTH 为 16、LV_COLOR_16_SWAP 为 %1。\n")
                         .arg(format.swap16 ? 1 : 0);
        } else {
            QStringList support;
            for (const auto pixels : {format.opaque, format.alpha}) {
                // RGB565A8 is drawn as RGB565 through a mask.
                const auto name = pixels == firmware::Pixels::Rgb565A8
                                      ? QStringLiteral("LV_DRAW_SW_SUPPORT_RGB565")
                                      : "LV_DRAW_SW_SUPPORT_" + QString::fromLatin1(pixelMacro(pixels).mid(14));
                if ((pixels == format.alpha || format.separateOpaque) && !support.contains(name))
                    support.append(name);
            }
            if (!media.videos.isEmpty() && !support.contains("LV_DRAW_SW_SUPPORT_RGB565"))
                support.append("LV_DRAW_SW_SUPPORT_RGB565");
            notes += QStringLiteral("软件渲染时请在 lv_conf.h 保持 %1 为 1，否则无法编译。\n")
                         .arg(support.join("、"));
        }
    }
    // The notes of a project with 8-bit fonts stay as they were.
    if (media.glyphBits == 4) {
        notes += QStringLiteral("\n本工程的字库按 4 位灰度导出：每个像素 16 级，两个像素占 1 字节，"
                                "字形数据约为 8 位字库的一半，排列与 LVGL 自带的 4 位字体相同。"
                                "文字边缘的过渡比 8 位略粗");
        // A target may have chosen on its own: the editor shows its levels
        // while that target is viewed, and its setting is in the dialog of
        // the targets.
        notes += project.contains("target")
                     ? QStringLiteral("。在编辑器的工具栏选中这个目标查看时，"
                                      "画布、预览和逐页核对按同样的 16 级显示。"
                                      "要改回 8 位，在“导出目标…”里这个目标的“字库灰度”列选择；"
                                      "该列是“跟随工程”时，在页面属性的“字库灰度”里选择。\n")
                     : QStringLiteral("，编辑器的预览和逐页核对按同样的 16 级显示。"
                                      "要改回 8 位，在页面属性的“字库灰度”里选择。\n");
    }
    if (media.compressed)
        notes += QStringLiteral("\n图片压缩已启用（LZ4）。每帧节省不足 1/8 时保留原始像素。"
                                "每个解码缓冲预留 %1 字节。请同时更新偏移表和资源文件，读取接口不变。\n")
                     .arg(media.margin);
    if (media.assetFile > 0)
        notes +=
            QStringLiteral(
                "\n## 放在 SD 卡或外部 Flash 的图片\n\n"
                "本工程按“读入 RAM”导出，图片、动图和视频封面的像素不在 C 代码里，"
                "全部在 firmware/assets/studio_assets.bin（%1 字节）。片内 Flash "
                "只需容纳代码、字库和页面数据。\n\n"
                "1. 把 studio_assets.bin 原样放到 SD 卡，或写入外部 Flash，位置自定。"
                "每次导出后这个文件标为“更新”时都要重新放一次。\n"
                "2. 提供 studio_port_t 的 read_asset 回调：把文件内 offset 起的 size 字节读到 buffer，"
                "成功返回 true。%3接入模板里已有可直接使用的实现。\n"
                "3. 像素从 LVGL 堆分配。请按编辑器“设备 RAM”页的 LVGL 堆峰值设置 LVGL "
                "的堆容量，并留出余量。\n\n"
                "- 创建页面时读入该页所有图片，页面释放时一并归还。保留的父页继续占用它的图片。\n"
                "%2"
                "- 视频播放时，不大于封面的帧直接写入封面所在的缓冲区，不再另占一帧。"
                "%4\n"
                "- studio_start 会核对文件开头 16 字节，接入模板每次重开文件也会核对。未提供 "
                "read_asset、读不到文件，"
                "或存储里不是本次导出的文件时返回 STUDIO_INVALID。"
                "创建页面时读取失败返回 STUDIO_BUILD_FAILED，原页面保持不变。\n")
                .arg(media.assetFile)
                .arg(media.readAhead
                         ? QStringLiteral(
                               "- 动图后台预读：每个动图在 RAM "
                               "里保留两帧，一帧显示，另一帧由读帧任务提前读好，"
                               "到换帧时间 UI 任务只交换指针，不等待存储。需要提供 lock、unlock 和 "
                               "asset_pending，并由一个独立任务调用 studio_asset_service，"
                               "read_asset 会被两个任务调用，需自行互斥。读取慢于帧间隔时自动跳帧，"
                               "读取失败时保留上一帧并重新请求。未提供 asset_pending 时退回由 UI "
                               "任务逐帧读取，每个动图常驻一帧，%5\n"
                               "- 读帧任务正在读取时 studio_stop 返回 STUDIO_BUSY，稍后再调用一次。\n")
                         : QStringLiteral(
                               "- 每个动图常驻一帧，%5读取慢于帧间隔时自动跳帧。"
                               "读取在 UI 任务里进行，存储越慢，"
                               "动图期间界面响应越慢。页面属性的“图片读取”选“读入 RAM，动图后台预读”"
                               "可改由独立任务提前读帧。\n"))
                .arg(media.readAhead ? QStringLiteral("它由 UI 任务同步调用，启用读帧任务后也由该任务调用。")
                                     : QStringLiteral("它只在 UI 任务里被同步调用。"))
                .arg(media.inPlace
                         ? QStringLiteral("本工程选了“原地读取”：恢复封面时直接读回原缓冲，不另外申请内存，"
                                          "读取失败时画面可能残留半帧，下次显示该视频时重读。")
                         : QStringLiteral("恢复被覆盖的封面时可能临时申请一帧，"
                                          "申请或读取失败时保留最后一帧完整画面。"))
                .arg(media.inPlace
                         ? QStringLiteral("本工程选了“原地读取”：换帧时直接读进正在显示的缓冲，"
                                          "不另外申请内存，读取失败时画面可能出现半帧，下一次定时重读。")
                         : QStringLiteral("换帧时临时申请一帧，完整读入后再更新画面，"
                                          "申请或读取失败时保留上一帧。"));
    notes += QStringLiteral(
        "\n## LVGL 配置裁剪（可选）\n\n"
        "firmware/core/studio_lv_conf.h 列出本工程页面实际用到的 LVGL 开关，其余的控件、布局和主题全部关掉，"
        "它们的代码就不会编进固件。在板端 lv_conf.h 的最后一行（结尾的 #endif 之前）加上：\n\n"
        "~~~c\n#include \"core/studio_lv_conf.h\"\n~~~\n\n"
        "- LVGL 源文件的头文件搜索路径里也要有 firmware 目录。\n"
        "- 不加这一行，行为和以前完全一样。\n"
        "- 页面增删控件后这个文件会随导出更新，LVGL 需要整体重新编译一次。\n"
        "- 自己的代码另外创建了 LVGL 对象（例如自己画的图表）时，在这一行之后把需要的开关重新设为 1。\n"
        "- 主题被关掉是因为生成的代码逐个对象设置样式，与编辑器预览一致，不依赖主题。\n");
    notes += integration;
    notes += QStringLiteral("\n初始化 LVGL 后调用 studio_start，在 UI 循环中调用 studio_process。"
                            "按 studio_ui.h 配置平台回调，使用 studio_post 投递数据与页面请求。"
                            "文字所需的字形已随代码生成，可选用自定义字库。\n");
    notes += dictionaryNotes;
    if (!media.videos.isEmpty()) {
        notes += QStringLiteral("\n## 视频接入\n\n默认显示封面，生成目录不含 MP4 文件或解码器。"
                                "板端需按下列 ID 提供媒体文件和解码服务。\n\n");
        for (auto it = media.videos.cbegin(); it != media.videos.cend(); ++it)
            notes += QStringLiteral("- `%1` → `%2`，时长 %3 ms\n")
                         .arg(it.key(), it->name, QString::number(it->durationMs));
        notes += QStringLiteral("\n若解码器直接输出不透明的小端 RGB565，可调用 "
                                "studio_video_frame_rgb565(token, pixels, width * height * 2)。"
                                "frame_bytes 仍表示原接口 studio_video_frame 的输入字节数。"
                                "两种入口在 UI 任务中同步复制。直接提交 RGB565 时每像素保存 2 字节。\n");
        if (media.format.separateOpaque)
            notes += QStringLiteral("原接口提交全不透明画面且控件透明度为 255 时，转成%1保存，每像素 %2 字节。\n")
                         .arg(pixelLayout(media.format.opaque, media.format))
                         .arg(firmware::pixelBytes(media.format.opaque));
        notes += QStringLiteral("\n在 UI 任务内，先调用 studio_process，再调用下例的 pump_video。"
                                "解码器按报告的宽高输出逐行紧密排列的%1，字节数为 frame_bytes。"
                                "解码帧应携带原始请求的 token，切页或隐藏后过期帧会被拒绝。"
                                "三个 board_ 函数由板端实现。board_select 收到空 ID 时停止播放，"
                                "board_take_frame 在没有可用帧时立即返回 NULL。\n\n")
                         .arg(pixelLayout(media.format.alpha, media.format));
        notes += QStringLiteral(R"(~~~c
#include "studio_ui.h"
void board_select(const char *id, uint32_t token, uint16_t width, uint16_t height);
const uint8_t *board_take_frame(uint32_t *token, uint32_t *size);
void board_release(const uint8_t *pixels);

studio_status_t pump_video(void)
{
    static uint32_t active;
    studio_video_t video;
    studio_status_t rc = studio_video_get(&video);
    if (rc != STUDIO_OK && rc != STUDIO_INVALID) return rc;
    if (active != video.token) {
        board_select(video.id, video.token, video.width, video.height);
        active = video.token;
    }
    uint32_t token, size;
    const uint8_t *pixels = board_take_frame(&token, &size);
    if (!pixels) return STUDIO_OK;
    rc = studio_video_frame(token, pixels, size);
    board_release(pixels);
    return rc;
}
~~~

帧提交同步复制，返回后可归还解码缓冲。STUDIO_STALE 表示已丢弃过期帧。播放结束可用 studio_video_frame(video.token, NULL, 0) 恢复封面。成功后查询可获得新 token，恢复失败返回 STUDIO_BUILD_FAILED，可用原 token 重试。隐藏控件或离开页面后旧 token 始终失效。若需停留在封面，请在板端等待下一次播放请求再启动解码。
)");
    }
    // Only an export with the option says anything about it, so the notes of
    // every other project stay as they were.
    if (media.diagnostics)
        notes += QStringLiteral(
            "\n## 诊断信息\n\n"
            "本次导出打开了诊断信息：core/studio_features.h 定义了 STUDIO_DIAGNOSTICS。界面出问题时把原因逐行交给 "
            "studio_port_t.log，并统计运行情况，供 studio_stats 读取。量产时在页面属性里取消“诊断信息”后重新导出，"
            "或者给编译器加 -DSTUDIO_DIAGNOSTICS=0，日志代码、消息文本和计数器就都不参与编译。\n\n"
            "- 日志函数：void log(void *context, studio_log_level_t level, const char *message)。"
            "每次一行英文文本，不带换行，只在调用期间有效，不使用 printf。它只在 UI 线程里、临界区之外被调用，"
            "不会在其他任务或中断里被调用：别的任务或中断里写入被拒绝、请求队列已满这类情况先记下来，"
            "由下一次 studio_process 报告；界面停止期间发生的调用由下一次 studio_start 报告。"
            "留到下一次 studio_process 报告的内容最多保留 8 条，其中连续重复的合并成一条并注明次数；"
            "UI 线程里的函数当场报告的内容每次调用一行，不合并。\n"
            "- STUDIO_LOG_FAULT：业务代码违反了接口约定，例如编号越界、必需的指针为空、在别的线程调用 UI 线程的函数、"
            "启动前或停止后调用、在事件处理函数里调用 studio_process。消息以函数名开头，"
            "例如 studio_post: page 7 out of range。函数照常返回原来的错误码，界面不会自行停机。"
            "调试时在日志函数里对这一级打断点，量产时可以选择复位，写法见 examples 里三个 port_ 示例的 port_log。\n"
            "- STUDIO_LOG_ERROR：环境出了问题，例如存储读取失败、内存不足、图片文件不属于本次导出、页面创建失败。"
            "例如 page 3 build failed: out of memory at widget 12。\n"
            "- STUDIO_LOG_WARN：数值或请求被拒绝或丢弃，界面继续运行，例如 data 5: value 300 outside 0..100、"
            "request queue full: 2 dropped，以及读取失败后的重试。\n"
            "- STUDIO_LOG_INFO：运行记录，例如 page 2 shown、stopped。\n"
            "- 统计：在 UI 线程里调用 studio_stats(&stats)，得到本次 studio_start 以来的计数，停止后仍可读取。"
            "data_accepted、data_rejected 是数据写入成功和被拒绝的次数；events 是界面上报的事件数，"
            "无论是否注册了处理函数；"
            "page_builds、page_build_failures 是页面创建成功和失败的次数；queue_peak 是请求队列里同时等待的最多请求数，"
            "requests_dropped 是因队列已满被丢弃的请求数；asset_reads 是 read_asset 的调用次数，"
            "asset_retries 是关闭重开后再读的次数，asset_failures 是最终失败的读取次数；"
            "longest_build_ms、longest_process_ms 是最慢的一次页面创建和最慢的一次 studio_process，"
            "单位是 lv_tick_get 的毫秒；heap_peak 是 lv_init 以来 LVGL 堆的最高占用字节数，"
            "只有使用 LVGL 自带分配器时才有，否则为 0。\n"
            "- 代价：Cortex-M 上按 -Os 编译约多 4 KB 代码和 0.3 KB RAM。\n");
    if (files.contains("firmware/examples/rows.md"))
        notes += QStringLiteral("\n按需列表接入说明见 firmware/examples/rows.md。\n");
    if (files.contains("firmware/examples/state.md"))
        notes += QStringLiteral("\n状态映射接入说明见 firmware/examples/state.md。\n");
    files[checklist] = notes.toUtf8();
    hashes.insert(checklist, digest(files[checklist]));
    files.insert(manifest, QJsonDocument(QJsonObject{{"files", hashes}}).toJson());
    return delivery::publish(out, files, previous, error);
}
} // namespace studio
