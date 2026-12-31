#include "window.h"
#include "appearance.h"
#include "catalog.h"
#include "resource_panel.h"
#include "scene.h"
#include <QApplication>
#include <QColorDialog>
#include <QDialogButtonBox>
#include <QDir>
#include <QEnterEvent>
#include <QJsonArray>
#include <QScrollBar>
#include <QSettings>
#include <QStatusBar>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>

using namespace studio;
class AppearanceTests : public QObject {
    Q_OBJECT
    QTemporaryDir settings;
    void capture(Window &window, const QString &name) {
        if (!qEnvironmentVariableIsSet("STUDIO_CAPTURE_UI"))
            return;
        auto path = QCoreApplication::applicationDirPath() + "/evidence";
        QVERIFY(QDir().mkpath(path));
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 10000);
        QTest::qWait(100);
        QVERIFY(window.grab().save(path + "/inspector-" + name + ".png"));
    }
private slots:
    void initTestCase() {
        QVERIFY(settings.isValid());
        QCoreApplication::setOrganizationName("Test");
        QCoreApplication::setApplicationName("StudioAppearance");
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, settings.path());
        QApplication::setStyle("Fusion");
    }
    void init() { QSettings().clear(); }
    void inspector() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.select("navigate"));
        QVERIFY(window.windowTitle().contains("LVGL Studio"));
        QVERIFY(!QPixmap(":/check.xpm").isNull());
        QVERIFY(!QPixmap(":/up.xpm").isNull());
        QVERIFY(!QPixmap(":/down.xpm").isNull());
        auto color = window.findChild<QLineEdit *>("bg");
        auto star = window.findChild<QToolButton *>("favorite_bg");
        auto x = window.findChild<QSpinBox *>("x"), y = window.findChild<QSpinBox *>("y");
        auto w = window.findChild<QSpinBox *>("w"), h = window.findChild<QSpinBox *>("h");
        auto search = window.findChild<QLineEdit *>("propertySearch");
        auto scroll = window.findChild<QScrollArea *>("propertyScroll");
        QVERIFY(color && star && x && y && w && h && search && scroll);
        QVERIFY(!color->actions().isEmpty() && !color->actions().first()->icon().isNull());
        for (auto mode : QStringList{"light", "dark"}) {
            auto action = window.findChild<QAction *>("appearance_" + mode);
            QVERIFY(action);
            action->trigger();
            QCoreApplication::processEvents();
            QCOMPARE(theme(mode == "dark").panel, window.palette().window().color());
            QCOMPARE(x->mapTo(&window, QPoint()).y(), y->mapTo(&window, QPoint()).y());
            QCOMPARE(w->mapTo(&window, QPoint()).y(), h->mapTo(&window, QPoint()).y());
            QVERIFY(x->mapTo(&window, QPoint()).x() < y->mapTo(&window, QPoint()).x());
            QVERIFY(color->height() >= color->fontMetrics().height() + 4);
            QTRY_COMPARE(scroll->horizontalScrollBar()->maximum(), 0);
            capture(window, mode);
        }
        search->setText("水平偏移");
        QVERIFY(x->isVisible());
        QVERIFY(!y->isVisible());
        search->clear();
        QVERIFY(y->isVisible());
        auto row = star->parentWidget();
        QEvent leave(QEvent::Leave);
        QApplication::sendEvent(row, &leave);
        QVERIFY(star->isHidden());
        QEnterEvent enter(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1));
        QApplication::sendEvent(row, &enter);
        QVERIFY(star->isVisible());
        star->click();
        QApplication::sendEvent(row, &leave);
        QVERIFY(star->isVisible() && star->isChecked());
        QTimer::singleShot(0, &window, [] {
            auto dlg = qobject_cast<QColorDialog *>(QApplication::activeModalWidget());
            if (dlg) {
                dlg->setCurrentColor(QColor("#285699"));
                dlg->accept();
            }
        });
        color->actions().first()->trigger();
        QCOMPARE(doc.selectedWidget()["bg"].toString(), QString("#285699"));
        doc.undo.undo();
        QVERIFY(doc.selectedWidget()["bg"].toString() != "#285699");
        QVERIFY(theme(true).selection.lightness() > theme(false).selection.lightness());
    }
    void libraryAndComponents() {
        Window window;
        window.show();
        auto tabs = window.findChild<QTabWidget *>("navigatorTabs");
        QVERIFY(tabs);
        tabs->setCurrentIndex(1);
        QCOMPARE(tabs->tabText(1), QString("控件库"));
        capture(window, "catalog");
        QVERIFY(window.doc.load(galleryProject()));
        QVERIFY(window.doc.switchPage("layout"));
        window.doc.setZoom(100);
        tabs->setCurrentIndex(2);
        QCOMPARE(tabs->tabText(2), QString("组件"));
        auto list = window.findChild<QListWidget *>("components");
        QVERIFY(list && list->count() > 0);
        list->setCurrentRow(0);
        capture(window, "components");
    }
    void pageAndProjectSettings() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.select({}));
        auto pane = window.findChild<QWidget *>("pageInspector");
        QVERIFY(pane && pane->isVisible());
        auto width = pane->findChild<QSpinBox *>("pageWidth");
        auto color = pane->findChild<QLineEdit *>("pageColor");
        auto keep = pane->findChild<QSpinBox *>("keepParents");
        QVERIFY(width && color && keep);
        const auto initial = doc.project();
        QCOMPARE(width->value(), doc.size().width());
        keep->setValue(3);
        QCOMPARE(doc.project()["keepParents"].toInt(), 3);
        auto access = pane->findChild<QComboBox *>("imageAccess");
        QVERIFY(access);
        QCOMPARE(access->currentData().toString(), QString("direct"));
        emit access->activated(access->currentIndex()); // choosing the current value is no edit
        QVERIFY(!doc.project().contains("imageAccess"));
        access->setCurrentIndex(access->findData("read"));
        emit access->activated(access->currentIndex());
        QCOMPARE(doc.project()["imageAccess"].toString(), QString("read"));
        access->setCurrentIndex(access->findData("readahead"));
        emit access->activated(access->currentIndex());
        QCOMPARE(doc.project()["imageAccess"].toString(), QString("readahead"));
        // What images are stored as. A new project starts at the smallest
        // layout, and LVGL 8 has the one of its colour depth.
        auto format = pane->findChild<QComboBox *>("imageFormat");
        QVERIFY(format && format->isEnabled());
        QCOMPARE(doc.version(), QString("9.5.0"));
        QCOMPARE(format->count(), 4);
        QCOMPARE(format->currentData().toString(), QString("rgb565"));
        format->setCurrentIndex(format->findData("rgb888"));
        emit format->activated(format->currentIndex());
        QCOMPARE(doc.project()["imageFormat"].toString(), QString("rgb888"));
        QVERIFY(!doc.changeProject({{"imageFormat", "bgr888"}}));
        QVERIFY(doc.changeProject({{"lvgl", "8.4.0"}}));
        QCOMPARE(format->count(), 1);
        QCOMPARE(format->currentData().toString(), QString("rgb565"));
        QVERIFY(!format->isEnabled());
        QVERIFY(doc.changeProject({{"lvgl", "9.5.0"}}));
        QCOMPARE(format->currentData().toString(), QString("rgb888"));
        // A project from before the option shows what it was exported with.
        QVERIFY(doc.changeProject({{"imageFormat", QJsonValue::Null}}));
        QCOMPARE(format->currentData().toString(), QString("argb8888"));
        emit format->activated(format->currentIndex()); // choosing the current value is no edit
        QVERIFY(!doc.project().contains("imageFormat"));
        QVERIFY(doc.changeProject({{"imageStorage", "native"}, {"lvgl", "8.4.0"}}));
        QCOMPARE(format->count(), 2);
        QCOMPARE(format->currentData().toString(), QString("rgb565a8"));
        format->setCurrentIndex(format->findData("rgb565"));
        emit format->activated(format->currentIndex());
        QCOMPARE(doc.project()["imageFormat"].toString(), QString("rgb565"));
        QCOMPARE(format->count(), 1);
        QVERIFY(doc.changeProject({{"imageStorage", QJsonValue::Null}, {"lvgl", "9.5.0"}}));
        // How a frame replaces the one on screen. The default is not stored.
        auto swap = pane->findChild<QComboBox *>("imageSwap");
        QVERIFY(swap && swap->isEnabled());
        QCOMPARE(swap->currentData().toString(), QString("staged"));
        emit swap->activated(swap->currentIndex());
        QVERIFY(!doc.project().contains("imageSwap"));
        swap->setCurrentIndex(swap->findData("inplace"));
        emit swap->activated(swap->currentIndex());
        QCOMPARE(doc.project()["imageSwap"].toString(), QString("inplace"));
        swap->setCurrentIndex(swap->findData("staged"));
        emit swap->activated(swap->currentIndex());
        QVERIFY(!doc.project().contains("imageSwap"));
        swap->setCurrentIndex(swap->findData("inplace"));
        emit swap->activated(swap->currentIndex());
        QVERIFY(!doc.changeProject({{"imageSwap", "overwrite"}}));
        QCOMPARE(doc.project()["imageSwap"].toString(), QString("inplace"));
        // Diagnostics of the generated code: one switch for the project and
        // all its export targets. Off is not stored.
        {
            auto diagnostics = pane->findChild<QCheckBox *>("diagnostics");
            QVERIFY(diagnostics && !diagnostics->isChecked());
            QVERIFY(diagnostics->toolTip().contains("STUDIO_DIAGNOSTICS") &&
                    diagnostics->toolTip().contains("KB"));
            QLabel *caption = nullptr;
            for (auto form : pane->findChildren<QFormLayout *>())
                if (auto label = qobject_cast<QLabel *>(form->labelForField(diagnostics)))
                    caption = label;
            QVERIFY(caption && caption->text() == QString("诊断信息"));
            diagnostics->click();
            QCOMPARE(doc.project()["diagnostics"], QJsonValue(true));
            QVERIFY(diagnostics->isChecked());
            doc.undo.undo();
            QVERIFY(!doc.project().contains("diagnostics") && !diagnostics->isChecked());
            doc.undo.redo();
            QVERIFY(doc.project()["diagnostics"].toBool() && diagnostics->isChecked());
            // The project file keeps it.
            QTemporaryDir files;
            QString problem;
            Document copy, restored;
            QVERIFY(copy.load(doc.project(), &problem));
            QVERIFY2(copy.save(files.filePath("diagnostics.json"), &problem), qPrintable(problem));
            QVERIFY2(restored.open(files.filePath("diagnostics.json"), &problem), qPrintable(problem));
            QCOMPARE(restored.project()["diagnostics"], QJsonValue(true));
            QCOMPARE(restored.project(), doc.project());
            // Every target is exported with it: a target has no switch of its own.
            QVERIFY(
                doc.changeProject({{"targets", QJsonArray{QJsonObject{{"name", "board"}, {"width", 240}}}}}));
            QCOMPARE(targetProject(doc.project(), "board")["diagnostics"], QJsonValue(true));
            QVERIFY(!doc.changeProject(
                {{"targets", QJsonArray{QJsonObject{{"name", "board"}, {"diagnostics", false}}}}}));
            QVERIFY(doc.changeProject({{"targets", QJsonValue::Null}}));
            QVERIFY(!doc.changeProject({{"diagnostics", "yes"}}));
            QVERIFY(!doc.changeProject({{"diagnostics", 1}}));
            diagnostics->click();
            QVERIFY(!doc.project().contains("diagnostics") && !diagnostics->isChecked());
            diagnostics->click();
            QVERIFY(doc.project()["diagnostics"].toBool());
        }
        width->setValue(420);
        QCOMPARE(doc.size().width(), 420);
        color->setText("#bfcfee");
        emit color->editingFinished();
        QCOMPARE(doc.page()["bg"].toString(), QString("#bfcfee"));
        capture(window, "page");
        doc.undo.setIndex(0);
        QCOMPARE(doc.project(), initial);
        QCOMPARE(access->currentData().toString(), QString("direct"));
        // Pixels read straight from Flash are never replaced.
        QVERIFY(!swap->isEnabled() && swap->currentData() == "staged");
        auto settingsAction = window.findChild<QAction *>("projectSettings");
        auto analysis = window.findChild<ResourcePanel *>();
        QVERIFY(settingsAction && analysis);
        const auto other = doc.version() == "8.4.0" ? QString("9.5.0") : QString("8.4.0");
        bool found = false;
        QTimer::singleShot(0, &window, [&] {
            auto dlg = qobject_cast<QDialog *>(QApplication::activeModalWidget());
            if (!dlg)
                return;
            auto version = dlg->findChild<QComboBox *>("lvglVersion");
            auto depth = dlg->findChild<QComboBox *>("projectDepth");
            auto height = dlg->findChild<QSpinBox *>("projectHeight");
            auto buttons = dlg->findChild<QDialogButtonBox *>();
            if (!version || !depth || !height || !buttons) {
                dlg->reject();
                return;
            }
            version->setCurrentText(other);
            depth->setCurrentIndex(1);
            height->setValue(321);
            for (auto button : buttons->buttons())
                if (buttons->buttonRole(button) == QDialogButtonBox::AcceptRole)
                    button->click();
            found = !dlg->isVisible();
            if (!found)
                dlg->reject();
        });
        settingsAction->trigger();
        QVERIFY(found);
        QCOMPARE(doc.version(), other);
        QCOMPARE(doc.size().height(), 321);
        QCOMPARE(analysis->displayDepth(), 32);
        doc.undo.undo();
        QCOMPARE(doc.project(), initial);
        QCOMPARE(analysis->displayDepth(), 32);
    }
    void dockTitlesAndTabs() {
        Window window;
        window.show();
        auto advanced = window.findChild<QDockWidget *>("configuration");
        auto live = window.findChild<QDockWidget *>("liveData");
        auto resources = window.findChild<ResourcePanel *>();
        QVERIFY(advanced && live && resources);
        for (auto name :
             QStringList{"navigator", "inspector", "configuration", "liveData", "resourceAnalysis"}) {
            auto dock = window.findChild<QDockWidget *>(name);
            QVERIFY(dock && dock->titleBarWidget());
            auto title = dock->titleBarWidget();
            QCOMPARE(title->height(), 32);
            QVERIFY(title->findChild<QToolButton *>("dockFloat"));
            QVERIFY(title->findChild<QToolButton *>("dockClose"));
        }
        advanced->show();
        live->show();
        resources->show();
        resources->raise();
        QTRY_VERIFY(window.tabifiedDockWidgets(advanced).contains(resources));
        QVERIFY(window.tabifiedDockWidgets(advanced).contains(live));
        QVERIFY(resources->statusButton()->isVisible());
        QVERIFY(!resources->statusButton()->font().bold());
        auto output = window.findChild<QToolButton *>("exportMenu");
        QVERIFY(output && output->menu() && !output->icon().isNull());
        capture(window, "tabs");
    }
};
QTEST_MAIN(AppearanceTests)
#include "appearance_tests.moc"
