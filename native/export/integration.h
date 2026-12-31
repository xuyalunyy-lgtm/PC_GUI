#pragma once

#include <QByteArray>
#include <QJsonObject>
#include <QList>
#include <QMap>
#include <QString>

namespace studio {
// The example code uses the page symbols assigned by the exporter, in design order.
bool emitIntegration(const QJsonObject &project, const QList<QByteArray> &pageNames, bool video,
                     bool readImages, bool readAhead, QMap<QString, QByteArray> &files, QString &notes,
                     QString *error);
} // namespace studio
