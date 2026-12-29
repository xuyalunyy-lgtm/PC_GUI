#pragma once

#include <QByteArray>
#include <QJsonObject>
#include <QString>

namespace studio {
// Read either container by its contents. A .json destination explicitly
// selects the legacy format. Document validates the restored project model.
bool readProjectFile(const QString &path, QJsonObject &project, QString *error,
                     QByteArray *digest = nullptr);
bool writeProjectFile(const QString &path, const QJsonObject &project, QString *error,
                      QByteArray *digest = nullptr);
}
