#pragma once
#include "document.h"
#include "video_playback.h"
#include <QElapsedTimer>
#include <QImage>
#include <QProcess>
#include <QQueue>
#include <QTimer>

namespace studio {
class Preview : public QObject {
    Q_OBJECT
public:
    explicit Preview(Document &doc, const QString &directory, QObject *parent = nullptr);
    ~Preview() override;
    void refresh();
    void restart();
    void pointer(QPoint pos, bool pressed);
    void pointerMove(QPoint pos);
    void wheel(QPoint pos, int dy);
    void setAnimationEnabled(bool enabled);
    bool ready() const { return valid; }
    const QImage &image() const { return frame; }
    QString status() const { return info; }
    QString version() const { return activeVersion; }
    QJsonObject frameContext() const { return context; }
    qint64 pid() const { return worker ? worker->processId() : 0; }
signals:
    void updated();
    void presented();
    void fault(QString error);

private:
    void stopWorker();
    void launch();
    void fail(const QString &reason);
    void pump();
    void read();
    void accept(const QJsonObject &response, QByteArray pixels);
    void updateClock();
    void resetClock();
    Document &model;
    VideoPlayback video;
    QString dir, activeVersion, session, info;
    QProcess *worker = nullptr;
    quint64 generation = 0, seq = 0, frameToken = 0, sentToken = 0;
    bool valid = false, online = false, needRender = false, resetPointer = true;
    int failures = 0;
    QImage frame;
    QTimer watchdog, retry, animation;
    QElapsedTimer elapsed;
    bool animationEnabled = true, tickDue = false, pointerDown = false;
    QByteArray buffer;
    bool rawRgba = false;
    int sentBytes = 0;
    qsizetype bodyOffset = 0;
    QJsonObject header;
    QJsonObject inFlight, context;
    QQueue<QJsonObject> input;
};
} // namespace studio
