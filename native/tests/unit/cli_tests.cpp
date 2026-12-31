#include "catalog.h"
#include "commands.h"
#include "document.h"
#include "executable.h"
#include "exporter.h"
#include "resource_estimate.h"
#include "scene.h"

#include <QDirIterator>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QMap>
#include <QProcess>
#include <QRegularExpression>
#include <QTemporaryDir>
#include <QTest>
#include <QtEndian>
#include <cstdio>
#include <iostream>
#include <memory>
#include <string>
#ifdef Q_OS_WIN
#include <QLibrary>
#include <fcntl.h>
#include <io.h>
#include <qt_windows.h>
#endif

using namespace studio;

namespace {
using Files = QMap<QString, QByteArray>;

struct Run {
    int code = -1;    // -1: the program did not start, crashed or did not end in time
    QString out, err; // decoded as UTF-8, without the carriage returns of Windows
    QByteArray bytes; // the standard output as it came
};

QString decoded(QByteArray bytes) {
    return QString::fromUtf8(bytes.replace("\r\n", "\n"));
}

// One run of a built program through pipes. It inherits the environment of
// this test, so it rasterizes fonts as the library calls it is compared with.
Run runIn(const QString &folder, const QString &program, const QStringList &arguments,
          const QProcessEnvironment &environment = QProcessEnvironment::systemEnvironment(),
          const QString &workingDirectory = {}) {
    QProcess process;
    process.setProcessEnvironment(environment);
    if (!workingDirectory.isEmpty())
        process.setWorkingDirectory(workingDirectory);
    process.start(QDir(folder).filePath(executableName(program)), arguments);
    Run run;
    // Verification compiles the export: leave it time on a busy machine.
    if (!process.waitForFinished(240000) || process.exitStatus() != QProcess::NormalExit) {
        run.err = process.errorString();
        process.kill();
        process.waitForFinished(5000);
        return run;
    }
    run.code = process.exitCode();
    run.bytes = process.readAllStandardOutput();
    run.out = decoded(run.bytes);
    run.err = decoded(process.readAllStandardError());
    return run;
}

Run cli(const QStringList &arguments) {
    return runIn(QCoreApplication::applicationDirPath(), "studio-cli", arguments);
}

Run editor(const QStringList &arguments) {
    return runIn(QCoreApplication::applicationDirPath(), "LVGLStudio", arguments);
}

// With --json the standard output is one object on one line and nothing else.
QJsonObject object(const Run &run) {
    const auto text = decoded(run.bytes);
    if (!text.endsWith('\n') || text.count('\n') != 1)
        return {};
    return QJsonDocument::fromJson(run.bytes).object();
}

// Keys are sorted, so equal objects give equal text, and a failure shows both.
QString compact(const QJsonObject &value) {
    return QString::fromUtf8(QJsonDocument(value).toJson(QJsonDocument::Compact));
}

// Every file below root with its bytes, hidden ones too.
Files tree(const QString &root) {
    Files files;
    QDirIterator walk(root, QDir::Files | QDir::Hidden | QDir::System, QDirIterator::Subdirectories);
    while (walk.hasNext()) {
        QFile file(walk.next());
        files.insert(QDir(root).relativeFilePath(file.fileName()),
                     file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray("unreadable"));
    }
    return files;
}

// The part of a tree in one folder, with the names it has there.
Files below(const Files &files, const QString &folder) {
    Files part;
    for (auto it = files.begin(); it != files.end(); ++it)
        if (it.key().startsWith(folder + '/'))
            part.insert(it.key(), it.value());
    return part;
}

// Empty if both trees have the same files with the same bytes.
QString difference(const Files &actual, const Files &expected) {
    for (auto it = expected.begin(); it != expected.end(); ++it) {
        if (!actual.contains(it.key()))
            return "missing: " + it.key();
        if (actual.value(it.key()) != it.value())
            return "other bytes: " + it.key();
    }
    for (auto it = actual.begin(); it != actual.end(); ++it)
        if (!expected.contains(it.key()))
            return "not expected: " + it.key();
    return {};
}

QString native(const QString &path) {
    return QDir::toNativeSeparators(path);
}

QJsonObject screenRow(const QString &name, int width, int height, const QString &lvgl) {
    return {{"name", name}, {"width", width}, {"height", height}, {"lvgl", lvgl}};
}

#ifdef Q_OS_WIN
// The subsystem Windows starts a program in: 2 with windows, 3 in a console.
int subsystem(const QString &path) {
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly))
        return -1;
    const auto image = file.read(4096);
    if (image.size() < 0x40 || !image.startsWith("MZ"))
        return -1;
    const qsizetype header = qFromLittleEndian<quint32>(image.constData() + 0x3c);
    // Signature, file header, then the optional header with the field at 68.
    if (header < 0 || header + 24 + 70 > image.size() || image.mid(header, 4) != QByteArray("PE\0\0", 4))
        return -1;
    return qFromLittleEndian<quint16>(image.constData() + header + 24 + 68);
}
#endif

// Stands in for a preview worker and paints every page in one colour, so the
// comparison with the compiled export has to find a difference.
int paintOneColour(const QString &version) {
#ifdef Q_OS_WIN
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    std::string line;
    while (std::getline(std::cin, line)) {
        const auto request = QJsonDocument::fromJson(QByteArray::fromStdString(line)).object();
        QJsonObject reply{{"version", version}, {"depth", 16}, {"ok", true}};
        for (const auto key : {"session", "revision", "page", "seq", "op"})
            reply[key] = request[key];
        QByteArray pixels;
        if (request["op"] == "hello")
            reply["rawRgba"] = true;
        else {
            pixels.fill(char(0x7f), request["width"].toInt() * request["height"].toInt() * 4);
            reply["rgbaBytes"] = int(pixels.size());
        }
        const auto bytes = QJsonDocument(reply).toJson(QJsonDocument::Compact) + '\n' + pixels;
        if (std::fwrite(bytes.constData(), 1, size_t(bytes.size()), stdout) != size_t(bytes.size()) ||
            std::fflush(stdout) != 0)
            return 1;
    }
    return 0;
}

#ifdef Q_OS_WIN
struct Shown {
    bool available = true; // false: this Windows has no pseudo console
    QString problem;
    int code = -1;
    QByteArray bytes;
};

