#include "simulator.h"
#include "executable.h"
#include "appearance.h"
#include "exporter.h"
#include "firmware_build.h"
#include "wheel.h"
#include <QApplication>
#include <QDir>
#include <QFileInfo>
#include <QLabel>
#include <QMouseEvent>
#include <QPainter>
#include <QProgressBar>
#include <QPushButton>
#include <QScreen>
#include <QShortcut>
#include <QTime>
#include <QVBoxLayout>
#include <functional>
#ifdef Q_OS_WIN
#include <windows.h>
#endif

namespace studio {
class SimulatorSurface final : public QWidget {
public:
    QImage frame;
    std::function<void(QPoint, bool, bool)> send;
    std::function<void(QPoint, int)> wheel;
    bool pressed = false;
    QRect area() const {
        const QSize s = frame.size().scaled(size(), Qt::KeepAspectRatio);
        return QRect((width() - s.width()) / 2, (height() - s.height()) / 2, s.width(), s.height());
    }
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.fillRect(rect(), theme(palette().window().color().lightness() < 128).workspace);
        if (frame.isNull())
            return;
        p.setRenderHint(QPainter::SmoothPixmapTransform);
        p.drawImage(area(), frame);
    }
    QPoint devicePoint(QPointF point, const QRect &r) const {
        const auto pos = point - r.topLeft();
        return {qBound(-1, qFloor(pos.x() * frame.width() / r.width()), frame.width()),
                qBound(-1, qFloor(pos.y() * frame.height() / r.height()), frame.height())};
    }
    void pointer(QMouseEvent *e, bool down, bool motion = false) {
        if (frame.isNull())
            return;
        const auto r = area();
        if (r.isEmpty() || (!pressed && !r.contains(e->pos())))
            return;
        pressed = down;
        send(devicePoint(e->position(), r), down, motion);
    }
    void mousePressEvent(QMouseEvent *e) override {
        if (e->button() == Qt::LeftButton)
            pointer(e, true);
    }
    void mouseMoveEvent(QMouseEvent *e) override {
        if (pressed)
            pointer(e, true, true);
    }
    void mouseReleaseEvent(QMouseEvent *e) override {
        if (pressed && e->button() == Qt::LeftButton)
            pointer(e, false);
    }
    void wheelEvent(QWheelEvent *e) override {
        if (!pressed && !frame.isNull()) {
            const auto r = area();
            if (!r.isEmpty() && r.contains(e->position().toPoint())) {
                const int dy = wheelPixels(*e, double(r.height()) / frame.height());
                const auto p = devicePoint(e->position(), r);
                if (dy && frame.rect().contains(p)) {
                    wheel(p, dy);
                    e->accept();
                    return;
                }
            }
        }
        QWidget::wheelEvent(e);
    }
};

