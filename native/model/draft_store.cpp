#include "draft_store.h"
#include "document.h"
#include "project_store.h"

#include <QDir>
#include <QFile>
#include <QLockFile>
#include <QRegularExpression>
#include <QUuid>

namespace studio {
namespace {
bool regularDraft(const QFileInfo &info) {
    static const QRegularExpression name(R"(\A[0-9a-f]{32}-[\p{L}\p{N}_-]{1,48}\.lvgs\z)");
    return name.match(info.fileName()).hasMatch() && info.isFile() && !info.isSymLink();
}

QString newName(const Document &doc) {
    auto label = QFileInfo(doc.path()).completeBaseName();
    if (label.isEmpty() && doc.project().value("example") == "album")
        label = "国漫影集";
    label.replace(QRegularExpression(R"([^\p{L}\p{N}_-])"), "_");
    label.truncate(48);
    if (!label.isEmpty() && label.back().isHighSurrogate())
        label.chop(1);
    if (label.isEmpty())
        label = "未命名工程";
    return QUuid::createUuid().toString(QUuid::Id128) + "-" + label + ".lvgs";
}
} // namespace

struct DraftStore::Lease {
    explicit Lease(const QString &file) : path(file), lock(path + ".lock") {
        // An idle editor can remain open indefinitely. Only a dead process
        // should make its lock stale.
        lock.setStaleLockTime(0);
    }
    const QString path;
    QLockFile lock;
};

DraftStore::DraftStore(Document &document, const QString &directory, QObject *parent)
    : QObject(parent), doc(document), root(directory) {
    writer.setMaxThreadCount(1);
    for (auto timer : {&idle, &deadline}) {
        timer->setSingleShot(true);
        connect(timer, &QTimer::timeout, this, &DraftStore::saveNow);
    }
    // During contentChanged the undo stack may still report the previous
    // index. cleanChanged also covers unsaved imports with no undo commands.
    connect(&doc.undo, &QUndoStack::indexChanged, this, &DraftStore::changed);
    connect(&doc.undo, &QUndoStack::cleanChanged, this, &DraftStore::changed);
    if (doc.dirty())
        changed();
}

DraftStore::~DraftStore() {
    // Destruction without an accepted close is not a request to discard.
    writer.waitForDone();
}

void DraftStore::changed() {
    if (!doc.dirty()) {
        discard();
        return;
    }
    idle.start(1500);
    if (!deadline.isActive())
        deadline.start(10000);
}

bool DraftStore::ownsPath(const QString &path) const {
    if (root.isEmpty())
        return false;
    const QFileInfo info(path);
    return QFileInfo(info.absolutePath()) == QFileInfo(root) ||
           (info.isSymLink() && QFileInfo(info.canonicalPath()) == QFileInfo(root));
}

std::shared_ptr<DraftStore::Lease> DraftStore::claim(const QString &name, QString *error) const {
    if (!root.isEmpty() && QFileInfo(name).fileName() == name) {
        const auto path = QDir(root).filePath(name);
        if (regularDraft(QFileInfo(path))) {
            auto lease = std::make_shared<Lease>(path);
            if (lease->lock.tryLock() && regularDraft(QFileInfo(path)))
                return lease;
        }
    }
    if (error)
        *error = "草稿已移除或正被其他编辑器使用。";
    return {};
}

QFileInfoList DraftStore::available() const {
    QFileInfoList result;
    if (root.isEmpty())
        return result;
    const auto files = QDir(root).entryInfoList({"*.lvgs"}, QDir::Files | QDir::NoSymLinks, QDir::Time);
    for (const auto &file : files)
        if (claim(file.fileName(), nullptr))
            result.append(file);
    return result;
}

bool DraftStore::recover(const QString &name, QString *error, bool discardConfirmed) {
    if (doc.dirty() && !discardConfirmed) {
        if (error)
            *error = "请先保存当前工程，或确认放弃更改。";
        return false;
    }
    auto lease = claim(name, error);
    if (!lease)
        return false;
    QJsonObject snapshot;
    if (!readProjectFile(lease->path, snapshot, error) || !doc.load(snapshot, error))
        return false;
    // Keep the committed source in place until another atomic checkpoint,
    // explicit discard or successful Save As. Never inherit the original path.
    current = std::move(lease);
    doc.undo.resetClean();
    return true;
}

bool DraftStore::remove(const QString &name, QString *error) {
    const auto lease = claim(name, error);
    if (!lease)
        return false;
    if (QFile::remove(lease->path))
        return true;
    if (error)
        *error = "无法删除草稿，请检查目录权限。";
    return false;
}

void DraftStore::discard() {
    idle.stop();
    deadline.stop();
    queued = false;
    if (!current)
        return;
    // The queue is serial. Keep the lease through both a pending commit
    // and its following cleanup so a late write cannot resurrect the draft.
    writer.start([lease = std::move(current)] {
        if (regularDraft(QFileInfo(lease->path)) && !QFile::remove(lease->path))
            qWarning("无法移除已保存或放弃的工程草稿。");
    });
}

void DraftStore::retry(const QString &error) {
    idle.start(5000);
    emit failed(error);
}

void DraftStore::saveNow() {
    idle.stop();
    deadline.stop();
    if (!doc.dirty())
        return;
    if (writing) {
        queued = true;
        return;
    }
    if (!current) {
        if (root.isEmpty() || !QDir().mkpath(root)) {
            retry("无法创建草稿目录。");
            return;
        }
        auto lease = std::make_shared<Lease>(QDir(root).filePath(newName(doc)));
        if (!lease->lock.tryLock()) {
            retry("无法锁定草稿文件。");
            return;
        }
        current = std::move(lease);
    }
    writing = true;
    // Only take a copy-on-write snapshot on the GUI thread. Coalesce edits
    // made during a long encode into one later snapshot of the latest state.
    writer.start([this, snapshot = doc.project(), lease = current] {
        QString error;
        const bool ok =
            !QFileInfo(lease->path).isSymLink() && writeProjectFile(lease->path, snapshot, &error);
        QMetaObject::invokeMethod(
            this,
            [this, path = lease->path, ok, error] {
                writing = false;
                if (current && current->path == path) {
                    if (ok)
                        emit saved();
                    else
                        retry(error.isEmpty() ? "草稿路径无效。" : error);
                }
                if (queued) {
                    queued = false;
                    saveNow();
                }
            },
            Qt::QueuedConnection);
    });
}
} // namespace studio
