#pragma once
#include "verifier.h"
#include <QThreadPool>

class QAction;
class QLabel;
class QMainWindow;
class QPushButton;

namespace studio {
// Verification, its freshness and the export job share a single lifetime.
// The editor decides when to close. A pending close can be withdrawn.
class Delivery final : public QObject {
    Q_OBJECT
public:
    Delivery(QMainWindow *window, Document &document, bool definition)
        : host(window), doc(document), editingDefinition(definition) {}
    void setup(QAction *check, QAction *generate);
    void verify();
    void exportFiles();
    void startExport(const QString &directory);
    void showResult();
    bool deferClose();
    void showVerification(bool show);

signals:
    void status(const QString &text);
    void compiledSize(quint64 revision, qint64 flash, qint64 staticRam, QString message);

private:
    void expireVerification();
    void expireForView();
    void finishExport(const QString &directory, quint64 revision, bool ok, const QString &error);

    QMainWindow *host;
    Document &doc;
    const bool editingDefinition;
    QAction *verifyAction, *exportAction;
    QPushButton *cancelClose;
    bool exporting = false;
    QLabel *checkLabel;
    QString checkResult = "尚未验证";
    bool stale = false, checked = false, viewExpired = false;
    Verifier verifier;
    // Drains before the other members are destroyed, even on application quit.
    QThreadPool exportPool;
};
} // namespace studio
