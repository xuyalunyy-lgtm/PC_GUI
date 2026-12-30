#pragma once

#include "font_export.h"
#include "scene.h"
#include <QJsonArray>
#include <QJsonObject>

namespace studio::firmware {
// The caller supplies a resolved scene. The estimator and C generator share
// storage policy, packing, and the exact per-widget glyph requirements.
bool compactImages(const QJsonObject &project);
struct PackedImage {
    QByteArray bytes;
    bool rgb565 = false;
};
PackedImage packImage(const QJsonObject &widget, bool v8, bool allowCompact);
// points: the data points of the project, for the text a bound label may show.
void collectGlyphs(const QJsonObject &widget, const QJsonArray &siblings, const QList<DataPoint> &points,
                   CharacterSets &sets);
} // namespace studio::firmware
