#include "window.h"
#include "draft_store.h"
#include "resource_estimate.h"
#include <QMenu>
#include "catalog.h"
#include "appearance.h"
#include "media.h"
#include <QAbstractItemDelegate>
#include <QPainter>
#include <QStyleOptionViewItem>
#include <QTabBar>
#include <QToolBar>
#include <QApplication>
#include <QDragEnterEvent>
#include <QMimeData>
#include <QTabWidget>
#include "exporter.h"
#include <QDir>
#include <QDockWidget>
#include <QDialog>
#include <QDialogButtonBox>
#include <QStatusBar>
#include <functional>
#include <QFile>
#include <QMessageBox>
#include <QTimer>
#include <QJsonDocument>
#include <QSettings>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#ifdef _WIN32
#include <windows.h>
#endif

using namespace studio;
class StudioTests : public QObject {
    Q_OBJECT
    QTemporaryDir home;

    void checkGalleryCoverage(const Document &doc, QListWidget *library) {
        // The gallery is exported and verified on both LVGL versions. A
        // newly declared type must participate in that same round trip.
        QVERIFY(!widgetType("container"));
        QVERIFY(!widgetType("unknown"));
        const auto scene = doc.resolvedProject();
        const auto pages = scene["pages"].toArray();
        FlashEstimator estimator;
        const auto flash = estimator.estimate(scene);
        QVERIFY2(flash.error.isEmpty(), qPrintable(flash.error));
        const auto ram = estimateRam(scene, {doc.pageId()}, {}, true, &flash);
        QCOMPARE(flash.pages.size(), pages.size());
        QCOMPARE(ram.pages.size(), pages.size());
        QSet<QString> measured;
        for (int i = 0; i < pages.size(); ++i) {
            const auto widgets = pages[i].toObject()["widgets"].toArray();
            QCOMPARE(flash.pages[i].widgets.size(), widgets.size());
            QCOMPARE(ram.pages[i].widgets.size(), widgets.size());
            for (int j = 0; j < widgets.size(); ++j) {
                const auto kind = widgets[j].toObject()["type"].toString();
                QVERIFY2(flash.pages[i].widgets[j].bytes > 0, qPrintable(kind));
                QVERIFY2(ram.pages[i].widgets[j].bytes > 0, qPrintable(kind));
                measured.insert(kind);
            }
        }
        const QSet<QString> basic{"label", "button", "box"};
        const QSet<QString> indexed{"dropdown", "roller", "list", "tabview", "tileview"};
        const auto multiline = indexed | QSet<QString>{"table", "chart", "textarea", "spangroup"};
        QStyleOptionViewItem style;
        style.rect = QRect(0, 0, 175, 34);
        style.palette = library->palette();
        for (const auto &type : widgetTypes()) {
            QCOMPARE(widgetType(type.name), &type);
            QCOMPARE(type.basic, basic.contains(type.name));
            QCOMPARE(type.indexed, indexed.contains(type.name));
            QCOMPARE(type.multiline, multiline.contains(type.name));
            QCOMPARE(newControl(type.name, "test")["type"].toString(), type.name);
            QVERIFY2(measured.contains(type.name), qPrintable(type.name));
            const auto matches = library->model()->match(library->model()->index(0, 0), Qt::UserRole,
                                                         type.name, 2, Qt::MatchExactly);
            QCOMPARE(matches.size(), 1);
            // The palette paints its own icons. Inspect only the icon area,
            // excluding the text, margins and rounded edges of the item.
            QImage cell(style.rect.size(), QImage::Format_ARGB32_Premultiplied);
            cell.fill(Qt::transparent);
            QPainter painter(&cell);
            library->itemDelegate()->paint(&painter, style, matches.first());
            painter.end();
            bool hasInk = false;
            for (int y = 9; y < 25; ++y)
                for (int x = 8; x < 24; ++x)
                    hasInk |= cell.pixel(x, y) != cell.pixel(5, y);
            QVERIFY2(hasInk, qPrintable(type.name));
        }
    }

private slots:
    void initTestCase() {
        QVERIFY(home.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, home.path());
        QCoreApplication::setOrganizationName("Test");
        QCoreApplication::setApplicationName("StudioQA");
    }
    void inspectorContracts() {
        Window window;
        auto &doc = window.doc;
        auto pane = window.findChild<QWidget *>("propertyPane");
        auto content = window.findChild<QPushButton *>("editControl");
        QVERIFY(pane && content);
        // One entry per form row. The two coordinates share a row, as do W and H.
        const QStringList rows{
            "canvasVisible:画布可见", "initialHidden:初始隐藏", "text:文字", "",
            "bg:背景色", "fg:前景色", "fontSize:字号", "radius:圆角", "opacity:背景透明度", "",
            "x:水平偏移 y:垂直偏移", "w:宽度 h:高度", "anchorX:横向锚点", "anchorY:纵向锚点", "",
            "widthPercent:相对宽度", "heightPercent:相对高度", "grow:伸展权重",
            "textSignal:显示内容", "textFormat:显示格式", "textDecimals:小数位数", "valueSignal:数值来源",
            "event:操作事件", "visibleSignal:显隐信号", "action:点击动作", "target:目标页面"};
        const QSet<QString> simple{"label", "button", "box"};
        const QSet<QString> noDialog{"label", "button", "box", "line", "spinner"};
        int fieldCount = 0;
        for (auto widget : pane->findChildren<QWidget *>())
            if (widget->property("row").isValid())
                ++fieldCount;
        QCOMPARE(fieldCount, 25);
        for (const auto &type : controlTypes()) {
            QVERIFY(doc.load(blankProject()));
            QVERIFY2(doc.addWidget(type), qPrintable(type));
            QCOMPARE(!content->isHidden(), !noDialog.contains(type));
            auto rendered = doc.widgets().first().toObject();
            rendered["visible"] = true;
            QCOMPARE(doc.renderList(), QJsonArray{rendered});
            QSet<QString> hidden;
            if (!simple.contains(type)) {
                hidden << "textFormat" << "textDecimals";
                if (type != "checkbox")
                    hidden << "text";
                if (!acceptsContent(type))
                    hidden << "textSignal";
            }
            if (!acceptsValue(type))
                hidden << "valueSignal";
            if (!reportsEvent(type))
                hidden << "event";
            if (type == "image")
                hidden << "bg" << "fg" << "fontSize" << "radius";
            for (int i = 0; i < rows.size(); ++i) {
                for (const auto &field : rows[i].split(' ', Qt::SkipEmptyParts)) {
                    const auto key = field.section(':', 0, 0);
                    auto input = pane->findChild<QWidget *>(key);
                    QVERIFY2(input, qPrintable(key));
                    QCOMPARE(input->property("label").toString(), field.section(':', 1));
                    QCOMPARE(input->property("row").toInt(), i);
                    QCOMPARE(input->property("irrelevant").toBool(), hidden.contains(key));
                }
            }
        }
    }

