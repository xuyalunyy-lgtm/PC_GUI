#pragma once

#include <QByteArray>
#include <QJsonObject>
#include <QList>
#include <QMap>
#include <QStringList>

namespace studio {
struct DataPoint;

// The data dictionary of a project with "dictionary": true. It lets a link
// address data points by name or by the code the project gives them, and
// events by name, without knowing which transport carries them.
namespace dictionary {
// The files for the other end of the link. They are delivered beside
// firmware/, and belong to no build of the UI.
QStringList fileNames();
// What studio_ui.h declares, and the rows of the two tables of
// core/studio_dictionary.c.
QByteArray api(bool rows);
QByteArray dataRows(const QList<DataPoint> &points);
QByteArray eventRows(const QStringList &events);
// Adds those files and the bridge examples of a resolved project, and
// returns the matching section of the update notes.
bool emitFiles(const QJsonObject &project, QMap<QString, QByteArray> &files, QString &notes, QString *error);
} // namespace dictionary
} // namespace studio
