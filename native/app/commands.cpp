#include "commands.h"
#include "document.h"
#include "exporter.h"
#include "resource_estimate.h"
#include "verifier.h"

#include <QDir>
#include <QEventLoop>
#include <QJsonArray>
#include <QTemporaryDir>
#include <QTimer>

namespace studio {
namespace {
CommandResult failure(CommandResult::Status status, const QString &message) {
    return {status, message, {}};
}

// Checked as the editor checks a project that it opens.
bool openProject(const QString &path, Document &doc, CommandResult &result) {
    QString error;
    if (doc.open(path, &error))
        return true;
    result = failure(CommandResult::Unreadable, error);
    return false;
}

// Empty if the project has every one of these targets.
QString missingTarget(const QJsonObject &project, const QStringList &wanted) {
    const auto names = targetNames(project);
    for (const auto &name : wanted)
        if (!names.contains(name))
            return names.isEmpty()
                       ? QString("工程没有定义导出目标，找不到 %1。").arg(name)
                       : QString("工程里没有导出目标 %1，已有的目标：%2。").arg(name, names.join("、"));
    return {};
}

// The targets in the order of the project, each with what it overrides applied.
QJsonArray targetRows(const QJsonObject &project) {
    QJsonArray rows;
    for (const auto &name : targetNames(project)) {
        const auto board = targetProject(project, name);
        rows.append(QJsonObject{
            {"name", name}, {"width", board["width"]}, {"height", board["height"]}, {"lvgl", board["lvgl"]}});
    }
    return rows;
}

QString screen(const QJsonObject &project) {
    return QString("LVGL %1，%2 × %3，%4 页")
        .arg(project["lvgl"].toString())
        .arg(project["width"].toInt())
        .arg(project["height"].toInt())
        .arg(project["pages"].toArray().size());
}

QJsonObject screenData(const QJsonObject &project) {
    return {{"lvgl", project["lvgl"]},
            {"width", project["width"]},
            {"height", project["height"]},
            {"pages", int(project["pages"].toArray().size())}};
}

QString amount(qint64 bytes) {
    QString text = QString::number(bytes) + " 字节";
    if (bytes >= 1024) {
        const bool mib = bytes >= 1024 * 1024;
        text += QString("（%1 %2）")
                    .arg(double(bytes) / (mib ? 1048576 : 1024), 0, 'f', 2)
                    .arg(mib ? "MiB" : "KiB");
    }
    return text;
}

QString native(const QString &path) {
    return QDir::toNativeSeparators(path);
}
} // namespace

CommandResult validateProject(const QString &path) {
    Document doc;
    CommandResult result;
    if (!openProject(path, doc, result))
        return result;
    const auto &project = doc.project();
    const auto names = targetNames(project);
    // As the dialog of the export targets: a target that cannot be built is
    // better found here than at export.
    for (const auto &name : names) {
        QString reason;
        const auto scene = resolveProject(targetProject(project, name), &reason);
        if (scene.isEmpty() || !reason.isEmpty())
            return failure(CommandResult::Unreadable,
                           "导出目标 " + name + "：" +
                               (reason.isEmpty() ? QString("无法展开工程。") : reason));
    }
    result.message = "工程有效：" + screen(project) +
                     (names.isEmpty() ? QString() : QString("，%1 个导出目标").arg(names.size())) + "。";
    result.data = screenData(project);
    result.data["targets"] = targetRows(project);
    return result;
}

CommandResult listTargets(const QString &path) {
    Document doc;
    CommandResult result;
    if (!openProject(path, doc, result))
        return result;
    const auto rows = targetRows(doc.project());
    qsizetype longest = 0;
    for (const auto row : rows)
        longest = qMax(longest, row.toObject()["name"].toString().size());
    QStringList lines;
    for (const auto item : rows) {
        const auto row = item.toObject();
        lines.append(QString("%1  %2 × %3  LVGL %4")
                         .arg(row["name"].toString().leftJustified(longest))
                         .arg(row["width"].toInt())
                         .arg(row["height"].toInt())
                         .arg(row["lvgl"].toString()));
    }
    result.message = rows.isEmpty() ? QString("工程没有定义导出目标。") : lines.join('\n');
    result.data["targets"] = rows;
    return result;
}

CommandResult exportProject(const QString &path, const QString &directory, const QStringList &targets) {
    Document doc;
    CommandResult result;
    if (!openProject(path, doc, result))
        return result;
    auto project = doc.project();
    if (!targets.isEmpty()) {
        const auto missing = missingTarget(project, targets);
        if (!missing.isEmpty())
            return failure(CommandResult::Failed, missing);
        // Without the other rows exportTargets() writes the chosen targets
        // exactly as a complete export does, each in its own folder.
        QJsonArray chosen;
        for (const auto row : project.value("targets").toArray())
            if (targets.contains(row.toObject()["name"].toString()))
                chosen.append(row);
        project["targets"] = chosen;
    }
    QString error;
    if (!exportTargets(project, directory, &error))
        return failure(CommandResult::Failed, error);
    const QDir out(directory);
    const auto names = targetNames(project);
    QJsonArray outputs;
    QStringList lines;
    if (names.isEmpty()) {
        outputs.append(QJsonObject{{"target", QJsonValue()}, {"directory", native(out.absolutePath())}});
        lines.append("生成完成：" + native(out.absoluteFilePath("firmware")));
    }
    for (const auto &name : names) {
        outputs.append(QJsonObject{{"target", name}, {"directory", native(out.absoluteFilePath(name))}});
        lines.append(
            QString("生成完成（%1）：%2").arg(name, native(out.absoluteFilePath(name + "/firmware"))));
    }
    result.message = lines.join('\n');
    result.data = {{"directory", native(out.absolutePath())}, {"outputs", outputs}};
    return result;
}

CommandResult estimateProject(const QString &path, const QString &target) {
    Document doc;
    CommandResult result;
    if (!openProject(path, doc, result))
        return result;
    auto scene = doc.resolvedProject();
    if (!target.isEmpty()) {
        const auto missing = missingTarget(doc.project(), {target});
        if (!missing.isEmpty())
            return failure(CommandResult::Failed, missing);
        QString reason;
        scene = resolveProject(targetProject(doc.project(), target), &reason);
        if (scene.isEmpty() || !reason.isEmpty())
            return failure(CommandResult::Failed,
                           "导出目标 " + target + "：" +
                               (reason.isEmpty() ? QString("无法展开工程。") : reason));
    }
    FlashEstimator estimator;
    const auto flash = estimator.estimate(scene);
    if (!flash.error.isEmpty())
        return failure(CommandResult::Failed, flash.error);
    // The device parameters of the resource panel (display buffers, decoder,
    // stacks) are settings of one editor, not of the project: left out here.
    const auto ram = estimateRam(scene, {}, {}, true, &flash);
    // A project that reads its images delivers their pixels as a file. Only
    // the rest has to fit the chip.
    const qint64 file = ram.readImages ? flash.images + flash.animations : 0;
    const QString pictures =
        "  静图与视频封面：" + amount(flash.images) + "\n  动图全部帧：" + amount(flash.animations);
    const QString program = "  字体字形：" + amount(flash.fonts) + "\n  控件与页面常量：" +
                            amount(flash.metadata) + "\n  生成代码：" + amount(flash.code);
    QStringList lines{screen(scene) + (target.isEmpty() ? QString() : "，导出目标 " + target)};
    if (file)
        lines << "片内 Flash：" + amount(flash.total() - file) << program
              << "图片文件（SD 卡或外部 Flash）：" + amount(file) << pictures;
    else
        lines << "工程 Flash：" + amount(flash.total()) << pictures << program;
    lines << "UI RAM（起始页）：" + amount(ram.total()) << "  生成模块静态区：" + amount(ram.staticBytes)
          << "  LVGL 常驻：" + amount(ram.resident) << "  起始页对象：" + amount(ram.current)
          << "  视频帧缓冲：" + amount(ram.video)
          << "UI RAM 峰值：" + amount(ram.peak) + (ram.peakPath.isEmpty() ? QString() : "，" + ram.peakPath)
          << "LVGL 堆峰值：" + amount(ram.heapPeak());
    // What the numbers assume and leave out.
    for (const auto &note : {flash.note, ram.note})
        if (!note.isEmpty())
            lines << note;
    result.message = lines.join('\n');
    result.data = screenData(scene);
    result.data["target"] = target.isEmpty() ? QJsonValue() : QJsonValue(target);
    result.data["flash"] = QJsonObject{{"total", flash.total()},
                                       {"firmware", flash.total() - file},
                                       {"assetFile", file},
                                       {"images", flash.images},
                                       {"animations", flash.animations},
                                       {"fonts", flash.fonts},
                                       {"metadata", flash.metadata},
                                       {"code", flash.code}};
    result.data["ram"] =
        QJsonObject{{"total", ram.total()},     {"static", ram.staticBytes}, {"resident", ram.resident},
                    {"page", ram.current},      {"video", ram.video},        {"peak", ram.peak},
                    {"peakPath", ram.peakPath}, {"heapPeak", ram.heapPeak()}};
    return result;
}

CommandResult verifyProject(const QString &path, const QString &target,
                            const std::function<void(const QString &)> &progress) {
    const auto failed = [](CommandResult::Status status, const QString &message) {
        auto result = failure(status, message);
        result.data["different"] = false;
        return result;
    };
    Document doc;
    QString error;
    if (!doc.open(path, &error))
        return failed(CommandResult::Unreadable, error);
    QStringList ignored;
    if (!target.isEmpty()) {
        const auto missing = missingTarget(doc.project(), {target});
        if (!missing.isEmpty())
            return failed(CommandResult::Failed, missing);
        auto project = targetProject(doc.project(), target);
        // The verifier draws on a 16-bit display with the low byte first. The
        // export for another display does not compile for it, and its pages
        // and layout are the same without these two settings.
        // value(): operator[] of an object that is not const adds the key.
        auto board = project.value("target").toObject();
        if (board.contains("colorDepth") && board.value("colorDepth") != 16)
            ignored.append("colorDepth");
        if (board.value("swap16").toBool())
            ignored.append("swap16");
        if (!ignored.isEmpty()) {
            // What only the export checks about them still decides the answer.
            QTemporaryDir scratch(QDir::temp().filePath("lvgl-check-XXXXXX"));
            if (!scratch.isValid())
                return failed(CommandResult::Failed,
                              "无法建立核对临时目录，请检查权限和可用空间。\n" + scratch.errorString());
            if (!exportFirmware(project, scratch.filePath("output"), &error))
                return failed(CommandResult::Failed, "导出目标 " + target + "：" + error);
            for (const auto &key : ignored)
                board.remove(key);
            project["target"] = board;
        }
        if (!doc.load(project, &error))
            return failed(CommandResult::Failed, "导出目标 " + target + "：" + error);
        if (!ignored.isEmpty() && progress)
            progress(QString("导出目标 %1 的 %2 是板端屏幕的设置，本机按 16 位色深、低字节在前核对页面。")
                         .arg(target, ignored.join("、")));
    }
    CommandResult result;
    QEventLoop loop;
    Verifier verifier;
    QObject::connect(&verifier, &Verifier::progress, &loop, [&progress](const QString &message) {
        if (progress)
            progress(message);
    });
    QObject::connect(&verifier, &Verifier::completed, &loop, [&](bool ok, const QString &message) {
        result.status = ok                    ? CommandResult::Done
                        : verifier.differed() ? CommandResult::Different
                                              : CommandResult::Failed;
        result.message = message;
        loop.quit();
    });
    // start() can finish at once. Let it do so inside the loop.
    QTimer::singleShot(0, &verifier, [&] { verifier.start(doc); });
    loop.exec();
    result.data = screenData(doc.project());
    result.data["target"] = target.isEmpty() ? QJsonValue() : QJsonValue(target);
    result.data["different"] = result.status == CommandResult::Different;
    result.data["ignored"] = QJsonArray::fromStringList(ignored);
    return result;
}
} // namespace studio