    void boundedHistoryAndValidatedScenes() {
        Document doc;
        const int limit = doc.undo.undoLimit();
        QVERIFY(limit > 0);
        QVERIFY(doc.select("title"));
        for (int i = 0; i < limit + 3; ++i)
            QVERIFY(doc.changeWidget({{"text", QString::number(i)}}));
        QCOMPARE(doc.undo.count(), limit);
        const auto scene = doc.resolvedProject();
        QVERIFY(!doc.changeWidget({{"w", 0}}));
        QCOMPARE(doc.resolvedProject(), scene);
        doc.undo.setIndex(0);
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("2"));
        QVERIFY(doc.dirty());
        doc.undo.setIndex(limit);
        QCOMPARE(doc.resolvedProject(), scene);
    }
    void projectDropAndRecovery() {
        const auto file = home.filePath("窗口恢复测试.lvgs");
        QSettings().remove("files/recent");
        Window window;
        window.show();
        auto recent = window.findChild<QMenu *>("recentProjects");
        auto recover = window.findChild<QAction *>("recoverDraft");
        QVERIFY(recent && recover && window.findChild<QAction *>("openLogFolder"));
        QString error;
        QJsonObject edited;
        {
            Document source;
            QVERIFY(source.save(file, &error));
            const auto folder = QFileInfo(QSettings().fileName()).absoluteDir().filePath("recovery");
            DraftStore drafts(source, folder);
            QSignalSpy saved(&drafts, &DraftStore::saved);
            QVERIFY(source.addPage());
            edited = source.project();
            drafts.saveNow();
            QTRY_COMPARE(saved.size(), 1);
        }
        auto drop = [&] {
            QMimeData mime;
            mime.setUrls({QUrl::fromLocalFile(file)});
            QDragEnterEvent enter({10, 10}, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(&window, &enter);
            if (!enter.isAccepted())
                return false;
            QDropEvent event({10, 10}, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(&window, &event);
            return event.isAccepted();
        };
        QVERIFY(drop());
        QCOMPARE(window.doc.path(), file);
        QVERIFY(QMetaObject::invokeMethod(recent, "aboutToShow"));
        QVERIFY(!recent->actions().isEmpty());
        QVERIFY(recent->actions().first()->text().contains("窗口恢复测试.lvgs"));
        bool clickedRestore = false;
        QTimer::singleShot(0, &window, [&] {
            auto dialog = window.findChild<QDialog *>("recoveryDialog");
            if (!dialog)
                return;
            if (auto restore = dialog->findChild<QPushButton *>("restoreCopy")) {
                clickedRestore = true;
                restore->click();
            } else
                dialog->reject();
        });
        recover->trigger();
        QVERIFY(clickedRestore);
        QCOMPARE(window.doc.project(), edited);
        QVERIFY(window.doc.dirty() && window.doc.path().isEmpty());
        bool asked = false;
        QTimer::singleShot(0, &window, [&] {
            auto message = window.findChild<QMessageBox *>();
            if (!message)
                return;
            asked = true;
            message->reject();
        });
        QVERIFY(!drop());
        QVERIFY(asked);
        QCOMPARE(window.doc.project(), edited);
        QVERIFY(window.doc.dirty() && window.doc.path().isEmpty());
        QVERIFY(window.doc.save(home.filePath("另存的工程.lvgs"), &error));
    }
    void editingShortcuts() {
        Window window;
        window.show();
        window.activateWindow();
        auto &doc = window.doc;
        QVERIFY(doc.load(galleryProject()));
        auto canvas = window.findChild<Canvas *>("designCanvas");
        QVERIFY(canvas);
        auto pages = window.findChild<QListWidget *>("pages");
        QVERIFY(pages);
        auto search = window.findChild<QLineEdit *>("pageFilter");
        QVERIFY(search);
        QVERIFY(doc.select("next"));
        canvas->setFocus();
        QTRY_VERIFY(canvas->hasFocus());
        QTest::keyClick(canvas, Qt::Key_C, Qt::ControlModifier);
        QTest::keyClick(canvas, Qt::Key_D, Qt::ControlModifier);
        QCOMPARE(doc.undo.count(), 1);
        QVERIFY(doc.selection() != "next");
        QCOMPARE(doc.selectedWidget()["x"], doc.widgetById("next")["x"]);
        QCOMPARE(doc.selectedWidget()["y"], doc.widgetById("next")["y"]);
        QVERIFY(doc.select("image"));
        search->setFocus();
        QTRY_VERIFY(search->hasFocus());
        QTest::keyClick(search, Qt::Key_D, Qt::ControlModifier);
        QTest::keyClick(search, Qt::Key_C, Qt::ControlModifier);
        QCOMPARE(doc.undo.count(), 1);
        QCOMPARE(doc.selection(), QString("image"));
        pages->setFocus();
        pages->setCurrentRow(2);
        QCOMPARE(doc.pageId(), QString("data"));
        QTest::keyClick(pages, Qt::Key_V, Qt::ControlModifier);
        QCOMPARE(doc.undo.count(), 2);
        QCOMPARE(doc.selectedWidget()["target"].toString(), QString("input"));
        QVERIFY(doc.selection() != "next");
    }
    void catalogLayersAndDrops() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(blankProject()));
        auto canvas = window.findChild<Canvas *>("designCanvas");
        QVERIFY(canvas);
        auto layers = window.findChild<QListWidget *>("layers");
        QVERIFY(layers);
        auto tabs = window.findChild<QTabWidget *>("navigatorTabs");
        QVERIFY(tabs);
        auto catalog = window.findChild<QListWidget *>("catalog");
        QVERIFY(catalog);
        tabs->setCurrentIndex(1);
        QTRY_VERIFY(catalog->isVisible());
        QTRY_COMPARE(catalog->visualItemRect(catalog->item(0)).y(),
                     catalog->visualItemRect(catalog->item(1)).y());
        QTRY_VERIFY(catalog->visualItemRect(catalog->item(2)).y() >
                    catalog->visualItemRect(catalog->item(1)).y());
        QVERIFY(catalog->dragEnabled());
        tabs->setCurrentIndex(0);
        doc.setZoom(150);
        auto drop = [canvas](QMimeData &mime, QPoint pos) {
            auto point = canvas->fromDevice(pos);
            QDragEnterEvent enter(point, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(canvas, &enter);
            if (!enter.isAccepted())
                return false;
            QDropEvent event(point, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(canvas, &event);
            return event.isAccepted();
        };
        QMimeData control;
        control.setData(Canvas::controlMime, "label");
        QVERIFY(drop(control, {16, 32}));
        QCOMPARE(doc.selectedWidget()["x"].toInt(), 16);
        QCOMPARE(doc.selectedWidget()["y"].toInt(), 32);
        const auto label = doc.selection();
        QTemporaryDir temp;
        QVERIFY(temp.isValid());
        QImage tile(6, 4, QImage::Format_ARGB32);
        tile.fill(Qt::blue);
        const auto path = temp.filePath("tile.png");
        QVERIFY(tile.save(path));
        QMimeData image;
        image.setUrls({QUrl::fromLocalFile(path)});
        QVERIFY(drop(image, {120, 48}));
        QCOMPARE(doc.selectedWidget()["type"].toString(), QString("image"));
        QCOMPARE(doc.selectedWidget()["w"].toInt(), 6);
        QCOMPARE(doc.selectedWidget()["h"].toInt(), 4);
        const auto photo = doc.selection();
        QCOMPARE(layers->count(), 2);
        auto toggle = [layers](int dx) {
            const auto rect = layers->visualItemRect(layers->item(1));
            QPoint point(rect.right() - dx, rect.center().y());
            QTest::mouseMove(layers->viewport(), point);
            QTest::mouseClick(layers->viewport(), Qt::LeftButton, Qt::NoModifier, point);
        };
        toggle(12);
        QVERIFY(!doc.canMove(label));
        QCOMPARE(doc.selection(), photo);
        toggle(36);
        QVERIFY(!doc.widgetById(label)["canvasVisible"].toBool());
        QCOMPARE(doc.selection(), photo);
        doc.undo.undo();
        doc.undo.undo();
        QVERIFY(doc.canMove(label));
        QCOMPARE(doc.undo.index(), 2);
    }
    void exportUsesFrozenSnapshot() {
        QTemporaryDir dir;
        Window window;
        auto action = window.findChild<QAction *>("exportFirmware");
        QVERIFY(action);
        QVERIFY(dir.isValid());
        const auto target = dir.filePath("out");
        QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, target)));
        QVERIFY(!action->isEnabled());
        QVERIFY(window.doc.addPage());
        const auto duplicate = dir.filePath("duplicate");
        QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, duplicate)));
        QTRY_VERIFY_WITH_TIMEOUT(action->isEnabled(), 30000);
        QVERIFY(!QFileInfo::exists(duplicate));
        QVERIFY(QFileInfo::exists(target + "/firmware/studio_ui.h"));
        QVERIFY(QFileInfo::exists(target + "/firmware/pages/studio_page_home.c"));
        QVERIFY(!QFileInfo::exists(target + "/firmware/pages/studio_page_page1.c"));
    }
    void closeWaitsForExportOnly() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        Window window;
        window.show();
        const auto target = dir.filePath("out");
        QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, target)));
        QVERIFY(!window.close());
        QTRY_VERIFY_WITH_TIMEOUT(!window.isVisible(), 30000);
        QVERIFY(QFileInfo::exists(target + "/firmware/studio_ui.h"));
        Window idle;
        idle.findChild<QAction *>("exportFirmware")->setEnabled(false);
        QVERIFY(idle.close());
    }
    void cancelDeferredCloseKeepsExport() {
        QTemporaryDir dir;
        Window window;
        window.show();
        auto cancel = window.findChild<QPushButton *>("cancelCloseAfterExport");
        auto action = window.findChild<QAction *>("exportFirmware");
        QVERIFY(dir.isValid() && cancel && action && cancel->isHidden());
        const auto target = dir.filePath("out");
        QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, target)));
        QVERIFY(!window.close());
        QVERIFY(!window.close());
        QVERIFY(cancel->isVisible());
        cancel->click();
        QVERIFY(cancel->isHidden());
        QTRY_VERIFY_WITH_TIMEOUT(action->isEnabled(), 30000);
        QVERIFY(window.isVisible());
        QVERIFY(QFileInfo::exists(target + "/firmware/studio_ui.h"));
        QVERIFY(window.close());
    }
    void exportFailureWhileClosing() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto target = dir.filePath("blocked");
        QFile file(target);
        QVERIFY(file.open(QIODevice::WriteOnly));
        file.close();
        for (bool leave : {false, true}) {
            Window window;
            window.show();
            bool asked = false, defaultStay = false;
            QTimer poll;
            connect(&poll, &QTimer::timeout, &window, [&] {
                auto box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                if (!box)
                    return;
                asked = box->objectName() == "exportFailedBeforeClose";
                defaultStay = box->defaultButton() && box->defaultButton()->text() == "留在编辑器";
                for (auto button : box->buttons())
                    if (button->text() == (leave ? "继续关闭" : "留在编辑器")) {
                        button->click();
                        return;
                    }
                box->reject();
            });
            poll.start(20);
            QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, target)));
            QVERIFY(!window.close());
            QTRY_VERIFY_WITH_TIMEOUT(asked, 30000);
            QVERIFY(defaultStay);
            QCOMPARE(window.isVisible(), !leave);
            QVERIFY(window.findChild<QPushButton *>("cancelCloseAfterExport")->isHidden());
        }
    }
    void appearanceAndInspector() {
        QSettings settings;
        settings.remove("appearance");
        Window window;
        window.show();
        auto &doc = window.doc;
        const auto original = doc.project();
        auto system = window.findChild<QAction *>("appearance_system");
        auto light = window.findChild<QAction *>("appearance_light");
        auto dark = window.findChild<QAction *>("appearance_dark");
        QVERIFY(system && light && dark && system->isChecked());
        auto design = window.findChild<QTabBar *>("propertyTabs");
        auto search = window.findChild<QLineEdit *>("propertySearch");
        auto hidden = window.findChild<QCheckBox *>("initialHidden");
        auto data = window.findChild<QComboBox *>("visibleSignal");
        auto action = window.findChild<QComboBox *>("action");
        auto nav = window.findChild<QTabWidget *>("navigatorTabs");
        auto pages = window.findChild<QListWidget *>("pages");
        auto query = window.findChild<QLineEdit *>("pageFilter");
        auto links = window.findChild<QListWidget *>("simulationLinks");
        QVERIFY(design && search && hidden && data && action && nav && pages && query && links);
        QVERIFY(doc.select("navigate"));
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 10000);
        QVERIFY(hidden->isVisible() && !action->isVisible() && !data->isVisible());
        auto picture = [&](QString name) {
            if (qEnvironmentVariableIsEmpty("STUDIO_CAPTURE_UI"))
                return;
            const auto dir = QCoreApplication::applicationDirPath() + "/evidence";
            QTest::qWait(100);
            QVERIFY(window.grab().save(dir + "/" + name + ".png"));
        };
        light->trigger();
        QVERIFY(!darkAppearance() && window.palette().window().color().lightness() > 128);
        picture("studio-light");
        dark->trigger();
        QCOMPARE(settings.value("appearance").toString(), QString("dark"));
        QVERIFY(darkAppearance() && window.palette().window().color().lightness() < 128);
        picture("studio-dark");
        design->setCurrentIndex(1);
        QVERIFY(data->isVisible() && !hidden->isVisible() && !action->isVisible());
        design->setCurrentIndex(2);
        QVERIFY(action->isVisible() && !data->isVisible());
        auto target = window.findChild<QComboBox *>("target");
        QVERIFY(target && target->isVisible() && target->isEnabled());
        QCOMPARE(target->currentData().toString(), QString("detail"));
        search->setText("初始隐藏");
        QVERIFY(hidden->isVisible() && !action->isVisible());
        search->clear();
        design->setCurrentIndex(0);
        query->setText("详情");
        QVERIFY(pages->item(0)->isHidden() && !pages->item(1)->isHidden());
        nav->setCurrentIndex(1);
        auto run = window.findChild<QToolButton *>("run");
        QVERIFY(run);
        run->click();
        QCOMPARE(doc.mode(), Document::Running);
        QVERIFY(links->isVisible() && !pages->isVisible());
        QCOMPARE(links->count(), 1);
        QTest::mouseClick(links->viewport(), Qt::LeftButton, Qt::NoModifier,
                          links->visualItemRect(links->item(0)).center());
        QTRY_COMPARE(doc.pageId(), QString("detail"));
        QCOMPARE(doc.stackDepth(), 2);
        run->click();
        QCOMPARE(doc.mode(), Document::Paused);
        QCOMPARE(nav->currentIndex(), 1);
        doc.stop(false);
        QCOMPARE(doc.pageId(), QString("home"));
        QCOMPARE(doc.selection(), QString("navigate"));
        system->trigger();
        QVERIFY(system->isChecked());
        QCOMPARE(doc.project(), original);
        QVERIFY(!doc.dirty());
    }
    void exportTargetsDialog() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto manage = window.findChild<QPushButton *>("manageTargets");
        QVERIFY(manage);
        QString problem;
        bool accepted = false;
        // The dialog is modal: drive it from its own event loop.
        auto dialogDo = [&](std::function<void(QTableWidget *, QPushButton *, QPushButton *)> act) {
            bool reached = false;
            QTimer::singleShot(0, &window, [&] {
                auto dialog = window.findChild<QDialog *>("targets");
                QVERIFY(dialog);
                auto table = dialog->findChild<QTableWidget *>("targetTable");
                auto add = dialog->findChild<QPushButton *>("addTarget");
                auto remove = dialog->findChild<QPushButton *>("removeTarget");
                auto buttons = dialog->findChild<QDialogButtonBox *>();
                auto label = dialog->findChild<QLabel *>("targetProblem");
                if (table && add && remove && buttons && label) {
                    act(table, add, remove);
                    table->setCurrentCell(-1, -1); // commits an open editor
                    buttons->button(QDialogButtonBox::Ok)->click();
                    accepted = dialog->result() == QDialog::Accepted;
                    problem = label->isHidden() ? QString() : label->text();
                    reached = true;
                }
                if (dialog->isVisible())
                    dialog->reject();
            });
            manage->click();
            return reached;
        };
        auto pick = [](QTableWidget *table, int row, int column, const QString &value) {
            auto combo = qobject_cast<QComboBox *>(table->cellWidget(row, column));
            combo->setCurrentIndex(combo->findData(value));
        };
        const bool v8 = doc.version() == "8.4.0";
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *add, QPushButton *) {
            QCOMPARE(table->rowCount(), 0);
            add->click();
            add->click();
            QCOMPARE(table->item(1, 0)->text(), QString("board2"));
            table->item(0, 0)->setText("small");
            table->item(0, 1)->setText("240");
            table->item(0, 2)->setText("160");
            table->item(1, 0)->setText("panel");
            pick(table, 1, 3, "keep");
            pick(table, 1, 6, "read");
            pick(table, 1, 7, v8 ? "16" : "32");
            if (v8)
                pick(table, 1, 8, "true");
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QJsonObject panel{{"name", "panel"}, {"layout", "keep"}, {"imageAccess", "read"}, {"colorDepth", v8 ? 16 : 32}};
        if (v8)
            panel["swap16"] = true;
        const QJsonArray expected{QJsonObject{{"name", "small"}, {"width", 240}, {"height", 160}}, panel};
        QCOMPARE(doc.project()["targets"].toArray(), expected);
        QVERIFY(doc.dirty());
        // Each target becomes a project of its own, at its own size.
        const auto small = targetProject(doc.project(), "small");
        QCOMPARE(small["width"].toInt(), 240);
        QVERIFY(!small.contains("targets") && small["target"].toObject()["name"] == "small");
        QString reason;
        QVERIFY2(!resolveProject(small, &reason).isEmpty(), qPrintable(reason));
        // What cannot be exported is refused in the dialog, and nothing changes.
        const auto before = doc.project();
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *, QPushButton *) {
            QCOMPARE(table->rowCount(), 2);
            table->item(1, 0)->setText("small");
        }));
        QVERIFY(!accepted && problem.contains("small"));
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *, QPushButton *) {
            table->item(0, 1)->setText("wide");
        }));
        QVERIFY(!accepted && !problem.isEmpty());
        QCOMPARE(doc.project(), before);
        // Without rows the key goes.
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *, QPushButton *remove) {
            table->setCurrentCell(0, 0);
            remove->click();
            table->setCurrentCell(0, 0);
            remove->click();
            QCOMPARE(table->rowCount(), 0);
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QVERIFY(!doc.project().contains("targets"));
    }
    void dataPointsAndBindings() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto manage = window.findChild<QPushButton *>("manageData");
        auto values = window.findChild<QTableWidget *>("dataValues");
        auto text = window.findChild<QComboBox *>("textSignal");
        auto format = window.findChild<QLineEdit *>("textFormat");
        auto decimals = window.findChild<QSpinBox *>("textDecimals");
        auto source = window.findChild<QComboBox *>("valueSignal");
        auto event = window.findChild<QLineEdit *>("event");
        auto shown = window.findChild<QComboBox *>("visibleSignal");
        QVERIFY(manage && values && text && format && decimals && source && event && shown);
        QVERIFY(values->isHidden() && values->rowCount() == 0);
        QCOMPARE(text->count(), 2);

        // The dialog is modal: drive it from its own event loop.
        QString problem;
        bool accepted = false;
        auto dialogDo = [&](std::function<void(QTableWidget *, QPushButton *, QPushButton *)> act) {
            bool reached = false;
            QTimer::singleShot(0, &window, [&] {
                auto dialog = window.findChild<QDialog *>("dataPoints");
                QVERIFY(dialog);
                auto table = dialog->findChild<QTableWidget *>("dataTable");
                auto add = dialog->findChild<QPushButton *>("addData");
                auto remove = dialog->findChild<QPushButton *>("removeData");
                auto buttons = dialog->findChild<QDialogButtonBox *>();
                auto label = dialog->findChild<QLabel *>("dataProblem");
                if (table && add && remove && buttons && label) {
                    act(table, add, remove);
                    table->setCurrentCell(-1, -1); // commits an open editor
                    buttons->button(QDialogButtonBox::Ok)->click();
                    accepted = dialog->result() == QDialog::Accepted;
                    problem = label->isHidden() ? QString() : label->text();
                    reached = true;
                }
                if (dialog->isVisible())
                    dialog->reject();
            });
            manage->click();
            return reached;
        };
        auto kind = [](QTableWidget *table, int row, const char *type) {
            auto combo = qobject_cast<QComboBox *>(table->cellWidget(row, 2));
            combo->setCurrentIndex(combo->findData(type));
            emit combo->activated(combo->currentIndex());
        };
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *add, QPushButton *) {
            QCOMPARE(table->rowCount(), 0);
            add->click();
            add->click();
            add->click();
            QCOMPARE(table->item(2, 0)->text(), QString("data3"));
            table->item(0, 0)->setText("speed");
            table->item(0, 1)->setText("车速");
            table->item(0, 4)->setText("3000");
            table->item(1, 0)->setText("title");
            kind(table, 1, "text");
            QCOMPARE(table->item(1, 5)->text(), QString("31"));
            QVERIFY(!(table->item(1, 3)->flags() & Qt::ItemIsEnabled));
            table->item(1, 5)->setText("12");
            table->item(1, 6)->setText("厨房客厅");
            table->item(2, 0)->setText("ready");
            kind(table, 2, "bool");
        }));
        QVERIFY2(accepted, qPrintable(problem));
        const QJsonArray expected{
            QJsonObject{{"id", "speed"}, {"type", "int"}, {"name", "车速"}, {"min", 0}, {"max", 3000}},
            QJsonObject{{"id", "title"}, {"type", "text"}, {"length", 12}, {"chars", "厨房客厅"}},
            QJsonObject{{"id", "ready"}, {"type", "bool"}}};
        QCOMPARE(doc.project()["data"].toArray(), expected);
        // Each binding offers the data points of a type it can use.
        QVERIFY(text->findData("speed") >= 0 && text->findData("title") >= 0 && text->findData("ready") < 0);
        QVERIFY(source->findData("speed") >= 0 && source->findData("ready") >= 0 &&
                source->findData("title") < 0);
        QVERIFY(shown->findData("ready") >= 0 && shown->findData("title") < 0);
        QCOMPARE(text->itemText(text->findData("speed")), QString("车速（speed）"));
        QCOMPARE(values->rowCount(), 3);
        QVERIFY(!values->isHidden());

        QVERIFY(doc.select("reading"));
        text->setCurrentIndex(text->findData("speed"));
        emit text->activated(text->currentIndex());
        format->setText("{} km/h");
        emit format->editingFinished();
        decimals->setValue(1);
        auto reading = doc.selectedWidget();
        QCOMPARE(reading["textSignal"].toString(), QString("speed"));
        QCOMPARE(reading["textFormat"].toString(), QString("{} km/h"));
        QCOMPARE(reading["textDecimals"].toInt(), 1);
        format->setText("km/h"); // refused, and the field returns to the project
        emit format->editingFinished();
        QCOMPARE(format->text(), QString("{} km/h"));
        QVERIFY(doc.select("navigate"));
        event->setText("open_detail");
        emit event->editingFinished();
        QCOMPARE(doc.selectedWidget()["event"].toString(), QString("open_detail"));
        event->setText("Open Detail");
        emit event->editingFinished();
        QCOMPARE(event->text(), QString("open_detail"));
        QVERIFY(doc.addWidget("slider"));
        source->setCurrentIndex(source->findData("speed"));
        emit source->activated(source->currentIndex());
        QCOMPARE(doc.selectedWidget()["valueSignal"].toString(), QString("speed"));
        const auto slider = doc.selection();

        // A data point in use stays: the dialog reports it and keeps the table.
        const auto bound = doc.project();
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *, QPushButton *remove) {
            QCOMPARE(table->rowCount(), 3);
            QCOMPARE(table->item(0, 4)->text(), QString("3000"));
            table->setCurrentCell(0, 0);
            remove->click();
        }));
        QVERIFY(!accepted && !problem.isEmpty());
        QCOMPARE(doc.project(), bound);
        QVERIFY(dialogDo(
            [&](QTableWidget *table, QPushButton *, QPushButton *) { table->item(0, 4)->setText("many"); }));
        QVERIFY2(!accepted && problem.contains("最大值"), qPrintable(problem));
        QVERIFY(dialogDo(
            [&](QTableWidget *table, QPushButton *, QPushButton *) { table->item(2, 0)->setText("alarm"); }));
        QVERIFY(!accepted && !problem.isEmpty());
        QCOMPARE(doc.project(), bound);

        // The simulated device writes the data points during a test run.
        auto row = [&](const QString &id) {
            for (int i = 0; i < values->rowCount(); ++i)
                if (values->item(i, 1)->data(Qt::UserRole) == id)
                    return values->item(i, 1);
            return static_cast<QTableWidgetItem *>(nullptr);
        };
        auto drawn = [&](const QString &id, const char *key) -> QJsonValue {
            for (const auto item : doc.renderList())
                if (item.toObject()["id"] == id)
                    return item.toObject().value(QLatin1String(key));
            return {};
        };
        QVERIFY(row("speed") && row("title") && row("ready"));
        QVERIFY(row("speed")->text().isEmpty());
        doc.run();
        QCOMPARE(drawn("reading", "text").toString(), QString("36 °C")); // nothing sent yet
        row("speed")->setText("235");
        QCOMPARE(doc.sample().custom["speed"].toInt(), 235);
        QCOMPARE(drawn("reading", "text").toString(), QString("23.5 km/h"));
        QCOMPARE(drawn(slider, "value").toInt(), 100);
        row("speed")->setText("3001"); // out of range: refused and shown again as it was
        QCOMPARE(row("speed")->text(), QString("235"));
        QCOMPARE(doc.sample().custom["speed"].toInt(), 235);
        QVERIFY(window.statusBar()->currentMessage().contains("0 至 3000"));
        row("ready")->setText("2");
        QVERIFY(row("ready")->text().isEmpty() && !doc.sample().custom.contains("ready"));
        row("title")->setText("十三个字节的文本");
        QVERIFY(!doc.sample().custom.contains("title"));
        row("title")->setText("厨房");
        QCOMPARE(doc.sample().custom["title"].toString(), QString("厨房"));
        row("speed")->setText("");
        QVERIFY(!doc.sample().custom.contains("speed"));
        QCOMPARE(drawn("reading", "text").toString(), QString("36 °C"));
        QStringList said;
        connect(&doc, &Document::message, this, [&said](const QString &line) { said.append(line); });
        doc.click("navigate");
        QVERIFY2(said.contains("上报事件 STUDIO_EVENT_OPEN_DETAIL"), qPrintable(said.join('|')));
        // A dialog does not open over a running simulation.
        bool opened = false;
        QTimer::singleShot(0, &window, [&] {
            if (auto dialog = window.findChild<QDialog *>("dataPoints")) {
                opened = true;
                dialog->reject();
            }
        });
        manage->click();
        QTest::qWait(20);
        QVERIFY(!opened);
        doc.stop(false);
    }
    // A code belongs to its data point: moving, adding and removing rows in
    // the dialog leaves every other code as it was.
    void dataDictionary() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto manage = window.findChild<QPushButton *>("manageData");
        QVERIFY(manage);
        QString problem;
        bool accepted = false;
        // The dialog is modal: drive it from its own event loop.
        auto dialogDo = [&](std::function<void(QDialog *, QTableWidget *)> act) {
            bool reached = false;
            QTimer::singleShot(0, &window, [&] {
                auto dialog = window.findChild<QDialog *>("dataPoints");
                QVERIFY(dialog);
                auto table = dialog->findChild<QTableWidget *>("dataTable");
                auto buttons = dialog->findChild<QDialogButtonBox *>();
                auto label = dialog->findChild<QLabel *>("dataProblem");
                if (table && buttons && label && dialog->findChild<QAbstractButton *>("dataDictionary") &&
                    dialog->findChild<QPushButton *>("moveDataUp") &&
                    dialog->findChild<QPushButton *>("moveDataDown")) {
                    act(dialog, table);
                    table->setCurrentCell(-1, -1); // commits an open editor
                    buttons->button(QDialogButtonBox::Ok)->click();
                    accepted = dialog->result() == QDialog::Accepted;
                    problem = label->isHidden() ? QString() : label->text();
                    reached = true;
                }
                if (dialog->isVisible())
                    dialog->reject();
            });
            manage->click();
            return reached;
        };
        auto press = [](QDialog *dialog, const char *name) {
            dialog->findChild<QPushButton *>(QLatin1String(name))->click();
        };
        auto kind = [](QTableWidget *table, int row, const char *type) {
            auto combo = qobject_cast<QComboBox *>(table->cellWidget(row, 2));
            combo->setCurrentIndex(combo->findData(type));
            emit combo->activated(combo->currentIndex());
        };
        // The data points in their order, each with its code if it has one.
        auto listed = [&] {
            QStringList rows;
            for (const auto item : doc.project()["data"].toArray()) {
                const auto row = item.toObject();
                rows.append(row["id"].toString() +
                            (row.contains("code") ? "=" + QString::number(row["code"].toInt()) : QString()));
            }
            return rows.join(' ');
        };

        // Three data points, two of them with a code.
        QVERIFY(dialogDo([&](QDialog *dialog, QTableWidget *table) {
            auto box = dialog->findChild<QAbstractButton *>("dataDictionary");
            QVERIFY(!box->isChecked());
            QCOMPARE(table->columnCount(), 8);
            QCOMPARE(table->horizontalHeaderItem(7)->text(), QString("编号"));
            for (int i = 0; i < 3; ++i)
                press(dialog, "addData");
            // A new data point has no code until somebody gives it one.
            QVERIFY(table->item(0, 7)->text().isEmpty() && table->item(2, 7)->text().isEmpty());
            table->item(0, 0)->setText("flow");
            table->item(0, 4)->setText("500");
            table->item(0, 7)->setText("10");
            table->item(1, 0)->setText("valve");
            kind(table, 1, "bool");
            table->item(1, 7)->setText(" 20 ");
            table->item(2, 0)->setText("note");
            kind(table, 2, "text");
            box->setChecked(true);
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(listed(), QString("flow=10 valve=20 note"));
        QCOMPARE(doc.project()["dictionary"], QJsonValue(true));

        // Moved: the data points change places, and each keeps its code and
        // everything else of its row.
        QVERIFY(dialogDo([&](QDialog *dialog, QTableWidget *table) {
            QVERIFY(dialog->findChild<QAbstractButton *>("dataDictionary")->isChecked());
            QCOMPARE(table->item(1, 7)->text(), QString("20"));
            table->setCurrentCell(0, 7);
            press(dialog, "moveDataDown");
            QCOMPARE(table->currentRow(), 1);
            QCOMPARE(table->item(0, 0)->text(), QString("valve"));
            QVERIFY(!(table->item(0, 3)->flags() & Qt::ItemIsEnabled));
            QVERIFY(table->item(1, 3)->flags() & Qt::ItemIsEnabled);
            press(dialog, "moveDataDown");
            press(dialog, "moveDataDown"); // already the last one
            QCOMPARE(table->currentRow(), 2);
            QCOMPARE(table->item(2, 0)->text(), QString("flow"));
            press(dialog, "moveDataUp");
            QCOMPARE(table->currentRow(), 1);
        }));
        QVERIFY2(accepted, qPrintable(problem));
        const QJsonArray moved{
            QJsonObject{{"id", "valve"}, {"type", "bool"}, {"code", 20}},
            QJsonObject{{"id", "flow"}, {"type", "int"}, {"min", 0}, {"max", 500}, {"code", 10}},
            QJsonObject{{"id", "note"}, {"type", "text"}, {"length", 31}}};
        QCOMPARE(doc.project()["data"].toArray(), moved);
        QVERIFY(dialogDo([&](QDialog *dialog, QTableWidget *table) {
            table->setCurrentCell(0, 0);
            press(dialog, "moveDataUp"); // already the first one
            QCOMPARE(table->item(0, 0)->text(), QString("valve"));
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(doc.project()["data"].toArray(), moved);

        // Inserted in front of the others.
        QVERIFY(dialogDo([&](QDialog *dialog, QTableWidget *table) {
            press(dialog, "addData");
            QCOMPARE(table->currentRow(), 3);
            QVERIFY(table->item(3, 7)->text().isEmpty());
            table->item(3, 0)->setText("extra");
            for (int i = 0; i < 3; ++i)
                press(dialog, "moveDataUp");
            QCOMPARE(table->currentRow(), 0);
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(listed(), QString("extra valve=20 flow=10 note"));
        // Removed from between them.
        QVERIFY(dialogDo([&](QDialog *dialog, QTableWidget *table) {
            table->setCurrentCell(1, 0);
            press(dialog, "removeData");
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(listed(), QString("extra flow=10 note"));

        // A code is used once, and it is a number from 1 to 65535.
        const auto kept = doc.project();
        QVERIFY(dialogDo([&](QDialog *, QTableWidget *table) { table->item(0, 7)->setText("10"); }));
        QVERIFY2(!accepted && problem.contains("编号重复") && problem.contains("flow") &&
                     problem.contains("extra") && problem.contains("10"),
                 qPrintable(problem));
        QCOMPARE(doc.project(), kept);
        for (const auto *wrong : {"0", "65536", "-1", "1.5", "abc", "1 2", "0x10"}) {
            QVERIFY(dialogDo([&](QDialog *, QTableWidget *table) { table->item(2, 7)->setText(wrong); }));
            QVERIFY2(!accepted && problem.contains("第 3 行“编号”应为 1 至 65535 的整数"), wrong);
            QCOMPARE(doc.project(), kept);
        }
        // Only somebody who types a new code changes one. An empty cell takes it away.
        QVERIFY(dialogDo([&](QDialog *, QTableWidget *table) {
            table->item(0, 7)->setText("10");
            table->item(1, 7)->setText("65535");
            table->item(2, 7)->setText("1");
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(listed(), QString("extra=10 flow=65535 note=1"));
        QVERIFY(dialogDo([&](QDialog *, QTableWidget *table) { table->item(2, 7)->setText(""); }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(listed(), QString("extra=10 flow=65535 note"));
        doc.undo.undo();
        QCOMPARE(listed(), QString("extra=10 flow=65535 note=1"));

        // The export follows: the place in the enumeration is the place in
        // the list, and the code is the one of the dialog.
        auto read = [](const QString &path) {
            QFile file(path);
            return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
        };
        QString err;
        const auto out = home.path() + "/dictionary";
        QVERIFY2(exportFirmware(doc.project(), out, &err), qPrintable(err));
        const auto codes = read(out + "/studio_dictionary.h");
        QVERIFY2(codes.contains("#define STUDIO_CODE_EXTRA 10\n") &&
                     codes.contains("#define STUDIO_CODE_FLOW 65535\n#define STUDIO_MIN_FLOW 0\n"
                                    "#define STUDIO_MAX_FLOW 500\n") &&
                     codes.contains("#define STUDIO_CODE_NOTE 1\n#define STUDIO_BYTES_NOTE 31\n"),
                 codes.constData());
        QVERIFY(
            read(out + "/firmware/studio_ui.h")
                .contains("    STUDIO_DATA_EXTRA, /* 0 to 100 */\n    STUDIO_DATA_FLOW, /* 0 to 500 */\n"));
        QVERIFY(read(out + "/firmware/core/studio_dictionary.c")
                    .contains("    {\"flow\", 65535, STUDIO_TYPE_INT, 0, 500},\n"));
        QVERIFY(QFile::exists(out + "/studio_dictionary.csv") &&
                QFile::exists(out + "/studio_dictionary.json"));

        // The box off: the codes stay in the project and the export is the plain one.
        QVERIFY(dialogDo([&](QDialog *dialog, QTableWidget *) {
            dialog->findChild<QAbstractButton *>("dataDictionary")->setChecked(false);
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QVERIFY(!doc.project().contains("dictionary"));
        QCOMPARE(listed(), QString("extra=10 flow=65535 note=1"));
        QVERIFY2(exportFirmware(doc.project(), out, &err), qPrintable(err));
        QVERIFY(!QFile::exists(out + "/studio_dictionary.h") &&
                !QFile::exists(out + "/studio_dictionary.csv") &&
                !QFile::exists(out + "/studio_dictionary.json") &&
                !QFile::exists(out + "/firmware/core/studio_dictionary.c") &&
                !read(out + "/firmware/studio_ui.h").contains("studio_data_find"));
        doc.undo.undo();
        QCOMPARE(doc.project()["dictionary"], QJsonValue(true));
        // Opening and closing the dialog changes nothing.
        const auto before = doc.project();
        QVERIFY(dialogDo([](QDialog *, QTableWidget *) {}));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(doc.project(), before);
    }
    void transactions() {
        Document doc;
        QString err;
        auto original = doc.project();
        QVERIFY(doc.select("warning"));
        QVERIFY(doc.changeWidget({{"x", 31}}));
        QVERIFY(doc.dirty());
        doc.undo.undo();
        QCOMPARE(doc.project(), original);
        QVERIFY(!doc.dirty());
        doc.undo.redo();
        QVERIFY(!doc.save(home.path() + "/missing/not.json", &err));
        QVERIFY(doc.dirty());
        QString path = home.path() + "/中文 测试.json";
        QVERIFY(doc.save(path, &err));
        QVERIFY(!doc.dirty());
        Document restored;
        QVERIFY(restored.open(path, &err));
        QCOMPARE(restored.project(), doc.project());
        QVERIFY(!restored.load({{"format", 0}}, &err));
        QCOMPARE(restored.project(), doc.project());
        doc.addPage();
        QVERIFY(doc.addWidget("button"));
        QVERIFY(doc.removeWidget());
        QVERIFY(doc.removePage());
        doc.undo.undo();
        QCOMPARE(doc.project()["pages"].toArray().size(), 3);
    }
    void visibility() {
        Document doc;
        doc.select("warning");
        QVERIFY(doc.changeWidget({{"canvasVisible", false}, {"initialHidden", false}}));
        const auto w = doc.selectedWidget();
        QVERIFY(!doc.isVisible(w));
        doc.run();
        QVERIFY(doc.isVisible(w));
        doc.setSample({88, false, {}});
        QVERIFY(!doc.isVisible(w));
        doc.setSample({88, true, {}});
        QVERIFY(doc.isVisible(w));
        doc.pause();
        doc.select("warning");
        doc.changeWidget({{"initialHidden", true}, {"visibleSignal", "door"}});
        doc.run();
        QVERIFY(!doc.renderList().at(2).toObject()["visible"].toBool());
        doc.setSample({88, false, true});
        QVERIFY(doc.renderList().at(2).toObject()["visible"].toBool());
    }
    void safeEdits() {
        Document doc;
        QString err;
        QString path = home.path() + "/unrelated.json";
        QFile other(path);
        QVERIFY(other.open(QIODevice::WriteOnly));
        other.write("old project");
        other.close();
        QVERIFY(!doc.save(path, &err));
        QVERIFY(other.open(QIODevice::ReadOnly));
        QCOMPARE(other.readAll(), QByteArray("old project"));
        other.close();
        path = home.path() + "/native.json";
        QVERIFY(doc.save(path, &err));
        doc.addPage();
        QFile disk(path);
        QVERIFY(disk.open(QIODevice::Append));
        disk.write(" ");
        disk.close();
        QVERIFY(!doc.save(path, &err));
        QVERIFY(doc.dirty());
        auto invalid = doc.project();
        invalid["simulation"] = QJsonObject{{"interval", 100}};
        QVERIFY(!doc.load(invalid, &err));
        QVERIFY(doc.dirty());
        doc.undo.undo();
#ifdef _WIN32
        path = home.path() + "/locked.json";
        QVERIFY(doc.save(path, &err));
        doc.addPage();
        HANDLE lock = CreateFileW(reinterpret_cast<const wchar_t *>(path.utf16()), GENERIC_READ,
                                  FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        QVERIFY(lock != INVALID_HANDLE_VALUE);
        const bool success = doc.save(path, &err);
        CloseHandle(lock);
        QVERIFY(!success);
        QVERIFY(doc.dirty());
        Document prior;
        QVERIFY(prior.open(path, &err));
        QCOMPARE(prior.project()["pages"].toArray().size(), 2);
        doc.undo.undo();
#endif
        doc.addWidget("button");
        const auto original = doc.selection();
        doc.run();
        doc.pause();
        doc.select(original);
        doc.removeWidget();
        doc.addWidget("button");
        QVERIFY(doc.selection() != original);
        doc.stop(false);
        QVERIFY(doc.selection().isEmpty());
        QVERIFY(doc.configurePage("起点", "#998877", true, {321, 237}));
        QCOMPARE(doc.size(), QSize(321, 237));
        doc.undo.undo();
        QCOMPARE(doc.size(), QSize(320, 240));
    }
    void dragAndSelect() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto canvas = window.findChild<Canvas *>("designCanvas");
        QVERIFY(canvas);
        for (auto ver : QStringList{"8.4.0", "9.5.0"}) {
            auto project = exampleProject();
            project["lvgl"] = ver;
            QVERIFY(doc.load(project));
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 12000);
            QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({90, 65}));
            QTest::mouseClick(canvas, Qt::LeftButton, Qt::ControlModifier, canvas->fromDevice({90, 123}));
            const QStringList pair{"reading", "warning"};
            QCOMPARE(doc.selections(), pair);
            QTest::mousePress(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({90, 123}));
            QTest::mouseRelease(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({96, 128}));
            QCOMPARE(doc.widgetById("reading")["x"].toInt(), 30);
            QCOMPARE(doc.widgetById("warning")["y"].toInt(), 110);
            QCOMPARE(doc.undo.count(), 1);
            doc.undo.undo();
            QCOMPARE(doc.project(), project);
            doc.undo.redo();
            QCOMPARE(doc.selections(), pair);
            doc.setZoom(150);
            doc.run();
            doc.click("navigate");
            doc.pause();
            doc.setZoom(95);
            doc.run();
            doc.stop(false);
            QCOMPARE(doc.selections(), pair);
            QCOMPARE(doc.zoom(), 150);
            QVERIFY(doc.alignSelection(Qt::AlignLeft));
            QCOMPARE(doc.widgetById("reading")["x"].toInt(), 26);
            QVERIFY(doc.removeWidget());
            QCOMPARE(doc.widgets().size(), 2);
            doc.undo.undo();
            QCOMPARE(doc.selections(), pair);
            QString error;
            auto file = home.path() + "/move-" + ver + ".json";
            QVERIFY(doc.save(file, &error));
            Document reopened;
            QVERIFY(reopened.open(file, &error));
            QCOMPARE(reopened.project(), doc.project());
            QVERIFY(reopened.selections().isEmpty());
        }
    }
    void pauseAndEdit() {
        Document doc;
        doc.select("reading");
        doc.setZoom(150);
        doc.run();
        doc.click("navigate");
        QCOMPARE(doc.pageId(), QString("detail"));
        QCOMPARE(doc.stackDepth(), 2);
        QSignalSpy requests(&doc, &Document::confirmationRequested);
        doc.setSample({88, true, false});
        doc.click("confirm");
        QCOMPARE(requests.count(), 1);
        QVERIFY(doc.sample().alarm.value());
        doc.pause();
        doc.setZoom(110);
        doc.select("warning");
        doc.changeWidget({{"y", 84}});
        doc.run();
        QCOMPARE(doc.pageId(), QString("detail"));
        QCOMPARE(doc.sample().temperature, 88);
        doc.stop(false);
        QCOMPARE(doc.pageId(), QString("home"));
        QCOMPARE(doc.selection(), QString("reading"));
        QCOMPARE(doc.zoom(), 150);
        QVERIFY(doc.dirty());
        doc.run();
        doc.click("navigate");
        doc.stop(true);
        QCOMPARE(doc.pageId(), QString("detail"));
        doc.select("warning");
        QCOMPARE(doc.selectedWidget()["y"].toInt(), 84);
        doc.run();
        doc.pause();
        doc.removePage();
        doc.run();
        QCOMPARE(doc.pageId(), QString("home"));
        doc.stop(false);
        QCOMPARE(doc.pageId(), QString("home"));
        QVERIFY(doc.selection().isEmpty());
    }
    void exportIsolation() {
        Document doc;
        QString err;
        for (const auto &version : {"8.4.0", "9.5.0"}) {
            doc.changeProject({{"lvgl", version}});
            auto path = home.path() + "/out-" + version;
            QVERIFY2(exportFirmware(doc.project(), path, &err), qPrintable(err));
            QFile c(path + "/firmware/pages/studio_page_home.c");
            QVERIFY(c.open(QIODevice::ReadOnly));
            auto initial = c.readAll();
            c.close();
            QVERIFY(!initial.isEmpty());
            doc.changeProject(
                {{"simulation", QJsonObject{{"interval", 3000},
                                            {"groups", QJsonArray{QJsonObject{{"temperature", 99}},
                                                                  QJsonObject{{"temperature", 0}}}}}}});
            doc.select("warning");
            doc.changeWidget({{"canvasVisible", false}});
            QVERIFY2(exportFirmware(doc.project(), path, &err), qPrintable(err));
            QVERIFY(c.open(QIODevice::ReadOnly));
            QCOMPARE(c.readAll(), initial);
            c.close();
            QVERIFY(c.open(QIODevice::Append));
            c.write("// changed by firmware team");
            c.close();
            QVERIFY(!exportFirmware(doc.project(), path, &err));
        }
    }
    void rotation() {
        Window window;
        window.show();
        auto play = window.findChild<QAbstractButton *>("play");
        auto interval = window.findChild<QSpinBox *>("interval");
        auto groups = window.findChild<QTableWidget *>("groups");
        QVERIFY(play && interval && groups);
        interval->setValue(220);
        groups->item(1, 0)->setText("96");
        play->click();
        auto &doc = window.doc;
        doc.run();
        QCOMPARE(doc.sample().temperature, 36);
        QTRY_COMPARE_WITH_TIMEOUT(doc.sample().temperature, 96, 3000);
        doc.pause();
        const int target = groups->currentRow();
        QTest::qWait(540);
        QCOMPARE(groups->currentRow(), target);
        QVERIFY(doc.select("warning"));
        QVERIFY(doc.moveSelection({3, 4}));
        doc.run();
        QCOMPARE(doc.sample().temperature, 96);
        QTRY_VERIFY(groups->currentRow() != target);
        doc.stop(false);
        auto row = groups->currentRow();
        QTest::qWait(300);
        QCOMPARE(groups->currentRow(), row);
        doc.undo.undo();
        QVERIFY(!doc.dirty());
    }
    void verification() {
        Document doc;
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        verifier.start(doc);
        verifier.cancel();
        QCOMPARE(results.size(), 1);
        QVERIFY(!results.takeFirst().first().toBool());
        for (auto ver : QStringList{"8.4.0", "9.5.0"}) {
            doc.changeProject({{"lvgl", ver}});
            doc.select("warning");
            doc.changeWidget({{"canvasVisible", false}, {"opacity", 156}});
            doc.setSample({88, true, false});
            verifier.start(doc);
            QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 30000);
            auto result = results.takeFirst();
            QVERIFY2(result.at(0).toBool(), qPrintable(result.at(1).toString()));
        }
        QImage image(doc.size(), QImage::Format_RGBA8888);
        image.fill(Qt::white);
        QByteArray bytes(reinterpret_cast<const char *>(image.constBits()), image.sizeInBytes());
        bytes[(125 * 320 + 30) * 4] = 0;
        doc.run();
        QVERIFY(Verifier::compare(image, bytes, doc).contains("home/warning"));
        QVERIFY(!Verifier::compare(image, {}, doc).isEmpty());
    }
    void customSampleVerification_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }
    void mappedSample_data() { customSampleVerification_data(); }
    void mappedSample() {
        QFETCH(QString, version);
        auto project = blankProject();
        project["lvgl"] = version;
        project["data"] = QJsonArray{
            QJsonObject{{"id", "tracks"}, {"type", "rows"}, {"max", 600}, {"length", 31}}};
        auto list = makeWidget("queue", "list", {10, 75, 280, 125}, "One\nTwo\nThree\nFour\nFive");
        list["textSignal"] = "tracks";
        auto button = makeWidget("mode", "button", {10, 5, 180, 50}, "Idle");
        button["event"] = "start";
        button["enabledSignal"] = "door";
        button["textSignal"] = "temperature";
        button["textMap"] = QJsonArray{QJsonObject{{"from", 3}, {"to", 9}, {"text", "运行"}}};
        button["colorSignal"] = "temperature";
        button["colorMap"] = QJsonArray{QJsonObject{{"from", 3}, {"to", 9}, {"bg", "#c31528"}}};
        auto icon = makeWidget("symbol", "image", {215, 5, 48, 48});
        icon["imageWidth"] = 1;
        icon["imageHeight"] = 1;
        icon["pixels"] = "/wAA/w==";
        icon["frames"] = QJsonArray{"AP8A/w=="};
        icon["frameSignal"] = "alarm";
        icon["frameMs"] = 30;
        auto page = project["pages"].toArray().first().toObject();
        page["widgets"] = QJsonArray{button, icon, list};
        project["pages"] = QJsonArray{page};
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        Sample sample{9, true, false};
        sample.custom["tracks"] = 600;
        doc.setSample(sample);
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        verifier.start(doc);
        QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 30000);
        const auto result = results.takeFirst();
        QVERIFY2(result.at(0).toBool(), qPrintable(result.at(1).toString()));
        QCOMPARE(doc.sample().custom["tracks"].toInt(), 600);
    }
    void customSampleVerification() {
        QFETCH(QString, version);
        auto project = exampleProject();
        project["lvgl"] = version;
        project["data"] =
            QJsonArray{QJsonObject{{"id", "speed"}, {"type", "int"}, {"min", -500}, {"max", 500}},
                       QJsonObject{{"id", "title"}, {"type", "text"}, {"chars", "厨房"}},
                       QJsonObject{{"id", "empty"}, {"type", "text"}},
                       QJsonObject{{"id", "short_text"}, {"type", "text"}, {"length", 254}},
                       QJsonObject{{"id", "long_text"}, {"type", "text"}, {"length", 255}},
                       QJsonObject{{"id", "max_text"}, {"type", "text"}, {"length", 1024}, {"chars", "厨"}},
                       QJsonObject{{"id", "ready"}, {"type", "bool"}},
                       QJsonObject{{"id", "unset"}, {"type", "bool"}},
                       QJsonObject{{"id", "zero"}, {"type", "int"}}};
        auto pages = project["pages"].toArray();
        for (int i = 0; i < pages.size(); ++i) {
            auto page = pages[i].toObject();
            QJsonArray items;
            for (const auto point : project["data"].toArray()) {
                const auto id = point.toObject()["id"].toString();
                auto w = makeWidget(id, "label", {10, int(items.size()) * 26, 280, 25}, "design");
                if (w["id"] == "ready" || w["id"] == "unset")
                    w["visibleSignal"] = id;
                else
                    w["textSignal"] = id;
                items.append(w);
            }
            page["widgets"] = items;
            pages[i] = page;
        }
        project["pages"] = pages;
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        Sample sample;
        sample.custom = {{"speed", -235}, {"title", "厨房 A"}, {"empty", ""}, {"ready", false}, {"zero", 0}};
        // Size includes a terminator: 254 bytes fit the old record, 255 need
        // the extension. Subsequent values and the next page must stay aligned.
        sample.custom["short_text"] = QString(254, 'A');
        sample.custom["long_text"] = QString(255, 'B');
        sample.custom["max_text"] = QString(341, u'厨') + "C";
        QCOMPARE(sample.custom.value("max_text").toString().toUtf8().size(), 1024);
        doc.setSample(sample);
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        verifier.start(doc);
        doc.setSample({}); // the verifier owns a snapshot across both pages
        QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 30000);
        const auto result = results.takeFirst();
        QVERIFY2(result.at(0).toBool(), qPrintable(result.at(1).toString()));
        QVERIFY(result.at(1).toString().contains("全部 2 页"));
    }
    // Every image layout a project can choose: the firmware draws from the
    // packed pixels, the preview from RGBA, and both must give the same frame.
    void imageFormats() {
        const auto picture = [](int w, int h, int phase, bool alpha) {
            QByteArray rgba;
            for (int y = 0; y < h; ++y)
                for (int x = 0; x < w; ++x) {
                    rgba.append(char(x * 255 / (w - 1)));
                    rgba.append(char((y * 255 / (h - 1) + phase) & 255));
                    rgba.append(char((x * 37 + y * 91 + phase) & 255));
                    rgba.append(alpha ? char((x * 255 / (w - 1) + y * 13) & 255) : char(255));
                }
            return QString::fromLatin1(rgba.toBase64());
        };
        const auto image = [&](const QString &id, QRect rect, bool alpha) {
            auto w = makeWidget(id, "image", rect);
            w["pixels"] = picture(rect.width(), rect.height(), 0, alpha);
            return w;
        };
        auto faded = image("faded", {70, 40, 48, 32}, false);
        faded["opacity"] = 120;
        auto frames = image("frames", {190, 40, 48, 32}, true);
        frames["frames"] = QJsonArray{picture(48, 32, 90, true)};
        frames["frameMs"] = 500;
        const QJsonArray widgets{image("plain", {10, 40, 48, 32}, false), faded,
                                 image("soft", {130, 40, 48, 32}, true), frames,
                                 makeWidget("under", "label", {10, 90, 300, 30}, "RGB565 888 A8")};
        struct Case {
            const char *lvgl, *format, *opaque, *alpha;
            int bytes; // pixels of all four images
        };
        const int count = 48 * 32;
        for (const auto &c : {Case{"8.4.0", "rgb565", "RGB565", "RGB565A8", count * (2 + 3 + 3 + 6)},
                              Case{"9.5.0", "rgb565", "RGB565", "RGB565A8", count * (2 + 3 + 3 + 6)},
                              Case{"9.5.0", "rgb565-argb8888", "RGB565", "ARGB8888", count * (2 + 4 + 4 + 8)},
                              Case{"9.5.0", "rgb888", "RGB888", "ARGB8888", count * (3 + 4 + 4 + 8)},
                              // One layout for all: the faded image shares the pixels of the plain one.
                              Case{"9.5.0", "argb8888", "ARGB8888", "ARGB8888", count * 4 * 4}}) {
            auto project = exampleProject();
            project["lvgl"] = c.lvgl;
            project["imageFormat"] = c.format;
            project["pages"] = QJsonArray{
                QJsonObject{{"id", "home"}, {"name", "首页"}, {"bg", "#3fa9d8"}, {"widgets", widgets}}};
            Document doc;
            QString error;
            QVERIFY2(doc.load(project, &error), qPrintable(error));
            QTemporaryDir out;
            QVERIFY2(exportFirmware(doc.project(), out.path(), &error), qPrintable(error));
            QFile features(out.filePath("firmware/core/studio_features.h"));
            QVERIFY(features.open(QIODevice::ReadOnly));
            const auto flags = features.readAll();
            QVERIFY2(flags.contains(QByteArray("#define STUDIO_IMAGE_OPAQUE STUDIO_PIXELS_") + c.opaque + "\n") &&
                         flags.contains(QByteArray("#define STUDIO_IMAGE_ALPHA STUDIO_PIXELS_") + c.alpha + "\n"),
                     c.format);
            FlashEstimator estimator;
            const auto flash = estimator.estimate(resolveProject(doc.project(), &error));
            QCOMPARE(flash.images + flash.animations, qint64(c.bytes));
            Verifier verifier;
            QSignalSpy results(&verifier, &Verifier::completed);
            verifier.start(doc);
            QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 60000);
            const auto result = results.takeFirst();
            QVERIFY2(result.at(0).toBool(),
                     qPrintable(QString("%1 %2: %3").arg(c.lvgl, c.format, result.at(1).toString())));
        }
    }
    void realWorkers() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto &engine = window.preview;
        auto canvas = window.findChild<Canvas *>("designCanvas");
        QVERIFY(canvas);
        QSignalSpy faults(&engine, &Preview::fault);
        QSignalSpy received(&doc, &Document::confirmationRequested);
        QDir evidence(QCoreApplication::applicationDirPath() + "/evidence");
        QVERIFY(evidence.mkpath("."));
        auto capture = [&](QString step) {
            auto context = engine.frameContext();
            QCOMPARE(context["page"].toString(), doc.pageId());
            QCOMPARE(context["revision"].toInteger(), qint64(doc.revision()));
            QCOMPARE(context["version"].toString(), doc.version());
            context["requests"] = received.count();
            context["temperature"] = doc.sample().temperature;
            if (doc.sample().alarm.has_value())
                context["alarm"] = *doc.sample().alarm;
            context["stackDepth"] = doc.stackDepth();
            const auto filename = evidence.filePath(doc.version() + "-" + step);
            QVERIFY(engine.ready());
            QVERIFY(engine.image().save(filename + ".png"));
            QFile f(filename + ".json");
            QVERIFY(f.open(QIODevice::WriteOnly));
            QVERIFY(f.write(QJsonDocument(context).toJson()) > 0);
        };
        for (QString ver : QStringList{"8.4.0", "9.5.0", "8.4.0"}) {
            doc.changeProject({{"lvgl", ver}});
            QString error;
            Document sample;
            QVERIFY(sample.load(doc.project()));
            QVERIFY(sample.save(evidence.filePath("alarm-" + ver + ".json"), &error));
            QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
            QCOMPARE(engine.image().size(), doc.size());
            QCOMPARE(engine.version(), ver);
            QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({80, 119}));
            QCOMPARE(doc.selection(), QString("warning"));
            doc.setSample({88, false, false});
            doc.run();
            QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 7000);
            auto pt = QPoint(34, 120);
            auto color = engine.image().pixel(pt);
            capture("1-off");
            doc.setSample({88, true, false});
            QTRY_VERIFY_WITH_TIMEOUT(color != engine.image().pixel(pt), 7000);
            capture("2-on");
            QTest::mousePress(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 184}));
            doc.pause();
            QTRY_VERIFY(engine.ready());
            doc.run();
            QTRY_VERIFY(engine.ready());
            QTest::mouseRelease(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 184}));
            QCOMPARE(doc.pageId(), QString("home"));
            QTest::mousePress(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 184}));
            doc.setSample({88, true, true});
            QTest::mouseRelease(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 184}));
            QTRY_COMPARE_WITH_TIMEOUT(doc.pageId(), QString("detail"), 7000);
            QTRY_VERIFY(engine.ready());
            auto n = received.count();
            capture("3-detail");
            QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 162}));
            QTRY_COMPARE(received.count(), n + 1);
            QVERIFY(doc.sample().alarm.value());
            capture("4-request");
            auto reply = window.findChild<QAbstractButton *>("reply");
            QVERIFY(reply);
            reply->click();
            QVERIFY(!doc.sample().alarm.value());
            QTRY_VERIFY(engine.ready());
            QTRY_COMPARE(engine.image().pixel(pt), color);
            capture("5-ack");
            QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 204}));
            QTRY_COMPARE(doc.pageId(), QString("home"));
            QTRY_VERIFY(engine.ready());
            QCOMPARE(engine.image().pixel(pt), color);
            QCOMPARE(received.count(), n + 1);
            capture("6-home");
            doc.stop(false);
            QTRY_VERIFY(engine.ready());
        }
        QCOMPARE(faults.count(), 0);
