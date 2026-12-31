#pragma once
#include "preview.h"
#include <QTemporaryDir>
#include <QThreadPool>
#include <memory>

namespace studio {
// A verifier always owns a private project snapshot, preview and output directory.
// It never borrows the editor's latest frame or a user's firmware directory.
class Verifier final : public QObject {
    Q_OBJECT
public:
    explicit Verifier(QObject *parent = nullptr);
    ~Verifier() override;
    void start(const Document &source);
    void cancel();
    bool busy() const { return bool(workspace); }
    // The last run got as far as comparing a page and found a difference.
    // Any other failure leaves the generated code unjudged.
    bool differed() const { return mismatch; }
    static QString compare(const QImage &expected, const QByteArray &actual, const Document &snapshot);
signals:
    void completed(bool success, QString message);
    void progress(QString message);
    void compiledSize(quint64 revision, qint64 flash, qint64 staticRam, QString message);

private:
    void finish(bool ok, QString text);
    void compile();
    void nextPage();
    void run();
    void checkFrame();
    int pageIndex = 0, pageCount = 0;
    qsizetype pixelCount = 0;
    void cleanup();
    void launch(const QString &program, const QStringList &args, bool compiler);
    std::unique_ptr<Document> snapshot;
    QThreadPool generator;
    QString phase, tools;
    QStringList linkArgs;
    quint64 sourceRevision = 0;
    bool sizeReported = false;
    bool mismatch = false;
    QByteArray frame, header, inputs;
    QTimer timeout;
    QImage reference;
    QProcess *process = nullptr;
    void *job = nullptr;
    std::unique_ptr<Preview> preview;
    // A cancelled export can finish writing only to its own temporary folder.
    std::shared_ptr<QTemporaryDir> workspace;
};
} // namespace studio
