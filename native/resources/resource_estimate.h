#pragma once

#include <QJsonObject>
#include <QList>
#include <QStringList>
#include <memory>

namespace studio {
// All sizes are bytes. Pages and widgets follow the resolved scene's array order.
// Do not retain a Document (GUI thread only) in any of the estimators.
struct FlashItem {
    qint64 bytes = 0; // attributed cost, shared data charged once
    qint64 media = 0; // full pixel payload, even for a shared use
    qint64 largestStoredFrame = 0;
    QString detail;   // e.g. format, dimensions, number of frames
    QString advice;   // optional, with saving if calculable
};
struct FlashPage {
    qint64 bytes = 0;
    QList<FlashItem> widgets;
};
struct FlashAsset {
    int page = 0, widget = 0; // first reference, for locating the source control
    QString name, detail;
    qint64 bytes = 0;
};
struct FlashReport {
    qint64 images = 0, animations = 0, fonts = 0, metadata = 0, code = 0;
    quint32 frameMargin = 0;
    qint64 fileOverhead = 0; // packed file header and padding, already included in metadata
    qint64 imageFileBytes() const { return images + animations + fileOverhead; }
    qint64 total() const { return images + animations + fonts + metadata + code; }
    QList<FlashPage> pages;
    QList<FlashAsset> assets;
    QString note; // assumptions or exclusions
    QString error;
};
class FlashEstimator {
public:
    FlashEstimator();
    ~FlashEstimator();
    FlashReport estimate(const QJsonObject &scene);

private:
    struct Cache;
    std::unique_ptr<Cache> cache;
};
struct RamItem {
    qint64 bytes = 0; // object and auxiliary allocations, excludes video
    qint64 video = 0; // full active video buffer
    QString detail;
    qint64 input = 0; // separate frame supplied by the decoder
};
struct RamPage {
    qint64 objects = 0, video = 0; // root and widgets; active video buffer separately
    qint64 total() const { return objects + video; }
    QList<RamItem> widgets;
    qint64 input = 0;
};
// Device assumptions are local to the editor. They never change the
// project's image format, generated APIs or LVGL configuration.
struct RamSettings {
    enum class Display { FullSingle, FullDouble, PartialSingle, PartialDouble };
    enum class Video { Rgb565, NativeOpaque, NativeAlpha };
    Display display = Display::FullSingle;
    Video video = Video::Rgb565;
    int depth = 16, rows = 40;
    qint64 pool = 0, decoder = 0, stacks = 0, reserve = 0; // bytes, 0 means unspecified
    bool operator==(const RamSettings &s) const {
        return display == s.display && video == s.video && depth == s.depth && rows == s.rows &&
               pool == s.pool && decoder == s.decoder && stacks == s.stacks && reserve == s.reserve;
    }
};
struct DeviceUse {
    qint64 ui = 0, heap = 0; // heap is already included in ui
    qint64 poolUnused = 0;   // only unused reserved bytes are added
    qint64 display = 0, input = 0, decoder = 0, stacks = 0, reserve = 0;
    qint64 total() const { return ui + poolUnused + display + input + decoder + stacks + reserve; }
};
struct RamReport {
    qint64 staticBytes = 0;                     // generated module, default queue/stack
    qint64 resident = 0;                        // additional common LVGL allocations if modelled
    qint64 parents = 0, current = 0, video = 0; // current excludes video
    qint64 peak = 0;                            // incl. fixed cost and active video
    qint64 total() const { return staticBytes + resident + parents + current + video; }
    QList<RamPage> pages;
    QString peakPath; // names of pages or scenario
    QString note;     // assumptions or exclusions
    RamSettings settings;
    qint64 lvglStatic = 0; // part of resident, outside the allocator
    DeviceUse device, devicePeak;
    QString devicePeakPath;
    bool readImages = false; // pixels are copied from storage into the LVGL heap
    qint64 heapPeak() const { return peak - staticBytes - lvglStatic; }
    qint64 poolMissing() const { return settings.pool ? qMax<qint64>(0, heapPeak() - settings.pool) : 0; }
};
// A project that reads its images keeps their pixels in RAM. The Flash report
// of the same scene supplies the exact formats. Without it, opaque images
// are assumed wherever the project allows RGB565.
RamReport estimateRam(const QJsonObject &scene, const QStringList &stack, const RamSettings &settings = {},
                      bool videoVisible = true, const FlashReport *flash = nullptr);
} // namespace studio