// What a program shows in a console of its own. The pseudo console is a real
// console for the program and hands what it shows to this test as UTF-8,
// whatever the code page of the console is.
Shown inConsole(const QString &program, const QString &arguments, const QByteArray &last) {
    Shown shown;
    using Create = HRESULT(WINAPI *)(COORD, HANDLE, HANDLE, DWORD, void **);
    using Close = void(WINAPI *)(void *);
    QLibrary kernel("kernel32");
    const auto createConsole = reinterpret_cast<Create>(kernel.resolve("CreatePseudoConsole"));
    const auto closeConsole = reinterpret_cast<Close>(kernel.resolve("ClosePseudoConsole"));
    if (!createConsole || !closeConsole) {
        shown.available = false;
        return shown;
    }
    HANDLE inRead = nullptr, inWrite = nullptr, outRead = nullptr, outWrite = nullptr;
    // Room for all the program shows, so that the console never waits for a reader.
    if (!CreatePipe(&inRead, &inWrite, nullptr, 0) || !CreatePipe(&outRead, &outWrite, nullptr, 1 << 20)) {
        shown.problem = QString("CreatePipe: error %1").arg(GetLastError());
        return shown;
    }
    void *console = nullptr;
    const HRESULT made = createConsole(COORD{200, 60}, inRead, outWrite, 0, &console);
    // The console has its own copies of these two ends.
    CloseHandle(inRead);
    CloseHandle(outWrite);
    if (FAILED(made)) {
        CloseHandle(inWrite);
        CloseHandle(outRead);
        shown.problem = QString("CreatePseudoConsole: 0x%1").arg(quint32(made), 8, 16, QChar('0'));
        return shown;
    }
    SIZE_T size = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
    const std::unique_ptr<char[]> memory(new char[size]);
    const auto list = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(memory.get());
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof startup;
    // Without this flag the program would write to the pipes of this test.
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.lpAttributeList = list;
    PROCESS_INFORMATION child{};
    auto command = ('"' + native(program) + "\" " + arguments).toStdWString();
    const DWORD_PTR pseudoConsole = 0x00020016; // PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
    const bool listed = InitializeProcThreadAttributeList(list, 1, 0, &size);
    const bool started =
        listed &&
        UpdateProcThreadAttribute(list, 0, pseudoConsole, console, sizeof console, nullptr, nullptr) &&
        CreateProcessW(nullptr, command.data(), nullptr, nullptr, FALSE, EXTENDED_STARTUPINFO_PRESENT,
                       nullptr, nullptr, &startup.StartupInfo, &child);
    if (!started)
        shown.problem = QString("CreateProcess: error %1").arg(GetLastError());
    // False when the console has closed its end.
    const auto drain = [&shown, outRead] {
        for (;;) {
            DWORD waiting = 0;
            if (!PeekNamedPipe(outRead, nullptr, 0, nullptr, &waiting, nullptr))
                return false;
            if (!waiting)
                return true;
            char chunk[4096];
            DWORD got = 0;
            if (!ReadFile(outRead, chunk, qMin<DWORD>(waiting, sizeof chunk), &got, nullptr) || !got)
                return false;
            shown.bytes.append(chunk, qsizetype(got));
        }
    };
    if (started) {
        QElapsedTimer clock;
        clock.start();
        while (WaitForSingleObject(child.hProcess, 20) == WAIT_TIMEOUT && clock.elapsed() < 60000)
            drain();
        DWORD code = 0;
        if (WaitForSingleObject(child.hProcess, 0) != WAIT_OBJECT_0) {
            TerminateProcess(child.hProcess, 1);
            shown.problem = "the program did not end";
        } else if (GetExitCodeProcess(child.hProcess, &code))
            shown.code = int(code);
        // The console draws a moment after the program wrote, also at its end.
        for (clock.restart(); !shown.bytes.contains(last) && clock.elapsed() < 10000; Sleep(20))
            if (!drain())
                break;
        CloseHandle(child.hThread);
        CloseHandle(child.hProcess);
    }
    if (listed)
        DeleteProcThreadAttributeList(list);
    closeConsole(console);
    QElapsedTimer closing;
    for (closing.start(); drain() && closing.elapsed() < 5000;)
        Sleep(20);
    CloseHandle(outRead);
    CloseHandle(inWrite);
    return shown;
}
#endif
} // namespace

class CliTests : public QObject {
    Q_OBJECT
    QTemporaryDir dir;
    std::unique_ptr<QTemporaryDir> staging; // removed with the rest, when the programs in it have ended
    // Project files as the editor saves them.
    QString plain, boards, pictures, empty, tiny;
    // Files that cannot be opened.
    QString missing, garbled, lost;
    QString help; // what --help prints

