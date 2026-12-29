#include "publish.h"

#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QScopeGuard>
#include <QSet>
#include <QTemporaryDir>

namespace studio::delivery {
namespace {
const QString manifest = QStringLiteral(".studio-export.json");
const QString checklist = QStringLiteral("更新清单.md");
constexpr qint64 maxManifestSize = 32 * 1024 * 1024;

bool fail(QString *error, const QString &reason)
{
    if (error) *error = reason;
    return false;
}

bool link(const QFileInfo &info)
{
    return info.isSymLink() || info.isJunction();
}

bool unchanged(const QString &path, const QString &expected)
{
    QFile f(path);
    const QFileInfo info(f);
    if (expected.isEmpty() || !info.isFile() || link(info) || !f.open(QIODevice::ReadOnly)) return false;
    QCryptographicHash sha(QCryptographicHash::Sha256);
    return sha.addData(&f) && QString::fromLatin1(sha.result().toHex()) == expected;
}

// Old names can become removal candidates. Never accept arbitrary paths
// supplied via an edited delivery record, even if their hashes match.
bool validNames(const QStringList &names)
{
    if (!names.contains(checklist) || !names.contains("firmware/studio_ui.h")) return false;
    if (names.contains("firmware/studio_ui.c")) return names.size() == 3;
    if (!names.contains("firmware/ui_sources.txt") || !names.contains("firmware/ui_sources.cmake"))
        return false;
    static const QRegularExpression source(QStringLiteral(
        R"(\Afirmware/(?:(?:core|pages|components|bindings|events|port|assets/(?:images|animations|fonts))/studio_[A-Za-z0-9_]+\.[ch]|components/widget_(?:kind|image|factory|advanced)\.h)\z)"));
    QSet<QString> distinct;
    for (const auto &name : names) {
        if (name == checklist || name == "firmware/studio_ui.h" || name == "firmware/ui_sources.txt" ||
            name == "firmware/ui_sources.cmake" || name == "firmware/assets/studio_assets.h") continue;
        if (!source.match(name).hasMatch() || distinct.contains(name.toLower())) return false;
        distinct.insert(name.toLower());
    }
    return true;
}

bool decode(const QByteArray &data, QJsonObject &hashes)
{
    if (data.isEmpty() || data.size() > maxManifestSize) return false;
    const auto object = QJsonDocument::fromJson(data).object();
    if (object.size() != 1) return false;
    hashes = object.value("files").toObject();
    if (!validNames(hashes.keys())) return false;
    static const QRegularExpression hex(QStringLiteral("\\A[0-9a-f]{64}\\z"));
    QByteArray sources;
    for (auto it = hashes.constBegin(); it != hashes.constEnd(); ++it) {
        if (!hex.match(it.value().toString()).hasMatch()) return false;
        if (it.key().endsWith(".c")) sources += it.key().mid(9).toLatin1() + '\n';
    }
    // The sorted relative source list independently records which .c files
    // belonged to this delivery. Check the hash, not the file on disk, so a
    // missing ui_sources.txt can still be rebuilt.
    if (hashes.contains("firmware/ui_sources.txt") &&
        hashes.value("firmware/ui_sources.txt").toString() != digest(sources)) return false;
    return true;
}

// Empty folders left by the removal of an optional layer are harmless.
// Only walk known real directories. Never follow a link or junction.
bool inspect(const QDir &out, const QString &relative, const QJsonObject &previous, QString *error)
{
    const QFileInfo dir(out.filePath(relative));
    if (link(dir) || (dir.exists() && (!dir.isDir() || !dir.isReadable())))
        return fail(error, QStringLiteral("无法安全访问固件目录。%1").arg(relative));
    if (!dir.exists()) return true;
    static const QSet<QString> folders{
        "firmware/core", "firmware/pages", "firmware/components", "firmware/bindings", "firmware/events",
        "firmware/port", "firmware/assets", "firmware/assets/images", "firmware/assets/animations",
        "firmware/assets/fonts"};
    const auto entries = QDir(dir.filePath()).entryInfoList(
        QDir::AllEntries | QDir::Hidden | QDir::System | QDir::NoDotAndDotDot, QDir::NoSort);
    for (const auto &item : entries) {
        const QString name = relative + "/" + item.fileName();
        if (link(item)) return fail(error, QStringLiteral("固件目录不能含链接。%1").arg(name));
        if (item.isDir() && folders.contains(name)) {
            if (!inspect(out, name, previous, error)) return false;
        } else if (!item.isFile() || !previous.contains(name)) {
            return fail(error, QStringLiteral("固件目录含归属未知的文件或目录，已停止导出。%1").arg(name));
        }
    }
    return true;
}

bool loadPrevious(const QDir &out, QJsonObject &hashes, QString *error)
{
    hashes = {};
    if (link(QFileInfo(out.absolutePath()))) return fail(error, QStringLiteral("导出目录不能是链接。"));
    QFile file(out.filePath(manifest));
    const QFileInfo info(file);
    if (link(info)) return fail(error, QStringLiteral("交付记录不能是链接。"));
    if (!info.exists()) return true;
    if (!info.isFile() || info.size() > maxManifestSize || !file.open(QIODevice::ReadOnly))
        return fail(error, QStringLiteral("无法读取交付记录。%1").arg(file.fileName()));
    const auto data = file.read(maxManifestSize + 1);
    if (file.error() != QFileDevice::NoError || !decode(data, hashes))
        return fail(error, QStringLiteral("上一次交付记录无效。%1").arg(file.fileName()));
    hashes.insert(manifest, digest(data));
    return true;
}

bool safeParent(const QDir &out, const QString &name)
{
    for (int i = name.indexOf('/'); i >= 0; i = name.indexOf('/', i + 1)) {
        const QFileInfo parent(out.filePath(name.left(i)));
        if (link(parent) || (parent.exists() && !parent.isDir())) return false;
    }
    return !link(QFileInfo(out.filePath(name)));
}
}

QString digest(const QByteArray &data)
{
    return QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
}

bool ownedFiles(const QDir &out, const Files &files, QJsonObject &previous, QString *error)
{
    if (!validNames(files.keys())) return fail(error, QStringLiteral("固件输出文件名无效。"));
    if (!loadPrevious(out, previous, error) || !inspect(out, "firmware", previous, error)) return false;
    const QFileInfo notes(out.filePath(checklist));
    if (link(notes) || (notes.exists() && !previous.contains(checklist)))
        return fail(error, QStringLiteral("更新清单归属未知，已停止导出。"));
    // Check removed files as well as replacements. A missing file can be
    // regenerated, but even one locally edited file blocks the transaction.
    for (auto it = previous.constBegin(); it != previous.constEnd(); ++it) {
        const auto path = out.filePath(it.key());
        if (QFile::exists(path) && !unchanged(path, it.value().toString()))
            return fail(error, QStringLiteral("文件已修改，已停止导出。%1").arg(it.key()));
    }
    return true;
}

bool publish(const QDir &out, const Files &files, const QJsonObject &previous, QString *error)
{
    QJsonObject next, disk;
    if (!decode(files.value(manifest), next)) return fail(error, QStringLiteral("生成的交付记录无效。"));
    next.insert(manifest, digest(files.value(manifest)));
    if (next.keys() != files.keys()) return fail(error, QStringLiteral("交付记录与文件列表不一致。"));
    if (!loadPrevious(out, disk, error) || !inspect(out, "firmware", disk, error)) return false;
    if (disk != previous) return fail(error, QStringLiteral("交付记录已被修改，请重新导出。"));

    QStringList changes;
    for (auto it = next.constBegin(); it != next.constEnd(); ++it) {
        const auto name = it.key();
        if (name == manifest) continue;
        if (previous.value(name) != it.value() || !QFile::exists(out.filePath(name)))
            changes.append(name);
        else if (!unchanged(out.filePath(name), it.value().toString()))
            return fail(error, QStringLiteral("导出期间文件已修改。%1").arg(name));
    }
    for (const auto &name : previous.keys())
        if (!next.contains(name) && QFile::exists(out.filePath(name))) changes.append(name);
    if (previous.value(manifest) != next.value(manifest)) changes.append(manifest);
    if (changes.isEmpty()) return true;

    QTemporaryDir stage(out.filePath(".studio-XXXXXX"));
    if (!stage.isValid()) return fail(error, QStringLiteral("无法建立临时导出目录。"));
    // Stage next to the destination, so Windows inherits the user's normal
    // folder ACL instead of the owner-only ACL on the private backup folder.
    const auto suffix = QFileInfo(stage.path()).fileName() + ".part";
    QStringList staged;
    const auto cleanup = qScopeGuard([&] {
        for (const auto &name : staged)
            if (safeParent(out, name)) QFile::remove(out.filePath(name) + suffix);
    });
    for (const auto &name : changes) {
        const auto path = out.filePath(name);
        if (!safeParent(out, name) || !QDir().mkpath(QFileInfo(stage.filePath(name)).path()))
            return fail(error, QStringLiteral("无法准备交付目录。%1").arg(name));
        const auto item = files.constFind(name);
        if (item == files.constEnd()) continue;
        if (!QDir().mkpath(QFileInfo(path).path()))
            return fail(error, QStringLiteral("无法创建固件目录。%1").arg(name));
        QFile f(path + suffix);
        if (!f.open(QIODevice::WriteOnly | QIODevice::NewOnly)) return fail(error, f.errorString());
        staged.append(name);
        if (f.write(item.value()) != item.value().size() || !f.flush()) return fail(error, f.errorString());
    }

    QStringList backed, published;
    for (const auto &name : changes) {
        const auto path = out.filePath(name);
        if (!safeParent(out, name)) break;
        if (QFile::exists(path)) {
            const auto backup = stage.filePath(name);
            if (!previous.contains(name) || !QFile::rename(path, backup)) break;
            backed.append(name);
            if (!unchanged(backup, previous.value(name).toString())) break;
        }
        if (files.contains(name) && !QFile::rename(path + suffix, path)) break;
        published.append(name);
    }
    if (published.size() == changes.size()) return true;

    bool restored = true;
    for (const auto &name : published) {
        if (!files.contains(name)) continue;
        const auto path = out.filePath(name);
        restored &= safeParent(out, name) && unchanged(path, next.value(name).toString()) &&
                    QFile::rename(path, path + suffix);
    }
    for (const auto &name : backed)
        restored &= safeParent(out, name) && QFile::rename(stage.filePath(name), out.filePath(name));
    if (!restored) {
        stage.setAutoRemove(false);
        return fail(error, QStringLiteral("导出中断，未完全恢复，请核对备份。%1").arg(stage.path()));
    }
    return fail(error, QStringLiteral("导出未完成，原文件已保留。请检查文件权限或占用。"));
}
}
