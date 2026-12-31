#pragma once

#include "scene.h"
#include <QJsonArray>
#include <QJsonObject>
#include <QRect>
#include <QSize>
#include <QSet>
#include <QUndoStack>
#include <QVariant>
#include <memory>
#include <optional>

namespace studio {

QJsonObject exampleProject();
QJsonObject makeWidget(const QString &id, const QString &type, QRect rect, const QString &text = {},
                       const QString &bg = "#ffffff", const QString &fg = "#18283d", int fontSize = 16);
QString validate(const QJsonObject &project);

// What the simulated device has sent. The three built-in data points have
// members of their own.
struct Sample {
    int temperature = 36;
    std::optional<bool> alarm, door;
    // The data points of the project, by id: a number or a text. One that
    // is absent has not been sent, and its widgets show the design.
    QJsonObject custom = {};
};

class Document : public QObject {
    Q_OBJECT
public:
    enum Mode { Design, Running, Paused };
    explicit Document(QObject *parent = nullptr);
    std::unique_ptr<Document> verificationSnapshot() const;
    // QUndoStack clears itself after the document members have been destroyed.
    ~Document() override { undo.blockSignals(true); }
    // The project that is edited, saved and exported.
    const QJsonObject &project() const { return data; }
    // The project that is displayed and measured: the same one, or what one
    // export target makes of it. It is derived, and never written back.
    const QJsonObject &shownProject() const { return shown; }
    // The shown project for the builds that run on this computer.
    QJsonObject hostProject() const;
    // The export target being viewed, empty for the project itself. A target
    // is read-only: every edit is refused until the view is the project again.
    QString viewTarget() const { return viewed; }
    bool setViewTarget(const QString &name);
    bool readOnly() const { return !viewed.isEmpty(); }
    // What the user is told while nothing can be edited, otherwise empty.
    QString readOnlyNotice() const;
    // Implicitly shared, validated display primitives, including component
    // instances, overrides and the scaled pixels seen by the generator.
    QJsonObject resolvedProject() const { return shownScene; }
    quint64 projectSerial() const { return serial; }
    QStringList residentPages() const;
    QJsonObject page() const;
    QJsonArray widgets() const;
    QJsonObject selectedWidget() const;
    QJsonObject widgetById(const QString &id) const;
    QJsonObject sourceWidget(const QString &path) const;
    QStringList componentUsers(const QString &definition) const;
    QString instanceParent(const QString &path) const;
    bool insertComponent(const QString &id);
    bool updateDefinition(const QString &id, const QString &name, const QJsonArray &widgets);
    bool removeDefinition(const QString &id);
    bool groupSelection(const QString &layout, const QString &name = {});
    bool detachComponent();
    bool publishOverride();
    bool clearOverride();
    bool reorder(int direction);
    bool resizeSelection(QRect r);
    bool setAnchor(const QString &horizontal, const QString &vertical);
    bool setPageLayout(const QJsonObject &fields);
    bool canMove(const QString &id) const;
    bool toggleLayer(const QString &id, const QString &field);
    bool copySelection();
    bool pasteSelection();
    bool duplicateSelection();
    bool dropControl(const QString &type, QPoint point, const QJsonObject &image = {});
    QJsonArray renderList() const;
    QString pageId() const { return current; }
    QString selection() const { return selected; }
    QStringList selections() const { return group; }
    int selectedRow() const { return positions.value(selected, -1); }
    QString path() const { return filename; }
    // Of what is shown, like the pages, the widgets and the render list.
    QString version() const { return shown["lvgl"].toString(); }
    QSize size() const { return {shown["width"].toInt(), shown["height"].toInt()}; }
    int zoom() const { return scale; }
    Mode mode() const { return state; }
    bool dirty() const { return !undo.isClean(); }
    // Changes with what is shown: an edit, or another view of the project.
    quint64 revision() const { return rev; }
    // Changes with the project only, not with the view of it.
    quint64 projectRevision() const { return edits; }
    quint64 generation() const { return epoch; }
    Sample sample() const { return values; }
    int stackDepth() const { return stack.size(); }
    QUndoStack undo;
    bool load(QJsonObject project, QString *error = nullptr, const QString &file = {});
    bool open(const QString &path, QString *error);
    bool save(const QString &path, QString *error);
    bool select(const QString &id);
    bool selectMany(const QStringList &ids);
    bool moveSelection(QPoint delta);
    bool alignSelection(Qt::AlignmentFlag edge);
    bool switchPage(const QString &id);
    void setZoom(int value);
    bool changeWidget(const QJsonObject &fields);
    bool addWidget(const QString &type);
    bool removeWidget();
    bool addPage();
    bool configurePage(const QString &name, const QString &bg, bool initial, QSize screen);
    bool removePage();
    bool changeProject(const QJsonObject &fields);
    void run();
    void pause();
    void stop(bool stayHere);
    void click(const QString &id);
    void setSample(Sample v);
    bool isVisible(const QJsonObject &item) const;
    // The data points of the project, the built-in ones first.
    const QList<DataPoint> &dataPoints() const { return points; }
    // What the simulated device sent for a data point. Undefined: nothing yet.
    QJsonValue dataValue(const DataPoint &point) const;
signals:
    void resetView();
    void selectionChanged();
    void contentChanged();
    void viewTargetChanged();
    void sampleChanged();
    void modeChanged();
    void zoomChanged();
    void message(const QString &text);
    void confirmationRequested();

private:
    struct Location {
        QString page, widget;
        int zoom = 100;
        QStringList group = {};
    };
    friend class Edit;
    bool edit(QJsonObject next, QString pageId, QString id, const QString &label, QStringList selection = {});
    void restore(const QJsonObject &project, const Location &view, const QJsonObject &expanded);
    void refreshPage();
    QString nextId(const QString &base);
    bool insertItem(QJsonObject w, std::optional<QPoint> drop = {});
    struct SelectionCopy {
        QString page;
        QStringList paths;
        QJsonArray nodes, videos;
        QList<QRect> rects;
    };
    SelectionCopy clipboard;
    static QSet<QString> referencedVideos(const QJsonArray &items);
    bool capture(SelectionCopy &copy);
    bool paste(const SelectionCopy &copy, bool inPlace);
    bool protectedLayer(const QString &path, bool descendants = false);
    QRect contentArea(const QString &parent) const;
    bool replaceSiblings(const QString &parent, const QJsonArray &children, const QString &selection,
                         const QString &title);
    bool applyEdits(const QHash<QString, QJsonObject> &changes, const QString &title);
    // Every entry point that edits starts with this. True, with the reason
    // sent as a message, while an export target is viewed.
    bool viewOnly();
    bool showTarget(const QString &name, QString *reason);
    QSet<QString> reservedIds;
    QJsonObject data, resolved;
    // What is displayed: data and resolved themselves, or those of the
    // export target `viewed`.
    QJsonObject shown, shownScene;
    QString viewed;
    SceneImageCache imageCache;
    QString filename, current, selected;
    QByteArray savedDigest;
    QStringList group;
    QStringList stack;
    int firstResident = 0;
    quint64 serial = 0;
    QHash<QString, int> positions;
    Mode state = Design;
    Sample values;
    QList<DataPoint> points;
    Location origin;
    QJsonObject pausePoint;
    int scale = 100;
    quint64 rev = 0, epoch = 0, edits = 0;
};
} // namespace studio