    QString save(const QString &name, const QJsonObject &project) {
        Document doc;
        QString error;
        const auto path = dir.filePath(name);
        if (doc.load(project, &error) && doc.save(path, &error))
            return path;
        qWarning().noquote() << name << error;
        return {};
    }
    QString write(const QString &name, const QByteArray &bytes) {
        QFile file(dir.filePath(name));
        if (!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size())
            return {};
        return file.fileName();
    }
    static QString openError(const QString &path) {
        Document doc;
        QString error;
        return doc.open(path, &error) ? QString() : error;
    }
    static QJsonObject opened(const QString &path) {
        Document doc;
        QString error;
        return doc.open(path, &error) ? doc.project() : QJsonObject();
    }
    QString fresh(const QString &name) { return dir.filePath(name); }

private slots:
    void initTestCase() {
        QVERIFY(dir.isValid());
        const QDir programs(QCoreApplication::applicationDirPath());
        for (const auto name : {"studio-cli", "LVGLStudio"})
            QVERIFY2(QFileInfo(programs.filePath(executableName(name))).isFile(), name);

        // A name that only survives with Unicode arguments and proper quoting.
        plain = save("工程 一.lvgs", exampleProject());
        auto project = exampleProject();
        project["targets"] =
            QJsonArray{QJsonObject{{"name", "wide"}, {"width", 480}, {"height", 320}},
                       QJsonObject{{"name", "small"}, {"width", 240}, {"height", 160}},
                       // Another LVGL and a board whose display is not the 16-bit one of the verifier.
                       QJsonObject{{"name", "legacy"}, {"lvgl", "8.4.0"}, {"colorDepth", 32}}};
        boards = save("boards.lvgs", project);

        // Images read from storage. LVGL 8 draws them on a 16-bit display
        // only, which the export refuses for this target and nothing before it.
        project = exampleProject();
        auto pages = project["pages"].toArray();
        auto page = pages[0].toObject();
        auto widgets = page["widgets"].toArray();
        widgets.append(newControl("image", "logo"));
        page["widgets"] = widgets;
        pages[0] = page;
        project["pages"] = pages;
        project["imageAccess"] = "read";
        project["targets"] = QJsonArray{QJsonObject{{"name", "deep"}, {"lvgl", "8.4.0"}, {"colorDepth", 32}}};
        pictures = save("pictures.lvgs", project);

        // Nothing to compare, so a verification ends before it compiles.
        project = blankProject();
        project["targets"] = QJsonArray{
            QJsonObject{{"name", "swapped"}, {"lvgl", "8.4.0"}, {"colorDepth", 16}, {"swap16", true}},
            QJsonObject{{"name", "sixteen"}, {"colorDepth", 16}}};
        empty = save("empty.lvgs", project);

        // The dial is large enough in the design and too small on this target.
        project = exampleProject();
        pages = project["pages"].toArray();
        page = pages[0].toObject();
        widgets = page["widgets"].toArray();
        auto dial = newControl("scale", "dial");
        dial["w"] = 16;
        dial["h"] = 16;
        widgets.append(dial);
        page["widgets"] = widgets;
        pages[0] = page;
        project["pages"] = pages;
        project["targets"] = QJsonArray{QJsonObject{{"name", "tiny"}, {"width", 100}, {"height", 100}}};
        tiny = save("tiny.lvgs", project);
        QVERIFY(!plain.isEmpty() && !boards.isEmpty() && !pictures.isEmpty() && !empty.isEmpty() &&
                !tiny.isEmpty());

        missing = dir.filePath("没有 这个.lvgs");
        garbled = write("garbled.lvgs", "{ \"format\": 1, ");
        project = exampleProject();
        project["initialPage"] = "nowhere";
        lost = write("lost.lvgs", QJsonDocument(project).toJson());
        QVERIFY(!garbled.isEmpty() && !lost.isEmpty());
        for (const auto &path : {missing, garbled, lost})
            QVERIFY2(!openError(path).isEmpty(), qPrintable(path));

        const auto run = cli({"--help"});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.err, QString());
        help = run.out;
    }

    void usage_data() {
        QTest::addColumn<QStringList>("arguments");
        QTest::addColumn<QString>("problem");
        QTest::newRow("nothing") << QStringList{} << "缺少命令。";
        QTest::newRow("only an option") << QStringList{"--target", "wide"} << "缺少命令。";
        QTest::newRow("command") << QStringList{"frobnicate", plain} << "不支持的命令 frobnicate。";
        QTest::newRow("no project") << QStringList{"validate"} << "命令 validate 需要 1 个参数，给了 0 个。";
        QTest::newRow("two projects")
            << QStringList{"targets", plain, boards} << "命令 targets 需要 1 个参数，给了 2 个。";
        QTest::newRow("no directory")
            << QStringList{"export", plain} << "命令 export 需要 2 个参数，给了 1 个。";
        QTest::newRow("estimate") << QStringList{"estimate"} << "命令 estimate 需要 1 个参数，给了 0 个。";
        QTest::newRow("verify") << QStringList{"verify", plain, boards}
                                << "命令 verify 需要 1 个参数，给了 2 个。";
        QTest::newRow("validate target")
            << QStringList{"validate", boards, "--target", "wide"} << "命令 validate 不能使用 --target。";
        QTest::newRow("targets target")
            << QStringList{"targets", "--target=wide", boards} << "命令 targets 不能使用 --target。";
        QTest::newRow("two estimates")
            << QStringList{"estimate", boards, "--target", "wide", "--target", "small"}
            << "命令 estimate 只能指定一个 --target。";
        QTest::newRow("two verifications")
            << QStringList{"verify", boards, "--target=wide", "--target", "small"}
            << "命令 verify 只能指定一个 --target。";
        QTest::newRow("target without name")
            << QStringList{"export", boards, fresh("u1"), "--target"} << "--target 后面要有导出目标的名称。";
        QTest::newRow("target then option")
            << QStringList{"estimate", boards, "--target", "--json"} << "--target 后面要有导出目标的名称。";
        QTest::newRow("empty target")
            << QStringList{"estimate", boards, "--target="} << "--target 后面要有导出目标的名称。";
        QTest::newRow("option") << QStringList{"validate", plain, "--frobnicate"}
                                << "不支持的选项 --frobnicate。";
        QTest::newRow("short option") << QStringList{"-x", "validate", plain} << "不支持的选项 -x。";
        // Options that Qt takes from the command line of a program are unknown here as well.
        QTest::newRow("option of Qt")
            << QStringList{"validate", plain, "-platform", "offscreen"} << "不支持的选项 -platform。";
        QTest::newRow("flag of Qt") << QStringList{"-reverse", "validate", plain}
                                    << "不支持的选项 -reverse。";
        // The first problem is the one reported.
        QTest::newRow("two problems")
            << QStringList{"--frobnicate", "frobnicate"} << "不支持的选项 --frobnicate。";
    }
    void usage() {
        QFETCH(QStringList, arguments);
        QFETCH(QString, problem);
        const bool json = arguments.contains("--json");
        const auto run = cli(arguments);
        QCOMPARE(run.code, 2);
        // The problem first, then how the program is used. Nothing was done.
        QCOMPARE(run.err, problem + "\n\n" + help);
        if (json) {
            const auto reply = object(run);
            QCOMPARE(compact(reply),
                     compact({{"command", arguments.first()}, {"ok", false}, {"error", problem}}));
        } else
            QCOMPARE(run.out, QString());
        QVERIFY(!QFileInfo::exists(fresh("u1")));
    }
    void usageAsJson() {
        // No command: the key is there and empty.
        auto run = cli({"--json"});
        QCOMPARE(run.code, 2);
        QCOMPARE(compact(object(run)), compact({{"command", ""}, {"ok", false}, {"error", "缺少命令。"}}));
        QVERIFY(run.err.startsWith("缺少命令。\n"));
        run = cli({"export", "--json", plain});
        QCOMPARE(run.code, 2);
        QCOMPARE(compact(object(run)), compact({{"command", "export"},
                                                {"ok", false},
                                                {"error", "命令 export 需要 2 个参数，给了 1 个。"}}));
        // Nothing was verified: these three keys, as for every command.
        run = cli({"verify", "--json"});
        QCOMPARE(run.code, 2);
        QCOMPARE(compact(object(run)), compact({{"command", "verify"},
                                                {"ok", false},
                                                {"error", "命令 verify 需要 1 个参数，给了 0 个。"}}));
    }

    void helpAndVersion() {
        QVERIFY(help.startsWith("用法：\n"));
        for (const auto word :
             {"studio-cli validate <工程>", "studio-cli targets <工程>",
              "studio-cli export <工程> <目录> [--target <名称>]...",
              "studio-cli estimate <工程> [--target <名称>]", "studio-cli verify <工程> [--target <名称>]",
              "--json", "--version", "退出码：0 成功，1 工程无效或操作失败，2 用法错误，3 逐页核对发现差异"})
            QVERIFY2(help.contains(word), word);
        // Asking for help is never a wrong use, whatever else is given.
        for (const auto &arguments : {QStringList{"-h"}, QStringList{"validate", "--help"},
                                      QStringList{"frobnicate", "--help", "--frobnicate"}}) {
            const auto same = cli(arguments);
            QCOMPARE(same.code, 0);
            QCOMPARE(same.out, help);
        }
        auto run = cli({"--help", "--json"});
        QCOMPARE(run.code, 0);
        QCOMPARE(compact(object(run)), compact({{"command", "help"}, {"ok", true}, {"usage", help}}));

        run = cli({"--version"});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.err, QString());
        const auto match = QRegularExpression("\\Astudio-cli (\\d+\\.\\d+\\.\\d+)\n\\z").match(run.out);
        QVERIFY2(match.hasMatch(), qPrintable(run.out));
        run = cli({"--json", "--version"});
        QCOMPARE(run.code, 0);
        QCOMPARE(compact(object(run)),
                 compact({{"command", "version"}, {"ok", true}, {"version", match.captured(1)}}));
    }

    void validate() {
        auto run = cli({"validate", plain});
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        QCOMPARE(run.out, QString("工程有效：LVGL 9.5.0，320 × 240，2 页。\n"));
        // A name that begins with a hyphen is an option, unless it follows "--".
        QVERIFY(!save("-dash.lvgs", exampleProject()).isEmpty());
        const auto here = [this](const QStringList &arguments) {
            return runIn(QCoreApplication::applicationDirPath(), "studio-cli", arguments,
                         QProcessEnvironment::systemEnvironment(), dir.path());
        };
        run = here({"validate", "--", "-dash.lvgs"});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.out, QString("工程有效：LVGL 9.5.0，320 × 240，2 页。\n"));
        run = here({"validate", "-dash.lvgs"});
        QCOMPARE(run.code, 2);
        QVERIFY2(run.err.startsWith("不支持的选项 -dash.lvgs。\n"), qPrintable(run.err));
        run = cli({"validate", boards});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.out, QString("工程有效：LVGL 9.5.0，320 × 240，2 页，3 个导出目标。\n"));

        run = cli({"--json", "validate", plain});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.err, QString());
        const QJsonObject screen{{"lvgl", "9.5.0"}, {"width", 320}, {"height", 240}, {"pages", 2}};
        auto expected = screen;
        expected["command"] = "validate";
        expected["ok"] = true;
        expected["targets"] = QJsonArray{};
        QCOMPARE(compact(object(run)), compact(expected));
        run = cli({"validate", boards, "--json"});
        QCOMPARE(run.code, 0);
        // Each target with what it overrides applied.
        expected["targets"] =
            QJsonArray{screenRow("wide", 480, 320, "9.5.0"), screenRow("small", 240, 160, "9.5.0"),
                       screenRow("legacy", 320, 240, "8.4.0")};
        QCOMPARE(compact(object(run)), compact(expected));
        // What only the export checks is not part of the validity of the file.
        QCOMPARE(cli({"validate", pictures}).code, 0);
    }
    void validateBroken_data() {
        QTest::addColumn<QString>("path");
        QTest::newRow("missing") << missing;
        QTest::newRow("garbled") << garbled;
        QTest::newRow("no start page") << lost;
    }
    void validateBroken() {
        QFETCH(QString, path);
        // The message of the editor when it opens the same file.
        const auto reason = openError(path);
        auto run = cli({"validate", path});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, reason + '\n');
        run = cli({"validate", path, "--json"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.err, reason + '\n');
        QCOMPARE(compact(object(run)), compact({{"command", "validate"}, {"ok", false}, {"error", reason}}));
        // Every command opens the project in the same way.
        for (const auto &arguments :
             {QStringList{"targets", path}, QStringList{"export", path, fresh("broken-out")},
              QStringList{"estimate", path}, QStringList{"verify", path}}) {
            run = cli(arguments);
            QVERIFY2(run.code == 1 && run.out.isEmpty() && run.err == reason + '\n',
                     qPrintable(arguments.first() + ": " + run.err));
        }
        QVERIFY(!QFileInfo::exists(fresh("broken-out")));
    }
    void validateTargets() {
        // The base design is valid, one of its targets cannot be laid out.
        const auto project = opened(tiny);
        QVERIFY(!project.isEmpty());
        QString reason;
        resolveProject(targetProject(project, "tiny"), &reason);
        QVERIFY(!reason.isEmpty());
        auto run = cli({"validate", tiny});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, "导出目标 tiny：" + reason + '\n');
        // The same answer where the target is used.
        run = cli({"estimate", tiny, "--target", "tiny"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.err, "导出目标 tiny：" + reason + '\n');
        QCOMPARE(cli({"estimate", tiny}).code, 0);
    }

    void targets() {
        auto run = cli({"targets", plain});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.out, QString("工程没有定义导出目标。\n"));
        run = cli({"targets", plain, "--json"});
        QCOMPARE(run.code, 0);
        QCOMPARE(compact(object(run)),
                 compact({{"command", "targets"}, {"ok", true}, {"targets", QJsonArray{}}}));

        run = cli({"targets", boards});
        QCOMPARE(run.code, 0);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.out, QString("wide    480 × 320  LVGL 9.5.0\n"
                                  "small   240 × 160  LVGL 9.5.0\n"
                                  "legacy  320 × 240  LVGL 8.4.0\n"));
        run = cli({"targets", boards, "--json"});
        QCOMPARE(run.code, 0);
        QCOMPARE(compact(object(run)),
                 compact({{"command", "targets"},
                          {"ok", true},
                          {"targets", QJsonArray{screenRow("wide", 480, 320, "9.5.0"),
                                                 screenRow("small", 240, 160, "9.5.0"),
                                                 screenRow("legacy", 320, 240, "8.4.0")}}}));
    }

    void exportEqualsLibrary_data() {
        QTest::addColumn<QString>("program");
        QTest::addColumn<QString>("project");
        QTest::addColumn<QStringList>("options");
        QTest::addColumn<QStringList>("chosen"); // empty: all that the project has
        QTest::newRow("no targets") << "studio-cli" << plain << QStringList{} << QStringList{};
        QTest::newRow("all targets") << "studio-cli" << boards << QStringList{} << QStringList{};
        QTest::newRow("one target") << "studio-cli" << boards << QStringList{"--target=small"}
                                    << QStringList{"small"};
        // In the order of the project, whatever the order on the command line.
        QTest::newRow("two targets") << "studio-cli" << boards
                                     << QString("--target legacy --target=wide --target legacy").split(' ')
                                     << QStringList{"wide", "legacy"};
        QTest::newRow("editor, no targets") << "LVGLStudio" << plain << QStringList{} << QStringList{};
        QTest::newRow("editor, all targets") << "LVGLStudio" << boards << QStringList{} << QStringList{};
    }
    void exportEqualsLibrary() {
        QFETCH(QString, program);
        QFETCH(QString, project);
        QFETCH(QStringList, options);
        QFETCH(QStringList, chosen);
        const QString tag = QString::number(qHash(QString(QTest::currentDataTag())), 16);
        // What the editor writes with "generate code": exportTargets() of the opened project.
        const auto source = opened(project);
        QVERIFY(!source.isEmpty());
        QString error;
        const auto reference = fresh("library-" + tag);
        QVERIFY2(exportTargets(source, reference, &error), qPrintable(error));
        auto expected = tree(reference);
        const auto names = targetNames(source);
        QVERIFY(expected.contains(names.isEmpty() ? QString("firmware/studio_ui.h")
                                                  : names.first() + "/firmware/studio_ui.h"));
        if (!chosen.isEmpty()) {
            Files part;
            for (const auto &name : chosen)
                part.insert(below(expected, name));
            expected = part;
            QVERIFY(!expected.isEmpty());
        }

        const auto out = fresh("program-" + tag);
        const bool editorMode = program == "LVGLStudio";
        const auto run = editorMode ? editor({"--export", project, out})
                                    : cli(QStringList{"export", project, out} + options);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        QCOMPARE(difference(tree(out), expected), QString());
        if (editorMode) {
            // This mode has never printed anything when it succeeds.
            QCOMPARE(run.out, QString());
            return;
        }
        QStringList lines;
        if (names.isEmpty())
            lines.append("生成完成：" + native(QDir(out).absoluteFilePath("firmware")));
        for (const auto &name : chosen.isEmpty() ? names : chosen)
            lines.append(QString("生成完成（%1）：%2")
                             .arg(name, native(QDir(out).absoluteFilePath(name + "/firmware"))));
        QCOMPARE(run.out, lines.join('\n') + '\n');
    }
    void exportAsJson() {
        // A relative directory is one below the working directory.
        auto run = runIn(QCoreApplication::applicationDirPath(), "studio-cli",
                         {"export", "工程 一.lvgs", "相对 目录", "--json"},
                         QProcessEnvironment::systemEnvironment(), dir.path());
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        const auto reply = object(run);
        const auto out = fresh("相对 目录");
        QVERIFY(QFileInfo(out + "/firmware/studio_ui.h").isFile());
        // The keys, and the directories as absolute paths in the form of the system.
        QCOMPARE(reply["outputs"].toArray().size(), 1);
        const auto written = reply["directory"].toString();
        QVERIFY2(QDir::isAbsolutePath(written) && written == native(written) &&
                     QFileInfo(written) == QFileInfo(out),
                 qPrintable(written));
        QCOMPARE(compact(reply), compact({{"command", "export"},
                                          {"ok", true},
                                          {"directory", written},
                                          {"outputs", QJsonArray{QJsonObject{{"target", QJsonValue()},
                                                                             {"directory", written}}}}}));

        const auto chosen = fresh("json-boards");
        run = cli({"--json", "export", boards, chosen, "--target", "small", "--target", "wide"});
        QCOMPARE(run.code, 0);
        const auto root = native(QDir(chosen).absolutePath());
        const auto folder = [&chosen](const QString &name) {
            return QJsonObject{{"target", name}, {"directory", native(QDir(chosen).absoluteFilePath(name))}};
        };
        QCOMPARE(compact(object(run)), compact({{"command", "export"},
                                                {"ok", true},
                                                {"directory", root},
                                                {"outputs", QJsonArray{folder("wide"), folder("small")}}}));
        QCOMPARE(QDir(chosen).entryList(QDir::AllEntries | QDir::NoDotAndDotDot),
                 QStringList({"small", "wide"}));
    }
    void exportFailures() {
        // A target that the project does not have: nothing is written.
        const auto out = fresh("refused");
        auto run = cli({"export", boards, out, "--target", "small", "--target", "nope"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, QString("工程里没有导出目标 nope，已有的目标：wide、small、legacy。\n"));
        run = cli({"export", plain, out, "--target", "small"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.err, QString("工程没有定义导出目标，找不到 small。\n"));
        QVERIFY(!QFileInfo::exists(out));

        // What the export itself refuses, in its own words.
        QString reason;
        QVERIFY(!exportTargets(opened(pictures), fresh("refused-library"), &reason));
        QVERIFY2(reason.startsWith("导出目标 deep：") && reason.contains("colorDepth"), qPrintable(reason));
        run = cli({"export", pictures, out});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, reason + '\n');
        run = cli({"export", pictures, out, "--json"});
        QCOMPARE(run.code, 1);
        QCOMPARE(compact(object(run)), compact({{"command", "export"}, {"ok", false}, {"error", reason}}));
        QCOMPARE(run.err, reason + '\n');

        // The mode of the editor: 1 with the reason, for the export and for the file.
        run = editor({"--export", pictures, fresh("refused-editor")});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, reason + '\n');
        run = editor({"--export", lost, fresh("refused-editor")});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.err, openError(lost) + '\n');
        QVERIFY(!QFileInfo::exists(fresh("refused-editor")));
    }

    void estimate_data() {
        QTest::addColumn<QString>("path");
        QTest::addColumn<QString>("target");
        QTest::addColumn<QString>("screen"); // the first line of the answer
        QTest::addColumn<bool>("readsImages");
        QTest::newRow("project") << plain << QString() << "LVGL 9.5.0，320 × 240，2 页" << false;
        QTest::newRow("scaled target")
            << boards << "small" << "LVGL 9.5.0，240 × 160，2 页，导出目标 small" << false;
        QTest::newRow("target with another LVGL")
            << boards << "legacy" << "LVGL 8.4.0，320 × 240，2 页，导出目标 legacy" << false;
        QTest::newRow("images in a file") << pictures << QString() << "LVGL 9.5.0，320 × 240，2 页" << true;
        QTest::newRow("images in a file, target")
            << pictures << "deep" << "LVGL 8.4.0，320 × 240，2 页，导出目标 deep" << true;
    }
    void estimate() {
        QFETCH(QString, path);
        QFETCH(QString, target);
        QFETCH(QString, screen);
        QFETCH(bool, readsImages);
        // The estimators of the resource panel, for the start page and with
        // no device parameters.
        const auto project = opened(path);
        QVERIFY(!project.isEmpty());
        QString error;
        const auto scene =
            resolveProject(target.isEmpty() ? project : targetProject(project, target), &error);
        QVERIFY2(!scene.isEmpty() && error.isEmpty(), qPrintable(error));
        FlashEstimator estimator;
        const auto flash = estimator.estimate(scene);
        QVERIFY2(flash.error.isEmpty(), qPrintable(flash.error));
        const auto ram = estimateRam(scene, {}, {}, true, &flash);
        QCOMPARE(ram.readImages, readsImages);
        QVERIFY(flash.fonts > 0 && flash.code > 0 && ram.total() > 0);
        QCOMPARE(flash.images > 0, readsImages);
        const qint64 file = readsImages ? flash.images + flash.animations : 0;

        QStringList arguments{"estimate", path};
        if (!target.isEmpty())
            arguments << "--target" << target << "--target=" + target; // the same name twice is one target
        auto run = cli(arguments + QStringList{"--json"});
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        const QJsonObject expected{{"command", "estimate"},
                                   {"ok", true},
                                   {"lvgl", scene["lvgl"]},
                                   {"width", scene["width"]},
                                   {"height", scene["height"]},
                                   {"pages", 2},
                                   {"target", target.isEmpty() ? QJsonValue() : QJsonValue(target)},
                                   {"flash", QJsonObject{{"total", flash.total()},
                                                         {"firmware", flash.total() - file},
                                                         {"assetFile", file},
                                                         {"images", flash.images},
                                                         {"animations", flash.animations},
                                                         {"fonts", flash.fonts},
                                                         {"metadata", flash.metadata},
                                                         {"code", flash.code}}},
                                   {"ram", QJsonObject{{"total", ram.total()},
                                                       {"static", ram.staticBytes},
                                                       {"resident", ram.resident},
                                                       {"page", ram.current},
                                                       {"video", ram.video},
                                                       {"peak", ram.peak},
                                                       {"peakPath", ram.peakPath},
                                                       {"heapPeak", ram.heapPeak()}}}};
        QCOMPARE(compact(object(run)), compact(expected));

        run = cli(arguments);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        const auto lines = run.out.split('\n');
        const auto bytes = [](qint64 count) {
            return QString::number(count) + " 字节";
        };
        const auto has = [&lines](const QString &start) {
            for (const auto &line : lines)
                if (line.startsWith(start))
                    return true;
            return false;
        };
        QCOMPARE(lines.first(), screen);
        QCOMPARE(QString("LVGL %1，%2 × %3，")
                     .arg(scene["lvgl"].toString())
                     .arg(scene["width"].toInt())
                     .arg(scene["height"].toInt()),
                 screen.left(screen.indexOf("2 页")));
        // What has to fit the chip is named apart from what is delivered as a file.
        if (readsImages)
            QVERIFY2(has("片内 Flash：" + bytes(flash.total() - file)) &&
                         has("图片文件（SD 卡或外部 Flash）：" + bytes(file)) && !has("工程 Flash："),
                     qPrintable(run.out));
        else
            QVERIFY2(has("工程 Flash：" + bytes(flash.total())) && !has("片内 Flash：") && !has("图片文件"),
                     qPrintable(run.out));
        QVERIFY2(has("  字体字形：" + bytes(flash.fonts)) && has("  生成代码：" + bytes(flash.code)) &&
                     has("UI RAM（起始页）：" + bytes(ram.total())) &&
                     has("UI RAM 峰值：" + bytes(ram.peak)) && has("LVGL 堆峰值：" + bytes(ram.heapPeak())),
                 qPrintable(run.out));
        // What the numbers assume, as the resource panel says it. No empty lines.
        QVERIFY2(!flash.note.isEmpty() && lines.contains(flash.note) && !ram.note.isEmpty() &&
                     lines.contains(ram.note) && !run.out.contains("\n\n"),
                 qPrintable(run.out));
    }
    void estimateFailures() {
        auto run = cli({"estimate", boards, "--target", "nope"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, QString("工程里没有导出目标 nope，已有的目标：wide、small、legacy。\n"));
        run = cli({"estimate", plain, "--target", "small", "--json"});
        QCOMPARE(run.code, 1);
        const QString reason = "工程没有定义导出目标，找不到 small。";
        QCOMPARE(compact(object(run)), compact({{"command", "estimate"}, {"ok", false}, {"error", reason}}));
        QCOMPARE(run.err, reason + '\n');
    }

    // The options of an export that the commands know nothing of: glyphs with
    // 4 bits, the data dictionary and diagnostics, in a project with a target
    // that has glyphs of its own. Every command takes them as the library
    // does, and its answer has the documented keys and no others.
    void exportOptions() {
        auto design = exampleProject();
        design["fontBpp"] = 4;
        design["diagnostics"] = true;
        design["dictionary"] = true;
        design["data"] =
            QJsonArray{QJsonObject{{"id", "speed"}, {"type", "int"}, {"min", 0}, {"max", 200}, {"code", 7}},
                       QJsonObject{{"id", "motto"}, {"type", "text"}, {"length", 15}, {"code", 9}}};
        design["targets"] = QJsonArray{QJsonObject{{"name", "fine"}, {"fontBpp", 8}},
                                       QJsonObject{{"name", "old"}, {"lvgl", "8.4.0"}}};
        const auto path = save("选项.lvgs", design);
        QVERIFY(!path.isEmpty());
        const auto project = opened(path);
        QVERIFY(project["diagnostics"].toBool() && project["dictionary"].toBool());
        QCOMPARE(project["fontBpp"].toInt(), 4);
        QCOMPARE(targetProject(project, "fine")["fontBpp"].toInt(), 8);

        const QJsonArray rows{screenRow("fine", 320, 240, "9.5.0"), screenRow("old", 320, 240, "8.4.0")};
        auto run = cli({"validate", path, "--json"});
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        QCOMPARE(compact(object(run)), compact({{"command", "validate"},
                                                {"ok", true},
                                                {"lvgl", "9.5.0"},
                                                {"width", 320},
                                                {"height", 240},
                                                {"pages", 2},
                                                {"targets", rows}}));
        run = cli({"targets", path, "--json"});
        QCOMPARE(run.code, 0);
        QCOMPARE(compact(object(run)), compact({{"command", "targets"}, {"ok", true}, {"targets", rows}}));

        // The estimate of a target is made with the glyphs of that target.
        QString error;
        QMap<QString, FlashReport> estimates;
        for (const QString &target : {QString(), QString("fine"), QString("old")}) {
            const auto scene =
                resolveProject(target.isEmpty() ? project : targetProject(project, target), &error);
            QVERIFY2(!scene.isEmpty() && error.isEmpty(), qPrintable(target + error));
            const auto flash = FlashEstimator().estimate(scene);
            QVERIFY2(flash.error.isEmpty(), qPrintable(flash.error));
            const auto ram = estimateRam(scene, {}, {}, true, &flash);
            QStringList arguments{"estimate", path};
            if (!target.isEmpty())
                arguments << "--target" << target;
            run = cli(arguments + QStringList{"--json"});
            QCOMPARE(run.err, QString());
            QCOMPARE(run.code, 0);
            const auto reply = object(run);
            const auto memory = reply["flash"].toObject(), working = reply["ram"].toObject();
            QCOMPARE(reply.keys().join(' '), QString("command flash height lvgl ok pages ram target width"));
            QCOMPARE(memory.keys().join(' '),
                     QString("animations assetFile code firmware fonts images metadata total"));
            QCOMPARE(working.keys().join(' '),
                     QString("heapPeak page peak peakPath resident static total video"));
            QCOMPARE(reply["target"], target.isEmpty() ? QJsonValue() : QJsonValue(target));
            QCOMPARE(reply["lvgl"].toString(), scene["lvgl"].toString());
            QCOMPARE(memory["fonts"].toInteger(), flash.fonts);
            QCOMPARE(memory["code"].toInteger(), flash.code);
            QCOMPARE(memory["total"].toInteger(), flash.total());
            QCOMPARE(working["static"].toInteger(), ram.staticBytes);
            QCOMPARE(working["total"].toInteger(), ram.total());
            QCOMPARE(working["heapPeak"].toInteger(), ram.heapPeak());
            // The note says which glyphs were measured.
            run = cli(arguments);
            QCOMPARE(run.code, 0);
            QVERIFY2(run.out.split('\n').contains(flash.note), qPrintable(run.out));
            QCOMPARE(flash.note.contains("4 位"), target != "fine");
            estimates.insert(target, flash);
        }
        // The same design on the same LVGL: with 8 bits the glyphs are nearly
        // twice as large, and the function that widens 4 bits is not there.
        const auto &half = estimates[QString()], &fine = estimates["fine"];
        QVERIFY2(fine.fonts > half.fonts && fine.fonts < 2 * half.fonts,
                 qPrintable(QString("%1 %2").arg(fine.fonts).arg(half.fonts)));
        QCOMPARE(half.code - fine.code, qint64(72));
        QCOMPARE(fine.metadata, half.metadata);
        // The dictionary and the diagnostics are counted for every target:
        // each of them, and what the dictionary reports with both.
        for (auto it = estimates.cbegin(); it != estimates.cend(); ++it) {
            const auto lacking = [&](const QStringList &options) {
                auto less = it.key().isEmpty() ? project : targetProject(project, it.key());
                for (const auto &option : options)
                    less.remove(option);
                return FlashEstimator().estimate(resolveProject(less, &error));
            };
            const auto without = lacking({"diagnostics", "dictionary"});
            const auto unnamed = lacking({"dictionary"}), silent = lacking({"diagnostics"});
            QVERIFY2((without.error + unnamed.error + silent.error + error).isEmpty(),
                     qPrintable(it.key() + error));
            QVERIFY2(unnamed.code > without.code + 7000, qPrintable(it.key()));
            QVERIFY2(silent.code > without.code + 896, qPrintable(it.key()));
            QCOMPARE(it.value().code - unnamed.code, silent.code - without.code + 590);
        }

        // Each target is exported with its own glyphs and with both options.
        const auto reference = fresh("options-library"), out = fresh("options-program");
        QVERIFY2(exportTargets(project, reference, &error), qPrintable(error));
        const auto expected = tree(reference);
        run = cli({"export", path, out});
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        const auto written = tree(out);
        QCOMPARE(difference(written, expected), QString());
        for (const auto name : {"fine", "old"}) {
            const auto root = QString(name) + '/';
            const auto switches = written.value(root + "firmware/core/studio_features.h");
            QVERIFY2(switches.contains("#define STUDIO_DIAGNOSTICS 1\n"), name);
            QCOMPARE(switches.contains("#define STUDIO_GLYPH_BITS 4\n"), name == QLatin1String("old"));
            for (const auto file : {"studio_dictionary.csv", "studio_dictionary.json", "studio_dictionary.h",
                                    "firmware/core/studio_dictionary.c", "firmware/examples/bridge_text.c",
                                    "firmware/examples/bridge_binary.c"})
                QVERIFY2(written.contains(root + file), qPrintable(root + file));
            QVERIFY2(written.value(root + "firmware/examples/port_posix.c").contains(".log = port_log,"),
                     name);
        }
        const auto one = fresh("options-one");
        run = cli({"export", path, one, "--target", "fine", "--json"});
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        QCOMPARE(object(run).keys().join(' '), QString("command directory ok outputs"));
        QCOMPARE(difference(tree(one), below(expected, "fine")), QString());

        // The glyphs of the target are the ones that are compiled and compared,
        // and nothing of the three options is left out of the verification.
        run = cli({"verify", path, "--target", "fine", "--json"});
        QVERIFY2(run.code == 0, qPrintable(run.err));
        QCOMPARE(compact(object(run)), compact({{"command", "verify"},
                                                {"ok", true},
                                                {"lvgl", "9.5.0"},
                                                {"width", 320},
                                                {"height", 240},
                                                {"pages", 2},
                                                {"target", "fine"},
                                                {"different", false},
                                                {"ignored", QJsonArray{}}}));
        // LVGL 8 with the 4 bits of the project. The program that draws the
        // pages registers no log, so the answer is the steps and the result.
        run = cli({"verify", path, "--target", "old"});
        QVERIFY2(run.code == 0, qPrintable(run.err));
        const auto lines = run.out.split('\n', Qt::SkipEmptyParts);
        QVERIFY2(lines.size() > 3, qPrintable(run.out));
        QCOMPARE(lines.first(), QString("正在生成 LVGL 8.4.0 固件代码和资源"));
        QCOMPARE(lines.last(), QString("LVGL 8.4.0 全部 2 页首帧一致，已核对 153600 个像素。"));
        for (const auto &line : lines)
            QVERIFY2(!line.startsWith("studio: "), qPrintable(run.out));
    }

    // The library tells its callers apart what the programs turn into exit codes.
    void statuses() {
        QCOMPARE(validateProject(plain).status, CommandResult::Done);
        QCOMPARE(validateProject(lost).status, CommandResult::Unreadable);
        QCOMPARE(validateProject(tiny).status, CommandResult::Unreadable);
        QCOMPARE(listTargets(missing).status, CommandResult::Unreadable);
        QCOMPARE(exportProject(garbled, fresh("status-out")).status, CommandResult::Unreadable);
        QCOMPARE(exportProject(boards, fresh("status-out"), {"nope"}).status, CommandResult::Failed);
        QCOMPARE(exportProject(pictures, fresh("status-out")).status, CommandResult::Failed);
        QCOMPARE(estimateProject(missing).status, CommandResult::Unreadable);
        QCOMPARE(estimateProject(boards, "nope").status, CommandResult::Failed);
        QStringList steps;
        const auto note = [&steps](const QString &step) {
            steps.append(step);
        };
        QCOMPARE(verifyProject(missing, {}, note).status, CommandResult::Unreadable);
        QCOMPARE(verifyProject(boards, "nope", note).status, CommandResult::Failed);
        const auto unjudged = verifyProject(empty, {}, note);
        QCOMPARE(unjudged.status, CommandResult::Failed);
        QCOMPARE(unjudged.message, QString("没有可核对的控件，未执行验证。"));
        QCOMPARE(steps, QStringList());
    }

    void verifyPasses() {
        // With --json the steps are not printed: one object is all there is.
        auto run = cli({"verify", plain, "--json"});
        QVERIFY2(run.code == 0, qPrintable(run.err));
        QCOMPARE(compact(object(run)), compact({{"command", "verify"},
                                                {"ok", true},
                                                {"lvgl", "9.5.0"},
                                                {"width", 320},
                                                {"height", 240},
                                                {"pages", 2},
                                                {"target", QJsonValue()},
                                                {"different", false},
                                                {"ignored", QJsonArray{}}}));
    }
    void verifyTarget() {
        // LVGL 8 at the size of the design. The 32-bit display of the board
        // is left out, said so, and the pages are compared.
        auto run = cli({"verify", boards, "--target", "legacy"});
        QVERIFY2(run.code == 0, qPrintable(run.err));
        const auto lines = run.out.split('\n', Qt::SkipEmptyParts);
        QVERIFY2(lines.size() > 4, qPrintable(run.out));
        QCOMPARE(lines.first(), QString("导出目标 legacy 的 colorDepth 是板端屏幕的设置，"
                                        "本机按 16 位色深、低字节在前核对页面。"));
        QCOMPARE(lines.at(1), QString("正在生成 LVGL 8.4.0 固件代码和资源"));
        QVERIFY2(lines.contains("正在核对第 2 / 2 页「详情」"), qPrintable(run.out));
        QCOMPARE(lines.last(), QString("LVGL 8.4.0 全部 2 页首帧一致，已核对 153600 个像素。"));
    }
    void verifyUnjudged() {
        // Nothing to compare is a failure, and not a difference.
        const QString reason = "没有可核对的控件，未执行验证。";
        auto run = cli({"verify", empty});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, reason + '\n');
        run = cli({"verify", empty, "--json"});
        QCOMPARE(run.code, 1);
        QCOMPARE(compact(object(run)), compact({{"command", "verify"},
                                                {"ok", false},
                                                {"error", reason},
                                                {"lvgl", "9.5.0"},
                                                {"width", 320},
                                                {"height", 240},
                                                {"pages", 1},
                                                {"target", QJsonValue()},
                                                {"different", false},
                                                {"ignored", QJsonArray{}}}));
        run = cli({"verify", boards, "--target", "nope", "--json"});
        QCOMPARE(run.code, 1);
        QCOMPARE(compact(object(run)),
                 compact({{"command", "verify"},
                          {"ok", false},
                          {"error", "工程里没有导出目标 nope，已有的目标：wide、small、legacy。"},
                          {"different", false}}));
        // Only what differs from the display of the verifier is left out
        // and named: the byte order here, and not the 16 bits.
        run = cli({"verify", empty, "--target", "swapped"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString("导出目标 swapped 的 swap16 是板端屏幕的设置，"
                                  "本机按 16 位色深、低字节在前核对页面。\n"));
        QCOMPARE(run.err, reason + '\n');
        for (const auto name : {"swapped", "sixteen"}) {
            const bool swapped = name == QLatin1String("swapped");
            run = cli({"verify", empty, "--target", name, "--json"});
            QCOMPARE(run.code, 1);
            QCOMPARE(compact(object(run)),
                     compact({{"command", "verify"},
                              {"ok", false},
                              {"error", reason},
                              {"lvgl", swapped ? "8.4.0" : "9.5.0"},
                              {"width", 320},
                              {"height", 240},
                              {"pages", 1},
                              {"target", name},
                              {"different", false},
                              {"ignored", swapped ? QJsonArray{"swap16"} : QJsonArray{}}}));
        }
        // A target that the export refuses is not verified without the
        // setting that it refuses.
        QString refusal;
        QVERIFY(!exportTargets(opened(pictures), fresh("unjudged-library"), &refusal));
        run = cli({"verify", pictures, "--target", "deep"});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, refusal + '\n');
    }
    // The modes of the editor keep their exit codes: 0, 1 for a file that
    // cannot be opened, 2 for a verification that fails.
    void editorVerify() {
        auto run = editor({"--verify", missing});
        QCOMPARE(run.code, 1);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, openError(missing) + '\n');
        run = editor({"--verify", empty});
        QCOMPARE(run.code, 2);
        QCOMPARE(run.out, QString());
        QCOMPARE(run.err, QString("没有可核对的控件，未执行验证。\n"));
        run = editor({"--verify", plain});
        QVERIFY2(run.code == 0, qPrintable(run.err));
        const auto lines = run.out.split('\n', Qt::SkipEmptyParts);
        QVERIFY2(lines.size() > 4, qPrintable(run.out));
        QCOMPARE(lines.first(), QString("正在生成 LVGL 9.5.0 固件代码和资源"));
        QCOMPARE(lines.last(), QString("LVGL 9.5.0 全部 2 页首帧一致，已核对 153600 个像素。"));
    }
    void verifyFindsDifference() {
        // The programs look for the preview worker and the font next to
        // themselves. Copies in a folder of their own get a worker that
        // paints something else: this test program under the name of one.
        const QDir programs(QCoreApplication::applicationDirPath());
        // With debug information the copies are large, and the temporary
        // folder of a small machine is memory. They go next to the originals.
        staging = std::make_unique<QTemporaryDir>(programs.filePath("cli-stage-XXXXXX"));
        QVERIFY2(staging->isValid(), qPrintable(staging->errorString()));
        const QDir stage(staging->path());
        QVERIFY(stage.mkpath("fonts"));
        const QString font = "fonts/SourceHanSansSC-Regular.otf";
        QVERIFY(QFile::copy(programs.filePath(font), stage.filePath(font)));
        for (const auto name : {"studio-cli", "LVGLStudio"})
            QVERIFY2(
                QFile::copy(programs.filePath(executableName(name)), stage.filePath(executableName(name))),
                name);
        QVERIFY(QFile::copy(QCoreApplication::applicationFilePath(), stage.filePath(previewName("9.5.0"))));

        auto run = runIn(stage.path(), "studio-cli", {"verify", plain, "--json"});
        QCOMPARE(run.code, 3);
        const auto reply = object(run);
        const auto reason = reply["error"].toString();
        QVERIFY2(reason.startsWith("核对第 1 / 2 页「首页」时发现差异。") && reason.contains("个像素不同"),
                 qPrintable(run.err));
        QCOMPARE(run.err, reason + '\n');
        QCOMPARE(compact(reply), compact({{"command", "verify"},
                                          {"ok", false},
                                          {"error", reason},
                                          {"lvgl", "9.5.0"},
                                          {"width", 320},
                                          {"height", 240},
                                          {"pages", 2},
                                          {"target", QJsonValue()},
                                          {"different", true},
                                          {"ignored", QJsonArray{}}}));
        // For the editor a difference stays one of the failures.
        run = runIn(stage.path(), "LVGLStudio", {"--verify", plain});
        QCOMPARE(run.code, 2);
        QCOMPARE(run.err, reason + '\n');
    }

    void noDisplay() {
        // No display server and no platform chosen: on Linux the program
        // takes the offscreen platform itself, elsewhere the system has one.
        auto environment = QProcessEnvironment::systemEnvironment();
        for (const auto name : {"QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY"})
            environment.remove(name);
        const auto folder = QCoreApplication::applicationDirPath();
        auto run = runIn(folder, "studio-cli", {"validate", plain}, environment);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        QCOMPARE(run.out, QString("工程有效：LVGL 9.5.0，320 × 240，2 页。\n"));
        // A display that is named and cannot be reached is not asked for either.
        auto unreachable = environment;
        unreachable.insert("DISPLAY", ":77");
        unreachable.insert("WAYLAND_DISPLAY", "wayland-77");
        run = runIn(folder, "studio-cli", {"validate", plain}, unreachable);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        // Fonts are rasterized there too.
        const auto out = fresh("no-display");
        run = runIn(folder, "studio-cli", {"export", plain, out}, environment);
        QCOMPARE(run.err, QString());
        QCOMPARE(run.code, 0);
        QString error;
        const auto reference = fresh("no-display-library");
        QVERIFY2(exportTargets(opened(plain), reference, &error), qPrintable(error));
        QCOMPARE(tree(out).keys(), tree(reference).keys());
#ifdef Q_OS_LINUX
        // The platform of this test, if it is the offscreen one as well.
        if (QGuiApplication::platformName() == "offscreen")
            QCOMPARE(difference(tree(out), tree(reference)), QString());
#endif
#ifdef Q_OS_WIN
        // The platform of the system rasterizes fonts in its own way. Started
        // as people start them, the editor and studio-cli write the same bytes.
        const auto edited = fresh("no-display-editor");
        run = runIn(folder, "LVGLStudio", {"--export", plain, edited}, environment);
        QVERIFY2(run.code == 0, qPrintable(run.err));
        QCOMPARE(difference(tree(out), tree(edited)), QString());
#endif
    }

    void consoleProgram() {
#ifdef Q_OS_WIN
        const QDir programs(QCoreApplication::applicationDirPath());
        QCOMPARE(subsystem(programs.filePath("studio-cli.exe")), 3);
        // The editor stays a program with windows: started from a console, it opens none.
        QCOMPARE(subsystem(programs.filePath("LVGLStudio.exe")), 2);
#else
        QSKIP("The subsystem is a property of Windows programs.");
#endif
    }
    void consoleShowsChinese_data() {
        QTest::addColumn<QString>("arguments");
        QTest::addColumn<int>("code");
        QTest::addColumn<QStringList>("texts"); // the last one is printed last
        QTest::newRow("standard output")
            << "--help" << 0
            << QStringList{"用法：", "按编辑器打开工程时的规则检查工程和每个导出目标", "逐页核对发现差异"};
        QTest::newRow("standard error")
            << "frobnicate" << 2 << QStringList{"不支持的命令", "用法：", "逐页核对发现差异"};
    }
    void consoleShowsChinese() {
#ifdef Q_OS_WIN
        QFETCH(QString, arguments);
        QFETCH(int, code);
        QFETCH(QStringList, texts);
        const auto program = QDir(QCoreApplication::applicationDirPath()).filePath("studio-cli.exe");
        const auto shown = inConsole(program, arguments, texts.last().toUtf8());
        if (!shown.available)
            QSKIP("This Windows has no pseudo console.");
        QVERIFY2(shown.problem.isEmpty(), qPrintable(shown.problem));
        QCOMPARE(shown.code, code);
        for (const auto &text : texts)
            QVERIFY2(shown.bytes.contains(text.toUtf8()),
                     shown.bytes.toPercentEncoding().left(3000).constData());
#else
        QSKIP("Only Windows has consoles with a code page.");
#endif
    }
};

int main(int argc, char **argv) {
    // verifyFindsDifference() starts a copy of this program as a preview worker.
    const auto name = QFileInfo(QString::fromLocal8Bit(argv[0])).baseName();
    if (name.startsWith("preview"))
        return paintOneColour(name == "preview84" ? "8.4.0" : "9.5.0");
#ifdef Q_OS_LINUX
    // In a shell without a UTF-8 locale, as in a container, Qt switches to
    // one and says so on the standard error of every program. This test
    // compares what the programs print there, so they start with that locale.
    QByteArray locale;
    for (const auto variable : {"LC_ALL", "LC_CTYPE", "LANG"})
        if (locale.isEmpty())
            locale = qgetenv(variable).toLower();
    if (!locale.contains("utf-8") && !locale.contains("utf8"))
        qputenv("LC_ALL", "C.UTF-8");
#endif
    QGuiApplication app(argc, argv);
    CliTests tests;
    return QTest::qExec(&tests, argc, argv);
}
#include "cli_tests.moc"
