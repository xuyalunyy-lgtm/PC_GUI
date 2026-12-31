#pragma once
#include <QObject>

class QListWidget;
class QTabWidget;
class QWidget;

namespace studio {
class Document;

class WidgetLibrary final : public QObject {
    Q_OBJECT
public:
    WidgetLibrary(QWidget *window, Document &document) : host(window), doc(document) {}
    void setup(QTabWidget *tabs, QList<QWidget *> &editors, bool editingDefinition);
    void refresh();
    void makeComponent();

signals:
    void inserted();
    void status(const QString &text);
    void editDefinition(const QString &id);

private:
    void requestDefinition();
    QWidget *host;
    Document &doc;
    QTabWidget *tabs;
    QListWidget *componentList;
};
} // namespace studio
