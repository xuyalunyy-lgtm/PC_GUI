#include "window.h"
#include "catalog.h"
#include <QApplication>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFileInfo>
#include <QJsonArray>
#include <QMenu>
#include <QMenuBar>
#include <QMessageBox>
#include <QSettings>
#include <QSignalSpy>
#include <QStandardPaths>
#include <QStatusBar>
#include <QTemporaryDir>
#include <QTest>
#include <QTabWidget>
#include <QTimer>
#include <QToolButton>

using namespace studio;

namespace {
QAction *findAction(Window &window, const QString &name) {
    for (auto *entry : window.menuBar()->actions())
        if (auto *menu = entry->menu())
            for (auto *action : menu->actions())
                if (action->text() == name)
                    return action;
    return nullptr;
}

bool configureTargets(Window &window) {
    auto *manage = window.findChild<QPushButton *>("manageTargets");
    if (!manage || !manage->isEnabled())
        return false;
    bool accepted = false;
    QTimer timer;
    timer.setSingleShot(true);
    QObject::connect(&timer, &QTimer::timeout, &window, [&] {
        auto *dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget());
        if (!dialog)
            return;
        auto *table = dialog->findChild<QTableWidget *>("targetTable");
        auto *add = dialog->findChild<QPushButton *>("addTarget");
        auto *buttons = dialog->findChild<QDialogButtonBox *>();
        if (table && add && buttons) {
            for (const QString &version : QStringList{"8.4.0", "9.5.0"}) {
                add->click();
                table->setCurrentCell(-1, -1);
                auto *box = qobject_cast<QComboBox *>(table->cellWidget(table->rowCount() - 1, 4));
                if (!box || box->findData(version) < 0) {
                    dialog->reject();
                    return;
                }
                box->setCurrentIndex(box->findData(version));
            }
            buttons->button(QDialogButtonBox::Ok)->click();
            accepted = dialog->result() == QDialog::Accepted;
        }
        if (dialog->isVisible())
            dialog->reject();
    });
    timer.start(0);
    manage->click();
    return accepted;
}
} // namespace

class WindowFlow final : public QObject {
    Q_OBJECT
private slots:
    void complete() {
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, temp.path());
        QCoreApplication::setOrganizationName("StudioFlow");
        QCoreApplication::setApplicationName("Workflow");
        QStandardPaths::setTestModeEnabled(true);
        Window window;
        window.resize(1600, 900);
        QString issue;
        QTimer guard;
        connect(&guard, &QTimer::timeout, &window, [&] {
            if (auto *msg = qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                issue = msg->text();
                msg->reject();
            }
        });
        guard.start(100);
        window.show();
        auto &doc = window.doc;
        auto *fresh = findAction(window, "新建");
        auto *undo = findAction(window, "撤销");
        auto *redo = findAction(window, "重做");
        auto *stop = findAction(window, "停止");
        auto *run = window.findChild<QToolButton *>("run");
        auto *tabs = window.findChild<QTabWidget *>("navigatorTabs");
        auto *search = window.findChild<QLineEdit *>("catalogSearch");
        auto *text = window.findChild<QLineEdit *>("text");
        auto *target = window.findChild<QComboBox *>("viewTarget");
        auto *exportAction = window.findChild<QAction *>("exportFirmware");
        QVERIFY(fresh && fresh->isEnabled() && tabs && search && text);
        QVERIFY(undo && redo && run && stop && exportAction && target);
        fresh->trigger();
        QCOMPARE(doc.project(), blankProject());
        qInfo("New project verified");

        tabs->setCurrentIndex(1);
        search->setFocus();
        QTest::keyClicks(search, "label");
        QTest::keyClick(search, Qt::Key_Return);
        QCOMPARE(doc.selectedWidget()["type"].toString(), "label");
        QCOMPARE(tabs->currentIndex(), 0);
        const auto before = doc.project();
        const QString selected = doc.selection();
        text->setFocus();
        text->selectAll();
        QTest::keyClicks(text, "Studio 123");
        QTest::keyClick(text, Qt::Key_Return);
        QCOMPARE(doc.selectedWidget()["text"].toString(), "Studio 123");
        const auto modified = doc.project();
        QVERIFY(before != modified && undo->isEnabled());
        undo->trigger();
        QCOMPARE(doc.project(), before);
        QVERIFY(redo->isEnabled());
        redo->trigger();
        QCOMPARE(doc.project(), modified);
        QCOMPARE(text->text(), "Studio 123");
        qInfo("Catalog, field edit, undo and redo verified");

        QSignalSpy presented(&window.preview, &Preview::presented);
        run->click();
        QCOMPARE(doc.mode(), Document::Running);
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready() && !presented.isEmpty(), 20000);
        QVERIFY(!window.preview.image().isNull());
        run->click();
        QCOMPARE(doc.mode(), Document::Paused);
        run->click();
        QCOMPARE(doc.mode(), Document::Running);
        QVERIFY(stop->isEnabled());
        stop->trigger();
        QCOMPARE(doc.mode(), Document::Design);
        QCOMPARE(doc.project(), modified);
        QCOMPARE(doc.selection(), selected);
        qInfo("Preview, pause, resume, stop and selection restore verified");

        QVERIFY(doc.select({}));
        QVERIFY(configureTargets(window));
        const auto project = doc.project();
        const auto rows = project["targets"].toArray();
        QCOMPARE(rows.size(), 2);
        for (const auto row : rows) {
            const auto name = row.toObject()["name"].toString();
            const auto version = row.toObject()["lvgl"].toString();
            const int index = target->findData(name);
            QVERIFY(index > 0 && !version.isEmpty());
            target->setCurrentIndex(index);
            emit target->activated(index);
            QCOMPARE(doc.viewTarget(), name);
            QCOMPARE(doc.version(), version);
            QVERIFY(doc.readOnly() && !text->isEnabled());
            presented.clear();
            run->click();
            QCOMPARE(doc.mode(), Document::Running);
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready() && window.preview.version() == version &&
                                         !presented.isEmpty(), 20000);
            QVERIFY(!window.preview.image().isNull());
            stop->trigger();
            QCOMPARE(doc.mode(), Document::Design);
            QCOMPARE(doc.viewTarget(), name);
            QCOMPARE(doc.project(), project);
            qInfo("Read-only target %s and LVGL preview %s verified", qPrintable(name), qPrintable(version));
        }
        const auto out = temp.filePath("export");
        QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, out)));
        QVERIFY(!exportAction->isEnabled());
        QTRY_VERIFY_WITH_TIMEOUT(exportAction->isEnabled(), 60000);
        QVERIFY2(issue.isEmpty(), qPrintable(issue));
        for (const auto row : rows) {
            const auto name = row.toObject()["name"].toString();
            const auto folder = out + "/" + name + "/firmware/";
            for (const auto file : {"studio_ui.h", "ui_sources.txt", "studio_ui_all.c"})
                QVERIFY2(QFileInfo(folder + file).size() > 0, qPrintable(folder + file));
        }
        target->setCurrentIndex(0);
        emit target->activated(0);
        QVERIFY(!doc.readOnly() && doc.viewTarget().isEmpty());
        QCOMPARE(doc.project(), project);
        qInfo("Asynchronous dual-target export and return to editing verified");
    }
};
QTEST_MAIN(WindowFlow)
#include "window_flow_tests.moc"
