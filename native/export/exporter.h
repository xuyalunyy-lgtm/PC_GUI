#pragma once

#include <QJsonObject>
#include <QString>

namespace studio {
// An empty directory or an unmodified export produced by this generator.
// Creates firmware/studio_ui.h, the modules listed in ui_sources.txt and a delivery manifest.
bool exportFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                    const QString &fontPath = {});
// The same for every target of project["targets"], each in outputDir/<name>
// as a delivery of its own. A project without targets is exported as it is.
bool exportTargets(const QJsonObject &project, const QString &outputDir, QString *error,
                   const QString &fontPath = {});
// Private, single-use native simulator workspace. The MinGW build is run in
// outputDir's parent, so keep the name "output" for the .incbin path.
bool exportSimulatorFirmware(const QJsonObject &project, const QString &outputDir, QString *error,
                             const QString &fontPath = {});
} // namespace studio
