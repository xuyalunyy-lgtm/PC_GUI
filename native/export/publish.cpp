#include "publish.h"
#include "dictionary.h"

#include <QByteArrayView>
#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QSet>
#include <QScopeGuard>
#include <QUuid>

namespace studio::delivery {
namespace {
const QString manifest = QStringLiteral(".studio-export.json");
const QString checklist = QStringLiteral("更新清单.md");
const QString pending = QStringLiteral(".studio-export.pending");
const QString journal = QStringLiteral("transaction.json");
constexpr qint64 maxManifestSize = 32 * 1024 * 1024;

bool fail(QString *error, const QString &reason) {
    if (error)
        *error = reason;
    return false;
}

bool link(const QFileInfo &info) {
    return info.isSymLink() || info.isJunction();
}

bool unchanged(const QString &path, const QString &expected) {
    QFile f(path);
    const QFileInfo info(f);
    if (expected.isEmpty() || !info.isFile() || link(info) || !f.open(QIODevice::ReadOnly))
        return false;
    QCryptographicHash sha(QCryptographicHash::Sha256);
    return sha.addData(&f) && QString::fromLatin1(sha.result().toHex()) == expected;
}

// Old names can become removal candidates. Never accept arbitrary paths
// supplied via an edited delivery record, even if their hashes match.
bool validNames(const QStringList &names) {
    if (!names.contains(checklist) || !names.contains("firmware/studio_ui.h"))
        return false;
    if (names.contains("firmware/studio_ui.c"))
        return names.size() == 3;
    if (!names.contains("firmware/ui_sources.txt") || !names.contains("firmware/ui_sources.cmake"))
        return false;
    static const QRegularExpression source(QStringLiteral(
        R"(\Afirmware/(?:(?:core|pages|components|bindings|events|port|assets/(?:images|animations|fonts))/studio_[A-Za-z0-9_]+\.[ch]|components/widget_(?:kind|image|factory|advanced|state|rows|unpack)\.h|examples/(?:state|rows)\.md|examples/[a-z_]+\.[ch])\z)"));
    QSet<QString> distinct;
    for (const auto &name : names) {
        if (name == checklist || name == "firmware/studio_ui.h" || name == "firmware/ui_sources.txt" ||
            name == "firmware/ui_sources.cmake" || name == "firmware/assets/studio_assets.h" ||
            name == "firmware/assets/studio_assets.c" || name == "firmware/assets/studio_assets.bin" ||
            name == "firmware/studio_page_ids.h" || name == "firmware/studio_ui_all.c")
            continue;
        // The data dictionary for the other end of a link, beside firmware/.
        if (dictionary::fileNames().contains(name))
            continue;
        if (!source.match(name).hasMatch() || distinct.contains(name.toLower()))
            return false;
        distinct.insert(name.toLower());
    }
    return true;
}

bool decode(const QByteArray &data, QJsonObject &hashes) {
    if (data.isEmpty() || data.size() > maxManifestSize)
        return false;
    const auto object = QJsonDocument::fromJson(data).object();
    if (object.size() != 1)
        return false;
    hashes = object.value("files").toObject();
    if (!validNames(hashes.keys()))
        return false;
    static const QRegularExpression hex(QStringLiteral("\\A[0-9a-f]{64}\\z"));
    QByteArray sources;
    for (auto it = hashes.constBegin(); it != hashes.constEnd(); ++it) {
        if (!hex.match(it.value().toString()).hasMatch())
            return false;
        // The same files as emitSourceList: neither the examples nor the
        // file that includes all the others.
        if (it.key().endsWith(".c") && !it.key().startsWith("firmware/examples/") &&
            it.key() != "firmware/studio_ui_all.c")
            sources += it.key().mid(9).toLatin1() + '\n';
    }
    // The sorted relative source list independently records which .c files
    // belonged to this delivery. Check the hash, not the file on disk, so a
    // missing ui_sources.txt can still be rebuilt.
    if (hashes.contains("firmware/ui_sources.txt") &&
        hashes.value("firmware/ui_sources.txt").toString() != digest(sources))
        return false;
    return true;
}

// Empty folders left by the removal of an optional layer are harmless.
// Only walk known real directories. Never follow a link or junction.
bool inspect(const QDir &out, const QString &relative, const QJsonObject &previous, QString *error) {
    const QFileInfo dir(out.filePath(relative));
    if (link(dir) || (dir.exists() && (!dir.isDir() || !dir.isReadable())))
        return fail(error, QStringLiteral("无法安全访问固件目录。%1").arg(relative));
    if (!dir.exists())
        return true;
    static const QSet<QString> folders{
        "firmware/core",        "firmware/pages",         "firmware/components",
        "firmware/bindings",    "firmware/events",        "firmware/port",
        "firmware/examples",
        "firmware/assets",      "firmware/assets/images", "firmware/assets/animations",
        "firmware/assets/fonts"};
    const auto entries =
        QDir(dir.filePath())
            .entryInfoList(QDir::AllEntries | QDir::Hidden | QDir::System | QDir::NoDotAndDotDot,
                           QDir::NoSort);
    for (const auto &item : entries) {
        const QString name = relative + "/" + item.fileName();
        if (link(item))
            return fail(error, QStringLiteral("固件目录不能含链接。%1").arg(name));
        if (item.isDir() && folders.contains(name)) {
            if (!inspect(out, name, previous, error))
                return false;
        } else if (!item.isFile() || !previous.contains(name)) {
            return fail(error, QStringLiteral("固件目录含归属未知的文件或目录，已停止导出。%1").arg(name));
        }
    }
    return true;
}

bool loadPrevious(const QDir &out, QJsonObject &hashes, QString *error, const QString &suffix = {}) {
    hashes = {};
    if (link(QFileInfo(out.absolutePath())))
        return fail(error, QStringLiteral("导出目录不能是链接。"));
    QFile file(out.filePath(manifest + suffix));
    const QFileInfo info(file);
    if (link(info))
        return fail(error, QStringLiteral("交付记录不能是链接。"));
    if (!info.exists())
        return true;
    if (!info.isFile() || info.size() > maxManifestSize || !file.open(QIODevice::ReadOnly))
        return fail(error, QStringLiteral("无法读取交付记录。%1").arg(file.fileName()));
    const auto data = file.read(maxManifestSize + 1);
    if (file.error() != QFileDevice::NoError || !decode(data, hashes))
        return fail(error, QStringLiteral("上一次交付记录无效。%1").arg(file.fileName()));
    hashes.insert(manifest, digest(data));
    return true;
}

bool safeParent(const QDir &out, const QString &name) {
    if (link(QFileInfo(out.absolutePath())))
        return false;
    for (int i = name.indexOf('/'); i >= 0; i = name.indexOf('/', i + 1)) {
        const QFileInfo parent(out.filePath(name.left(i)));
        if (link(parent) || (parent.exists() && !parent.isDir()))
            return false;
    }
    return !link(QFileInfo(out.filePath(name)));
}

bool readJournal(const QDir &stage, QByteArray &data, QJsonObject &before, QJsonObject &after) {
    if (!safeParent(stage, journal))
        return false;
    QFile f(stage.filePath(journal));
    if (!QFileInfo(f).isFile() || !f.open(QIODevice::ReadOnly))
        return false;
    data = f.read(4 * maxManifestSize + 1);
    if (!f.atEnd() || f.error() != QFileDevice::NoError)
        return false;
    const auto object = QJsonDocument::fromJson(data).object();
    if (object.size() != 2 || !object.value("before").isString() || !object.value("after").isString())
        return false;
    const auto load = [&](const QString &key, QJsonObject &hashes) {
        const auto bytes = object.value(key).toString().toUtf8();
        if (key == "before" && bytes.isEmpty())
            return true;
        if (!decode(bytes, hashes))
            return false;
        hashes.insert(manifest, digest(bytes));
        return true;
    };
    return load("before", before) && load("after", after);
}

QString temporaryName() {
    return ".studio-" + QUuid::createUuid().toString(QUuid::Id128);
}

// Only the one in-flight file may have a short write. Keep it separate
// from completed candidates so a later edit can never look like a short write.
bool writeNew(const QDir &stage, const QString &path, const QByteArray &data, const QString &hash) {
    const auto partial = stage.filePath(hash + ".part");
    QFile file(partial);
    if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly))
        return false;
    const bool written = file.write(data) == data.size() && file.flush();
    file.close();
    if (written && file.rename(path))
        return true;
    QFile::remove(partial);
    return false;
}

