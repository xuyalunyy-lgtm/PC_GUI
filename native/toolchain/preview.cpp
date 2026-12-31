#include "preview.h"
#include "wheel.h"
#include "executable.h"
#include "../export/firmware_assets.h"
#include <QCoreApplication>
#include <QDir>
#include <QJsonDocument>
#include <QTime>
#include <QUuid>

namespace studio {
static QPoint boundedPointer(QPoint pos, QSize size) {
    // A drag can leave the canvas by thousands of device pixels at 10% zoom.
    // Keep a one-pixel outside sentinel so a release still cancels the click.
    return {qBound(-1, pos.x(), size.width()), qBound(-1, pos.y(), size.height())};
}
Preview::Preview(Document &doc, const QString &directory, QObject *parent)
    : QObject(parent), model(doc), dir(directory) {
    watchdog.setSingleShot(true);
    retry.setSingleShot(true);
    animation.setInterval(33);
    animation.setTimerType(Qt::PreciseTimer);
    connect(&video, &VideoPlayback::frameReady, this, &Preview::pump);
    connect(&video, &VideoPlayback::failed, this, [this](const QString &error) {
        qWarning().noquote() << error;
        info = "视频播放失败，请检查编码格式和视频文件";
        emit updated();
        emit fault(info);
    });
    connect(&animation, &QTimer::timeout, this, [this] {
        // At most one tick can be due, even if a large frame is still in flight.
        tickDue = true;
        pump();
    });
    connect(&retry, &QTimer::timeout, this, &Preview::launch);
    connect(&watchdog, &QTimer::timeout, this, [this] { fail("预览进程响应超时"); });
    connect(&doc, &Document::resetView, this, &Preview::refresh);
    connect(&doc, &Document::sampleChanged, this, [this] {
        // Same scene. A pending release must reach the worker even during a data refresh.
        if (model.mode() != Document::Design) {
            needRender = true;
            pump();
        }
    });
    connect(&doc, &Document::modeChanged, this, [this] {
        if (model.mode() == Document::Paused)
            refresh();
    });
}
Preview::~Preview() {
    stopWorker();
}
void Preview::setAnimationEnabled(bool enabled) {
    animationEnabled = enabled;
    if (!enabled)
        video.clear();
    updateClock();
}
void Preview::resetClock() {
    animation.stop();
    tickDue = false;
    elapsed.invalidate();
}
void Preview::updateClock() {
    if (!animationEnabled || !valid || model.mode() != Document::Running ||
        (!pointerDown && !context["animating"].toBool())) {
        if (animation.isActive())
            resetClock();
    } else if (!animation.isActive()) {
        elapsed.start();
        animation.start();
    }
}
void Preview::stopWorker() {
    video.clear();
    resetClock();
    pointerDown = false;
    retry.stop();
    watchdog.stop();
    if (worker) {
        auto old = worker;
        worker = nullptr;
        old->disconnect(this);
        if (old->state() != QProcess::NotRunning) {
            old->kill();
            old->waitForFinished(1200);
        }
        old->deleteLater();
    }
    valid = false;
    online = false;
    input.clear();
    inFlight = {};
    buffer.clear();
    rawRgba = false;
    bodyOffset = 0;
    header = {};
}
void Preview::restart() {
    failures = 0;
    launch();
}
void Preview::launch() {
    stopWorker();
    generation = model.generation();
    activeVersion = model.version();
    session = QUuid::createUuid().toString(QUuid::WithoutBraces);
    info = "正在连接 LVGL " + activeVersion;
    needRender = true;
    emit updated();
    const auto path = QDir(dir).filePath(previewName(activeVersion));
    worker = new QProcess(this);
    connect(worker, &QProcess::errorOccurred, this, [this](QProcess::ProcessError) {
        if (worker) {
            qWarning().noquote() << worker->errorString();
            fail("无法启动或连接预览进程");
        }
    });
    connect(worker, &QProcess::finished, this, [this](int, QProcess::ExitStatus) { fail("预览已退出"); });
    connect(worker, &QProcess::readyReadStandardOutput, this, &Preview::read);
    connect(worker, &QProcess::readyReadStandardError, this, [this] {
        if (worker)
            qWarning().noquote() << worker->readAllStandardError().trimmed();
    });
    connect(worker, &QProcess::started, this, &Preview::pump);
    watchdog.start(12000);
    worker->start(path, QStringList{});
}
void Preview::fail(const QString &reason) {
    stopWorker();
    info = reason;
    if (failures++ == 0) {
        info += "，正在自动重连";
        retry.start(300);
    } else
        info += "，请重试";
    emit updated();
    emit fault(info);
}
void Preview::refresh() {
    video.suspend();
    resetClock();
    pointerDown = false;
    ++frameToken;
    valid = false;
    needRender = true;
    resetPointer = true;
    input.clear();
    if (generation != model.generation() || activeVersion != model.version()) {
        restart();
        return;
    }
    info = "正在绘制 " + model.page()["name"].toString().trimmed();
    emit updated();
    pump();
}
void Preview::pointer(QPoint pos, bool pressed) {
    if (!valid || model.mode() != Document::Running)
        return;
    if (!pressed && !pointerDown)
        return;
    pointerDown = pressed;
    pos = boundedPointer(pos, model.size());
    input.enqueue(QJsonObject{{"op", "pointer"}, {"pressed", pressed}, {"x", pos.x()}, {"y", pos.y()}});
    pump();
}
void Preview::pointerMove(QPoint pos) {
    if (!pointerDown || !valid || model.mode() != Document::Running)
        return;
    pos = boundedPointer(pos, model.size());
    // Collapse unsent motion, never a press or release. The final move remains
    // ahead of the release so the slider sees its actual destination.
    QJsonObject move{{"op", "pointer"}, {"pressed", true}, {"motion", true}, {"x", pos.x()}, {"y", pos.y()}};
    if (!input.isEmpty() && input.last().value("motion").toBool())
        input.last() = move;
    else
        input.enqueue(move);
    pump();
}
void Preview::wheel(QPoint pos, int dy) {
    if (!valid || pointerDown || model.mode() != Document::Running || !dy ||
        !QRect(QPoint(), model.size()).contains(pos))
        return;
    // Fold high-rate touchpad deltas at the same location, preserving their sum.
    if (!input.isEmpty() && input.last()["op"] == "wheel" && input.last()["x"] == pos.x() &&
        input.last()["y"] == pos.y() && canMergeWheel(input.last()["dy"].toInt(), dy))
        dy += input.takeLast()["dy"].toInt();
    input.enqueue({{"op", "wheel"}, {"x", pos.x()}, {"y", pos.y()}, {"dy", qBound(-4096, dy, 4096)}});
    pump();
}
void Preview::pump() {
    if (!worker || worker->state() != QProcess::Running || !inFlight.isEmpty())
        return;
    QJsonObject req;
    QByteArray payload;
    if (!online)
        req = {{"op", "hello"}, {"rawRgba", true}};
    else if (!input.isEmpty()) {
        req = input.dequeue();
        req.remove("motion");
    } else if (needRender) {
        needRender = false;
        auto widgets = model.renderList();
        if (animationEnabled) {
            video.bind(model, widgets);
            if (resetPointer && !video.still().isEmpty()) {
                for (int i = 0; i < widgets.size(); ++i) {
                    auto item = widgets.at(i).toObject();
                    if (item.value("id") != video.target())
                        continue;
                    item["pixels"] = QString::fromLatin1(video.still().toBase64());
                    widgets[i] = item;
                    break;
                }
            }
        }
        req = {{"op", "render"},
               {"width", model.size().width()},
               {"height", model.size().height()},
               {"bg", model.page()["bg"]},
               {"widgets", widgets},
               {"resetPointer", resetPointer},
               // Semi-transparent pixels blend differently from RGB565 + A8.
               {"alpha565", firmware::imageFormat(model.shownProject()).alpha == firmware::Pixels::Rgb565A8},
               // Glyphs are drawn with the levels the export stores.
               {"fontBpp", firmware::glyphBits(model.shownProject())},
               {"fontPath", QDir(dir).filePath("fonts/SourceHanSansSC-Regular.otf")}};
        resetPointer = false;
    } else if (tickDue && animation.isActive() && model.mode() == Document::Running) {
        tickDue = false;
        req = {{"op", "tick"}, {"ms", int(qBound(qint64(1), elapsed.restart(), qint64(250)))}};
    } else if (rawRgba) {
        qint64 position;
        payload = video.takePixels(&position);
        if (payload.isEmpty())
            return;
        if (payload.size() > 2047 * 2047 * 4 || payload.size() % 4) {
            fail("视频帧尺寸错误");
            return;
        }
        req = {{"op", "video"},
               {"id", video.target()},
               {"rgbaBytes", int(payload.size())},
               {"positionMs", position}};
    } else {
        req = video.takeFrame();
        if (req.isEmpty())
            return;
    }
    req["session"] = session;
    req["revision"] = qint64(model.revision());
    req["page"] = model.pageId();
    req["seq"] = qint64(++seq);
    inFlight = req;
    sentToken = frameToken;
    sentBytes = model.size().width() * model.size().height() * 4;
    const QByteArray bytes = QJsonDocument(req).toJson(QJsonDocument::Compact) + '\n';
    watchdog.start(12000);
    if (bytes.size() > 128 * 1024 * 1024) {
        fail("预览页面数据过大，请减少本页素材");
        return;
    }
    if (worker->write(bytes) != bytes.size() ||
        (!payload.isEmpty() && worker->write(payload) != payload.size()))
        fail("预览写入失败");
}
void Preview::read() {
    if (!worker)
        return;
    const auto start = buffer.size();
    buffer += worker->readAllStandardOutput();
    // Only one request can be in flight. Do not interpret LF bytes inside
    // the raw frame as JSON, even after a page switch or display resize.
    if (inFlight.isEmpty() || buffer.size() > 32 * 1024 * 1024) {
        fail("预览响应异常或过大");
        return;
    }
    if (!bodyOffset) {
        const auto end = buffer.indexOf('\n', start);
        const auto limit = rawRgba ? 64 * 1024 : 32 * 1024 * 1024;
        if (end > limit || (end < 0 && buffer.size() > limit)) {
            fail("预览响应头过大");
            return;
        }
        if (end < 0)
            return;
        bodyOffset = end + 1;
        header = QJsonDocument::fromJson(QByteArray::fromRawData(buffer.constData(), end)).object();
    }
    const int bytes = rawRgba && header["ok"].toBool() ? sentBytes : 0;
    if (header.value("rgbaBytes").toInt(0) != bytes || buffer.size() > bodyOffset + bytes) {
        fail("预览帧尺寸错误");
        return;
    }
    if (buffer.size() < bodyOffset + bytes)
        return;
    auto reply = std::move(header);
    auto packet = std::move(buffer);
    const auto offset = bodyOffset;
    bodyOffset = 0;
    accept(reply, QByteArray::fromRawData(packet.constData() + offset, bytes));
}
void Preview::accept(const QJsonObject &res, QByteArray raw) {
    watchdog.stop();
    const auto req = inFlight;
    inFlight = {};
    for (auto key : {"session", "revision", "page", "seq", "op"}) {
        if (res[key] != req[key]) {
            fail("预览会话或版本不匹配");
            return;
        }
    }
    if (res["version"].toString() != activeVersion || res["depth"].toInt() != 16) {
        fail("LVGL 版本或色深不匹配");
        return;
    }
    if (req["op"] != "hello" && sentToken != frameToken) {
        pump();
        return;
    }
    if (!res["ok"].toBool()) {
        const auto detail = res["error"].toString();
        qWarning().noquote() << "Preview" << activeVersion << req["op"].toString() << detail;
        if (detail.contains("font", Qt::CaseInsensitive))
            fail("预览字体加载失败，请检查随附字库");
        else if (req["op"] == "video")
            fail("预览无法更新视频帧，请检查目标图片和尺寸");
        else if (detail.contains("image", Qt::CaseInsensitive))
            fail("预览图片数据无效或过大，请检查素材");
        else
            fail("无法绘制当前预览，请检查页面和控件设置");
        return;
    }
    if (req["op"] == "hello") {
        rawRgba = res["rawRgba"].toBool();
        online = true;
        pump();
        return;
    }
    if (sentToken == frameToken && req["page"].toString() == model.pageId() &&
        req["revision"].toInteger() == qint64(model.revision())) {
        const QSize size = model.size();
        if (!rawRgba)
            raw = QByteArray::fromBase64(res["rgba"].toString().toLatin1(),
                                         QByteArray::AbortOnBase64DecodingErrors);
        if (raw.size() != size.width() * size.height() * 4) {
            fail("预览帧尺寸错误");
            return;
        }
        frame = QImage(reinterpret_cast<const uchar *>(raw.constData()), size.width(), size.height(),
                       size.width() * 4, QImage::Format_RGBA8888)
                    .copy();
        context = res;
        context.remove("rgba");
        context.remove("rgbaBytes");
        valid = true;
        failures = 0;
        info = "LVGL " + activeVersion + "  ·  RGB565";
        if (req["op"] == "render" && model.mode() == Document::Running && animationEnabled)
            video.play();
        if (req["op"] == "video") {
            const auto position = req["positionMs"].toInteger();
            context["videoMs"] = position;
            const auto fmt = video.duration() >= 3600000 ? "hh:mm:ss" : "mm:ss";
            info += "   " + QTime::fromMSecsSinceStartOfDay(int(position)).toString(fmt) + " / " +
                    QTime::fromMSecsSinceStartOfDay(int(video.duration())).toString(fmt);
        }
        updateClock();
        emit updated();
        emit presented();
        const auto id = res["clicked"].toString();
        if (!id.isEmpty() && req["op"] == "pointer" && !req["pressed"].toBool())
            model.click(id);
    }
    pump();
}
} // namespace studio
