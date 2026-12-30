#include "logging.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QDebug>
#include <QDir>
#include <QFile>
#include <QLockFile>
#include <QMutex>
#include <QStandardPaths>

namespace studio {
namespace {
constexpr qint64 maxSize = 2 * 1024 * 1024;
QMutex mutex;
QString destination;
QtMessageHandler original = nullptr;

void append(const QByteArray &line) {
    if (destination.isEmpty())
        return;
    // A single rolling history across all editor instances. Never block the
    // UI waiting for another process or touch unrelated files in this folder.
    const auto path = QDir(destination).filePath("studio.log");
    QLockFile lock(path + ".lock");
    if (!lock.tryLock())
        return;
    QFile log(path);
    if (log.size() + line.size() > maxSize) {
        const auto older = path + ".1";
        const auto oldest = path + ".2";
        if (QFile::exists(oldest) && !QFile::remove(oldest))
            return;
        if (QFile::exists(older) && !QFile::rename(older, oldest))
            return;
        if (!QFile::rename(path, older))
            return;
    }
    if (log.open(QIODevice::WriteOnly | QIODevice::Append))
        log.write(line);
}

void handler(QtMsgType type, const QMessageLogContext &context, const QString &message) {
    const char *level = type == QtFatalMsg      ? "FATAL"
                        : type == QtCriticalMsg ? "ERROR"
                        : type == QtWarningMsg  ? "WARN"
                        : type == QtInfoMsg     ? "INFO"
                                                : "DEBUG";
    const auto line = QString("%1 %2 [%3] %4\n")
                          .arg(QDateTime::currentDateTimeUtc().toString(Qt::ISODateWithMs))
                          .arg(QCoreApplication::applicationPid())
                          .arg(level)
                          .arg(message.left(4096).replace('\r', ' ').replace('\n', ' '))
                          .toUtf8();
    QtMessageHandler previous;
    {
        QMutexLocker guard(&mutex);
        append(line);
        previous = original;
    }
    if (previous)
        previous(type, context, message);
}
} // namespace

QString logDirectory() {
    const auto root = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
    return root.isEmpty() ? QString() : QDir(root).filePath("logs");
}

void installLogging(const QString &directory) {
    const auto path = directory.isEmpty() ? logDirectory() : directory;
    if (path.isEmpty() || !QDir().mkpath(path))
        return;
    QMutexLocker guard(&mutex);
    if (!destination.isEmpty())
        return;
    destination = path;
    original = qInstallMessageHandler(handler);
}

void stopLogging() {
    QMutexLocker guard(&mutex);
    if (destination.isEmpty())
        return;
    qInstallMessageHandler(original);
    destination.clear();
}
} // namespace studio
