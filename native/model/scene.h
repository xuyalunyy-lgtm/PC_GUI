#pragma once
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QList>
#include <QStringList>

namespace studio {
enum class LvglMajor { Invalid, V8, V9 };
enum class Contract { Document, Export };
struct ProjectSettings {
    LvglMajor lvgl;
    QString version;
    int width, height, keepParents;
    QString imageFormat, imageAccess, imageSwap, imageCompression;
    int fontBpp;
    bool diagnostics, dictionary;
    int colorDepth;
    bool swap16;
    QString target;
    bool readsImages() const { return imageAccess == "read" || imageAccess == "readahead"; }
};
enum class Destination { Project, Target, Layout };
struct TargetField {
    QString key, title;
    Destination destination;
    QStringList values = {}, labels = {};
    bool numeric = false;
};
const QList<TargetField> &targetFields();
LvglMajor lvglMajor(const QString &version);
ProjectSettings readSettings(const QJsonObject &project);
QString settingsError(const QJsonObject &project, Contract contract);
QString displayError(const ProjectSettings &settings, bool hasImages);
bool validColor(const QString &value);
bool validAction(const QString &type, const QString &action);

struct WidgetType {
    QString name;
    bool basic, range, value, content, event, multiline, indexed;
    int maxRows; // Zero for controls without a limit on newline-separated rows.
};
// Presentation order in the palette is independent of this stable type order.
const QList<WidgetType> &widgetTypes();
// A process-lifetime descriptor, or nullptr for groups and unknown types.
const WidgetType *widgetType(const QString &name);
QStringList controlTypes();
bool isGroup(const QString &type);
bool isBasicControl(const QString &type);
bool usesRange(const QString &type);
// Maximum newline-separated rows, or zero for controls without a row limit.
int controlRowLimit(const QString &type);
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
    int code = 0; // 1 to 65535: what a link calls it, whatever its place in the list. 0: none
};
// The built-in points, then project["data"] in its order: the firmware IDs.
QList<DataPoint> dataPoints(const QJsonObject &project);
// Empty if project["data"] is valid.
int rowPitch(int pixels);
int rowLimit(int pixels, bool narrow);
QString dataError(const QJsonObject &project);
const DataPoint *findData(const QList<DataPoint> &points, const QString &id);
// A value as the firmware would take it: a number for int and bool, a text
// for text. Undefined if the data point would refuse it.
QJsonValue acceptedValue(const DataPoint &point, const QJsonValue &value);
// Controls a data point can write a value to, and controls that report what
// the user did with them.
bool acceptsValue(const QString &type);
bool reportsEvent(const QString &type);
// A list, a table or a chart: a text data point replaces what it shows.
bool acceptsContent(const QString &type);
// The text shown for a bound value. "{}" stands for the value.
QString defaultTextFormat(const QString &dataId);
QJsonObject mappedState(const QJsonArray &map, int value);
QString boundText(const QJsonObject &widget, const DataPoint &point, const QJsonValue &value);
// Event names of a resolved project, sorted: the firmware IDs.
QStringList eventNames(const QJsonObject &resolved);

// Export targets: one design for more than one board. Each entry of
// project["targets"] has a name and may override the screen size, the LVGL
// version and the image settings of the project. At another screen size the
// layout is scaled to it, unless the target says "layout": "keep".
// Empty if project["targets"] is valid.
QString targetsError(const QJsonObject &project);
QStringList targetNames(const QJsonObject &project);
// The project as that target exports it: without "targets", with the
// overrides applied, and with what only a target has under "target". Empty
// if there is no such target.
QJsonObject targetProject(const QJsonObject &project, const QString &name);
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

QString validateAndResolve(const QJsonObject &project, QJsonObject *expanded, SceneImageCache *cache = nullptr);

// A resolved page only contains display primitives. Its order and coordinates
// are shared between selection, simulation and the firmware emitter.
QJsonObject resolveProject(const QJsonObject &project, QString *error, SceneImageCache *cache = nullptr);
} // namespace studio
