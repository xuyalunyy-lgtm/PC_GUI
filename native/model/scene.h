#pragma once
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QStringList>

namespace studio {
QStringList controlTypes();
bool isGroup(const QString &type);
bool usesRange(const QString &type);
QString kindOf(const QJsonObject &w);
int anchorOffset(const QString &anchor, int available, int extent);

// One document's last successful resolution. Only the resolver can populate
// the cache. Export and standalone validation always start without one.
class SceneImageCache {
public:
    struct Entry {
        QJsonObject input, output;
    };
    using Images = QHash<QPair<QString, QString>, Entry>;

private:
    Images images;
    friend QJsonObject resolveProject(const QJsonObject &, QString *, SceneImageCache *);
};

// A resolved page only contains display primitives. Its order and coordinates
// are shared between selection, simulation and the firmware emitter.
QJsonObject resolveProject(const QJsonObject &project, QString *error, SceneImageCache *cache = nullptr);
} // namespace studio
