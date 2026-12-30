#pragma once

#include <QByteArray>
#include <QMap>
#include <QSet>
#include <QString>

namespace studio {
using CharacterSets = QMap<int, QSet<uint>>;
bool emitFonts(const CharacterSets &sets, const QString &path, QMap<QString, QByteArray> &files,
               QString *error);
} // namespace studio
