#include "scene.h"
#include "firmware_build.h"
#include "executable.h"
#include <QCoreApplication>
#include <QDir>
#include <QDirIterator>
#include <QFile>
#include <QFileInfo>
#include <QRegularExpression>
#include <QSaveFile>
#include <QSet>
#include <QtEndian>
#include <limits>
#if defined(Q_OS_WIN) && !defined(STUDIO_DEV_CONFIG)
#include <qt_windows.h>
#endif

namespace studio {
#ifndef STUDIO_DEV_CONFIG
// MinGW ld cannot reopen non-ASCII absolute paths passed by collect2.
// Give it short, relative library names in the private build workspace.
// The compiler and headers stay in place. No installation or shared cache.
static bool stageLinkInputs(const QString &sdk, const QString &lvglArchive, const QDir &work) {
    if (!work.mkdir("link"))
        return false;
    const auto stage = [&work](const QString &source) {
        const auto dest = work.filePath("link/" + QFileInfo(source).fileName());
#ifdef Q_OS_WIN
        if (CreateHardLinkW(qUtf16Printable(QDir::toNativeSeparators(dest)),
                            qUtf16Printable(QDir::toNativeSeparators(source)), nullptr))
            return true;
#endif
        // A temporary directory on a different drive needs real copies.
        return QFile::copy(source, dest);
    };
    QDirIterator files(sdk + "/mingw", {"*.a", "*.o"}, QDir::Files | QDir::NoSymLinks,
                       QDirIterator::Subdirectories);
    while (files.hasNext())
        if (!stage(files.next()))
            return false;
    return stage(lvglArchive);
}
#endif

bool firmwareBuild(const QString &version, const QString &directory, bool simulator, QString *compiler,
                   QStringList *args, QString *error, QStringList *moduleArgs, qint64 *sourceBytes) {
    if (error)
        error->clear();
    if (moduleArgs)
        moduleArgs->clear();
    if (sourceBytes)
        *sourceBytes = 0;
    const auto fail = [error](const QString &message) {
        if (error)
            *error = message;
        return false;
    };
    if (!compiler || !args)
        return fail("未指定编译命令的输出位置。");
    compiler->clear();
    args->clear();
    const bool v8 = studio::lvglMajor(version) == studio::LvglMajor::V8;
    if (studio::lvglMajor(version) == studio::LvglMajor::Invalid)
        return fail("请使用 LVGL 8.4.0 或 9.5.0 工程。");
    if (directory.isEmpty() || !QFileInfo(directory).isDir())
        return fail("找不到编译工作目录。请检查临时目录权限。");

#ifdef STUDIO_DEV_CONFIG
    const auto config = QString::fromUtf8(STUDIO_DEV_CONFIG);
    const auto gcc = QString::fromUtf8(STUDIO_DEV_CC);
    const auto entry = config + (simulator ? "/hosts/simulator_main.c" : "/hosts/verify_main.c");
    const auto lvgl = QString::fromUtf8(STUDIO_DEV_LVGL) + "/lvgl-" + version;
    const auto library = QString::fromUtf8(v8 ? STUDIO_DEV_84 : STUDIO_DEV_95);
#else
    // Never fall back to the build machine or a compiler from the user's PATH.
    const QString sdk = QCoreApplication::applicationDirPath() + "/sdk";
    const QString gcc = sdk + "/mingw/bin/gcc.exe";
    const QString config = sdk + "/studio";
    const QString entry = config + (simulator ? "/simulator_main.c" : "/verify_main.c");
    const QString lvgl = sdk + "/lvgl-" + version;
    QString library = lvgl + "/liblvgl.a";
#endif
    const QString firmware = QDir(directory).absoluteFilePath("output/firmware") + '/';
    const auto base = QFileInfo(firmware).canonicalFilePath();
    const auto generated = [&base](const QFileInfo &file) {
        return !base.isEmpty() && file.isFile() && file.isReadable() && file.size() > 0 &&
               file.canonicalFilePath().startsWith(base + '/');
    };
    QFile manifest(firmware + "ui_sources.txt");
    if (!generated(QFileInfo(firmware + "studio_ui.h")) || !generated(QFileInfo(manifest)) ||
        manifest.size() > 16 * 1024 * 1024 || !manifest.open(QIODevice::ReadOnly))
        return fail("缺少有效的固件接口或编译清单 ui_sources.txt，请重新导出。");

    // Only accept generated relative C paths. Never feed the raw manifest to
    // gcc, where options or additional @response files would be interpreted.
    static const QRegularExpression pathPattern(
        R"(\A(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.c\z)");
    QSet<QString> seen;
    QByteArray response;
    qint64 bytes = 0;
    while (!manifest.atEnd()) {
        auto line = manifest.readLine();
        if (line.endsWith('\n'))
            line.chop(1);
        if (line.endsWith('\r'))
            line.chop(1);
        const auto name = QString::fromLatin1(line);
        if (!pathPattern.match(name).hasMatch())
            return fail("固件编译清单包含无效的 C 文件路径。");
        const QFileInfo file(firmware + name);
        if (!generated(file))
            return fail("编译清单中的文件缺失或不可读。\n" + name);
        const auto key = file.canonicalFilePath().toCaseFolded();
        if (seen.contains(key))
            return fail("编译清单中的文件重复。\n" + name);
        seen.insert(key);
        bytes += file.size();
        response += "output/firmware/" + line + '\n';
    }
    if (response.isEmpty() || manifest.error() != QFile::NoError)
        return fail("无法读取固件编译清单 ui_sources.txt。");
    QSaveFile sources(QDir(directory).filePath("studio_sources.rsp"));
    if (!sources.open(QIODevice::WriteOnly) || sources.write(response) != response.size() ||
        !sources.commit())
        return fail("无法创建编译参数文件。\n" + sources.errorString());
    if (sourceBytes)
        *sourceBytes = bytes;
    for (const auto &path : {gcc, entry, config + "/lv_conf.h", lvgl + "/lvgl.h", library}) {
        const QFileInfo file(path);
        if (!file.isFile() || !file.isReadable() || file.size() == 0)
            return fail("找不到或无法读取 LVGL " + version +
                        " 编译依赖。请完整解压一体版，或重新构建开发环境。\n" +
                        QDir::toNativeSeparators(path));
    }

    // Keep user-dependent paths out of MinGW command arguments, including
    // non-ASCII temp directories. Stream large image arrays to the assembler.
    *compiler = gcc;
    *args = QStringList{"-std=c99",
                        "-O0",
                        "-pipe",
                        "-Wall",
                        "-Wextra",
                        "-Wpedantic",
                        "-Werror",
                        "-fdiagnostics-color=never",
                        "-fmax-errors=8",
                        "-DLV_CONF_INCLUDE_SIMPLE",
                        "-DLV_LVGL_H_INCLUDE_SIMPLE",
                        "-DLV_KCONFIG_IGNORE",
                        "-I" + config,
                        "-isystem",
                        lvgl,
                        "-Ioutput/firmware"};
    if (v8)
        *args << "-DPREVIEW_LVGL8=1";
#ifndef STUDIO_DEV_CONFIG
    if (sdk.toUtf8().size() != sdk.size()) {
        if (!stageLinkInputs(sdk, library, QDir(directory)))
            return fail("无法在临时编译目录准备链接库，请检查可用空间和写入权限。");
        *args << "-B./link/" << "-L./link/";
        library = "link/liblvgl.a";
    }
#endif
    QString module = "@studio_sources.rsp";
    if (moduleArgs && !simulator) {
        *moduleArgs = *args;
        // -r merges only the generated objects. Do not mix CRT, LVGL or the
        // verification program into the resource measurement.
        *moduleArgs << "-nostdlib" << "-r" << module << "-o" << "studio_ui.o";
        module = "studio_ui.o";
    }
#ifdef Q_OS_WIN
    if (!simulator)
        *args << "-municode";
#endif
    *args << entry << module << library;
#ifdef Q_OS_UNIX
    *args << "-lm";
#endif
    *args << "-o" << executableName(simulator ? "simulator" : "check");
    return true;
}

namespace {
CompiledSize elfSize(QFile &file) {
    // gcc -r emits ET_REL. Count allocated sections by flags, including
    // split .text.*, .rodata.* and .data.* sections. Debugging and symbol
    // tables aren't loaded. SHT_NOBITS reserves RAM without an initializer.
    const CompiledSize invalid{-1, -1, "ELF 目标文件的节表不完整或无效，已跳过资源实测。"};
    // A fixed buffer lets the compiler prove every header field is in bounds.
    char p[64] = {};
    const auto available = file.peek(p, sizeof p);
    if (available < 52 || (p[4] != 1 && p[4] != 2) || p[5] != 1 || p[6] != 1 ||
        qFromLittleEndian<quint16>(p + 16) != 1 || qFromLittleEndian<quint32>(p + 20) != 1)
        return invalid;
    const bool wide = p[4] == 2;
    const int headerSize = wide ? 64 : 52;
    const int entrySize = wide ? 64 : 40;
    const auto word = [wide](const char *p) -> quint64 {
        return wide ? qFromLittleEndian<quint64>(p) : qFromLittleEndian<quint32>(p);
    };
    if (available < headerSize)
        return invalid;
    if (qFromLittleEndian<quint16>(p + headerSize - 12) != headerSize ||
        qFromLittleEndian<quint16>(p + headerSize - 6) != entrySize)
        return invalid;
    const int count = qFromLittleEndian<quint16>(p + headerSize - 4);
    const quint64 offset = word(p + (wide ? 40 : 32));
    const quint64 length = quint64(file.size());
    const int tableSize = count * entrySize;
    if (!count || offset < quint64(headerSize) || offset > length || quint64(tableSize) > length - offset ||
        !file.seek(qint64(offset)))
        return invalid;
    const auto table = file.read(tableSize);
    if (table.size() != tableSize)
        return invalid;
    constexpr quint64 limit = std::numeric_limits<qint64>::max();
    quint64 flash = 0, ram = 0;
    for (int i = 1; i < count; ++i) {
        const auto entry = table.constData() + i * entrySize;
        const auto flags = word(entry + 8);
        if (!(flags & 2))
            continue; // SHF_ALLOC
        const auto size = word(entry + (wide ? 32 : 20));
        const bool zeroed = qFromLittleEndian<quint32>(entry + 4) == 8;
        if (!zeroed && size) {
            const auto start = word(entry + (wide ? 24 : 16));
            if (start < quint64(headerSize) || start > length || size > length - start ||
                size > limit - flash)
                return invalid;
            flash += size;
        }
        if (zeroed || (flags & 1)) { // SHF_WRITE
            if (size > limit - ram)
                return invalid;
            ram += size;
        }
    }
    if (!flash)
        return invalid;
    return {qint64(flash), qint64(ram),
            "按主机 ELF 目标文件的装载节统计，不含 LVGL 库、栈和动态内存。板上用量请以固件链接结果为准。"};
}
} // namespace

CompiledSize compiledModuleSize(const QString &objectFile) {
    QFile file(objectFile);
    if (!file.open(QIODevice::ReadOnly))
        return {-1, -1, "无法读取生成模块的目标文件，已跳过资源实测。"};
    if (file.peek(4) == "\177ELF")
        return elfSize(file);
    // Read only the COFF file and section headers. The generated pixel data
    // can exceed 100 MiB. MinGW size -A reports SizeOfRawData even for .bss,
    // which has no backing data in the file. Never count .rdata$* metadata.
    constexpr int headerBytes = 20, sectionBytes = 40;
    const CompiledSize invalid{-1, -1, "目标文件的节表不完整或无效，已跳过资源实测。"};
    char header[headerBytes] = {};
    if (file.read(header, headerBytes) != headerBytes)
        return invalid;
    const auto machine = qFromLittleEndian<quint16>(header);
    const int count = qFromLittleEndian<quint16>(header + 2);
    const auto optional = qFromLittleEndian<quint16>(header + 16);
    // Every external page/asset may add a .rdata$.refptr section to a
    // relocatable MinGW object. The COFF section count is already 16-bit.
    if ((machine != 0x8664 && machine != 0x014c) || optional || !count)
        return {-1, -1, "目标文件不是支持的 MinGW COFF 格式，已跳过资源实测。"};
    const auto table = file.read(count * sectionBytes);
    if (table.size() != count * sectionBytes)
        return invalid;
    const qint64 fileSize = file.size();
    qint64 code = -1, constants = -1, data = -1, bss = -1;
    for (int i = 0; i < count; ++i) {
        const auto entry = table.constData() + i * sectionBytes;
        const QByteArray name = QByteArray::fromRawData(entry, 8).split('\0').first();
        qint64 *field = nullptr;
        if (name == ".text")
            field = &code;
        else if (name == ".rdata")
            field = &constants;
        else if (name == ".data")
            field = &data;
        else if (name == ".bss")
            field = &bss;
        else
            continue;
        const qint64 size = qFromLittleEndian<quint32>(entry + 16);
        const qint64 offset = qFromLittleEndian<quint32>(entry + 20);
        if (*field >= 0 ||
            (size && field != &bss && (offset < headerBytes + table.size() || offset + size > fileSize)))
            return invalid;
        *field = size;
    }
    if (code < 0 || constants < 0 || data < 0 || bss < 0)
        return invalid;
    return {code + constants + data, bss + data,
            "按 MinGW 目标文件统计生成模块，未计入 LVGL 库、栈和动态内存。板上用量请以固件链接结果为准。"};
}
} // namespace studio
