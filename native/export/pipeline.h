#pragma once
#include "firmware_assets.h"
#include "publish.h"
#include <QFile>

namespace studio::generation {
using delivery::Files;
inline bool fail(QString *error, const QString &reason) {
    if (error)
        *error = reason;
    return false;
}

struct VideoInfo {
    QString name;
    int durationMs = 0;
};

struct MediaInfo {
    bool images = false;
    firmware::ImageFormat format;
    bool compressed = false;
    quint32 margin = 0;
    qint64 assetFile = 0;     // size of the image file of a project that reads its images
    bool readAhead = false;   // its animations have their next frame read by another task
    bool inPlace = false;     // frames are read over the pixels on screen, with no staging buffer
    bool diagnostics = false; // the UI is compiled with its log and its counters
    qint64 largestBlock = 0;  // biggest pixel buffer taken from the LVGL heap: a read image or a video frame
    QMap<QString, VideoInfo> videos;
    int glyphBits = 0; // 8 or 4 bits a pixel of the exported fonts, 0 without fonts
};

// Only the handoff stage needs these after the layout has been emitted.
struct Summary {
    MediaInfo media;
    QList<QByteArray> pageNames;
    bool rows = false, stateMaps = false;
};

struct Analysis {
    ProjectSettings settings{};
    QJsonArray pages;
    QMap<QString, int> indices;
    int initial = -1;
    QStringList controls, events;
    QList<DataPoint> points;
    bool sequences = false, buttons = false;
};

// What the data center, the bindings and the event bus of one project need.
struct DataUse {
    QByteArray table;   // rows of studio_points
    int textBytes = 0;  // RAM for the text data points
    int bindBuffer = 0; // longest bound text and its terminator
    bool enabled = false, frames = false, colors = false, mappedText = false;
    int rows = 0;
    bool rowsWidget = false;
    bool contents = false; // a list, a table or a chart shows a text data point
    bool values = false;   // a data point writes the value of a control
    bool events = false;   // a widget reports what the user did
    bool controls = false; // one of them is not a plain button
    bool stateMaps() const { return enabled || frames || colors || mappedText; }
};

struct PageOutput {
    DataUse data;
    CharacterSets glyphs;
    bool labels = false;
};

class Images;
bool analyze(const QJsonObject &project, Analysis &plan, Summary &summary, QString *error);
bool emitPages(const Analysis &plan, const QList<QByteArray> &names, Images &images, PageOutput &output,
               Files &files, QString *error);
bool emitRuntime(const Analysis &plan, Summary &summary, const PageOutput &pages, Files &files,
                 QString *error);
QByteArray pixelMacro(firmware::Pixels pixels);
void emitSourceList(Files &files);
void emitGuides(const Summary &summary, Files &files);
bool emitChecklist(const QDir &out, const QJsonObject &project, const MediaInfo &media,
                   const QString &integration, const QString &dictionaryNotes, Files &files,
                   QJsonObject &previous, QString *error);
} // namespace studio::generation