void removeEmptyParents(const QDir &base, const QString &relative) {
    // mkpath and cleanup can both be interrupted between two levels.
    // A missing child is no reason to leave an empty ancestor behind.
    for (auto i = relative.lastIndexOf('/'); i > 0; i = relative.lastIndexOf('/', i - 1)) {
        const auto directory = relative.left(i);
        if (!base.rmdir(directory) && base.exists(directory))
            break;
    }
}

// Never recursively delete a directory found on disk. Only discard exact
// generated bytes, leaving unexpected files in the detached staging directory.
void discard(const QDir &stage, const QJsonObject &before, const QJsonObject &after,
             const QByteArray &record) {
    bool complete = true;
    auto remove = [&](const QString &relative, const QString &hash) {
        const auto path = stage.filePath(relative);
        if (!safeParent(stage, relative) ||
            (QFile::exists(path) && (!unchanged(path, hash) || !QFile::remove(path)))) {
            complete = false;
            return;
        }
        removeEmptyParents(stage, relative);
    };
    for (auto it = before.constBegin(); it != before.constEnd(); ++it)
        remove("old/" + it.key(), it.value().toString());
    for (auto it = after.constBegin(); it != after.constEnd(); ++it)
        remove("new/" + it.key(), it.value().toString());
    // Keep the ownership record while a locked or edited file remains.
    if (complete && !record.isEmpty() &&
        stage.entryList({"*.part"}, QDir::Files | QDir::Hidden | QDir::System).isEmpty())
        remove(journal, digest(record));
    QDir().rmdir(stage.absolutePath());
}

