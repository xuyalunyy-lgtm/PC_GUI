#include "window.h"
#include "logging.h"
#include "exporter.h"
#include "media.h"
#include "qt_chinese.h"
#include "simulator.h"
#include <QApplication>
#include <QAction>
#include <QFileInfo>
#include <QDir>
#include <QDockWidget>
#include <QEventLoop>
#include <QStyleFactory>
#include <QTextStream>
#include <QSettings>
#include <QTemporaryDir>
#include <cstring>

namespace {
int verifyPackageVersion(const QString &version) {
    studio::Document doc;
    auto project = studio::exampleProject();
    project["lvgl"] = version;
    QString error;
    if (!doc.load(project, &error)) {
        QTextStream(stderr) << "LVGL " << version << " 自检工程载入失败。" << error << Qt::endl;
        return 2;
    }
    doc.setSample({88, true, false});

    // Verifier exports production sources, builds the entire manifest and
    // compares the independent runner against the preview on every page.
    QEventLoop check;
    studio::Verifier verifier;
    QObject::connect(&verifier, &studio::Verifier::progress, &check,
                     [](const QString &message) { QTextStream(stdout) << message << Qt::endl; });
    QObject::connect(&verifier, &studio::Verifier::completed, &check, [&](bool ok, const QString &message) {
        if (ok)
            QTextStream(stdout) << message << Qt::endl;
        else
            QTextStream(stderr) << "[LVGL " << version << "] " << message << Qt::endl;
        check.exit(ok ? 0 : 3);
    });
    QTimer::singleShot(0, &check, [&] { verifier.start(doc); });
    if (int status = check.exec())
        return status;

    // Exercise the interactive simulator's separate export and executable.
    // Let receive() return before closing the window and reaping the runner.
    QTextStream(stdout) << "正在启动 LVGL " << version << " 独立模拟器…" << Qt::endl;
    QEventLoop firstFrame;
    studio::SimulatorWindow simulator(doc);
    QObject::connect(&simulator, &studio::SimulatorWindow::error, &firstFrame, [&](const QString &message) {
        QTextStream(stderr) << "[LVGL " << version << "] 独立模拟器失败。" << message << Qt::endl;
        firstFrame.exit(4);
    });
    QObject::connect(&simulator, &studio::SimulatorWindow::presented, &firstFrame, [&] {
        if (!simulator.ready() || simulator.pageId() != doc.pageId() || simulator.depth() != 1 ||
            simulator.image().size() != doc.size()) {
            QTextStream(stderr) << "[LVGL " << version << "] 独立模拟器首帧或页面栈无效。" << Qt::endl;
            firstFrame.exit(5);
        } else
            firstFrame.quit();
    });
    simulator.show();
    QTimer::singleShot(0, &simulator, &studio::SimulatorWindow::start);
    const int status = firstFrame.exec();
    simulator.close();
    return status;
}
} // namespace

