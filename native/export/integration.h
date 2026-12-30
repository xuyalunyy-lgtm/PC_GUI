#pragma once

#include <QByteArray>
#include <QJsonObject>
#include <QMap>
#include <QString>

namespace studio {
// Adds firmware/port/studio_app_template.h and .c for an expanded project and
// returns the matching section of the delivery checklist. The two files are a
// starter that the user copies out of the generated directory. Until then
// the source file is switched off and compiles to nothing.
QString emitIntegration(const QJsonObject &project, bool video, QMap<QString, QByteArray> &files);
} // namespace studio
