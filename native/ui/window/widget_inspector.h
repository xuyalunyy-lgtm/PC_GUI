#pragma once
#include <QHash>
#include <QJsonObject>
#include <QObject>
#include <QSet>

class QComboBox;
class QFormLayout;
class QHBoxLayout;
class QLabel;
class QLineEdit;
class QMainWindow;
class QDockWidget;
class QPushButton;
class QTabBar;
class QWidget;

namespace studio {
class Document;

// The property sheet and the advanced editor share one set of binding drafts.
// The document owns committed edits, and the host coordinates selection changes.
class WidgetInspector final : public QObject {
    Q_OBJECT
public:
    WidgetInspector(QMainWindow *window, Document &document, bool &refreshing, bool definition)
        : host(window), doc(document), updating(refreshing), editingDefinition(definition) {}
    QWidget *setup();
    void filter();
    QDockWidget *setupAdvanced();
    void refreshDataChoices();
    void refreshDraft();
    void refreshWidget(const QJsonObject &w);
    void changeLayout(bool page);
    void setEditable(bool enabled);
    void setPages(const QJsonArray &pages);
    bool hasDrafts() const { return !drafts.isEmpty(); }
    void clearDrafts() { drafts.clear(); }

signals:
    void dataChanged();
    void status(const QString &text);
    void editDataPoints();
    void refreshSelection();

private:
    struct RowContext {
        QString category;
        QHBoxLayout *pair = nullptr;
    };
    void addSection(RowContext &row, const QString &title);
    void addField(RowContext &context, const QString &key, const QString &name, QWidget *widget);
    void addDesignFields();
    void addBindingFields();
    void editControl();
    void editStateMaps();
    void updateStructureTools();
    QString draftKey() const;

    QMainWindow *host;
    Document &doc;
    bool &updating;
    const bool editingDefinition;
    QWidget *properties;
    QTabBar *propertyTabs;
    QLineEdit *search;
    QFormLayout *fields;
    QHash<QString, QWidget *> inputs;
    QHash<QString, QPushButton *> sections;
    QSet<QString> pinned;
    QString propertyType;
    QLabel *selectedName, *instanceLabel, *draftLabel, *noResults;
    QPushButton *contentButton, *layoutButton, *publishButton, *resetButton, *detachButton;
    QPushButton *advancedButton, *stateMaps = nullptr;
    QComboBox *signal = nullptr, *action, *draftSignal = nullptr, *draftAction, *draftTarget;
    QComboBox *textSource = nullptr, *valueSource = nullptr;
    QJsonValue loadedData = QJsonValue::Null;
    QDockWidget *advanced;
    struct Draft {
        QJsonObject patch;
        quint64 revision;
    };
    QHash<QString, Draft> drafts;
};
} // namespace studio
