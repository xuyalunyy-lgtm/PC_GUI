#pragma once

#include <QByteArray>
#include <QImage>
#include <QString>
#include <memory>

namespace studio {
// Own and use a reader on one decoding thread. Returned images are independent
// of the decoder, including after a seek, reopen or destruction of the reader.
class VideoReader final {
public:
    VideoReader();
    ~VideoReader();
    VideoReader(const VideoReader &) = delete;
    VideoReader &operator=(const VideoReader &) = delete;

    bool open(const QByteArray &mp4, QString *error);
    qint64 durationMs() const;
    QImage frameAt(qint64 ms, QSize fit, QString *error);

private:
    struct Impl;
    std::unique_ptr<Impl> d;
};
} // namespace studio