void discardPartial(const QDir &stage, const QString &hash, const QByteArray &bytes) {
    const auto name = hash + ".part";
    if (!safeParent(stage, name))
        return;
    QFile file(stage.filePath(name));
    const QFileInfo info(file);
    if (!info.isFile() || info.size() > bytes.size() || !file.open(QIODevice::ReadOnly))
        return;
    // A retry of the same export can verify even a truncated image without
    // accepting arbitrary data or copying the entire resource into memory.
    qsizetype offset = 0;
    while (!file.atEnd()) {
        const auto chunk = file.read(65536);
        if (chunk.isEmpty() || chunk.size() > bytes.size() - offset ||
            QByteArrayView(bytes).sliced(offset, chunk.size()) != QByteArrayView(chunk))
            return;
        offset += chunk.size();
    }
    if (file.error() == QFileDevice::NoError && offset == info.size() && safeParent(stage, name))
        file.remove();
}

// Run under the same output lock as recovery, including on a no-op export.
// A UUID folder is either still being prepared, or was already detached from
// pending after commit/rollback. Never restore from it or use its name alone
// to delete a tree. Unknown contents do not block the current export.
void discardAbandoned(const QDir &out, const QJsonObject &previous, const QJsonObject &next,
                      const Files &files, const QByteArray &record) {
    static const QRegularExpression name(QStringLiteral(R"(\A\.studio-[0-9a-f]{32}\z)"));
    const auto candidates = out.entryList({".studio-*"}, QDir::Dirs | QDir::Hidden | QDir::NoSymLinks);
    for (const auto &folder : candidates) {
        if (!name.match(folder).hasMatch() || !safeParent(out, folder))
            continue;
        const QDir stage(out.filePath(folder));
        if (!safeParent(stage, journal))
            continue;
        QJsonObject before, after;
        QByteArray data;
        if (QFile::exists(stage.filePath(journal))) {
            if (!readJournal(stage, data, before, after))
                continue;
            const auto partials = stage.entryList({"*.part"}, QDir::Files | QDir::NoSymLinks);
            if (!partials.isEmpty()) {
                for (auto it = after.constBegin(); it != after.constEnd(); ++it) {
                    const auto hash = it.value().toString();
                    const auto part = hash + ".part";
                    if (!partials.contains(part))
                        continue;
                    if (next.value(it.key()) == it.value()) {
                        discardPartial(stage, hash, files.value(it.key()));
                    } else if (safeParent(stage, part) && unchanged(stage.filePath(part), hash)) {
                        // The write finished before the kill, but the rename did not.
                        QFile::remove(stage.filePath(part));
                    }
                }
            }
            discard(stage, before, after, data);
        } else {
            // Older builds wrote new/ first and transaction.json last. In
            // that window no live file was moved and there is no backup.
            if (!safeParent(stage, "old") || QFileInfo::exists(stage.filePath("old")))
                continue;
            discardPartial(stage, digest(record), record);
            const QDir prepared(stage.filePath("new"));
            if (!loadPrevious(prepared, after, nullptr))
                continue;
            if (after.isEmpty()) {
                discard(stage, {}, previous, {});
                after = next;
            }
            discard(stage, {}, after, {});
        }
    }
}

