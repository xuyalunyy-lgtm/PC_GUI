#include "window.h"
#include "catalog.h"
#include "exporter.h"
#include "firmware_assets.h"
#include "resource_panel.h"
#include "simulator.h"
#include <QApplication>
#include <QDialog>
#include <QDialogButtonBox>
#include <QSettings>
#include <QSignalSpy>
#include <QStatusBar>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <functional>

// The options of an export met in the view of an export target: glyphs with
// 4 bits a pixel that only the target has, with the data dictionary and the
// diagnostics of the project.
using namespace studio;

namespace {
// The example (320 × 240, LVGL 9.5.0, two pages) with the two options that
// are the project's alone, two data points with a code, and two targets: one
// that differs in nothing but its glyphs, one that follows the project in them.
QJsonObject design() {
    auto project = exampleProject();
    project["diagnostics"] = true;
    project["dictionary"] = true;
    project["data"] =
        QJsonArray{QJsonObject{{"id", "speed"}, {"type", "int"}, {"min", 0}, {"max", 200}, {"code", 7}},
                   QJsonObject{{"id", "motto"}, {"type", "text"}, {"length", 15}, {"code", 9}}};
    project["targets"] = QJsonArray{QJsonObject{{"name", "half"}, {"fontBpp", 4}},
                                    QJsonObject{{"name", "small"}, {"width", 240}, {"height", 160}}};
    return project;
}

// What choosing an entry of the selector does. An empty name is the project itself.
void pick(QComboBox *selector, const QString &name) {
    const int row = selector->findData(name);
    QVERIFY2(row >= 0, qPrintable(name));
    selector->setCurrentIndex(row);
    emit selector->activated(row);
}

QAction *actionNamed(Window &window, const QString &text) {
    for (auto action : window.findChildren<QAction *>())
        if (action->text() == text)
            return action;
    return nullptr;
}

// The first frame of what a verification of this document compares.
QImage firstFrame(const Document &source) {
    const auto snapshot = source.verificationSnapshot();
    snapshot->run();
    snapshot->pause();
    Preview preview(*snapshot, QCoreApplication::applicationDirPath());
    preview.setAnimationEnabled(false);
    preview.refresh();
    const bool drawn = QTest::qWaitFor(
        [&] { return preview.ready() && preview.frameContext()["page"] == snapshot->pageId(); }, 20000);
    return drawn ? preview.image().copy() : QImage();
}
} // namespace

class InterplayTests : public QObject {
    Q_OBJECT
    QTemporaryDir home;

private slots:
    void initTestCase() {
        QVERIFY(home.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, home.path());
        QCoreApplication::setOrganizationName("Test");
        QCoreApplication::setApplicationName("StudioInterplay");
    }

