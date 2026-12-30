#pragma once

#include <QStringList>

namespace studio {
// Call after exportFirmware(project, directory + "/output", ...).
// Launch in directory. Both modes use the same LVGL ABI as the preview.
// Each .c listed in ui_sources.txt is compiled separately. For verification,
// moduleArgs builds a relocatable object for sizing, then args links it to the
// separate verification entry point. Both commands use a private workspace.
bool firmwareBuild(const QString &version, const QString &directory, bool simulator, QString *compiler,
                   QStringList *args, QString *error, QStringList *moduleArgs = nullptr,
                   qint64 *sourceBytes = nullptr);

struct CompiledSize {
    qint64 flash = -1;
    qint64 staticRam = -1;
    QString message;
};

CompiledSize compiledModuleSize(const QString &objectFile);
} // namespace studio