SimulatorWindow::SimulatorWindow(Document &source, QWidget *parent)
    : QWidget(parent, Qt::Window), project(source.hostProject()), revision(source.revision()),
      points(source.dataPoints()), events(eventNames(source.resolvedProject())), sample(source.sample()),
      screenSize(source.size()) {
    setObjectName("firmwareSimulator");
    setWindowTitle("独立模拟器  ·  LVGL " + source.version() + "  ·  " + QString::number(screenSize.width()) +
                   " × " + QString::number(screenSize.height()));
    applyAppearance(this);
    auto layout = new QVBoxLayout(this);
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(0);
    auto row = new QHBoxLayout;
    row->setContentsMargins(12, 8, 12, 8);
    row->setSpacing(8);
    layout->addLayout(row);
    auto action = [row](const QString &label, const QString &id) {
        auto button = new QPushButton(label);
        button->setObjectName(id);
        button->setEnabled(false);
        row->addWidget(button);
        return button;
    };
    back = action("后退", "firmwareBack");
    home = action("首页", "firmwareHome");
    pageLabel = new QLabel("正在准备模拟器");
    pageLabel->setTextFormat(Qt::PlainText);
    pageLabel->setObjectName("pageTitle");
    pageLabel->setAlignment(Qt::AlignCenter);
    pageLabel->setMinimumWidth(0);
    pageLabel->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    row->addWidget(pageLabel, 1);
    pause = action("暂停", "firmwarePause");
    pause->setShortcut(Qt::Key_F5);
    auto full = action("全屏", "firmwareFull");
    full->setEnabled(true);
    full->setShortcut(Qt::Key_F11);
    connect(full, &QPushButton::clicked, this, [this, full] {
        if (isFullScreen()) {
            showNormal();
            full->setText("全屏");
        } else {
            showFullScreen();
            full->setText("退出全屏");
        }
    });
    connect(new QShortcut(Qt::Key_Escape, this), &QShortcut::activated, this, [this, full] {
        if (isFullScreen())
            full->click();
    });
    connect(back, &QPushButton::clicked, this, [this] { enqueue("back"); });
    connect(home, &QPushButton::clicked, this, [this] { enqueue("root"); });
    connect(pause, &QPushButton::clicked, this, &SimulatorWindow::togglePause);
    message = new QLabel("正在从当前工程生成固件代码…");
    message->setAlignment(Qt::AlignCenter);
    message->setTextFormat(Qt::PlainText);
    message->setTextInteractionFlags(Qt::TextSelectableByMouse);
    message->setMargin(16);
    message->setWordWrap(true);
    layout->addWidget(message, 1);
    surface = new SimulatorSurface;
    surface->setObjectName("firmwareSurface");
    surface->hide();
    surface->send = [this](QPoint p, bool down, bool motion) {
        if (down && !motion && !animated && !inputAnimating)
            elapsed.restart();
        enqueue("pointer " + QByteArray::number(p.x()) + " " + QByteArray::number(p.y()) +
                    (down ? " 1" : " 0"),
                motion);
    };
    surface->wheel = [this](QPoint p, int dy) {
        const auto prefix = "wheel " + QByteArray::number(p.x()) + " " + QByteArray::number(p.y()) + " ";
        if (!commands.isEmpty() && commands.last().startsWith(prefix) &&
            canMergeWheel(commands.last().mid(prefix.size()).toInt(), dy))
            dy += commands.takeLast().mid(prefix.size()).toInt();
        enqueue(prefix + QByteArray::number(qBound(-4096, dy, 4096)));
    };
    layout->addWidget(surface, 1);
    progress = new QProgressBar;
    progress->setFixedHeight(4);
    progress->setRange(0, 0);
    progress->setTextVisible(false);
    layout->addWidget(progress);
    state = new QLabel("独立编译中，编辑器可以继续使用");
    state->setMargin(8);
    state->setObjectName("simStatus");
    state->setTextFormat(Qt::PlainText);
    layout->addWidget(state);
    // Keep the last report across animation ticks, navigation and pauses.
    // Reserve the row up front so a click never changes the canvas size.
    lastEvent = new QLabel("最近事件    尚未触发", this);
    lastEvent->setObjectName("simEvent");
    lastEvent->setProperty("muted", true);
    lastEvent->setTextFormat(Qt::PlainText);
    lastEvent->setMargin(6);
    lastEvent->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    lastEvent->setTextInteractionFlags(Qt::TextSelectableByMouse);
    lastEvent->setVisible(!events.isEmpty());
    layout->addWidget(lastEvent);
    setMinimumSize(430, 260);
    // Album pages already supply their own title. Use a single line of host
    // controls and reserve the same progress strip for stills and movies so
    // changing pages never causes a native-sized frame to be resampled.
    const int barHeight = row->sizeHint().height() + progress->height();
    const int footer = (project["example"] == "album" ? 0 : state->sizeHint().height()) +
                       (events.isEmpty() ? 0 : lastEvent->sizeHint().height());
    resize((screenSize.expandedTo({580, 380}) + QSize(0, barHeight + footer))
               .boundedTo(screen()->availableSize() - QSize(40, 80)));
    connect(&source, &Document::sampleChanged, this, [this, &source] {
        if (!matches(source))
            return;
        sample = source.sample();
        if (ready() && !paused)
            sendSample();
    });
    deadline.setSingleShot(true);
    connect(&deadline, &QTimer::timeout, this,
            [this] { fail(ready() ? "固件运行超时。" : "生成或编译模拟器超时。"); });
    connect(&video, &VideoPlayback::failed, this, [this](QString why) {
        state->setText(why);
        state->show();
    });
    connect(&video, &VideoPlayback::frameReady, this, &SimulatorWindow::pump);
    tick.setInterval(30);
    tick.setTimerType(Qt::PreciseTimer);
    connect(&tick, &QTimer::timeout, this, &SimulatorWindow::pump);
    connect(&runner, &QProcess::readyReadStandardOutput, this, &SimulatorWindow::receive);
    connect(&compiler, &QProcess::errorOccurred, this,
            [this] { fail("无法运行本地编译器。" + compiler.errorString()); });
    connect(&compiler, &QProcess::finished, this, [this](int code, QProcess::ExitStatus result) {
        if (failed)
            return;
        if (code || result != QProcess::NormalExit) {
            fail("固件编译失败，请检查代码和本地工具链。\n" +
                 QString::fromLocal8Bit(compiler.readAllStandardError()).left(600));
            return;
        }
        boot();
    });
    connect(&runner, &QProcess::started, this, [this] {
        elapsed.start();
        sendSample();
    });
    connect(&runner, &QProcess::errorOccurred, this,
            [this] { fail("固件进程无法运行。" + runner.errorString()); });
    connect(&runner, &QProcess::finished, this, [this](int code) {
        if (!failed)
            fail(QString("固件进程已退出（%1）。\n").arg(code) +
                 QString::fromLocal8Bit(runner.readAllStandardError()).left(500));
    });
}
SimulatorWindow::~SimulatorWindow() {
    tick.stop();
    deadline.stop();
    video.clear();
    compiler.disconnect(this);
    runner.disconnect(this);
#ifdef Q_OS_WIN
    if (job)
        CloseHandle(job);
#endif
    for (auto p : {&runner, &compiler})
        if (p->state() != QProcess::NotRunning) {
            p->kill();
            p->waitForFinished(2000);
        }
    generator.waitForDone();
}
bool SimulatorWindow::matches(const Document &source) const {
    return !failed && source.revision() == revision;
}
QString SimulatorWindow::pageId() const {
    return page < 0 ? QString() : project["pages"].toArray().at(page).toObject()["id"].toString();
}
QImage SimulatorWindow::image() const {
    return surface->frame;
}
void SimulatorWindow::fail(const QString &what) {
    if (failed)
        return;
    failed = true;
    tick.stop();
    deadline.stop();
    video.clear();
#ifdef Q_OS_WIN
    if (job) {
        CloseHandle(job);
        job = nullptr;
    }
#endif
    if (compiler.state() != QProcess::NotRunning)
        compiler.kill();
    if (runner.state() != QProcess::NotRunning)
        runner.kill();
    pageLabel->setText("无法运行");
    surface->hide();
    progress->hide();
    message->setText(what);
    message->show();
    for (auto button : {back, home, pause})
        button->setEnabled(false);
    state->setText("修复后可从编辑器重新启动独立模拟器");
    state->show();
    lastEvent->hide();
    emit error(what);
}
void SimulatorWindow::start() {
    if (workspace)
        return;
    workspace = std::make_shared<QTemporaryDir>(QDir::temp().filePath("lvgl-simulator-XXXXXX"));
    if (!workspace->isValid()) {
        fail("无法创建模拟器临时目录。");
        return;
    }
    deadline.start(360000);
    const auto font = QApplication::applicationDirPath() + "/fonts/SourceHanSansSC-Regular.otf";
    generator.start([this, dir = workspace, copy = project, font] {
        QString why;
        const bool ok = exportSimulatorFirmware(copy, dir->filePath("output"), &why, font);
        QMetaObject::invokeMethod(
            this,
            [this, ok, why] {
                if (failed)
                    return;
                if (!ok) {
                    fail("固件生成失败。" + why);
                    return;
                }
                compile();
            },
            Qt::QueuedConnection);
    });
}
void SimulatorWindow::compile() {
    QString gcc, why;
    QStringList args;
    if (!firmwareBuild(project["lvgl"].toString(), workspace->path(), true, &gcc, &args, &why)) {
        fail(why);
        return;
    }
    message->setText("正在按清单编译并链接 LVGL " + project["lvgl"].toString() + "…");
    auto env = QProcessEnvironment::systemEnvironment();
    env.insert("PATH", QDir::toNativeSeparators(QFileInfo(gcc).absolutePath()) + QDir::listSeparator() +
                           env.value("PATH"));
    for (auto key : {"TMP", "TEMP", "TMPDIR"})
        env.insert(key, ".");
    compiler.setProcessEnvironment(env);
    compiler.setWorkingDirectory(workspace->path());
#ifdef Q_OS_WIN
    job = CreateJobObjectW(nullptr, nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        fail("无法创建编译进程组。");
        return;
    }
    connect(&compiler, &QProcess::started, this, [this] {
        auto handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, FALSE, DWORD(compiler.processId()));
        const bool ok = handle && AssignProcessToJobObject(job, handle);
        if (handle)
            CloseHandle(handle);
        if (!ok)
            fail("无法管理编译进程组。");
    });
