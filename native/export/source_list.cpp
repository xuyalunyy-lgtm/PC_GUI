#include "pipeline.h"

namespace studio::generation {
void emitSourceList(Files &files) {
    QByteArray paths;
    QByteArray cmake = "set(STUDIO_UI_INCLUDE_DIR \"${CMAKE_CURRENT_LIST_DIR}\")\nset(STUDIO_UI_SOURCES\n";
    // The same sources as one translation unit, for an IDE project that
    // lists files by hand: one file and one include path.
    QByteArray unity = "/* Every source file of this UI in one. Add either this file alone to your\n"
                       "   project, or the files of ui_sources.txt, never both. The include path is\n"
                       "   the directory of this file. */\n";
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        // The examples are for reading: nothing in the UI needs them.
        if (!it.key().endsWith(".c") || it.key().startsWith("firmware/examples/") ||
            it.key() == "firmware/studio_ui_all.c")
            continue;
        const auto path = it.key().mid(9).toLatin1(); // relative to firmware/
        paths += path + "\n";
        cmake += "    \"${CMAKE_CURRENT_LIST_DIR}/" + path + "\"\n";
        unity += "#include \"" + path + "\"\n";
    }
    files.insert("firmware/ui_sources.txt", paths);
    files.insert("firmware/ui_sources.cmake", cmake + ")\n");
    files.insert("firmware/studio_ui_all.c", unity);
}
} // namespace studio::generation
