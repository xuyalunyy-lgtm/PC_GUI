#pragma once
#include "resource_estimate.h"
#include <QThreadPool>
#include <QTimer>

namespace studio {
class Document;

// Small display records only. The model does not own a copy of the pixels.
struct ResourceRow {
    QString pageId, widgetId, pageName, name, detail, advice;
    qint64 flash = 0, ram = 0, media = 0;
};
struct ResourceResult {
    quint64 serial = 0, revision = 0;
    QString version;
    QStringList stack;
    FlashReport flash;
    RamReport ram;
    QList<ResourceRow> rows, assets;
};

// Coalesce input bursts, run one bounded worker and reject superseded results.
// A page switch reuses the last Flash breakdown, not the previous page's RAM.
class ResourceMonitor final : public QObject {
    Q_OBJECT
public:
    ResourceMonitor(Document &source, QObject *parent);
    ~ResourceMonitor() override;
    const ResourceResult &result() const { return latest; }
    bool pending() const { return requested != delivered; }
    RamSettings settings() const { return deviceSettings; }
    void setSettings(const RamSettings &settings);
signals:
    void updating();
    void updated();

private:
    void schedule();
    void start();
    struct Worker;
    std::unique_ptr<Worker> worker;
    Document &doc;
    QTimer debounce;
    QThreadPool pool;
    quint64 requested = 0, delivered = 0, wantedRevision = 0;
    QStringList wantedStack;
    RamSettings deviceSettings;
    bool wantedVideo = true;
    bool running = false;
    ResourceResult latest;
};
} // namespace studio
