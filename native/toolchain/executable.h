#pragma once

#include <QString>

namespace studio {
inline QString executableName(QString base) {
#ifdef Q_OS_WIN
    base += ".exe";
#endif
    return base;
}

inline QString previewName(const QString &version) {
    return executableName(version == "8.4.0" ? "preview84" : "preview95");
}
} // namespace studio