    // The page settings show the glyphs of the target and the two options of
    // the project, and none of the three can be changed from the view.
    void inspectorShowsTheTargetAndRefuses() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(design()));
        QVERIFY(doc.select({}));
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto pane = window.findChild<QWidget *>("pageInspector");
        auto depth = window.findChild<QComboBox *>("fontBpp");
        auto diagnostics = window.findChild<QCheckBox *>("diagnostics");
        auto manageData = window.findChild<QPushButton *>("manageData");
        auto manageTargets = window.findChild<QPushButton *>("manageTargets");
        QVERIFY(selector && pane && depth && diagnostics && manageData && manageTargets);
        // Anything modal that opens here is a failure, not a test that hangs.
        QStringList opened;
        QTimer watch;
        connect(&watch, &QTimer::timeout, &window, [&] {
            if (auto dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget())) {
                opened.append(dialog->objectName());
                dialog->reject();
            }
        });
        watch.start(20);
        const auto project = doc.project();
        const auto unchanged = [&] {
            return doc.project() == project && doc.undo.count() == 0 && !doc.dirty();
        };
        QCOMPARE(depth->currentData().toString(), QString("8"));
        QVERIFY(diagnostics->isChecked() && pane->isEnabled());

        pick(selector, "half");
        QVERIFY(doc.readOnly());
        const auto notice = doc.readOnlyNotice();
        QCOMPARE(notice, QString("正在查看导出目标 half，只读；切回“工程本身”后可编辑"));
        QCOMPARE(depth->currentData().toString(), QString("4"));
        QVERIFY(diagnostics->isChecked());
        QVERIFY(!pane->isEnabled() && !depth->isEnabled() && !diagnostics->isEnabled());
        QVERIFY(!manageData->isEnabled() && !manageTargets->isEnabled());
        // What is built and measured for this view: the target's glyphs with
        // the project's dictionary and diagnostics.
        for (const auto &built : {doc.shownProject(), doc.hostProject(), doc.resolvedProject()}) {
            QCOMPARE(firmware::glyphBits(built), 4);
            QVERIFY(built["diagnostics"].toBool() && built["dictionary"].toBool());
        }
        QCOMPARE(doc.hostProject()["data"].toArray(), project["data"].toArray());
        QCOMPARE(firmware::glyphBits(doc.project()), 8);

        // A control that is reached all the same. The depth of the project
        // is not the one that is shown: choosing it is an edit, and refused.
        window.statusBar()->clearMessage();
        depth->setCurrentIndex(depth->findData("8"));
        emit depth->activated(depth->currentIndex());
        QVERIFY(unchanged());
        QCOMPARE(depth->currentData().toString(), QString("4"));
        QCOMPARE(window.statusBar()->currentMessage(), notice);
        // Choosing what is shown is no edit and says nothing.
        window.statusBar()->clearMessage();
        emit depth->activated(depth->currentIndex());
        QVERIFY(unchanged());
        QCOMPARE(window.statusBar()->currentMessage(), QString());
        diagnostics->setChecked(false);
        emit diagnostics->clicked(false);
        QVERIFY(unchanged());
        QVERIFY(diagnostics->isChecked());
        QCOMPARE(window.statusBar()->currentMessage(), notice);
        // The two dialogs are not opened.
        manageData->click();
        manageTargets->click();
        QTest::qWait(60);
        QVERIFY2(opened.isEmpty(), qPrintable(opened.join(", ")));

        // What the page settings and the two dialogs would send.
        auto points = project["data"].toArray();
        auto first = points[0].toObject();
        first["code"] = 70;
        points[0] = first;
        auto targets = project["targets"].toArray();
        targets.removeFirst();
        const QList<QJsonObject> edits{
            QJsonObject{{"fontBpp", 4}},
            QJsonObject{{"fontBpp", QJsonValue::Null}},
            QJsonObject{{"diagnostics", QJsonValue::Null}},
            QJsonObject{{"dictionary", QJsonValue::Null}},
            QJsonObject{{"data", points}, {"dictionary", true}},
            QJsonObject{{"data", QJsonValue::Null}, {"dictionary", QJsonValue::Null}},
            QJsonObject{{"targets", targets}},
            QJsonObject{{"targets", QJsonValue::Null}}};
        QSignalSpy said(&doc, &Document::message);
        for (const auto &edit : edits) {
            const auto keys = edit.keys().join(" ");
            said.clear();
            QVERIFY2(!doc.changeProject(edit), qPrintable(keys));
            QVERIFY2(unchanged(), qPrintable(keys));
            QCOMPARE(said.size(), 1);
            QCOMPARE(said.first().first().toString(), notice);
            QCOMPARE(doc.viewTarget(), QString("half"));
            QCOMPARE(depth->currentData().toString(), QString("4"));
        }

        // The other target follows the project in its glyphs.
        pick(selector, "small");
        QCOMPARE(depth->currentData().toString(), QString("8"));
        QVERIFY(diagnostics->isChecked() && !pane->isEnabled());

        // Back at the project the same controls edit it.
        pick(selector, QString());
        QVERIFY(!doc.readOnly() && unchanged());
        QVERIFY(pane->isEnabled() && depth->isEnabled() && diagnostics->isEnabled());
        QVERIFY(manageData->isEnabled() && manageTargets->isEnabled());
        QCOMPARE(depth->currentData().toString(), QString("8"));
        diagnostics->click();
        QVERIFY(!doc.project().contains("diagnostics"));
        QCOMPARE(doc.undo.count(), 1);
        depth->setCurrentIndex(depth->findData("4"));
        emit depth->activated(depth->currentIndex());
        QCOMPARE(doc.project()["fontBpp"].toInt(), 4);
        QCOMPARE(doc.undo.count(), 2);
        // Now the project has 4 bits too, and a target that says 8 is shown with 8.
        targets = doc.project()["targets"].toArray();
        targets.append(QJsonObject{{"name", "fine"}, {"fontBpp", 8}});
        QVERIFY(doc.changeProject({{"targets", targets}}));
        pick(selector, "fine");
        QCOMPARE(depth->currentData().toString(), QString("8"));
        QVERIFY(!diagnostics->isChecked());
        depth->setCurrentIndex(depth->findData("4"));
        emit depth->activated(depth->currentIndex());
        QCOMPARE(depth->currentData().toString(), QString("8"));
        QCOMPARE(doc.undo.count(), 3);
        QVERIFY2(opened.isEmpty(), qPrintable(opened.join(", ")));
    }

    // The selector lists what the targets dialog stored, and the view of a
    // target that the dialog made has that target's glyphs.
    void selectorFollowsTheTargetsDialog() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto project = design();
        project.remove("targets");
        QVERIFY(doc.load(project));
        QVERIFY(doc.select({}));
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto depth = window.findChild<QComboBox *>("fontBpp");
        auto manage = window.findChild<QPushButton *>("manageTargets");
        QVERIFY(selector && depth && manage);
        bool accepted = false;
        // The dialog is modal: drive it from its own event loop.
        auto dialogDo = [&](std::function<void(QTableWidget *, QDialog *)> act) {
            bool reached = false;
            accepted = false;
            QTimer::singleShot(0, &window, [&] {
                auto dialog = window.findChild<QDialog *>("targets");
                auto table = dialog ? dialog->findChild<QTableWidget *>("targetTable") : nullptr;
                auto buttons = dialog ? dialog->findChild<QDialogButtonBox *>() : nullptr;
                if (table && buttons) {
                    act(table, dialog);
                    table->setCurrentCell(-1, -1); // commits an open editor
                    buttons->button(QDialogButtonBox::Ok)->click();
                    accepted = dialog->result() == QDialog::Accepted;
                    reached = true;
                }
                if (dialog && dialog->isVisible())
                    dialog->reject();
            });
            manage->click();
            return reached;
        };
        const int glyphs = 9; // the column of 字库灰度
        QCOMPARE(selector->count(), 1);
        QVERIFY(dialogDo([&](QTableWidget *table, QDialog *dialog) {
            auto add = dialog->findChild<QPushButton *>("addTarget");
            QVERIFY(add);
            for (const auto name : {"half", "same"}) {
                add->click();
                table->item(table->rowCount() - 1, 0)->setText(name);
            }
            auto box = qobject_cast<QComboBox *>(table->cellWidget(0, glyphs));
            QVERIFY(box);
            box->setCurrentIndex(box->findData("4"));
        }));
        QVERIFY(accepted);
        QCOMPARE(selector->count(), 3);
        QCOMPARE(selector->itemText(1), QString("half"));
        QCOMPARE(selector->itemText(2), QString("same"));
        QCOMPARE(selector->currentIndex(), 0);
        pick(selector, "half");
        QCOMPARE(doc.viewTarget(), QString("half"));
        QCOMPARE(depth->currentData().toString(), QString("4"));
        // The dialog cannot be opened from the view, so the target that is
        // viewed cannot go or change behind it.
        QVERIFY(!manage->isEnabled());
        manage->click();
        QVERIFY(!window.findChild<QDialog *>("targets"));
        pick(selector, QString());
        QCOMPARE(depth->currentData().toString(), QString("8"));
        // Renamed and removed: the list follows.
        QVERIFY(dialogDo([&](QTableWidget *table, QDialog *dialog) {
            auto remove = dialog->findChild<QPushButton *>("removeTarget");
            QVERIFY(remove);
            table->item(0, 0)->setText("lean");
            table->setCurrentCell(1, 0);
            remove->click();
        }));
        QVERIFY(accepted);
        QCOMPARE(selector->count(), 2);
        QCOMPARE(selector->itemText(1), QString("lean"));
        QCOMPARE(selector->currentIndex(), 0);
        pick(selector, "lean");
        QCOMPARE(depth->currentData().toString(), QString("4"));
        QCOMPARE(firmware::glyphBits(doc.project()), 8);
    }

    // The estimates of the view are those of a project of its own with the
    // settings of the target: its fonts at 4 bits, and the code of all three options.
    void estimatesAreThoseOfTheTarget() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(design()));
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto dock = window.findChild<ResourcePanel *>("resourceAnalysis");
        QVERIFY(selector && dock);
        auto monitor = dock->findChild<ResourceMonitor *>();
        QVERIFY(monitor);
        const auto settled = [&] {
            return !monitor->pending() && monitor->result().revision == doc.revision();
        };
        QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
        const auto own = monitor->result();
        QVERIFY2(own.flash.error.isEmpty(), qPrintable(own.flash.error));
        QVERIFY(!own.flash.note.contains("4 位"));

        pick(selector, "half");
        QVERIFY(monitor->pending());
        QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
        const auto viewed = monitor->result();
        QVERIFY2(viewed.flash.error.isEmpty(), qPrintable(viewed.flash.error));
        QString error;
        const auto alone = targetProject(doc.project(), "half");
        const auto expected = FlashEstimator().estimate(resolveProject(alone, &error));
        QVERIFY2(expected.error.isEmpty() && error.isEmpty(), qPrintable(expected.error + error));
        QCOMPARE(viewed.flash.fonts, expected.fonts);
        QCOMPARE(viewed.flash.code, expected.code);
        QCOMPARE(viewed.flash.metadata, expected.metadata);
        QCOMPARE(viewed.flash.total(), expected.total());
        QCOMPARE(viewed.flash.note, expected.note);
        QVERIFY(viewed.flash.note.contains("4 位"));
        // Against the project: the glyphs are about half, their tables are
        // not, and LVGL 9 gets the function that widens a glyph.
        QVERIFY2(viewed.flash.fonts < own.flash.fonts && viewed.flash.fonts * 2 > own.flash.fonts,
                 qPrintable(QString("%1 %2").arg(viewed.flash.fonts).arg(own.flash.fonts)));
        QCOMPARE(viewed.flash.code - own.flash.code, qint64(72));
        QCOMPARE(viewed.flash.images, own.flash.images);
        QCOMPARE(viewed.flash.metadata, own.flash.metadata);
        // The two options of the project are part of what is measured for the
        // target: each of them, and what the dictionary reports with both.
        const auto lacking = [&](const QStringList &options) {
            auto less = alone;
            for (const auto &option : options)
                less.remove(option);
            return FlashEstimator().estimate(resolveProject(less, &error));
        };
        const auto without = lacking({"diagnostics", "dictionary"});
        const auto unnamed = lacking({"dictionary"}), silent = lacking({"diagnostics"});
        QVERIFY2((without.error + unnamed.error + silent.error + error).isEmpty(), qPrintable(error));
        QVERIFY(unnamed.code > without.code + 7000);
        QVERIFY(silent.code > without.code + 896);
        QCOMPARE(viewed.flash.code - unnamed.code, silent.code - without.code + 590);
        QCOMPARE(viewed.flash.fonts, without.fonts);
        // The RAM of the glyphs does not depend on their depth; the statistics are there.
        QCOMPARE(viewed.ram.devicePeak.total(), own.ram.devicePeak.total());

        pick(selector, QString());
        QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
        QCOMPARE(monitor->result().flash.total(), own.flash.total());
        QCOMPARE(monitor->result().flash.fonts, own.flash.fonts);
    }

    // What the canvas shows, what is verified page by page and what the
    // simulator runs is the target: 4-bit glyphs, compiled with the data
    // dictionary and with diagnostics, whose log lines disturb neither.
    void hostBuildsOfTheViewedTarget() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(design()));
        const auto project = doc.project();
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto check = window.findChild<QLabel *>("verificationStatus");
        auto verify = actionNamed(window, "逐页核对");
        auto simulate = window.findChild<QAction *>("openSimulator");
        QVERIFY(selector && check && verify && simulate);
        auto &engine = window.preview;
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        const auto own = engine.image().copy();
        const auto full = firstFrame(doc);

        pick(selector, "half");
        QVERIFY(!engine.ready());
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        // The same screen and the same LVGL: only the glyphs differ.
        QCOMPARE(engine.image().size(), own.size());
        QVERIFY(engine.image() != own);
        const auto half = firstFrame(doc);
        QVERIFY(!half.isNull() && !full.isNull());
        QCOMPARE(half.size(), full.size());
        QVERIFY(half != full);
        {
            Document alone;
            QVERIFY(alone.load(targetProject(project, "half")));
            QCOMPARE(firstFrame(alone), half);
        }

        // That frame is the one the compiled export has to match.
        const QString running("验证进行中");
        verify->trigger();
        QCOMPARE(check->text(), running);
        QTRY_VERIFY_WITH_TIMEOUT(check->text() != running, 150000);
        QVERIFY2(check->text() == QString("各页首帧一致"),
                 qPrintable(check->text() + " " + check->toolTip()));
        QCOMPARE(check->toolTip(), QString("导出目标 half：LVGL 9.5.0 全部 2 页首帧一致，已核对 153600 个像素。"));

        simulate->trigger();
        auto simulator = window.findChild<SimulatorWindow *>();
        QVERIFY(simulator);
        QString failure;
        connect(simulator, &SimulatorWindow::error, &window, [&](const QString &what) { failure = what; });
        QTRY_VERIFY_WITH_TIMEOUT(simulator->ready() || !simulator->matches(doc), 240000);
        QVERIFY2(simulator->ready() && failure.isEmpty(), qPrintable(failure));
        QCOMPARE(simulator->image().size(), QSize(320, 240));
        QCOMPARE(simulator->pageId(), QString("home"));
        // It keeps running with what the diagnostics wrote at its start.
        QTest::qWait(500);
        QVERIFY2(simulator->ready() && failure.isEmpty(), qPrintable(failure));
        QVERIFY(simulator->matches(doc));
        // Its glyphs are those of the target: of the pixels that the two
        // depths draw differently on this page, it has the 4-bit ones.
        QString counted;
        const auto glyphsOf = [&](const SimulatorWindow *running, bool target) {
            const auto screen = running->image().convertToFormat(QImage::Format_ARGB32);
            const auto fine = full.convertToFormat(QImage::Format_ARGB32),
                       coarse = half.convertToFormat(QImage::Format_ARGB32);
            if (screen.size() != coarse.size())
                return false;
            int apart = 0, asTarget = 0, asProject = 0;
            for (int y = 0; y < coarse.height(); ++y)
                for (int x = 0; x < coarse.width(); ++x) {
                    if (coarse.pixel(x, y) == fine.pixel(x, y))
                        continue;
                    ++apart;
                    asTarget += screen.pixel(x, y) == coarse.pixel(x, y);
                    asProject += screen.pixel(x, y) == fine.pixel(x, y);
                }
            counted = QString("%1 pixels differ, %2 as 4 bits, %3 as 8 bits")
                          .arg(apart)
                          .arg(asTarget)
                          .arg(asProject);
            const int same = target ? asTarget : asProject, other = target ? asProject : asTarget;
            return apart > 0 && same * 2 > apart && other * 10 < apart;
        };
        QTRY_VERIFY2_WITH_TIMEOUT(glyphsOf(simulator, true), qPrintable(counted), 10000);
        pick(selector, QString());
        QVERIFY(!simulator->matches(doc));
        // The simulator of the project itself replaces it, with 8-bit glyphs.
        simulate->trigger();
        SimulatorWindow *whole = nullptr;
        for (auto each : window.findChildren<SimulatorWindow *>())
            if (each->matches(doc))
                whole = each;
        QVERIFY(whole && whole != simulator);
        connect(whole, &SimulatorWindow::error, &window, [&](const QString &what) { failure = what; });
        QTRY_VERIFY_WITH_TIMEOUT(whole->ready() || !whole->matches(doc), 240000);
        QVERIFY2(whole->ready() && failure.isEmpty(), qPrintable(failure));
        QCOMPARE(whole->pageId(), QString("home"));
        QTRY_VERIFY2_WITH_TIMEOUT(glyphsOf(whole, false), qPrintable(counted), 10000);
        whole->close();
        QCOMPARE(doc.project(), project);
        QVERIFY(!doc.dirty() && doc.undo.count() == 0);
    }
};
QTEST_MAIN(InterplayTests)
#include "interplay_tests.moc"
