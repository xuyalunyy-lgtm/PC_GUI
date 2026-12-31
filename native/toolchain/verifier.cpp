#include "verifier.h"
#include "executable.h"
#include "exporter.h"
#include "firmware_build.h"
#include <QCoreApplication>
#include <QDir>
#include <QFileInfo>
#include <QPointer>
#include <QSignalBlocker>
#include <cstring>
#ifdef Q_OS_WIN
#include <windows.h>
#endif

namespace studio {
namespace {
QString boolean(std::optional<bool> value) {
    return value ? (*value ? "1" : "0") : "-";
}

// Each page starts a fresh firmware instance. Replay the immutable sample over
// stdin, outside the exported files and without the Windows command-line limit.
QByteArray pageInputs(const Document &snapshot) {
    QByteArray records;
    int count = 0;
    const auto &points = snapshot.dataPoints();
    for (int id = 0; id < points.size(); ++id) {
        const auto &point = points.at(id);
        if (point.builtin)
            continue;
        const auto value = snapshot.dataValue(point);
        if (value.isUndefined())
            continue;
        ++count;
        if (value.isString()) {
            const auto text = value.toString().toUtf8();
            const auto size = text.size() + 1; // includes NUL, even for empty text
            // IDs are 0..254. Prefix a long record with 255 and use a
            // little-endian 16-bit length. All short records stay unchanged.
            if (size > 255)
                records += char(255);
            records += char(id);
            records += char(size & 255);
            if (size > 255)
                records += char(size >> 8);
            records += text;
            records += '\0';
        } else {
            const qint32 number = value.toInt();
            records += char(id);
            records += '\0'; // native int32_t, both processes run on this host
            records.append(reinterpret_cast<const char *>(&number), sizeof number);
        }
    }
    return count ? " " + QByteArray::number(count) + '\n' + records : QByteArray("\n");
}

// Keep these messages in sync with native/firmware/hosts/verify_main.c.
QString runnerError(int code) {
    switch (code) {
    case 1:
        return "核对程序参数无效";
    case 2:
        return "显示缓冲区或 LVGL 显示设备创建失败";
    case 3:
        return "无法创建固件起始页";
    case 4:
        return "模拟输入或页面切换失败";
    case 5:
        return "未绘制首帧或无法传回图像数据";
    default:
        return "独立固件程序运行失败";
    }
}
} // namespace

Verifier::Verifier(QObject *parent) : QObject(parent) {
    generator.setMaxThreadCount(1);
    timeout.setSingleShot(true);
    connect(&timeout, &QTimer::timeout, this, [this] {
        QString waiting;
        if (preview && pageIndex < pageCount) {
            if (reference.isNull())
                waiting += " 未收到预览画面。";
            if (frame.size() < header.size() + snapshot->size().width() * snapshot->size().height() * 4)
                waiting += QString(" 已收到独立固件程序的 %1 字节。").arg(frame.size());
        }
        finish(false,
               phase + QString("超时（%1 秒），已停止核对。").arg(timeout.interval() / 1000) + waiting);
    });
}
Verifier::~Verifier() {
    cleanup();
    generator.waitForDone();
}
void Verifier::cleanup() {
    timeout.stop();
    generator.clear();
    if (process)
        process->disconnect(this);
#ifdef Q_OS_WIN
    if (job) {
        CloseHandle(job);
        job = nullptr;
    }
#endif
    if (process) {
        if (process->state() != QProcess::NotRunning) {
            process->kill();
            process->waitForFinished(2000);
        }
        process->deleteLater();
        process = nullptr;
    }
    preview.reset();
    snapshot.reset();
    reference = {};
    frame.clear();
    inputs.clear();
    linkArgs.clear();
    workspace.reset();
}
void Verifier::finish(bool ok, QString message) {
    if (!busy())
        return;
    if (!sizeReported) {
        const auto current = workspace;
        sizeReported = true;
        emit compiledSize(sourceRevision, -1, -1, "未完成生成模块的编译，已跳过资源实测。");
        if (workspace != current)
            return;
    }
    cleanup();
    emit completed(ok, message);
}
void Verifier::cancel() {
    finish(false, "已取消本次验证。");
}
void Verifier::start(const Document &source) {
    if (busy())
        return;
    // The private verification snapshot has its own revision counter.
    sourceRevision = source.revision();
    sizeReported = false;
    mismatch = false;
    workspace = std::make_shared<QTemporaryDir>(QDir::temp().filePath("lvgl-check-XXXXXX"));
    if (!workspace->isValid()) {
        finish(false, "无法建立核对临时目录，请检查权限和可用空间。\n" + workspace->errorString());
        return;
    }
    const auto app = QCoreApplication::applicationDirPath();
    const auto worker = QDir(app).filePath(previewName(source.version()));
    for (const auto &path : {worker, app + "/fonts/SourceHanSansSC-Regular.otf"}) {
        if (!QFileInfo(path).isFile()) {
            finish(false, "缺少核对所需的预览程序或字体，请检查应用目录是否完整。\n" +
                              QDir::toNativeSeparators(path));
            return;
        }
    }
    snapshot = source.verificationSnapshot();
    const auto pages = snapshot->project()["pages"].toArray();
    pageIndex = 0;
    pageCount = pages.size();
    pixelCount = 0;
    bool nonempty = false;
    for (auto value : pages)
        if (!value.toObject()["widgets"].toArray().isEmpty())
            nonempty = true;
    if (!nonempty) {
        finish(false, "没有可核对的控件，未执行验证。");
        return;
    }
    phase = "生成 LVGL " + snapshot->version() + " 固件代码和资源";
    timeout.start(120000);
    const auto current = workspace;
    emit progress("正在" + phase);
    if (workspace != current)
        return;
    // Rasterize fonts and format the large image arrays off the GUI thread.
    // A cancellation followed by another start must never launch an old build.
    generator.start([this, current, project = snapshot->project()] {
        QString error;
        const bool ok = exportFirmware(project, current->filePath("output"), &error);
        QMetaObject::invokeMethod(
            this,
            [this, current, ok, error] {
                if (workspace != current)
                    return;
                if (!ok) {
                    finish(false, "生成固件代码失败。" + error);
                    return;
                }
                compile();
            },
            Qt::QueuedConnection);
    });
}
void Verifier::nextPage() {
    // Paused mode applies runtime bindings and allows direct page selection.
    // Calling stop() between pages changes the generation and restarts LVGL.
    if (!preview) {
        snapshot->run();
        snapshot->pause();
        preview = std::make_unique<Preview>(*snapshot, QCoreApplication::applicationDirPath());
        preview->setAnimationEnabled(false);
        // Do not destroy Preview from inside its QProcess receive callback.
        QPointer<Preview> sender = preview.get();
        connect(
            sender, &Preview::fault, this,
            [this, sender](QString reason) {
                if (sender)
                    finish(false, phase + "时预览失败。" + reason);
            },
            Qt::QueuedConnection);
        connect(
            sender, &Preview::presented, this,
            [this, sender] {
                if (!sender || !sender->ready() || sender->frameContext()["page"] != snapshot->pageId())
                    return;
                reference = sender->image();
                checkFrame();
            },
            Qt::QueuedConnection);
    }
    const auto page = snapshot->project()["pages"].toArray().at(pageIndex).toObject();
    phase = QString("核对第 %1 / %2 页「%3」")
                .arg(pageIndex + 1)
                .arg(pageCount)
                .arg(page["name"].toString().trimmed());
    bool selected;
    {
        const QSignalBlocker blocker(snapshot.get());
        selected = snapshot->switchPage(page["id"].toString());
    }
    if (!selected) {
        finish(false, phase + "时无法切换页面。");
        return;
    }
    reference = {};
    timeout.start(30000);
    const auto current = workspace;
    emit progress("正在" + phase);
    if (workspace != current)
        return;
    // The firmware and the preview render independently, in parallel.
    const auto pageNumber = QByteArray::number(pageIndex);
    const auto request = pageNumber + inputs;
    header = "FRAME " + pageNumber + '\n';
    frame.resize(0);
    if (process->write(request) != request.size()) {
        finish(false, phase + "时发送页面请求失败。");
        return;
    }
    preview->refresh();
}
void Verifier::compile() {
    QString compiler, error;
    QStringList args;
    qint64 bytes = 0;
    if (!firmwareBuild(snapshot->version(), workspace->path(), false, &compiler, &linkArgs, &error, &args,
                       &bytes)) {
        finish(false, error);
        return;
    }
    tools = QFileInfo(compiler).absolutePath();
    phase = "按清单严格编译 LVGL " + snapshot->version() + " 独立固件程序";
    timeout.start(bytes > 16 * 1024 * 1024 ? 360000 : 120000);
    const auto current = workspace;
    emit progress("正在" + phase + QString("（共 %1 页）").arg(pageCount));
    if (workspace != current)
        return;
    launch(compiler, args, true);
}
void Verifier::run() {
    const Sample sample = snapshot->sample();
    inputs = pageInputs(*snapshot);
    phase = "启动独立固件程序";
    timeout.start(30000);
    launch(workspace->filePath(executableName("check")),
           {"--batch", QString::number(sample.temperature), boolean(sample.alarm), boolean(sample.door)},
           false);
}
void Verifier::launch(const QString &program, const QStringList &args, bool compiler) {
    auto child = new QProcess(this);
    process = child;
    auto env = QProcessEnvironment::systemEnvironment();
    env.insert("PATH", QDir::toNativeSeparators(tools) + QDir::listSeparator() + env.value("PATH"));
    // The child works in its own temporary directory. Keep ld inputs relative.
    for (auto key : {"TMP", "TEMP", "TMPDIR"})
        env.insert(key, ".");
    child->setProcessEnvironment(env);
    child->setWorkingDirectory(workspace->path());
#ifdef Q_OS_WIN
    // Include compiler subprocesses in cancellation, even if the editor closes.
    if (!job) {
        job = CreateJobObjectW(nullptr, nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!job ||
            !SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
            finish(false, phase + QString("时无法建立独立进程组（系统错误 %1）。").arg(GetLastError()));
            return;
        }
    }
    connect(child, &QProcess::started, this, [this, child] {
        HANDLE handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, FALSE, DWORD(child->processId()));
        bool assigned = handle && AssignProcessToJobObject(job, handle);
        const auto code = GetLastError();
        if (handle)
            CloseHandle(handle);
        if (!assigned)
            finish(false, phase + QString("时无法管理子进程（系统错误 %1）。").arg(code));
    });
#endif
    if (!compiler) {
        connect(
            child, &QProcess::started, this,
            [this, owner = QPointer<QProcess>(child)] {
                if (owner && process == owner)
                    nextPage();
            },
            Qt::QueuedConnection);
        connect(child, &QProcess::readyReadStandardOutput, this, [this, child] {
            frame += child->readAllStandardOutput();
            checkFrame();
        });
    }
    connect(child, &QProcess::errorOccurred, this, [this, child](QProcess::ProcessError error) {
        if (error == QProcess::Crashed)
            return; // finished() supplies the exit code and diagnostic output.
        finish(false,
               phase + "时无法运行 " + QFileInfo(child->program()).fileName() + "。" + child->errorString());
    });
    connect(child, &QProcess::finished, this, [this, child, compiler](int code, QProcess::ExitStatus status) {
        auto raw = child->readAllStandardError();
        if (raw.isEmpty())
            raw = child->readAllStandardOutput();
        auto err = QString::fromUtf8(raw).trimmed();
        if (err.contains(QChar::ReplacementCharacter))
            err = QString::fromLocal8Bit(raw).trimmed();
        process = nullptr;
        child->deleteLater();
        if (code || status != QProcess::NormalExit) {
            const QString detail = status != QProcess::NormalExit ? "进程异常退出"
                                   : compiler                     ? "编译器返回错误"
                                                                  : runnerError(code);
            finish(false, phase + "失败。" + detail + QString("（退出码 %1）").arg(code) +
                              (err.isEmpty() ? QString() : "\n" + err.left(1600)));
            return;
        }
        if (compiler) {
            if (!linkArgs.isEmpty()) {
                QStringList args;
                args.swap(linkArgs);
                launch(child->program(), args, true);
                return;
            }
            const auto current = workspace;
            const auto measured = compiledModuleSize(workspace->filePath("studio_ui.o"));
            sizeReported = true;
            emit compiledSize(sourceRevision, measured.flash, measured.staticRam, measured.message);
            if (workspace == current)
                run();
            return;
        }
        if (pageIndex != pageCount) {
            finish(false, phase + "时独立固件程序提前退出。");
            return;
        }
        finish(true, QString("LVGL %1 全部 %2 页首帧一致，已核对 %3 个像素。")
                         .arg(snapshot->version())
                         .arg(pageCount)
                         .arg(pixelCount));
    });
    child->start(program, args);
}
void Verifier::checkFrame() {
    const auto pixels = snapshot->size().width() * snapshot->size().height();
    const auto bytes = header.size() + pixels * 4;
    if (pageIndex >= pageCount || frame.size() > bytes ||
        (frame.size() >= header.size() && !frame.startsWith(header))) {
        finish(false, phase + "时独立程序返回的页面序号或图像长度错误。");
        return;
    }
    if (reference.isNull() || frame.size() < bytes)
        return;
    const auto payload = QByteArray::fromRawData(frame.constData() + header.size(), pixels * 4);
    const auto difference = compare(reference, payload, *snapshot);
    if (!difference.isEmpty()) {
        mismatch = true;
        finish(false, phase + "时发现差异。" + difference);
        return;
    }
    pixelCount += pixels;
    if (++pageIndex < pageCount) {
        nextPage();
        return;
    }
    phase = "结束独立固件程序";
    process->closeWriteChannel();
}
QString Verifier::compare(const QImage &expected, const QByteArray &actual, const Document &snapshot) {
    if (expected.isNull() || expected.size() != snapshot.size() ||
        expected.format() != QImage::Format_RGBA8888 || actual.size() != expected.sizeInBytes())
        return "帧格式或长度不匹配。";
    int count = 0;
    QPoint first;
    for (int y = 0; y < expected.height(); ++y) {
        const auto left = expected.constScanLine(y);
        const auto right = actual.constData() + y * expected.bytesPerLine();
        if (std::memcmp(left, right, expected.bytesPerLine()) == 0)
            continue;
        for (int x = 0; x < expected.width(); ++x) {
            if (std::memcmp(left + 4 * x, right + 4 * x, 4) == 0)
                continue;
            if (count++ == 0)
                first = {x, y};
        }
    }
    if (!count)
        return {};
    QString target = "背景";
    for (auto obj : snapshot.renderList()) {
        auto w = obj.toObject();
        if (w["visible"].toBool() &&
            QRect(w["x"].toInt(), w["y"].toInt(), w["w"].toInt(), w["h"].toInt()).contains(first))
            target = w["id"].toString();
    }
    return QString("%1 个像素不同，首处在 %2/%3 范围内 (%4, %5)。")
        .arg(count)
        .arg(snapshot.pageId(), target)
        .arg(first.x())
        .arg(first.y());
}
} // namespace studio
