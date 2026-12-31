#pragma once

#include <QByteArray>
#include <QMap>
#include <QSet>
#include <QString>

namespace studio {
using CharacterSets = QMap<int, QSet<uint>>;
// bits: what a pixel of a glyph takes, 8 or 4 ("fontBpp" of the project).
bool emitFonts(const CharacterSets &sets, const QString &path, QMap<QString, QByteArray> &files,
               QString *error, int bits = 8);
} // namespace studio
