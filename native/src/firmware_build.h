#pragma once

#include <QStringList>

namespace studio {
// Call after exportFirmware(project, directory + "/output", ...).
// Launch in directory. Both modes use the same LVGL ABI as the preview.
// For manual verification, pass moduleArgs to compile the generated module
// once and link that very object with the separate verification entry point.
bool firmwareBuild(const QString &version, const QString &directory, bool simulator,
                   QString *compiler, QStringList *args, QString *error, QStringList *moduleArgs = nullptr);

struct CompiledSize {
    qint64 flash = -1;
    qint64 staticRam = -1;
    QString message;
};

CompiledSize compiledModuleSize(const QString &objectFile);
}
