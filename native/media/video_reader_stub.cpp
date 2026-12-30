#include "video_reader.h"

namespace studio {
struct VideoReader::Impl {};
VideoReader::VideoReader() = default;
VideoReader::~VideoReader() = default;
bool VideoReader::open(const QByteArray &, QString *error) {
    if (error)
        *error = QStringLiteral("本平台未提供 MP4 解码器，请使用 Windows 版播放。");
    return false;
}
qint64 VideoReader::durationMs() const {
    return 0;
}
QImage VideoReader::frameAt(qint64, QSize, QString *error) {
    if (error)
        *error = QStringLiteral("本平台未提供 MP4 解码器。");
    return {};
}
} // namespace studio