#endif
    compiler.start(gcc, args);
}
void SimulatorWindow::boot() {
    message->setText("正在启动生成的固件…");
    runner.setWorkingDirectory(workspace->path());
    runner.start(workspace->filePath(executableName("simulator")), QStringList{});
}
void SimulatorWindow::sendSample() {
    auto bit = [](std::optional<bool> v) {
        return QByteArray::number(v ? int(*v) : -1);
    };
    enqueue("sample " + QByteArray::number(sample.temperature) + " " + bit(sample.alarm) + " " +
            bit(sample.door));
    // The data points of the project, by firmware ID. One the device has
    // not sent, or one that no longer fits, is left as the firmware has it.
    for (int id = 0; id < points.size(); ++id) {
        const auto &point = points.at(id);
        const auto value = acceptedValue(point, sample.custom.value(point.id));
        if (point.builtin || value.isUndefined() || sent.value(point.id) == value)
            continue;
        sent[point.id] = value;
        const auto text = value.toString().toUtf8().toHex();
        enqueue(point.type == "text"
                    ? "text " + QByteArray::number(id) + " " + (text.isEmpty() ? QByteArray("-") : text)
                    : "data " + QByteArray::number(id) + " " + QByteArray::number(qint64(value.toDouble())));
    }
}
void SimulatorWindow::enqueue(QByteArray command, bool movement) {
    if (failed || paused)
        return;
    if (movement && moving && !commands.isEmpty())
        commands.last() = command;
    else
        commands.enqueue(command);
    moving = movement;
    pump();
}
void SimulatorWindow::pump() {
    if (failed || paused || waiting || runner.state() != QProcess::Running)
        return;
    QByteArray command, payload;
    if (!commands.isEmpty())
        command = commands.dequeue();
    else if (token && !(payload = video.takePixels(&position)).isEmpty()) {
        command = "video " + QByteArray::number(token) + " " + QByteArray::number(payload.size());
    } else if (elapsed.isValid() && elapsed.elapsed() >= 24 &&
               (animated || inputAnimating || surface->pressed)) {
        command = "tick " + QByteArray::number(qMin<qint64>(3600000, elapsed.restart()));
    } else
        return;
    waiting = true;
    deadline.start(15000);
    command += '\n';
    if (runner.write(command) != command.size() ||
        (!payload.isEmpty() && runner.write(payload) != payload.size()))
        fail("无法向固件进程发送数据。");
}
void SimulatorWindow::receive() {
    input += runner.readAllStandardOutput();
    const int length = screenSize.width() * screenSize.height() * 4;
    const auto split = input.indexOf('\n');
    if ((split < 0 && input.size() > 200) || split > 200 || input.size() > length + 201 || !waiting) {
        fail("固件返回了无效的画面数据。");
        return;
    }
    if (split < 0 || input.size() < split + 1 + length)
        return;
    const auto fields = input.left(split).split(' ');
    if ((fields.size() != 11 && !(fields.size() == 12 && fields.last() == "1")) ||
        fields.first() != "FRAME" || fields[1].toInt() != length || input.size() != split + 1 + length) {
        fail("固件画面尺寸不匹配。");
        return;
    }
    deadline.stop();
    waiting = false;
    auto bytes = std::move(input);
    input.clear();
    display(fields, QByteArray::fromRawData(bytes.constData() + split + 1, length));
    pump();
}
void SimulatorWindow::display(const QList<QByteArray> &fields, const QByteArray &bytes) {
    const auto pages = project["pages"].toArray();
    const int next = fields[2].toInt(), depth = fields[3].toInt();
    if (next < 0 || next >= pages.size() || depth < 1) {
        fail("固件返回了无效页码。");
        return;
    }
    inputAnimating = fields.size() == 12;
    // What the user did since the last frame, as the application would get it.
    const int event = fields[8].toInt();
    if (event >= 0 && event < events.size()) {
        lastEvent->setText(QString("最近事件    STUDIO_EVENT_%1    值 %2%3")
                               .arg(events.at(event).toUpper(), QString::fromLatin1(fields[9]),
                                    fields[10] == "1" ? "    拖动中" : ""));
        lastEvent->setToolTip(lastEvent->text());
    }
    surface->frame = QImage(reinterpret_cast<const uchar *>(bytes.constData()), screenSize.width(),
                            screenSize.height(), screenSize.width() * 4, QImage::Format_RGBA8888)
                         .copy();
    if (page != next || depth != stack) {
        page = next;
        stack = depth;
        elapsed.restart();
        const auto current = pages.at(page).toObject();
        const QString name = current["name"].toString().trimmed();
        if (project["example"] == "album")
            state->hide();
        else
            pageLabel->setText(name);
        pageLabel->setToolTip(name);
        setWindowTitle(name + "  ·  独立模拟器  ·  LVGL " + project["lvgl"].toString());
        message->hide();
        surface->show();
        pause->setEnabled(true);
        back->setEnabled(!paused && stack > 1);
        home->setEnabled(!paused);
        // Album pages have static navigation except on animated details.
        // Other projects may include a spinner, slider, keyboard or LVGL timer.
        animated = project["example"] != "album";
        for (auto value : current["widgets"].toArray()) {
            const auto item = value.toObject();
            if (!item["frames"].toArray().isEmpty() || item["type"] == "spinner")
                animated = true;
        }
        if (!paused)
            tick.start();
    }
    const quint32 nextToken = fields[4].toUInt();
    if (token != nextToken || progress->maximum() == 0) {
        token = nextToken;
        position = 0;
        if (token) {
            video.bindClip(project, QString::fromLatin1(fields[5]), {fields[6].toInt(), fields[7].toInt()},
                           token, pageId(), "display");
            if (!video.duration()) {
                fail("未找到视频资源，请检查工程。");
                return;
            }
            if (!paused)
                video.play();
        } else
            video.clear();
        progress->setRange(0, qMax(1, int(video.duration())));
        progress->setValue(0);
        progress->setVisible(token != 0 || project["example"] == "album");
    }
    QString detail =
        QString("第 %1 层    ·    %2 × %3").arg(stack).arg(screenSize.width()).arg(screenSize.height());
    if (token) {
        const auto format = video.duration() >= 3600000 ? "hh:mm:ss" : "mm:ss";
        progress->setValue(int(position));
        if (project["example"] == "album")
            detail = "静音    ";
        else
            detail += "    ·    静音    ";
        detail += QTime::fromMSecsSinceStartOfDay(int(position)).toString(format) + " / " +
                  QTime::fromMSecsSinceStartOfDay(int(video.duration())).toString(format);
    }
    auto status = project["example"] == "album" ? pageLabel : state;
    status->setText(paused ? "已暂停，按 F5 继续" : detail);
    surface->update();
    emit presented();
}
void SimulatorWindow::togglePause() {
    if (!ready())
        return;
    if (!paused && surface->pressed) {
        surface->pressed = false;
        enqueue("pointer -1 -1 0");
    }
    paused = !paused;
    back->setEnabled(!paused && stack > 1);
    home->setEnabled(!paused);
    pause->setText(paused ? "继续" : "暂停");
    pause->setShortcut(Qt::Key_F5);
    surface->setEnabled(!paused);
    if (paused) {
        tick.stop();
        video.suspend();
        (project["example"] == "album" ? pageLabel : state)->setText("已暂停，按 F5 继续");
    } else {
        elapsed.restart();
        tick.start();
        video.play();
        sendSample();
    }
}
} // namespace studio
