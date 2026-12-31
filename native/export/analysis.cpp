#include "pipeline.h"
#include <QCryptographicHash>
#include <QRegularExpression>

namespace studio::generation {
namespace {
// Keep readable names for ordinary IDs. Bound external C identifiers and
// disambiguate mixed case, punctuation and Unicode even on case-folding disks.
QByteArray pageName(const QString &id, QSet<QByteArray> &used) {
    static const QRegularExpression simple(QStringLiteral("\\A[a-z0-9_]{1,18}\\z"));
    QByteArray key =
        simple.match(id).hasMatch()
            ? id.toLatin1()
            : "p_" + QCryptographicHash::hash(id.toUtf8(), QCryptographicHash::Sha256).toHex().left(16);
    const auto base = key;
    for (int i = 2; used.contains(key); ++i)
        key = base.left(12) + "_" + QByteArray::number(i);
    used.insert(key);
    return "studio_page_" + key;
}

// Names are display-only metadata in the handoff notes. Never treat a name
// as a path, C identifier, Markdown link or instruction to read a file.
QString displayFilename(QString value) {
    value = value.replace('\\', '/').section('/', -1).left(255);
    QString result;
    for (const auto cp : value.toUcs4()) {
        if (QChar::isSpace(cp))
            result += ' ';
        else if (!QChar::isPrint(cp) || cp == '`' || cp == '<' || cp == '>')
            result += '_';
        else
            result += QChar::fromUcs4(cp);
    }
    result = result.trimmed();
    return result.isEmpty() ? QStringLiteral("未提供文件名") : result;
}

} // namespace

bool analyze(const QJsonObject &project, Analysis &plan, Summary &summary, QString *error) {
    if (const auto issue = settingsError(project, Contract::Export); !issue.isEmpty())
        return fail(error, issue);
    plan.settings = readSettings(project);
    plan.pages = project["pages"].toArray();
    const auto &settings = plan.settings;
    const auto &pages = plan.pages;
    auto &media = summary.media;
    media.diagnostics = settings.diagnostics;
    media.format = firmware::imageFormat(project);
    QSet<QString> used;
    for (int i = 0; i < pages.size(); ++i) {
        const auto page = pages.at(i).toObject();
        const auto id = page["id"].toString();
        if (id.isEmpty() || id.contains(QChar::Null) || plan.indices.contains(id))
            return fail(error, QStringLiteral("页面标识无效或重复。"));
        plan.indices.insert(id, i);
        for (auto item : page["widgets"].toArray()) {
            const auto widget = item.toObject();
            const auto type = widget["type"].toString();
            if (!widgetType(type))
                return fail(error, QStringLiteral("页面 %1 包含不支持的控件 %2。").arg(id, type));
            used.insert(type);
            if (type == "image") {
                const auto frames = widget["frames"];
                const auto count = frames.toArray().size();
                const auto period = widget["frameMs"].isUndefined() ? 0 : widget["frameMs"].toInt(-1);
                if ((!frames.isUndefined() && !frames.isArray()) || count > 31 ||
                    (count ? period < 20 || period > 5000 : period != 0))
                    return fail(error, QStringLiteral("页面 %1 的图片帧数或播放间隔无效。").arg(id));
                plan.sequences |= count > 0;
                const auto clip = widget["videoId"].toString();
                if (!clip.isEmpty())
                    media.videos.insert(clip, VideoInfo{});
            }
        }
    }
    media.images = used.remove("image");
    if (const auto issue = displayError(settings, media.images); !issue.isEmpty())
        return fail(error, issue);
    plan.buttons = used.contains("button");
    for (const auto &type : widgetTypes())
        if (type.basic)
            used.remove(type.name);
    plan.controls = used.values();
    plan.controls.sort();
    plan.initial = plan.indices.value(project["initialPage"].toString(), -1);
    if (plan.initial < 0)
        return fail(error, QStringLiteral("起始页面不存在。"));
    if (!media.videos.isEmpty()) {
        // resolveProject validates references. Never decode or emit mp4 here.
        for (const auto &entry : project["videos"].toArray()) {
            const auto asset = entry.toObject();
            auto it = media.videos.find(asset["id"].toString());
            if (it != media.videos.end())
                it.value() = {displayFilename(asset["name"].toString()), asset["durationMs"].toInt()};
        }
    }
    // Reserve public identifiers, the page ID header guard, runtime symbols
    // and the object basename of core/studio_page_stack.c.
    QSet<QByteArray> taken{"count", "invalid", "ids_h", "t", "index", "sequences", "stack"};
    for (const auto &page : pages)
        summary.pageNames.append(pageName(page.toObject()["id"].toString(), taken));
    plan.points = dataPoints(project);
    plan.events = eventNames(project);
    return true;
}
} // namespace studio::generation
