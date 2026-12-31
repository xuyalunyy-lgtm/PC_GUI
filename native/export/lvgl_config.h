#pragma once

#include "firmware_assets.h"
#include <QByteArray>
#include <QStringList>

namespace studio::firmware {
// What the pages of a project use of LVGL.
struct LvglUse {
    QString version;      // "8.4.0" or "9.5.0"
    QStringList controls; // widget types other than label, button, box and image
    bool labels = false, buttons = false, images = false, video = false;
    ImageFormat format;
};
// core/studio_lv_conf.h: the LVGL switches for these pages, to be included at
// the end of the lv_conf.h of the board. Everything the pages do not use is
// switched off, which leaves its code out of the firmware.
QByteArray lvglConfig(const LvglUse &use);
// core/studio_check.h: compiled with the UI, it stops the build with a plain
// message when the lv_conf.h of the board lacks something these pages need.
// largestBlock: the biggest single buffer the pages take from the LVGL heap
// for pixels, 0 if none.
// colorDepth: LV_COLOR_DEPTH of the display an export target is for, 0 if
// the project does not say.
QByteArray lvglCheck(const LvglUse &use, qint64 largestBlock, int colorDepth = 0);
// The switches that are 1 in that file, for the update notes and the tests.
QStringList lvglEnabled(const LvglUse &use);
} // namespace studio::firmware
