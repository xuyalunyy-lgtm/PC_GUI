#pragma once

#include <QFileInfo>
#include <QObject>
#include <QThreadPool>
#include <QTimer>
#include <memory>

namespace studio {
class Document;

// One independent lease per document. A crashed process leaves its last
// committed snapshot available, while live windows cannot claim each other.
class DraftStore final : public QObject {
    Q_OBJECT
public:
    DraftStore(Document &document, const QString &directory, QObject *parent = nullptr);
    ~DraftStore() override;

    QFileInfoList available() const;
    bool recover(const QString &name, QString *error, bool discardConfirmed = false);
    bool remove(const QString &name, QString *error);
    bool ownsPath(const QString &path) const;
    void saveNow();
    void discard();

signals:
    void saved();
    void failed(const QString &error);

private:
    struct Lease;
    std::shared_ptr<Lease> claim(const QString &name, QString *error) const;
    void changed();
    void retry(const QString &error);

    Document &doc;
    QString root;
    QTimer idle, deadline;
    QThreadPool writer;
    std::shared_ptr<Lease> current;
    bool writing = false, queued = false;
};
} // namespace studio
