#pragma once
#include <QByteArray>
#include <QMap>
#include <QString>

namespace studio::firmware {
using Substitutions = QMap<QByteArray, QByteArray>;
QByteArray load(const QString &name);
// Keys include both @ delimiters. Values are literal bytes, never another template.
bool expand(QByteArray &text, const Substitutions &values, QString *error);
bool render(const QString &name, const Substitutions &values, QByteArray &out, QString *error);
} // namespace studio::firmware
