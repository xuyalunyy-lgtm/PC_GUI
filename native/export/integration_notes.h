#pragma once

#include <QStringList>
#include <QJsonObject>

namespace studio {
struct IntegrationInfo {
    bool video, readImages, readAhead, diagnostics, lvgl8;
    qsizetype pages = 0;
    qsizetype events = 0;
    int confirms = 0;
    QStringList pointNames;
};

QString integrationNotes(const QJsonObject &project, const IntegrationInfo &info);
QString dictionaryNotes(int coded, const QStringList &bare);
} // namespace studio
