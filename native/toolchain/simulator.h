#pragma once
#include "document.h"
#include "video_playback.h"
#include <QImage>
#include <QProcess>
#include <QQueue>
#include <QTemporaryDir>
#include <QThreadPool>
#include <QWidget>
#include <memory>

class QLabel;
class QPushButton;
class QProgressBar;
namespace studio {
class SimulatorSurface;

// The only source of screen pixels, navigation and hit testing is the compiled
// firmware process. The editor supplies the display, pointer and media ports.
class SimulatorWindow final : public QWidget {
    Q_OBJECT
public:
    explicit SimulatorWindow(Document &source, QWidget *parent = nullptr);
    ~SimulatorWindow() override;
    void start();
    QString pageId() const;
    int depth() const { return stack; }
    QImage image() const;
    bool ready() const { return page >= 0 && !failed; }
    bool matches(const Document &source) const;
signals:
    void error(QString message);
    void presented();

private:
    void compile();
    void boot();
    void fail(const QString &what);
    void enqueue(QByteArray command, bool movement = false);
    void sendSample();
    void pump();
    void receive();
    void display(const QList<QByteArray> &fields, const QByteArray &bytes);
    void togglePause();
    const QJsonObject project;
    const quint64 revision;
    // In the order of the firmware IDs.
    const QList<DataPoint> points;
    const QStringList events;
    // The data point values the firmware has, to send only what changed.
    QJsonObject sent;
    Sample sample;
    QSize screenSize;
    std::shared_ptr<QTemporaryDir> workspace;
    QThreadPool generator;
    QProcess compiler, runner;
    void *job = nullptr;
    QTimer deadline, tick;
    QElapsedTimer elapsed;
    SimulatorSurface *surface;
    QLabel *pageLabel, *state, *lastEvent, *message;
    QProgressBar *progress;
    QPushButton *back, *home, *pause;
    VideoPlayback video;
    QQueue<QByteArray> commands;
    QByteArray input;
    quint32 token = 0;
    qint64 position = 0;
    int page = -1, stack = 0;
    bool failed = false, paused = false, waiting = false, moving = false, animated = false;
    bool inputAnimating = false;
};
} // namespace studio
