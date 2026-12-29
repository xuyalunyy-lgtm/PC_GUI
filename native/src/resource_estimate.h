#pragma once

#include <QJsonObject>
#include <QList>
#include <QStringList>
#include <memory>

namespace studio {
// All sizes are bytes. Pages and widgets follow the resolved scene's array order.
// Do not retain a Document (GUI thread only) in any of the estimators.
struct FlashItem {
    qint64 bytes=0;            // attributed cost, shared data charged once
    qint64 media=0;            // full pixel payload, even for a shared use
    QString detail;            // e.g. format, dimensions, number of frames
    QString advice;            // optional, with saving if calculable
};
struct FlashPage {
    qint64 bytes=0;
    QList<FlashItem> widgets;
};
struct FlashAsset {
    int page=0,widget=0; // first reference, for locating the source control
    QString name,detail;
    qint64 bytes=0;
};
struct FlashReport {
    qint64 images=0,animations=0,fonts=0,metadata=0,code=0;
    qint64 total() const {return images+animations+fonts+metadata+code;}
    QList<FlashPage> pages;
    QList<FlashAsset> assets;
    QString note;              // assumptions or exclusions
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
    qint64 bytes=0;            // object and auxiliary allocations, excludes video
    qint64 video=0;            // full active video buffer
    QString detail;
};
struct RamPage {
    qint64 objects=0,video=0;  // root and widgets; active video buffer separately
    qint64 total() const {return objects+video;}
    QList<RamItem> widgets;
};
struct RamReport {
    qint64 staticBytes=0;      // generated module, default queue/stack
    qint64 resident=0;         // additional common LVGL allocations if modelled
    qint64 parents=0,current=0,video=0;  // current excludes video
    qint64 peak=0;             // incl. fixed cost and active video
    qint64 total() const {return staticBytes+resident+parents+current+video;}
    QList<RamPage> pages;
    QString peakPath;          // names of pages or scenario
    QString note;              // assumptions or exclusions
};
RamReport estimateRam(const QJsonObject &scene,const QStringList &stack);
}
