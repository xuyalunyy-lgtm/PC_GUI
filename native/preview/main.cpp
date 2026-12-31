#include "font.h"
#include <QFileInfo>
#include <QGuiApplication>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSet>
#include <algorithm>
#include <cstring>
#include <iostream>
#include <memory>
#include <utility>
#include <vector>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {

bool integer(QJsonValue value, int low, int high) {
    const int n = value.toInt(low - 1);
    return n >= low && n <= high;
}

bool color(const QJsonValue &value, unsigned &result) {
    const auto text = value.toString();
    if (text.size() != 7 || text[0] != '#')
        return false;
    result = 0;
    for (auto ch : QStringView(text).sliced(1)) {
        const auto c = ch.toLatin1();
        result <<= 4;
        if (c >= '0' && c <= '9')
            result += c - '0';
        else if (c >= 'a' && c <= 'f')
            result += c - 'a' + 10;
        else if (c >= 'A' && c <= 'F')
            result += c - 'A' + 10;
        else
            return false;
    }
    return true;
}

bool sameLayout(const preview_widget &left, const preview_widget &right) {
    return left.kind == right.kind && left.button == right.button && left.input_index == right.input_index &&
           (left.value == right.value || preview_can_set_value(left.kind)) && left.minimum == right.minimum &&
           left.maximum == right.maximum && left.frame_count == right.frame_count &&
           left.virtual_rows == right.virtual_rows && left.row_bytes == right.row_bytes &&
           left.frame_ms == right.frame_ms && (left.kind == 0 || std::strcmp(left.text, right.text) == 0) &&
           left.x == right.x && left.y == right.y && left.width == right.width &&
           left.height == right.height && (left.kind == 0 || left.kind == preview_kind("led") ||
           (left.background == right.background && left.foreground == right.foreground)) && left.radius == right.radius &&
           left.opacity == right.opacity && left.font == right.font && left.alpha565 == right.alpha565;
}

class Worker {
    QString fontPath;
    int fontDepth = 8; // bits a pixel of the glyphs, as the project exports them
    std::unique_ptr<FontSet> fonts;
    std::unique_ptr<preview_display, decltype(&preview_destroy)> display{nullptr, preview_destroy};
    QString session, page;
    qint64 revision = -1, lastSequence = -1;
    int width = 0, height = 0;
    QStringList ids;
    QHash<QString, int> sceneIndices;
    QSet<int> streamed;
    unsigned sceneBackground = 0;
    bool visibleSequence = false, rawRgba = false;
    QByteArray payload;
    std::vector<QByteArray> sceneTexts;
    std::vector<QByteArray> scenePixels;
    std::vector<preview_widget> sceneItems;

