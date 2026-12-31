#include "commands.h"
#include "qt_chinese.h"
#include <QGuiApplication>
#include <QJsonDocument>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#ifdef Q_OS_WIN
#include <qt_windows.h>
#include <shellapi.h>
#endif

namespace {
enum ExitCode { Success = 0, Failure = 1, WrongUsage = 2, Difference = 3 };

const char usage[] = "用法：\n"
                     "  studio-cli validate <工程>\n"
                     "  studio-cli targets <工程>\n"
                     "  studio-cli export <工程> <目录> [--target <名称>]...\n"
                     "  studio-cli estimate <工程> [--target <名称>]\n"
                     "  studio-cli verify <工程> [--target <名称>]\n"
                     "  studio-cli --help | --version\n"
                     "\n"
                     "  validate  按编辑器打开工程时的规则检查工程和每个导出目标\n"
                     "  targets   列出导出目标\n"
                     "  export    导出 C 代码。有导出目标时每个目标写入 <目录>/<名称>\n"
                     "  estimate  估算 Flash 和 UI RAM\n"
                     "  verify    编译生成的代码，逐页与预览对照\n"
                     "\n"
                     "选项：\n"
                     "  --target <名称>  只处理这个导出目标。export 可以给出多个，不给时导出全部目标\n"
                     "  --json           标准输出只打印一个 JSON 对象\n"
                     "\n"
                     "退出码：0 成功，1 工程无效或操作失败，2 用法错误，3 逐页核对发现差异\n";

// A Windows console takes UTF-16 whatever its code page is. A file or a pipe
// gets UTF-8, which is also what the terminals of the other systems expect.
void print(FILE *stream, const QString &text) {
#ifdef Q_OS_WIN
    const HANDLE console = GetStdHandle(stream == stderr ? STD_ERROR_HANDLE : STD_OUTPUT_HANDLE);
    DWORD mode = 0;
    if (console && console != INVALID_HANDLE_VALUE && GetConsoleMode(console, &mode)) {
        std::fflush(stream);
        QString rest = text;
        rest.replace(QLatin1String("\r\n"), QLatin1String("\n"))
            .replace(QLatin1String("\n"), QLatin1String("\r\n"));
        const auto *units = reinterpret_cast<const wchar_t *>(rest.utf16());
        for (qsizetype done = 0; done < rest.size();) {
            // One call takes a limited amount. Never split a surrogate pair.
            auto count = qMin<qsizetype>(rest.size() - done, 4096);
            if (count > 1 && rest.at(done + count - 1).isHighSurrogate())
                --count;
            DWORD written = 0;
            if (!WriteConsoleW(console, units + done, DWORD(count), &written, nullptr) || !written)
                break;
            done += written;
        }
        return;
    }
#endif
    const auto bytes = text.toUtf8();
    std::fwrite(bytes.constData(), 1, size_t(bytes.size()), stream);
    std::fflush(stream);
}

void line(FILE *stream, const QString &text) {
    print(stream, text.endsWith('\n') ? text : text + '\n');
}

// Warnings of Qt and of the libraries: in the same encoding as the rest.
void qtMessage(QtMsgType type, const QMessageLogContext &, const QString &message) {
    line(stderr, message);
    // abort() ends a Windows program with 3, the code of a difference.
    if (type == QtFatalMsg)
        std::_Exit(Failure);
}

// The words after the name of the program, as they were typed.
QStringList commandLine(int argc, char **argv) {
    QStringList words;
#ifdef Q_OS_WIN
    // Only the command line of the system has them as Unicode.
    int count = 0;
    if (wchar_t **wide = CommandLineToArgvW(GetCommandLineW(), &count)) {
        for (int i = 1; i < count; ++i)
            words.append(QString::fromWCharArray(wide[i]));
        LocalFree(wide);
        return words;
    }
#endif
    for (int i = 1; i < argc; ++i)
        words.append(QString::fromLocal8Bit(argv[i]));
    return words;
}

struct Arguments {
    QString command, problem;
    QStringList operands, targets;
    bool json = false, help = false, version = false;
};

Arguments parse(const QStringList &words) {
    Arguments a;
    const auto wrong = [&a](const QString &problem) {
        if (a.problem.isEmpty())
            a.problem = problem;
    };
    bool options = true;
    for (qsizetype i = 0; i < words.size(); ++i) {
        const auto &word = words.at(i);
        if (!options || !word.startsWith('-') || word == "-")
            a.operands.append(word);
        else if (word == "--")
            options = false;
        else if (word == "--json")
            a.json = true;
        else if (word == "--help" || word == "-h")
            a.help = true;
        else if (word == "--version")
            a.version = true;
        else if (word == "--target" || word.startsWith("--target=")) {
            const bool attached = word != "--target";
            const auto name = attached ? word.mid(9) : words.value(i + 1);
            // No name starts with a hyphen: that is the next option.
            if (name.isEmpty() || name.startsWith('-')) {
                wrong("--target 后面要有导出目标的名称。");
                continue;
            }
            if (!attached)
                ++i;
            if (!a.targets.contains(name))
                a.targets.append(name);
        } else
            wrong(QString("不支持的选项 %1。").arg(word));
    }
    if (a.help || a.version)
        return a;
    if (a.operands.isEmpty()) {
        wrong("缺少命令。");
        return a;
    }
    a.command = a.operands.takeFirst();
    struct Shape {
        const char *command;
        int operands;
        int targets; // how many --target it takes, -1: any number
    };
    for (const auto &shape : {Shape{"validate", 1, 0}, Shape{"targets", 1, 0}, Shape{"export", 2, -1},
                              Shape{"estimate", 1, 1}, Shape{"verify", 1, 1}}) {
        if (a.command != shape.command)
            continue;
        if (a.operands.size() != shape.operands)
            wrong(QString("命令 %1 需要 %2 个参数，给了 %3 个。")
                      .arg(a.command)
                      .arg(shape.operands)
                      .arg(a.operands.size()));
        else if (shape.targets == 0 && !a.targets.isEmpty())
            wrong(QString("命令 %1 不能使用 --target。").arg(a.command));
        else if (shape.targets == 1 && a.targets.size() > 1)
            wrong(QString("命令 %1 只能指定一个 --target。").arg(a.command));
        return a;
    }
    wrong(QString("不支持的命令 %1。").arg(a.command));
    return a;
}

int run(const QStringList &words) {
    const auto a = parse(words);
    // With --json the standard output is one object, whatever happens.
    const auto report = [&a](const QString &command, const studio::CommandResult &result, int code) {
        if (a.json) {
            QJsonObject object = result.data;
            object["command"] = command;
            object["ok"] = result.ok();
            if (!result.ok())
                object["error"] = result.message;
            print(stdout, QString::fromUtf8(QJsonDocument(object).toJson(QJsonDocument::Compact)) + '\n');
        }
        if (!result.ok())
            line(stderr, result.message);
        else if (!a.json)
            line(stdout, result.message);
        return code;
    };
    using studio::CommandResult;
    // Asking for these is never a wrong use, whatever else is given.
    if (a.help)
        return report("help", {CommandResult::Done, usage, {{"usage", usage}}}, Success);
    if (a.version) {
        const auto version = QCoreApplication::applicationVersion();
        return report("version", {CommandResult::Done, "studio-cli " + version, {{"version", version}}},
                      Success);
    }
    if (!a.problem.isEmpty()) {
        const auto code = report(a.command, {CommandResult::Failed, a.problem, {}}, WrongUsage);
        line(stderr, QString());
        line(stderr, usage);
        return code;
    }
    const auto &project = a.operands.first();
    CommandResult result;
    if (a.command == "validate")
        result = studio::validateProject(project);
    else if (a.command == "targets")
        result = studio::listTargets(project);
    else if (a.command == "export")
        result = studio::exportProject(project, a.operands.at(1), a.targets);
    else if (a.command == "estimate")
        result = studio::estimateProject(project, a.targets.value(0));
    else
        result = studio::verifyProject(project, a.targets.value(0), [&a](const QString &step) {
            if (!a.json)
                line(stdout, step);
        });
    return report(a.command, result,
                  result.ok()                                 ? Success
                  : result.status == CommandResult::Different ? Difference
                                                              : Failure);
}
} // namespace

int main(int argc, char **argv) {
#if defined(Q_OS_UNIX) && !defined(Q_OS_DARWIN)
    // Nothing is ever shown, so no display server is asked for: the one that
    // DISPLAY names may be out of reach.
    if (qEnvironmentVariableIsEmpty("QT_QPA_PLATFORM"))
        qputenv("QT_QPA_PLATFORM", "offscreen");
#endif
#ifdef Q_OS_WIN
    // abort() ends a Windows program with 3, the code of a difference. It is
    // where an exception that nobody caught ends.
    std::signal(SIGABRT, [](int) { std::_Exit(Failure); });
#endif
    qInstallMessageHandler(qtMessage);
    const auto words = commandLine(argc, argv);
    // Qt sees none of them. It would take out the options that it knows,
    // -platform among them, and they would not be refused as the others are.
    int count = qMin(argc, 1);
    char *name[] = {argv[0], nullptr};
    // Fonts are rasterized by the platform, as in the editor and the preview.
    QGuiApplication app(count, name);
    studio::ChineseQtTranslator qtChinese;
    app.installTranslator(&qtChinese);
    app.setApplicationVersion(STUDIO_VERSION);
    return run(words);
}
