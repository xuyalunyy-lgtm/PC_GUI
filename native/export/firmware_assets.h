#pragma once

#include "font_export.h"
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
void collectGlyphs(const QJsonObject &widget, const QJsonArray &siblings, CharacterSets &sets);
} // namespace studio::firmware
