#pragma once

#include <QString>

namespace studio {
QString logDirectory();
void installLogging(const QString &directory = {});
void stopLogging();
} // namespace studio
