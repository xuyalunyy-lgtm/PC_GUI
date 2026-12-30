#pragma once

#include <QByteArray>
#include <QJsonObject>
#include <QString>

namespace studio {
// LVGS keeps media in one portable file. JSON points to its sibling .assets
// directory. Existing inline JSON and numbered LVGS records stay readable.
bool readProjectFile(const QString &path, QJsonObject &project, QString *error, QByteArray *digest = nullptr);
bool writeProjectFile(const QString &path, const QJsonObject &project, QString *error,
                      QByteArray *digest = nullptr);
} // namespace studio