bool detach(const QDir &out, const QJsonObject &before, const QJsonObject &after, const QByteArray &record) {
    const auto name = temporaryName();
    if (!QDir(out).rename(pending, name))
        return false;
    discard(QDir(out.filePath(name)), before, after, record);
    return true;
}

bool restoreFiles(const QDir &out, const QDir &backups, const QDir &preparedRoot, const QString &suffix,
                  const QJsonObject &before, const QJsonObject &after, QString *error) {
    const auto stop = [&](const QString &name) {
        return fail(error, QStringLiteral("无法安全恢复上次中断的导出，请核对 %1。备份位于 %2")
                               .arg(name, backups.absolutePath()));
    };
    const auto live = out.filePath(manifest);
    const bool committed = unchanged(live, after.value(manifest).toString());
    const auto oldRecord = backups.filePath(manifest);
    const auto newRecord = preparedRoot.filePath(manifest + suffix);
    if (!safeParent(backups, manifest) || !safeParent(preparedRoot, manifest + suffix) ||
        (!committed && !unchanged(newRecord, after.value(manifest).toString())) ||
        (!before.isEmpty() && !unchanged(live, before.value(manifest).toString()) &&
         !unchanged(oldRecord, before.value(manifest).toString())))
        return stop(manifest);

    auto names = before;
    for (auto it = after.constBegin(); it != after.constEnd(); ++it)
        names.insert(it.key(), it.value());
    auto allowed = names;
    if (!suffix.isEmpty())
        for (const auto &name : after.keys())
            allowed.insert(name + suffix, after.value(name));
    if (!inspect(out, "firmware", allowed, error))
        return false;
    QStringList unpublish, restore;
    for (const auto &name : names.keys()) {
        const auto path = out.filePath(name);
        const auto backup = backups.filePath(name);
        const auto prepared = preparedRoot.filePath(name + suffix);
        if (!safeParent(out, name) || !safeParent(backups, name) || !safeParent(preparedRoot, name + suffix))
            return stop(name);
        const auto oldHash = before.value(name).toString();
        const auto newHash = after.value(name).toString();
        const bool backed = QFile::exists(backup);
        const bool staged = QFile::exists(prepared);
        if ((backed && !unchanged(backup, oldHash)) || (staged && !unchanged(prepared, newHash)))
            return stop(name);
        if (committed) {
            if (QFile::exists(path) && !unchanged(path, newHash))
                return stop(name);
            continue;
        }
        if (backed)
            restore.append(name);
        if (!QFile::exists(path) || (!backed && unchanged(path, oldHash)))
            continue;
        if (staged || !unchanged(path, newHash))
            return stop(name);
        unpublish.append(name);
    }
    for (const auto &name : unpublish)
        if (!safeParent(out, name) || !safeParent(preparedRoot, name + suffix) ||
            !unchanged(out.filePath(name), after.value(name).toString()) ||
            !QFile::rename(out.filePath(name), preparedRoot.filePath(name + suffix)))
            return stop(name);
    for (const auto &name : restore)
        if (!safeParent(out, name) || !safeParent(backups, name) ||
            !QFile::rename(backups.filePath(name), out.filePath(name)))
            return stop(name);
    return true;
}

