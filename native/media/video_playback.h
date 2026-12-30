#pragma once
#include <QElapsedTimer>
#include <QJsonObject>
#include <QThread>
#include <QTimer>
#include <QSize>

namespace studio {
class Document;

// One stream per visible page. Decoding stays off the GUI thread. At most
// one request is outstanding, and the preview only keeps the latest result.
class VideoPlayback final : public QObject {
    Q_OBJECT
public:
    VideoPlayback();
    ~VideoPlayback() override;
    void suspend();
    void clear();
    void bind(const Document &doc, const QJsonArray &widgets);
    void bindClip(const QJsonObject &project, const QString &key, QSize target, quint64 instance,
                  const QString &pageId, const QString &widgetId);
    void play();
    QJsonObject takeFrame();
    const QString &target() const { return widget; }
    QByteArray takePixels(qint64 *position);
    const QByteArray &still() const { return latest; }
    qint64 duration() const { return length; }
signals:
    void frameReady();
    void failed(const QString &reason);

private:
    void requestFrame();
    class Decoder;
    Decoder *decoder = nullptr;
    QThread thread;
    QTimer timer;
    QElapsedTimer clock;
    QString widget, clip, page;
    QByteArray latest;
    QJsonValue source;
    QSize size;
    quint64 generation = 0, serial = 0;
    qint64 offset = 0, length = 0;
    qint64 pending = -1;
    bool busy = false, broken = false;
};
} // namespace studio
