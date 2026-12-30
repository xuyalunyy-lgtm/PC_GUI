#pragma once

#include <QByteArray>
#include <QDir>
#include <QJsonObject>
#include <QMap>

namespace studio::delivery {
using Files = QMap<QString, QByteArray>;

QString digest(const QByteArray &data);

// The caller holds the output directory lock across both calls. Preflight
// accepts a placeholder checklist. Publish requires the completed manifest.
bool ownedFiles(const QDir &out, const Files &files, QJsonObject &previous, QString *error);
bool publish(const QDir &out, const Files &files, const QJsonObject &previous, QString *error);
} // namespace studio::delivery
