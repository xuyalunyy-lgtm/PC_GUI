#include "exporter.h"
#include "pipeline.h"
#include "image_export.h"
#include "integration.h"
#include "dictionary.h"
#include <QLockFile>

namespace studio {
namespace {
using delivery::Files;
using generation::fail;
using generation::Summary;

bool emitLayout(const QJsonObject &project, Files &files, const QString &fontPath, Summary &summary,
                QString *error, QFile *simulatorAssets = nullptr) {
    generation::Analysis plan;
    if (!generation::analyze(project, plan, summary, error))
        return false;

    auto &media = summary.media;
    generation::Images images(plan.settings, media.format);
    generation::PageOutput pages;
    if (!generation::emitPages(plan, summary.pageNames, images, pages, files, error))
        return false;

    images.describe(plan, media);
    const bool fonts = pages.labels || !plan.controls.isEmpty();
    media.glyphBits = fonts && !pages.glyphs.isEmpty() ? plan.settings.fontBpp : 0;
    if (!generation::emitRuntime(plan, summary, pages, files, error))
        return false;
    if (fonts && !emitFonts(pages.glyphs, fontPath, files, error, media.glyphBits))
        return false;
    // The simulator streams its pixels to disk. Do not create that file
    // until all templates and fonts have passed validation.
    return images.write(files, simulatorAssets, error);
}
} // namespace

bool exportSimulatorFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                             const QString &fontPath) {
    if (error)
        error->clear();
    const QDir out(outputDir);
    if (out.dirName() != "output" || !out.mkpath(".") || !out.mkdir("firmware"))
        return fail(error, QStringLiteral("模拟器需要全新的临时目录 output/firmware。"));
    QString reason;
    const auto expanded = resolveProject(project, &reason);
    if (expanded.isEmpty() || !reason.isEmpty())
        return fail(error, reason.isEmpty() ? QStringLiteral("无法展开工程。") : reason);
    Files files;
    Summary summary;
    QFile assets(out.filePath("firmware/studio_pixels.bin"));
    if (!emitLayout(expanded, files, fontPath, summary, error, &assets))
        return false;
    generation::emitSourceList(files);
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        QFile file(out.filePath(it.key()));
        if (!out.mkpath(QFileInfo(file).path()) || !file.open(QIODevice::WriteOnly | QIODevice::NewOnly) ||
            file.write(it.value()) != it.value().size() || !file.flush())
            return fail(error, QStringLiteral("写入模拟器代码失败。") + file.errorString());
    }
    return true;
}

bool exportTargets(const QJsonObject &project, const QString &outputDir, QString *error,
                   const QString &fontPath) {
    const auto names = targetNames(project);
    if (names.isEmpty())
        return exportFirmware(project, outputDir, error, fontPath);
    if (error)
        error->clear();
    if (outputDir.trimmed().isEmpty())
        return fail(error, QStringLiteral("请选择独立的导出目录。"));
    const auto issue = targetsError(project);
    if (!issue.isEmpty())
        return fail(error, issue);
    // Each target is a delivery of its own in a folder of its own. Files
    // beside them would be mistaken for part of one, or lost track of.
    QDir out(outputDir);
    if (out.exists() && !out.entryList(QDir::Files | QDir::Hidden | QDir::System).isEmpty())
        return fail(error,
                    QStringLiteral("有多个导出目标时，导出目录里只能有各目标的子目录。请选择空目录。"));
    QStringList done;
    for (const auto &name : names) {
        QString reason;
        if (exportFirmware(targetProject(project, name), out.filePath(name), &reason, fontPath)) {
            done.append(name);
            continue;
        }
        reason = QStringLiteral("导出目标 ") + name + QStringLiteral("：") + reason;
        if (!done.isEmpty())
            reason += QStringLiteral("\n已写出的目标：") + done.join(QStringLiteral("、"));
        return fail(error, reason);
    }
    return true;
}

bool exportFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                    const QString &fontPath) {
    if (error)
        error->clear();
    if (outputDir.trimmed().isEmpty())
        return fail(error, QStringLiteral("请选择独立的导出目录。"));
    Files files;
    QString reason;
    const auto expanded = resolveProject(project, &reason);
    if (expanded.isEmpty() || !reason.isEmpty())
        return fail(error, reason.isEmpty() ? QStringLiteral("无法展开工程。") : reason);
    Summary summary;
    if (!emitLayout(expanded, files, fontPath, summary, error))
        return false;
    QDir out(outputDir);
    if (!out.mkpath("."))
        return fail(error, QStringLiteral("无法创建导出目录。"));
    QLockFile lock(out.filePath(".studio-export.lock"));
    lock.setStaleLockTime(0); // A large export may outlast the default stale interval.
    if (!lock.tryLock())
        return fail(error, QStringLiteral("无法锁定导出目录。"));
    QString integration, dictionaryNotes;
    const auto &media = summary.media;
    if (!emitIntegration(expanded, summary.pageNames, !media.videos.isEmpty(), media.assetFile > 0,
                         media.readAhead, files, integration, error))
        return false;
    if (expanded["dictionary"].toBool() && !dictionary::emitFiles(expanded, files, dictionaryNotes, error))
        return false;
    generation::emitGuides(summary, files);
    generation::emitSourceList(files);
    QJsonObject previous;
    if (!generation::emitChecklist(out, project, media, integration, dictionaryNotes, files, previous, error))
        return false;
    return delivery::publish(out, files, previous, error);
}
} // namespace studio