// Older releases left sibling .part files. Only trust them when the matching
// backup directory and the complete staged manifest both survived. Remove the
// staged manifest last so a second interruption is also recoverable.
bool recoverLegacy(const QDir &out, QString *error) {
    static const QRegularExpression legacy(QStringLiteral(R"(\A\.studio-[0-9A-Za-z]{6}\z)"));
    const auto candidates = out.entryList({".studio-??????"}, QDir::Dirs | QDir::Hidden | QDir::NoSymLinks);
    for (const auto &folder : candidates) {
        const auto suffix = folder + ".part";
        if (!legacy.match(folder).hasMatch() || !QFile::exists(out.filePath(manifest + suffix)))
            continue;
        const QDir backups(out.filePath(folder));
        QJsonObject before, after;
        if (!loadPrevious(backups, before, error) || !loadPrevious(out, after, error, suffix) ||
            (before.isEmpty() && !loadPrevious(out, before, error)))
            return false;
        if (after.isEmpty())
            continue;
        if (!restoreFiles(out, backups, out, suffix, before, after, error))
            return false;
        auto names = after.keys();
        names.removeOne(manifest);
        names.append(manifest);
        for (const auto &name : names) {
            const auto path = out.filePath(name + suffix);
            if (QFile::exists(path) &&
                (!safeParent(out, name + suffix) || !unchanged(path, after.value(name).toString()) ||
                 !QFile::remove(path)))
                return fail(error, QStringLiteral("上次导出的临时文件仍被占用或已修改。%1").arg(path));
        }
        // Any unknown files left in the old backup directory are preserved.
        for (const auto &name : before.keys())
            if (safeParent(backups, name))
                removeEmptyParents(backups, name);
        out.rmdir(folder);
    }
    return true;
}

// The caller holds .studio-export.lock. A directory rename makes the journal
// and all new files visible together. The live manifest is installed last.
// Before that commit point, new files move back to staging and old files move
// home. Either direction can be interrupted and resumed without overwrites.
bool recover(const QDir &out, QString *error) {
    const QDir stage(out.filePath(pending));
    const auto stop = [&](const QString &name) {
        return fail(error, QStringLiteral("无法安全恢复上次中断的导出，请核对 %1。备份位于 %2")
                               .arg(name, stage.absolutePath()));
    };
    if (!safeParent(out, pending + "/" + journal))
        return stop(pending);
    if (!stage.exists())
        return recoverLegacy(out, error);
    QByteArray data;
    QJsonObject before, after;
    if (!readJournal(stage, data, before, after))
        return stop(journal);
    if (!restoreFiles(out, QDir(stage.filePath("old")), QDir(stage.filePath("new")), {}, before, after,
                      error))
        return false;
    return detach(out, before, after, data) || stop(pending);
}
} // namespace

QString digest(const QByteArray &data) {
    return QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
}

bool ownedFiles(const QDir &out, const Files &files, QJsonObject &previous, QString *error) {
    if (!validNames(files.keys()))
        return fail(error, QStringLiteral("固件输出文件名无效。"));
    if (!recover(out, error))
        return false;
    if (!loadPrevious(out, previous, error) || !inspect(out, "firmware", previous, error))
        return false;
    const QFileInfo notes(out.filePath(checklist));
    if (link(notes) || (notes.exists() && !previous.contains(checklist)))
        return fail(error, QStringLiteral("更新清单归属未知，已停止导出。"));
    // The dictionary files are beside firmware/ too, where inspect() does
    // not look. One that no earlier export wrote is somebody else's.
    for (const auto &name : dictionary::fileNames()) {
        const QFileInfo file(out.filePath(name));
        if (files.contains(name) && (link(file) || (file.exists() && !previous.contains(name))))
            return fail(error, QStringLiteral("数据字典文件归属未知，已停止导出。%1").arg(name));
    }
    // Check removed files as well as replacements. A missing file can be
    // regenerated, but even one locally edited file blocks the transaction.
    for (auto it = previous.constBegin(); it != previous.constEnd(); ++it) {
        const auto path = out.filePath(it.key());
        if (QFile::exists(path) && !unchanged(path, it.value().toString()))
            return fail(error, QStringLiteral("文件已修改，已停止导出。%1").arg(it.key()));
    }
    return true;
}

