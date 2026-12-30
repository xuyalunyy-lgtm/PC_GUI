#include "video_playback.h"
#include "video_reader.h"
#include "document.h"
#include <QImage>
#include <memory>

namespace studio {
class VideoPlayback::Decoder final : public QObject {
public:
    std::unique_ptr<VideoReader> reader;
    QByteArray decode(const QJsonValue &bytes, qint64 at, QSize size, QString *error) {
        if (!reader) {
            const auto raw =
                QByteArray::fromBase64(bytes.toString().toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
            if (raw.isEmpty()) {
                *error = "MP4 数据无效";
                return {};
            }
            reader = std::make_unique<VideoReader>();
            if (!reader->open(raw, error))
                return {};
        }
        auto image = reader->frameAt(at, size, error);
        if (image.isNull())
            return {};
        if (image.size() != size)
            image = image.scaled(size, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
        image = image.convertToFormat(QImage::Format_RGBA8888);
        return QByteArray(reinterpret_cast<const char *>(image.constBits()), image.sizeInBytes());
    }
};

VideoPlayback::VideoPlayback() {
    timer.setInterval(33);
    timer.setTimerType(Qt::PreciseTimer);
    connect(&timer, &QTimer::timeout, this, &VideoPlayback::requestFrame);
}
VideoPlayback::~VideoPlayback() {
    timer.stop();
    thread.quit();
    thread.wait();
}
void VideoPlayback::suspend() {
    timer.stop();
    if (clock.isValid() && length)
        offset = (offset + clock.elapsed()) % length;
    clock.invalidate();
    pending = -1;
    ++serial;
}
void VideoPlayback::clear() {
    suspend();
    if (decoder && !widget.isEmpty())
        QMetaObject::invokeMethod(decoder, [d = decoder] { d->reader.reset(); }, Qt::QueuedConnection);
    widget.clear();
    clip.clear();
    page.clear();
    source = {};
    latest.clear();
    offset = length = 0;
    broken = false;
}
void VideoPlayback::bind(const Document &doc, const QJsonArray &widgets) {
    if (doc.mode() != Document::Design && doc.project().contains("videos")) {
        for (auto obj : widgets) {
            const auto w = obj.toObject();
            const QString key = w["videoId"].toString();
            if (key.isEmpty() || !w["visible"].toBool())
                continue;
            const QSize target(w["w"].toInt(), w["h"].toInt());
            bindClip(doc.project(), key, target, doc.generation(), doc.pageId(), w["id"].toString());
            return;
        }
    }
    if (!widget.isEmpty())
        clear();
}
void VideoPlayback::bindClip(const QJsonObject &project, const QString &key, QSize target, quint64 instance,
                             const QString &pageId, const QString &widgetId) {
    if (generation == instance && page == pageId && widget == widgetId && clip == key && size == target)
        return;
    clear();
    if (key.isEmpty())
        return;
    for (auto item : project["videos"].toArray()) {
        const auto meta = item.toObject();
        if (meta["id"] != key)
            continue;
        generation = instance;
        page = pageId;
        clip = key;
        widget = widgetId;
        size = target;
        source = meta["mp4"];
        length = meta["durationMs"].toInteger();
        return;
    }
}
void VideoPlayback::play() {
    if (widget.isEmpty() || broken || timer.isActive())
        return;
    if (!decoder) {
        decoder = new Decoder;
        decoder->moveToThread(&thread);
        connect(&thread, &QThread::finished, decoder, &QObject::deleteLater);
        thread.start();
    }
    timer.start();
    requestFrame();
}
void VideoPlayback::requestFrame() {
    if (busy || !length || !timer.isActive())
        return;
    busy = true;
    const qint64 at = clock.isValid() ? (offset + clock.elapsed()) % length : offset;
    QMetaObject::invokeMethod(
        decoder,
        [this, d = decoder, token = serial, bytes = source, at, fit = size] {
            QString error;
            auto pixels = d->decode(bytes, at, fit, &error);
            QMetaObject::invokeMethod(
                this,
                [this, token, pixels, error, at] {
                    busy = false;
                    if (token != serial)
                        return;
                    if (pixels.isEmpty()) {
                        broken = true;
                        timer.stop();
                        emit failed("视频播放失败 · " +
                                    (error.isEmpty() ? QString("无法解码当前帧") : error));
                        return;
                    }
                    if (!clock.isValid())
                        clock.start();
                    latest = pixels;
                    pending = at;
                    emit frameReady();
                },
                Qt::QueuedConnection);
        },
        Qt::QueuedConnection);
}
QJsonObject VideoPlayback::takeFrame() {
    qint64 position;
    const auto pixels = takePixels(&position);
    if (pixels.isEmpty())
        return {};
    return {{"op", "video"},
            {"id", widget},
            {"pixels", QString::fromLatin1(pixels.toBase64())},
            {"positionMs", position}};
}
QByteArray VideoPlayback::takePixels(qint64 *position) {
    if (pending < 0)
        return {};
    *position = pending;
    pending = -1;
    return latest;
}
} // namespace studio
