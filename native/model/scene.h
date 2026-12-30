#pragma once
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QList>
#include <QStringList>

namespace studio {
QStringList controlTypes();
bool isGroup(const QString &type);
bool usesRange(const QString &type);
QString kindOf(const QJsonObject &w);

// A value the application writes and the UI shows. The firmware keeps the
// latest one of each. "temperature", "alarm" and "door" always exist.
struct DataPoint {
    QString id, name;
    QString type;                 // int, bool or text
    int minimum = 0, maximum = 1; // int: inclusive range
    int length = 0;               // text: UTF-8 bytes it may hold
    QString chars;                // text: what it may contain besides ASCII
    bool builtin = false;
};
// The built-in points, then project["data"] in its order: the firmware IDs.
QList<DataPoint> dataPoints(const QJsonObject &project);
// Empty if project["data"] is valid.
QString dataError(const QJsonObject &project);
const DataPoint *findData(const QList<DataPoint> &points, const QString &id);
// A value as the firmware would take it: a number for int and bool, a text
// for text. Undefined if the data point would refuse it.
QJsonValue acceptedValue(const DataPoint &point, const QJsonValue &value);
// Controls a data point can write a value to, and controls that report what
// the user did with them.
bool acceptsValue(const QString &type);
bool reportsEvent(const QString &type);
// The text shown for a bound value. "{}" stands for the value.
QString defaultTextFormat(const QString &dataId);
QString boundText(const QJsonObject &widget, const DataPoint &point, const QJsonValue &value);
// Event names of a resolved project, sorted: the firmware IDs.
QStringList eventNames(const QJsonObject &resolved);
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