bool publish(const QDir &out, const Files &files, const QJsonObject &previous, QString *error) {
    QJsonObject next, disk;
    if (!decode(files.value(manifest), next))
        return fail(error, QStringLiteral("生成的交付记录无效。"));
    next.insert(manifest, digest(files.value(manifest)));
    if (next.keys() != files.keys())
        return fail(error, QStringLiteral("交付记录与文件列表不一致。"));
    if (!loadPrevious(out, disk, error) || !inspect(out, "firmware", disk, error))
        return false;
    if (disk != previous)
        return fail(error, QStringLiteral("交付记录已被修改，请重新导出。"));

    QStringList changes;
    for (auto it = next.constBegin(); it != next.constEnd(); ++it) {
        const auto name = it.key();
        if (name == manifest)
            continue;
        if (previous.value(name) != it.value() || !QFile::exists(out.filePath(name)))
            changes.append(name);
        else if (!unchanged(out.filePath(name), it.value().toString()))
            return fail(error, QStringLiteral("导出期间文件已修改。%1").arg(name));
    }
    for (const auto &name : previous.keys())
        if (!next.contains(name) && QFile::exists(out.filePath(name)))
            changes.append(name);
    if (previous.value(manifest) != next.value(manifest))
        changes.append(manifest);
    QByteArray oldRecord;
    if (!previous.isEmpty()) {
        QFile f(out.filePath(manifest));
        if (f.open(QIODevice::ReadOnly))
            oldRecord = f.read(maxManifestSize + 1);
        if (digest(oldRecord) != previous.value(manifest).toString()) {
            return fail(error, QStringLiteral("交付记录已被修改，请重新导出。"));
        }
    }
    const auto record = QJsonDocument(QJsonObject{{"before", QString::fromUtf8(oldRecord)},
                                                  {"after", QString::fromUtf8(files.value(manifest))}})
                            .toJson(QJsonDocument::Compact);
    discardAbandoned(out, previous, next, files, record);
    if (changes.isEmpty())
        return true;

    const auto temporary = temporaryName();
    const QDir stage(out.filePath(temporary));
    // Write ownership first. The live files stay untouched until the whole
    // prepared tree is renamed to pending.
    if (!out.mkdir(temporary))
        return fail(error, QStringLiteral("无法建立临时导出目录。"));
    auto cleanup = qScopeGuard([&] { discard(stage, previous, next, record); });
    if (!writeNew(stage, stage.filePath(journal), record, digest(record)))
        return fail(error, QStringLiteral("无法写入导出事务记录。"));
    for (const auto &name : changes) {
        const auto path = out.filePath(name);
        const auto item = files.constFind(name);
        if (!safeParent(out, name) ||
            (QFile::exists(path) && !unchanged(path, previous.value(name).toString())))
            return fail(error, QStringLiteral("导出期间文件已修改。%1").arg(name));
        if (item == files.constEnd())
            continue;
        const auto prepared = stage.filePath("new/" + name);
        if (!safeParent(stage, "new/" + name) || !QDir().mkpath(QFileInfo(prepared).path()) ||
            !QDir().mkpath(QFileInfo(path).path()) ||
            !writeNew(stage, prepared, item.value(), next.value(name).toString()))
            return fail(error, QStringLiteral("无法准备交付文件。%1").arg(name));
    }
    if (!QDir(out).rename(temporary, pending))
        return fail(error, QStringLiteral("无法写入导出事务记录。"));
    cleanup.dismiss();

    const QDir active(out.filePath(pending));
    for (const auto &name : changes) {
        const auto path = out.filePath(name);
        const auto backup = active.filePath("old/" + name);
        const auto prepared = active.filePath("new/" + name);
        bool ok =
            safeParent(out, name) && safeParent(active, "old/" + name) && safeParent(active, "new/" + name);
        if (ok && QFile::exists(path))
            ok = previous.contains(name) && QDir().mkpath(QFileInfo(backup).path()) &&
                 QFile::rename(path, backup) && unchanged(backup, previous.value(name).toString());
        if (ok && files.contains(name))
            ok = QFile::rename(prepared, path);
        if (!ok) {
            if (!recover(out, error))
                return false;
            return fail(error, QStringLiteral("导出未完成，原文件已保留。请检查文件权限或占用。"));
        }
    }
    if (!detach(out, previous, next, record))
        return fail(error, QStringLiteral("文件已交付，备份暂时被占用。下次导出会继续清理。"));
    return true;
}
} // namespace studio::delivery