#ifdef _WIN32
        doc.select("warning");
        doc.changeWidget({{"x", 24}});
        QTRY_VERIFY(engine.ready());
        const auto old = engine.pid();
        HANDLE proc = OpenProcess(PROCESS_TERMINATE, FALSE, DWORD(old));
        QVERIFY(proc);
        QVERIFY(TerminateProcess(proc, 42));
        CloseHandle(proc);
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready() && engine.pid() != old, 12000);
        QVERIFY(doc.dirty());
        QCOMPARE(doc.selectedWidget()["x"].toInt(), 24);
        doc.run();
        QTRY_VERIFY(engine.ready());
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 184}));
        QTRY_COMPARE(doc.pageId(), QString("detail"));
        QTRY_VERIFY(engine.ready());
        auto count = received.count();
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({150, 162}));
        QTRY_COMPARE(received.count(), count + 1);
        QTest::qWait(120);
        QCOMPARE(received.count(), count + 1);
        capture("7-recovered");
#endif
    }
    void definitionEditing() {
        Window window;
        window.resize(1260, 820);
        window.show();
        const auto project = galleryProject();
        auto &doc = window.doc;
        QVERIFY(doc.load(project));
        QVERIFY(doc.switchPage("layout"));
        QVERIFY(doc.select("channels/second/level"));
        QVERIFY(!doc.removeDefinition("channel"));
        auto children = project["components"].toArray().first().toObject()["widgets"].toArray();
        children.removeAt(1);
        QVERIFY(!doc.updateDefinition("channel", "通道", children));
        QCOMPARE(doc.project(), project);
        QVERIFY(!doc.dirty());
        auto tabs = window.findChild<QTabWidget *>("navigatorTabs");
        QVERIFY(tabs);
        tabs->setCurrentIndex(2);
        auto open = window.findChild<QAction *>("editDefinition");
        QVERIFY(open);
        for (bool save : {false, true}) {
            bool edited = false;
            QTimer::singleShot(80, &window, [&] {
                auto dialog = window.findChild<QDialog *>("definitionDialog");
                if (!dialog)
                    return;
                auto editor = dialog->findChild<Window *>();
                auto apply = dialog->findChild<QPushButton *>("applyDefinition");
                if (!editor || !apply) {
                    dialog->reject();
                    return;
                }
                edited = editor->doc.select("level") && editor->doc.changeWidget({{"value", 85}}) &&
                         editor->doc.addWidget("led");
                if (save)
                    apply->click();
                if (dialog->isVisible())
                    dialog->reject();
            });
            open->trigger();
            QVERIFY(edited);
            if (!save) {
                QCOMPARE(doc.project(), project);
                QVERIFY(!doc.dirty());
            }
        }
        QCOMPARE(doc.widgetById("channels/first/level")["value"].toInt(), 85);
        QCOMPARE(doc.widgetById("channels/second/level")["value"].toInt(), 28);
        for (auto id : {"channels/first/led1", "channels/second/led1"})
            QVERIFY(!doc.widgetById(id).isEmpty());
        QCOMPARE(doc.undo.count(), 1);
        doc.undo.undo();
        QCOMPARE(doc.project(), project);
        QVERIFY(!doc.dirty());
        QCOMPARE(doc.selection(), QString("channels/second/level"));
        QVERIFY(doc.select("channels"));
        QVERIFY(doc.removeWidget());
        QVERIFY(doc.removeDefinition("channel"));
        QVERIFY(doc.project()["components"].toArray().isEmpty());
    }
    void gallery_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }
    void gallery() {
        QFETCH(QString, version);
        Window window;
        window.resize(1340, 860);
        window.show();
        auto project = galleryProject();
        project["lvgl"] = version;
        QString error;
        auto &doc = window.doc;
        QDir evidence(QCoreApplication::applicationDirPath() + "/evidence");
        QVERIFY(evidence.mkpath("."));
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QVERIFY2(doc.save(evidence.filePath("gallery-" + version + ".json"), &error), qPrintable(error));
        QVERIFY2(exportFirmware(doc.project(), evidence.filePath("controls-" + version), &error),
                 qPrintable(error));
        auto tabs = window.findChild<QTabWidget *>("navigatorTabs");
        QVERIFY(tabs);
        auto library = window.findChild<QListWidget *>("catalog");
        QVERIFY(library);
        auto query = window.findChild<QLineEdit *>("catalogSearch");
        QVERIFY(query);
        tabs->setCurrentIndex(1);
        checkGalleryCoverage(doc, library);
        for (auto page : project["pages"].toArray()) {
            auto id = page.toObject()["id"].toString();
            QVERIFY(doc.switchPage(id));
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 10000);
            auto frame = window.preview.image();
            QCOMPARE(frame.size(), QSize(640, 480));
            QCOMPARE(window.preview.frameContext()["page"].toString(), id);
            QVERIFY(frame.save(evidence.filePath(version + "-controls-" + id + ".png")));
            if (id == "layout")
                QVERIFY(doc.select("channels/second/level"));
            else if (id == "data")
                QVERIFY(doc.select("chart"));
            else if (id == "home")
                QVERIFY(doc.select("image"));
            else
                QVERIFY(doc.select("roller"));
            QTest::qWait(80);
            QVERIFY(window.grab().save(evidence.filePath(version + "-workspace-" + id + ".png")));
        }
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        verifier.start(doc);
        QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 60000);
        auto result = results.takeFirst();
        QVERIFY2(result[0].toBool(), qPrintable(result[1].toString()));
        QVERIFY(result[1].toString().contains("4 页"));
        QVERIFY(!doc.dirty());
        QVERIFY(doc.switchPage("home"));
        QTRY_VERIFY(window.preview.ready());
        doc.run();
        QTRY_VERIFY(window.preview.ready());
        auto still = window.preview.image();
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.image() != still, 3000);
        doc.pause();
        QTRY_VERIFY(window.preview.ready());
        still = window.preview.image();
        QTest::qWait(180);
        QCOMPARE(window.preview.image(), still);
        doc.stop(false);
        QVERIFY(doc.switchPage("layout"));
        QTRY_VERIFY(window.preview.ready());
        doc.run();
        QTRY_VERIFY(window.preview.ready());
        auto canvas = window.findChild<Canvas *>("designCanvas");
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice({100, 310}));
        QTRY_COMPARE(doc.pageId(), QString("data"));
        doc.stop(true);
        doc.select({});
        tabs->setCurrentIndex(1);
        query->setText("slider");
        QVERIFY(library->currentItem());
        QTest::keyClick(query, Qt::Key_Return);
        QCOMPARE(doc.selectedWidget()["type"].toString(), QString("slider"));
        doc.undo.undo();
        QCOMPARE(doc.project(), project);
        // Exercise edited layout, not just the immutable examples. The next
        // button retains its lower-right anchor and instance 2 keeps its tint.
        QVERIFY(doc.switchPage("layout"));
        QVERIFY(doc.select("channels/first"));
        QVERIFY(doc.changeWidget({{"reverse", true}, {"wrap", true}, {"gap", 8}}));
        QVERIFY(doc.select("channels/second/level"));
        QVERIFY(doc.changeWidget({{"value", 51}}));
        QVERIFY(doc.configurePage("自适应布局", "#e7efff", false, {671, 511}));
        QCOMPARE(doc.widgetById("next")["x"].toInt(), 511);
        QVERIFY(doc.switchPage("data"));
        QVERIFY(doc.select("chart"));
        QVERIFY(doc.changeWidget({{"text", "98, 34, 74, 0, 61"}}));
        verifier.start(doc);
        QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 60000);
        result = results.takeFirst();
        QVERIFY2(result[0].toBool(), qPrintable(result[1].toString()));
        QVERIFY(result[1].toString().contains("4 页"));
    }
    void visual() {
        Window window;
        window.show();
        window.resize(1260, 820);
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
        window.doc.select("warning");
        QTest::qWait(130);
        QVERIFY(window.grab().save(QCoreApplication::applicationDirPath() + "/studio-sample.png"));
        auto dock = window.findChild<QDockWidget *>("liveData");
        QVERIFY(dock);
        dock->show();
        window.doc.setZoom(150);
        window.doc.setSample({88, true, false});
        window.doc.run();
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
        QTest::qWait(100);
        QVERIFY(window.grab().save(QCoreApplication::applicationDirPath() + "/studio-live.png"));
    }
};
QTEST_MAIN(StudioTests)
#include "studio_tests.moc"
