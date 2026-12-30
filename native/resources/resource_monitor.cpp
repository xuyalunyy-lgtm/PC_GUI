#include "resource_monitor.h"
#include "catalog.h"
#include "document.h"

namespace studio {
namespace {
QString joined(const QString &a, const QString &b) {
    return a.isEmpty() ? b : b.isEmpty() ? a : a + " · " + b;
}
} // namespace

struct ResourceMonitor::Worker {
    FlashEstimator estimator;
    quint64 cachedRevision = 0;
    FlashReport cached;

    void analyze(ResourceResult &out, const QJsonObject &scene, const RamSettings &settings,
                 bool videoVisible) {
        if (cachedRevision != out.revision) {
            cached = estimator.estimate(scene);
            cachedRevision = out.revision;
        }
        out.flash = cached;
        if (!cached.error.isEmpty())
            return;
        out.ram = estimateRam(scene, out.stack, settings, videoVisible, &cached);
        const auto pages = scene.value("pages").toArray();
        if (pages.size() != out.ram.pages.size() || pages.size() != cached.pages.size()) {
            out.flash.error = "资源统计缺少页面";
            return;
        }
        for (const auto &asset : cached.assets) {
            const auto page = pages.at(asset.page).toObject();
            const auto w = page["widgets"].toArray().at(asset.widget).toObject();
            out.assets.append({page["id"].toString(),
                               w["id"].toString(),
                               page["name"].toString().trimmed(),
                               asset.name.isEmpty() ? layerName(w) : asset.name,
                               asset.detail,
                               {},
                               asset.bytes,
                               0,
                               0});
        }
        for (int p = 0; p < pages.size(); ++p) {
            const auto page = pages.at(p).toObject();
            const auto id = page.value("id").toString();
            const auto title = page.value("name").toString().trimmed();
            const auto &flash = cached.pages.at(p);
            const auto &ram = out.ram.pages.at(p);
            const auto widgets = page.value("widgets").toArray();
            if (widgets.size() != flash.widgets.size() || widgets.size() != ram.widgets.size()) {
                out.flash.error = "控件统计与画布不一致";
                return;
            }
            out.rows.append({id,
                             {},
                             title,
                             title,
                             QString("%1 个控件").arg(widgets.size()),
                             {},
                             flash.bytes,
                             ram.total()});
            for (int w = 0; w < widgets.size(); ++w) {
                const auto object = widgets.at(w).toObject();
                const auto &f = flash.widgets.at(w);
                const auto &r = ram.widgets.at(w);
                const auto name = layerName(object);
                const auto detail = joined(f.detail, r.detail);
                out.rows.append({id, object.value("id").toString(), title, name,
                                 detail.isEmpty() ? controlName(object.value("type").toString()) : detail,
                                 f.advice, f.bytes, r.bytes + r.video, f.media});
            }
        }
    }
};

ResourceMonitor::ResourceMonitor(Document &source, QObject *parent)
    : QObject(parent), worker(std::make_unique<Worker>()), doc(source) {
    pool.setMaxThreadCount(1);
    debounce.setSingleShot(true);
    connect(&debounce, &QTimer::timeout, this, &ResourceMonitor::start);
    connect(&doc, &Document::resetView, this, &ResourceMonitor::schedule);
    connect(&doc, &Document::sampleChanged, this, &ResourceMonitor::schedule);
    connect(&doc, &Document::modeChanged, this, &ResourceMonitor::schedule);
    schedule();
}
ResourceMonitor::~ResourceMonitor() {
    debounce.stop();
    pool.waitForDone();
}
void ResourceMonitor::setSettings(const RamSettings &settings) {
    if (deviceSettings == settings)
        return;
    deviceSettings = settings;
    ++requested;
    debounce.start(40);
    emit updating();
}
void ResourceMonitor::schedule() {
    const auto stack = doc.residentPages();
    bool videoVisible = true;
    if (doc.mode() != Document::Design && doc.project().contains("videos")) {
        for (auto value : doc.widgets()) {
            const auto widget = value.toObject();
            if (!widget.value("videoId").toString().isEmpty()) {
                videoVisible = doc.isVisible(widget);
                break;
            }
        }
    }
    if (requested && doc.revision() == wantedRevision && wantedStack == stack && wantedVideo == videoVisible)
        return;
    wantedVideo = videoVisible;
    const bool edited = doc.revision() != wantedRevision;
    wantedRevision = doc.revision();
    wantedStack = stack;
    ++requested;
    debounce.start(edited ? 100 : 0);
    emit updating();
}
void ResourceMonitor::start() {
    if (running || !pending())
        return;
    running = true;
    const auto ticket = requested;
    ResourceResult result;
    result.serial = doc.projectSerial();
    result.revision = wantedRevision;
    result.version = doc.version();
    result.stack = wantedStack;
    pool.start([this, ticket, scene = doc.resolvedProject(), settings = deviceSettings, visible = wantedVideo,
                result = std::move(result)]() mutable {
        worker->analyze(result, scene, settings, visible);
        QMetaObject::invokeMethod(
            this,
            [this, ticket, result = std::move(result)]() mutable {
                running = false;
                if (ticket == requested) {
                    latest = std::move(result);
                    delivered = ticket;
                    emit updated();
                } else if (!debounce.isActive())
                    start();
            },
            Qt::QueuedConnection);
    });
}
} // namespace studio
