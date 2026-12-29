#include "firmware_build.h"
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QtEndian>

namespace studio {
bool firmwareBuild(const QString &version, const QString &directory, bool simulator,
                   QString *compiler, QStringList *args, QString *error, QStringList *moduleArgs)
{
    if (error) error->clear();
    if (moduleArgs) moduleArgs->clear();
    const auto fail = [error](const QString &message) {
        if (error) *error = message;
        return false;
    };
    if (!compiler || !args) return fail("未指定编译命令的输出位置。");
    compiler->clear();
    args->clear();
    const bool v8 = version == "8.4.0";
    if (!v8 && version != "9.5.0") return fail("请使用 LVGL 8.4.0 或 9.5.0 工程。");
    if (directory.isEmpty() || !QFileInfo(directory).isDir())
        return fail("找不到编译工作目录。请检查临时目录权限。");

    const QString root = QString::fromUtf8(STUDIO_DEV_ROOT);
    const QString gcc = root + "/build/native-deps/Tools/mingw1310_64/bin/gcc.exe";
    const QString entry = root + (simulator ? "/native/preview/simulator_main.c" : "/native/export/verify_main.c");
    const QString config = root + "/native/preview";
    const QString lvgl = root + "/runtime/lvgl-" + version;
    const QString library = root + "/build/native-preview-qt" +
        (v8 ? "84/lib/liblvgl.a" : "95/lvgl/lib/liblvgl.a");
    const QString firmware = QDir(directory).absoluteFilePath("output/firmware") + '/';
    for (const auto &path : {firmware + "studio_ui.c", firmware + "studio_ui.h"}) {
        const QFileInfo file(path);
        if (!file.isFile() || !file.isReadable() || file.size() == 0)
            return fail("生成的固件文件缺失或不可读，请重新导出。\n" + QDir::toNativeSeparators(path));
    }
    for (const auto &path : {gcc, entry, config + "/lv_conf.h", lvgl + "/lvgl.h", library}) {
        const QFileInfo file(path);
        if (!file.isFile() || !file.isReadable() || file.size() == 0)
            return fail("找不到或无法读取 LVGL " + version +
                        " 开发版编译依赖。请在源码工程中重新运行 native/build.ps1。\n" +
                        QDir::toNativeSeparators(path));
    }

    // Keep user-dependent paths out of MinGW command arguments, including
    // non-ASCII temp directories. Stream large image arrays to the assembler.
    *compiler = gcc;
    *args = QStringList{"-std=c11", "-O0", "-pipe", "-fdiagnostics-color=never",
                       "-DLV_CONF_INCLUDE_SIMPLE", "-DLV_LVGL_H_INCLUDE_SIMPLE",
                       "-DLV_KCONFIG_IGNORE", "-I" + config, "-I" + lvgl, "-Ioutput/firmware"};
    if (v8) *args << "-DPREVIEW_LVGL8=1";
    QString module = "output/firmware/studio_ui.c";
    if (moduleArgs && !simulator) {
        *moduleArgs = *args;
        *moduleArgs << "-c" << module << "-o" << "studio_ui.o";
        module = "studio_ui.o";
    }
    if (!simulator) *args << "-municode";
    *args << entry << module << library << "-o"
          << (simulator ? "simulator.exe" : "check.exe");
    return true;
}

CompiledSize compiledModuleSize(const QString &objectFile)
{
    // Read only the COFF file and section headers. The generated pixel data
    // can exceed 100 MiB. MinGW size -A reports SizeOfRawData even for .bss,
    // which has no backing data in the file. Never count .rdata$* metadata.
    QFile file(objectFile);
    if (!file.open(QIODevice::ReadOnly)) return {-1, -1, "无法读取生成模块的目标文件，已跳过资源实测。"};
    constexpr int headerBytes = 20, sectionBytes = 40;
    const auto header = file.read(headerBytes);
    const CompiledSize invalid{-1, -1, "目标文件的节表不完整或无效，已跳过资源实测。"};
    if (header.size() != headerBytes) return invalid;
    const auto machine = qFromLittleEndian<quint16>(header.constData());
    const int count = qFromLittleEndian<quint16>(header.constData() + 2);
    const auto optional = qFromLittleEndian<quint16>(header.constData() + 16);
    if ((machine != 0x8664 && machine != 0x014c) || optional || count > 256)
        return {-1, -1, "目标文件不是支持的 MinGW COFF 格式，已跳过资源实测。"};
    const auto table = file.read(count * sectionBytes);
    if (table.size() != count * sectionBytes) return invalid;
    const qint64 fileSize = file.size();
    qint64 code = -1, constants = -1, data = -1, bss = -1;
    for (int i = 0; i < count; ++i) {
        const auto entry = table.constData() + i * sectionBytes;
        const QByteArray name = QByteArray::fromRawData(entry, 8).split('\0').first();
        qint64 *field = nullptr;
        if (name == ".text") field = &code;
        else if (name == ".rdata") field = &constants;
        else if (name == ".data") field = &data;
        else if (name == ".bss") field = &bss;
        else continue;
        const qint64 size = qFromLittleEndian<quint32>(entry + 16);
        const qint64 offset = qFromLittleEndian<quint32>(entry + 20);
        if (*field >= 0 || (size && field != &bss &&
            (offset < headerBytes + table.size() || offset + size > fileSize))) return invalid;
        *field = size;
    }
    if (code < 0 || constants < 0 || data < 0 || bss < 0) return invalid;
    return {code + constants + data, bss + data,
            "按 MinGW 目标文件统计生成模块，未计入 LVGL 库、栈和动态内存。板上用量请以固件链接结果为准。"};
}
}
