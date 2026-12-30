#pragma once

#include <QJsonObject>
#include <QSize>
#include <functional>

namespace studio {
// Desktop projects embed images, GIF frames and compressed MP4 files. Firmware
// takes video frames from the board and embeds only the poster for each clip.
// A nonempty project may include warnings about skipped files in *error.
// Cancellation returns an empty project and an empty diagnostic.
QJsonObject mediaProject(const QString &folder, QString *error,
                         const std::function<bool(int, int, const QString &)> &progress = {});
QJsonObject imageReplacement(const QString &file, QSize target, QString *error);
// Instantiate a built-in album in the requested colours before it becomes an editable document.
QJsonObject albumForAppearance(QJsonObject project, bool dark);
} // namespace studio