    QString render(const QJsonObject &request) {
        unsigned background;
        if (!integer(request["width"], 1, 2048) || !integer(request["height"], 1, 2048) ||
            !color(request["bg"], background) || !request["widgets"].isArray() ||
            (request.contains("resetPointer") && !request["resetPointer"].isBool()) ||
            (request.contains("alpha565") && !request["alpha565"].isBool()) ||
            (request.contains("fontBpp") && request["fontBpp"] != 4 && request["fontBpp"] != 8))
            return "Invalid display settings";
        const auto path = request["fontPath"].toString();
        const int depth = request["fontBpp"].toInt(8);
        // Another depth is another set of glyphs, like another file.
        const bool sameFonts = path == fontPath && depth == fontDepth;
        std::unique_ptr<FontSet> nextFonts;
        if (!sameFonts && !path.isEmpty()) {
            if (!QFileInfo(path).isFile())
                return "Preview font file not found";
            nextFonts = std::make_unique<FontSet>(path, depth);
            if (!nextFonts->valid())
                return "Cannot load preview font";
        }
        auto currentFonts = sameFonts ? fonts.get() : nextFonts.get();
        const auto widgets = request["widgets"].toArray();
        QStringList nextIds;
        QHash<QString, int> nextIndices;
        std::vector<QByteArray> texts;
        std::vector<QByteArray> images;
        qint64 remainingImageBytes = 64 * 1024 * 1024;
        bool hasSequence = false;
        texts.reserve(2 * widgets.size());
        std::vector<preview_widget> items;
        items.reserve(widgets.size());
        for (const auto &value : widgets) {
            const auto w = value.toObject();
            auto &item = items.emplace_back();
            const auto id = w["id"].toString(), type = w["type"].toString();
            item.kind = preview_kind(type.toLatin1().constData());
            if (id.isEmpty() || nextIndices.contains(id) || item.kind < 0 || type.contains(QChar(0)) ||
                !integer(w["x"], -32768, 32767) || !integer(w["y"], -32768, 32767) ||
                !integer(w["w"], 1, 4096) || !integer(w["h"], 1, 4096) || !integer(w["radius"], 0, 2048) ||
                !integer(w["opacity"], 0, 255) || !integer(w["fontSize"], 6, 128) || !w["visible"].isBool() ||
                !w["text"].isString() || w["text"].toString().contains(QChar(0)) ||
                !color(w["bg"], item.background) || !color(w["fg"], item.foreground))
                return "Invalid or duplicate widget: " + id;
            for (auto key : {"value", "min", "max"})
                if (w.contains(key) && !integer(w[key], -32768, 32767))
                    return "Invalid range: " + id;
            item.value = w["value"].toInt();
            item.minimum = w["min"].toInt();
            item.maximum = w["max"].toInt(100);
            if (item.minimum >= item.maximum)
                return "Invalid range: " + id;
            item.input_index = -1;
            if (w.contains("inputIndex")) {
                if (!integer(w["inputIndex"], -1, int(widgets.size()) - 1))
                    return "Invalid keyboard target index: " + id;
                item.input_index = w["inputIndex"].toInt();
                if (item.input_index >= 0 &&
                    (type != "keyboard" || widgets.at(item.input_index).toObject()["type"] != "textarea"))
                    return "Keyboard target must be a textarea: " + id;
            }
            nextIndices.insert(id, int(nextIds.size()));
            nextIds.append(id);
            item.button = type == "button";
            item.disabled = w["disabled"].toBool();
            item.visible = w["visible"].toBool();
            item.x = w["x"].toInt();
            item.y = w["y"].toInt();
            item.width = w["w"].toInt();
            item.height = w["h"].toInt();
            item.radius = w["radius"].toInt();
            item.opacity = w["opacity"].toInt();
            item.text = texts.emplace_back(w["text"].toString().toUtf8()).constData();
            if (w.contains("rowCount")) {
                if (item.kind != preview_kind("list") || !integer(w["rowCount"], 0, INT32_MAX) ||
                    !integer(w["rowBytes"], 2, 1025) || w.contains("contentSample"))
                    return "Invalid row count: " + id;
                item.virtual_rows = true;
                item.row_bytes = uint16_t(w["rowBytes"].toInt());
                item.row_count = w["rowCount"].toInt();
            }
            if (w.contains("contentSample")) {
                const auto sample = w["contentSample"];
                if ((type != "list" && type != "table" && type != "chart") || !sample.isString() ||
                    sample.toString().contains(QChar(0)))
                    return "Invalid content sample: " + id;
                item.content_sample = texts.emplace_back(sample.toString().toUtf8()).constData();
            }
            item.font = currentFonts ? currentFonts->at(w["fontSize"].toInt()) : nullptr;
            if (type == "image") {
                if (item.width > 2047 || item.height > 2047)
                    return "Image too large: " + id;
                const auto extra = w["frames"].toArray();
                if ((w.contains("frames") && !w["frames"].isArray()) || extra.size() > 31)
                    return "Invalid image frame count: " + id;
                if (extra.isEmpty() ? w.contains("frameMs") && !integer(w["frameMs"], 0, 0)
                                    : !integer(w["frameMs"], 20, 5000))
                    return "Invalid image frame duration: " + id;
                item.frame_count = uint16_t(1 + extra.size());
                item.alpha565 = request["alpha565"].toBool();
                item.frame_ms = uint16_t(w["frameMs"].toInt());
                if (!w["frameSignal"].toString().isEmpty() && item.frame_count > 1) {
                    item.frame_ms = 0;
                    item.frame_index = w["frameIndex"].toInt();
                }
                const int bytes = item.width * item.height * 4;
                const auto total = qint64(bytes) * item.frame_count;
                remainingImageBytes -= total;
                if (remainingImageBytes < 0)
                    return "Image data exceeds 64 MiB: " + id;
                QByteArray data;
                if (item.frame_count > 1)
                    data.reserve(total);
                for (int i = 0; i < item.frame_count; ++i) {
                    const auto src = (i ? extra.at(i - 1) : w["pixels"]).toString();
                    if (src.isEmpty() || src.size() > (bytes + 2) / 3 * 4)
                        return "Invalid image size: " + id;
                    auto frame =
                        QByteArray::fromBase64(src.toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
                    if (frame.size() != bytes)
                        return "Invalid image data: " + id;
                    if (item.frame_count == 1)
                        data = std::move(frame);
                    else
                        data.append(frame);
                }
                if (item.visible && item.frame_count > 1 && item.frame_ms)
                    hasSequence = true;
                images.push_back(std::move(data));
                item.pixels = reinterpret_cast<const uint8_t *>(images.back().constData());
            }
        }

        // Finish validation before replacing the current scene. LVGL may still
        // measure the old objects' text during cleanup, so retain both font sets.
        const int newWidth = request["width"].toInt(), newHeight = request["height"].toInt();
        const bool resized = !display || newWidth != width || newHeight != height;
        if (resized) {
            display.reset();
            display.reset(preview_create(newWidth, newHeight));
            if (!display)
                return "Cannot allocate LVGL display";
            width = newWidth;
            height = newHeight;
        }
        if (!resized && revision == request["revision"].toInteger() && page == request["page"] && sameFonts &&
            sceneBackground == background && ids == nextIds && scenePixels == images &&
            std::equal(items.begin(), items.end(), sceneItems.begin(), sameLayout)) {
            if (request["resetPointer"].toBool()) {
                preview_cancel_pointer(display.get());
                // Ordinary data refreshes retain playback. Explicit resets
                // restore only the changed posters in a single LVGL refresh.
                for (int index : std::as_const(streamed)) {
                    const auto &poster = items[index];
                    if (!preview_video(display.get(), index, poster.pixels, poster.width * poster.height * 4,
                                       false))
                        return "Cannot restore image: " + ids.at(index);
                }
                streamed.clear();
            }
            preview_update(display.get(), sceneItems.data(), items.data(), int(items.size()));
        } else {
            if (!preview_render(display.get(), background, items.data(), int(items.size()))) {
                display.reset();
                return "LVGL could not construct the requested controls";
            }
            streamed.clear();
        }
        if (!sameFonts) {
            fontPath = path;
            fontDepth = depth;
            fonts = std::move(nextFonts);
        }
        ids = std::move(nextIds);
        sceneIndices = std::move(nextIndices);
        sceneBackground = background;
        visibleSequence = hasSequence;
        sceneTexts = std::move(texts);
        scenePixels = std::move(images);
        sceneItems = std::move(items);
        page = request["page"].toString();
        revision = request["revision"].toInteger();
        return {};
    }

    QString video(const QJsonObject &request) {
        const auto id = request["id"].toString();
        const int index = sceneIndices.value(id, -1);
        if (index < 0)
            return "Unknown video target: " + id;
        const auto &item = sceneItems[index];
        if (item.kind != preview_kind("image") || item.frame_count != 1)
            return "Video target must be a static image: " + id;
        const int bytes = item.width * item.height * 4;
        QByteArray frame;
        if (rawRgba) {
            if (request.contains("pixels"))
                return "Unexpected base64 video";
            frame = payload;
        } else {
            const auto encoded = request["pixels"].toString();
            if (encoded.size() != (bytes + 2) / 3 * 4)
                return "Invalid video frame size: " + id;
            frame = QByteArray::fromBase64(encoded.toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
        }
        if (frame.size() != bytes)
            return "Invalid video frame data: " + id;
        if (!preview_video(display.get(), index, reinterpret_cast<const uint8_t *>(frame.constData()), bytes,
                           true))
            return "Cannot update video target: " + id;
        streamed.insert(index);
        return {};
    }

    QString process(const QJsonObject &request, QJsonObject &reply) {
        const auto op = request["op"].toString();
        const auto token = request["session"].toString();
        const qint64 seq = request["seq"].toInteger(-1);
        const qint64 rev = request["revision"].toInteger(-1);
        if (token.isEmpty() || seq < 0 || rev < 0 || request["page"].toString().isEmpty())
            return "Invalid request context";
        if (op == "hello") {
            display.reset();
            rawRgba = request["rawRgba"].toBool();
            if (rawRgba)
                reply["rawRgba"] = true;
            streamed.clear();
            sceneIndices.clear();
            session = token;
            lastSequence = seq;
            revision = -1;
            return {};
        }
        if (token != session || seq <= lastSequence || rev < revision)
            return "Stale session, sequence or revision";
        lastSequence = seq;
        int clicked = -1;
        if (op == "render") {
            const auto error = render(request);
            if (!error.isEmpty())
                return error;
        } else {
            if (!display || rev != revision || request["page"] != page)
                return "Scene not active";
            if (op == "pointer") {
                if (!integer(request["x"], -32768, 32767) || !integer(request["y"], -32768, 32767) ||
                    !request["pressed"].isBool())
                    return "Invalid pointer";
                clicked = preview_pointer(display.get(), request["x"].toInt(), request["y"].toInt(),
                                          request["pressed"].toBool());
            } else if (op == "wheel") {
                if (!integer(request["x"], 0, width - 1) || !integer(request["y"], 0, height - 1) ||
                    !integer(request["dy"], -4096, 4096))
                    return "Invalid wheel input";
                preview_wheel(display.get(), request["x"].toInt(), request["y"].toInt(),
                              request["dy"].toInt());
            } else if (op == "tick") {
                if (!integer(request["ms"], 0, 3600000))
                    return "Invalid clock advance";
                preview_tick(display.get(), request["ms"].toInt());
            } else if (op == "video") {
                const auto error = video(request);
                if (!error.isEmpty())
                    return error;
            } else {
                return "Unknown operation";
            }
        }
        reply["clicked"] = ids.value(clicked);
        reply["animating"] = visibleSequence || preview_animating(display.get());
        return {};
    }

    void writeFrame(std::ostream &stream) {
        // RGB565 stays in LVGL's framebuffer. Base64 of complete 3-row groups
        // concatenates without padding, so even a 2048² frame uses <1 MiB scratch.
        constexpr int group = 48;
        QByteArray data;
        for (int y = 0; y < height && stream; y += group) {
            const int rows = std::min(group, height - y);
            data.resize(width * rows * 4);
            preview_read_rows(display.get(), y, rows, reinterpret_cast<uint8_t *>(data.data()));
            const auto block = rawRgba ? data : data.toBase64();
            stream.write(block.constData(), block.size());
        }
    }

public:
    bool handle(const QByteArray &line, std::istream &input, std::ostream &stream) {
        const auto request = QJsonDocument::fromJson(line).object();
        // After negotiation each JSON header ends in LF. An exact byte block
        // follows immediately, without any separator before the next header.
        // Consume it even for late frames so the next request stays aligned.
        if (rawRgba && request["op"] == "video") {
            const int bytes = request["rgbaBytes"].toInt(-1);
            if (bytes < 0 || bytes > 2047 * 2047 * 4)
                return false;
            payload.resize(bytes);
            if (bytes && !input.read(payload.data(), bytes))
                return false;
        }
        QJsonObject reply;
        for (auto field : {"seq", "session", "revision", "page", "op"})
            reply[field] = request[field];
        reply["version"] = QStringLiteral("%1.%2.%3")
                               .arg(LVGL_VERSION_MAJOR)
                               .arg(LVGL_VERSION_MINOR)
                               .arg(LVGL_VERSION_PATCH);
        reply["depth"] = LV_COLOR_DEPTH;
        const auto error = process(request, reply);
        reply["ok"] = error.isEmpty();
        if (!error.isEmpty())
            reply["error"] = error;
        if (rawRgba && reply.contains("clicked"))
            reply["rgbaBytes"] = width * height * 4;
        const auto json = QJsonDocument(reply).toJson(QJsonDocument::Compact);
        if (!rawRgba && reply.contains("clicked")) {
            // Serialize every variable field through Qt. Only append the
            // standard base64 alphabet, which contains no JSON escape bytes.
            stream.write(json.constData(), json.size() - 1) << ",\"rgba\":\"";
            writeFrame(stream);
            stream << "\"}\n";
        } else {
            stream.write(json.constData(), json.size()) << '\n';
            if (reply.contains("rgbaBytes"))
                writeFrame(stream);
        }
        return bool(stream.flush());
    }
};
} // namespace

int main(int argc, char **argv) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    QGuiApplication app(argc, argv);
    Worker worker;
    std::ios::sync_with_stdio(false);
    // Bound even unterminated input. A render may include 64 MiB of images
    // in base64 plus widget metadata. Smaller commands normally fit one chunk.
    char chunk[65536];
    QByteArray line;
    while (true) {
        std::cin.getline(chunk, sizeof chunk);
        if (std::cin.bad())
            return 1;
        const bool partial = std::cin.fail() && !std::cin.eof();
        const auto length = std::cin.gcount() - (partial || std::cin.eof() ? 0 : 1);
        if (line.size() + length > 128 * 1024 * 1024)
            return 1;
        line.append(chunk, length);
        if (partial) {
            std::cin.clear();
            continue;
        }
        if (line.isEmpty() && std::cin.eof())
            break;
        if (!worker.handle(line, std::cin, std::cout))
            return 1;
        if (std::cin.eof())
            break;
        line.clear();
    }
    return 0;
}
