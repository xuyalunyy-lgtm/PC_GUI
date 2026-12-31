#pragma once
#include <QObject>

class QCheckBox;
class QComboBox;
class QLineEdit;
class QScrollArea;
class QSpinBox;
class QStackedWidget;
class QWidget;

namespace studio {
class Document;

class PageInspector final : public QObject {
    Q_OBJECT
public:
    PageInspector(Document &document, bool &refreshing) : doc(document), updating(refreshing) {}
    QWidget *setup(QStackedWidget *stack);
    void refresh();

signals:
    void status(const QString &text);
    void editTargets();

private:
    void bindSettings();
    Document &doc;
    bool &updating;
    QLineEdit *pageName, *pageColor;
    QSpinBox *pageWidth, *pageHeight, *depth;
    QCheckBox *pageInitial, *diagnostics;
    QComboBox *imageFormat, *imageAccess, *imageSwap, *imageCompression, *fontBpp;
};
} // namespace studio
