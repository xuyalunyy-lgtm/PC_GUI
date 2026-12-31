#pragma once
#include <QDirIterator>
#include <QFile>
#include <QSet>
#include <cstdio>
#include <cstdlib>

// Check the exact delivered compilation set, including deliberately empty
// pages. Read small fixtures only, never concatenate HD projects.
inline QByteArray fixtureBytes(const QString &dir) {
    const auto root = dir + "/firmware/";
    auto read = [](const QString &path) {
        QFile f(path);
        if (!f.open(QIODevice::ReadOnly)) {
            std::fprintf(stderr, "Cannot open %s\n", qUtf8Printable(path));
            std::exit(1);
        }
        return f.readAll();
    };
    const auto sourceList = read(root + "ui_sources.txt");
    const auto cmake = read(root + "ui_sources.cmake");
    QSet<QString> listed;
    QByteArray bytes;
    for (const auto &name : sourceList.split('\n')) {
        if (name.isEmpty())
            continue;
        const QString key = root + QString::fromLatin1(name);
        if (!name.endsWith(".c") || name == "studio_ui.c" || name.contains("..") || listed.contains(key) ||
            !cmake.contains("/" + name + "\""))
            std::exit(1);
        listed.insert(key);
        bytes += read(key);
    }
    if (listed.isEmpty())
        std::exit(1);
    QDirIterator entries(root, {"*.c"}, QDir::Files, QDirIterator::Subdirectories);
    while (entries.hasNext()) {
        // The examples and the file that includes all sources are not sources.
        const auto path = entries.next();
        if (path.startsWith(root + "examples/") || path == root + "studio_ui_all.c")
            continue;
        if (!listed.remove(path)) {
            std::fprintf(stderr, "Not in ui_sources.txt: %s\n", qUtf8Printable(path));
            std::exit(1);
        }
    }
    if (!listed.isEmpty())
        std::exit(1);
    return read(root + "core/studio_features.h") + bytes;
}
