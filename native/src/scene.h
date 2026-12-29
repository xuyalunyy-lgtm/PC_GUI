#pragma once
#include <QJsonArray>
#include <QJsonObject>
#include <QStringList>

namespace studio {
QStringList controlTypes();
bool isGroup(const QString &type);
bool usesRange(const QString &type);
QString kindOf(const QJsonObject &w);
int anchorOffset(const QString &anchor,int available,int extent);
// A resolved page only contains display primitives. Its order and coordinates
// are shared between selection, simulation and the firmware emitter.
QJsonObject resolveProject(const QJsonObject &project,QString *error);
}