int main(int argc, char **argv) {
    const bool packageCheck = argc > 1 && std::strcmp(argv[1], "--verify-package") == 0;
    if (packageCheck)
        qputenv("QT_QPA_PLATFORM", "offscreen");
    QApplication app(argc, argv);
    if (packageCheck)
        qputenv("QT_QPA_FONTDIR", (app.applicationDirPath() + "/fonts").toUtf8());
    studio::ChineseQtTranslator qtChinese;
    app.installTranslator(&qtChinese);
    app.setOrganizationName("LVGLStudio");
    app.setApplicationName("LVGL Studio Preview");
    app.setApplicationDisplayName("LVGL Studio");
    app.setStyle(QStyleFactory::create("Fusion"));
    QStringList args = app.arguments();
    if (packageCheck) {
        if (args.size() != 2) {
            QTextStream(stderr) << "用法：LVGLStudio.exe --verify-package" << Qt::endl;
            return 1;
        }
        app.setQuitOnLastWindowClosed(false);
        QTemporaryDir scratch;
        if (!scratch.isValid()) {
            QTextStream(stderr) << "自检临时目录无法创建。" << scratch.errorString() << Qt::endl;
            return 1;
        }
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, scratch.path());
        for (const auto &version : QStringList{"8.4.0", "9.5.0"}) {
            if (int status = verifyPackageVersion(version))
                return status;
            QTextStream(stdout) << "LVGL " << version << " 独立模拟器首帧正常，已关闭。" << Qt::endl;
        }
        QTextStream(stdout) << "离线包双版本自检通过。" << Qt::endl;
        return 0;
    }
    if (args.size() == 4 && args[1] == "--convert-project") {
        QString error;
        if (QFileInfo::exists(args[3])) {
            QTextStream(stderr) << "目标文件已存在，请指定新文件名。" << Qt::endl;
            return 1;
        }
        studio::Document doc;
        if (!doc.open(args[2], &error) || !doc.save(args[3], &error)) {
            QTextStream(stderr) << error << Qt::endl;
            return 1;
        }
        return 0;
    }
    if (args.size() == 4 && args[1] == "--make-album") {
        QString error;
        if (QFileInfo::exists(args[3])) {
            QTextStream(stderr) << "请指定新的示例文件名。" << Qt::endl;
            return 1;
        }
        auto project = studio::mediaProject(args[2], &error);
        if (!project.isEmpty() && !error.isEmpty()) {
            QTextStream(stderr) << "以下素材未导入：" << Qt::endl << error << Qt::endl;
            error.clear();
        }
        studio::Document doc;
        if (project.isEmpty() || !doc.load(project, &error) || !doc.save(args[3], &error)) {
            QTextStream(stderr) << error << Qt::endl;
            return 1;
        }
        QTextStream(stdout) << doc.project()["pages"].toArray().size() << " pages" << Qt::endl;
        return 0;
    }
    if (args.size() == 2 && args[1] == "--self-test") {
        QTemporaryDir scratch;
        if (!scratch.isValid())
            return 2;
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, scratch.path());
        studio::Window window;
        QTimer::singleShot(25000, &app, [] { QCoreApplication::exit(3); });
        QObject::connect(&window.preview, &studio::Preview::fault, &app, [] { QCoreApplication::exit(4); });
        QObject::connect(&window.preview, &studio::Preview::presented, &app, [&] {
            if (window.preview.image().size() != window.doc.size()) {
                app.exit(5);
                return;
            }
            if (window.preview.version() == "9.5.0")
                QTimer::singleShot(0, &window, [&] { window.doc.changeProject({{"lvgl", "8.4.0"}}); });
            else
                app.exit(0);
        });
        window.show();
        return app.exec();
    }
    if (args.size() == 3 && args[1] == "--verify") {
        studio::Document doc;
        QString error;
        if (!doc.open(args[2], &error)) {
            QTextStream(stderr) << error << Qt::endl;
            return 1;
        }
        studio::Verifier verifier;
        QObject::connect(&verifier, &studio::Verifier::progress, &app,
                         [](const QString &message) { QTextStream(stdout) << message << Qt::endl; });
        QObject::connect(&verifier, &studio::Verifier::completed, &app, [&](bool ok, const QString &message) {
            QTextStream(ok ? stdout : stderr) << message << Qt::endl;
            app.exit(ok ? 0 : 2);
        });
        QTimer::singleShot(0, &verifier, [&] { verifier.start(doc); });
        return app.exec();
    }
    if (args.size() == 4 && args[1] == "--export") {
        studio::Document doc;
        QString error;
        if (!doc.open(args[2], &error) || !studio::exportFirmware(doc.project(), args[3], &error)) {
            QTextStream(stderr) << error << Qt::endl;
            return 1;
        }
        return 0;
    }
    const bool resources = args.size() > 1 && args.last() == "--resources";
    if (resources)
        args.removeLast();
    studio::installLogging();
    qInfo("编辑器启动。");
    QObject::connect(&app, &QCoreApplication::aboutToQuit, &app, [] {
        qInfo("编辑器退出。");
        studio::stopLogging();
    });
    studio::Window window;
    const bool simulateAlbum = args.size() == 2 && args[1] == "--simulate-album";
    if (args.size() == 2 && (args[1] == "--run-album" || simulateAlbum)) {
        if (!window.runAlbum())
            return 1;
    } else if (args.size() == 2 && !window.openPath(args[1]))
        return 1;
    window.show();
    if (args.size() == 1)
        window.offerRecovery();
    if (resources) {
        if (auto panel = window.findChild<QDockWidget *>("resourceAnalysis")) {
            panel->show();
            panel->raise();
        }
    }
    if (simulateAlbum) {
        auto action = window.findChild<QAction *>("openSimulator");
        if (!action)
            return 2;
        QTimer::singleShot(0, action, &QAction::trigger);
    }
    return app.exec();
}
