#include "window.h"
#include "resource_panel.h"
#include "catalog.h"
#include <QAction>
#include <QDialog>
#include <QDir>
#include <QLabel>
#include <QSettings>
#include <QSignalSpy>
#include <QTabBar>
#include <QTableView>
#include <QTemporaryDir>
#include <QTextBrowser>
#include <QTest>

using namespace studio;
class ResourcePanelTests : public QObject {
    Q_OBJECT
    QTemporaryDir home;
    void capture(Window &window, QString name) {
        if (!qEnvironmentVariableIsSet("STUDIO_CAPTURE_UI"))
            return;
        const auto dir = QCoreApplication::applicationDirPath() + "/evidence/resources";
        QVERIFY(QDir().mkpath(dir));
        QTest::qWait(160);
        QVERIFY(window.grab().save(dir + "/" + name + ".png"));
    }
private slots:
    void initTestCase() {
        QVERIFY(home.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, home.path());
        QCoreApplication::setOrganizationName("StudioQA");
        QCoreApplication::setApplicationName("ResourceQA");
    }
    void retainedHistory() {
        auto scene = exampleProject();
        auto pages = scene["pages"].toArray();
        auto detail = pages[1].toObject();
        auto extra = detail;
        extra["id"] = "leaf";
        pages.append(extra);
        auto buttons = detail["widgets"].toArray();
        auto jump = buttons[3].toObject();
        jump["action"] = "push";
        jump["target"] = "leaf";
        buttons[3] = jump;
        detail["widgets"] = buttons;
        pages[1] = detail;
        scene["pages"] = pages;
        Document doc;
        QString error;
        QVERIFY2(doc.load(scene, &error), qPrintable(error));
        doc.run();
        doc.click("navigate");
        QCOMPARE(doc.residentPages(), QStringList({"home", "detail"}));
        doc.click("navigate");
        QCOMPARE(doc.residentPages(), QStringList({"detail", "leaf"}));
        doc.click("navigate");
        QCOMPARE(doc.residentPages(), QStringList{"detail"});
        doc.click("navigate");
        doc.pause();
        doc.switchPage("home");
        QCOMPARE(doc.residentPages(), QStringList{"home"});
        doc.run();
        QCOMPARE(doc.residentPages(), QStringList({"detail", "leaf"}));
        doc.stop(false);
        QCOMPARE(doc.residentPages(), QStringList{"home"});
    }
    void boundVideo() {
        Document doc;
        auto scene = exampleProject();
        auto pages = scene["pages"].toArray();
        auto page = pages.first().toObject();
        auto image = makeWidget("poster", "image", {0, 0, 10, 10});
        image["pixels"] = QString::fromLatin1(QByteArray(400, char(255)).toBase64());
        image["imageWidth"] = 10;
        image["imageHeight"] = 10;
        image["initialHidden"] = true;
        image["visibleSignal"] = "alarm";
        image["videoId"] = "movie";
        page["widgets"] = QJsonArray{image};
        pages[0] = page;
        scene["pages"] = pages;
        scene["imageStorage"] = "rgb565";
        scene["videos"] = QJsonArray{
            QJsonObject{{"id", "movie"}, {"name", "sample"}, {"mp4", "AAAA"}, {"durationMs", 500}}};
        QString why;
        QVERIFY2(doc.load(scene, &why), qPrintable(why));
        ResourceMonitor monitor(doc, nullptr);
        doc.run();
        QTRY_VERIFY(!monitor.pending());
        QCOMPARE(monitor.result().ram.video, 0);
        QCOMPARE(monitor.result().ram.device.input, 0);
        QCOMPARE(monitor.result().ram.pages.first().input, 200);
        const auto devicePeak = monitor.result().ram.devicePeak.total();
        const auto flash = monitor.result().flash.total();
        const auto peak = monitor.result().ram.peak;
        doc.setSample({80, true, false});
        QTRY_VERIFY(!monitor.pending());
        QCOMPARE(monitor.result().ram.video, 200);
        QCOMPARE(monitor.result().ram.device.input, 200);
        QCOMPARE(monitor.result().ram.devicePeak.total(), devicePeak);
        QCOMPARE(monitor.result().flash.total(), flash);
        QCOMPARE(monitor.result().ram.peak, peak);
        doc.setSample({80, false, false});
        QTRY_VERIFY(!monitor.pending());
        QCOMPARE(monitor.result().ram.video, 0);
        QCOMPARE(monitor.result().ram.device.input, 0);
        QCOMPARE(monitor.result().ram.devicePeak.total(), devicePeak);
    }
    void imagesOutsideFirmware() {
        Window window;
        window.show();
        auto scene = exampleProject();
        auto pages = scene["pages"].toArray();
        auto page = pages.first().toObject();
        auto image = makeWidget("photo", "image", {0, 0, 10, 10});
        image["pixels"] = QString::fromLatin1(QByteArray(400, char(255)).toBase64());
        image["imageWidth"] = 10;
        image["imageHeight"] = 10;
        auto widgets = page["widgets"].toArray();
        widgets.append(image);
        page["widgets"] = widgets;
        pages[0] = page;
        scene["pages"] = pages;
        scene["imageStorage"] = "rgb565";
        QString why;
        QVERIFY2(window.doc.load(scene, &why), qPrintable(why));
        auto dock = window.findChild<ResourcePanel *>("resourceAnalysis");
        QVERIFY(dock);
        auto monitor = dock->findChild<ResourceMonitor *>();
        auto flashLabel = dock->findChild<QLabel *>("estimatedFlash");
        QVERIFY(monitor && flashLabel);
        QTRY_VERIFY_WITH_TIMEOUT(!monitor->pending(), 10000);
        const auto direct = monitor->result();
        QCOMPARE(direct.flash.images, 200); // opaque, two bytes per pixel
        QVERIFY(!direct.ram.readImages && !dock->statusButton()->text().contains("图片文件"));
        const auto whole = flashLabel->text();
        // Reading the image moves its pixels out of the firmware and into RAM.
        QVERIFY(window.doc.changeProject({{"imageAccess", "read"}}));
        QTRY_VERIFY_WITH_TIMEOUT(!monitor->pending() && monitor->result().ram.readImages, 10000);
        const auto &read = monitor->result();
        QCOMPARE(read.flash.total(), direct.flash.total());
        QCOMPARE(read.ram.current - direct.ram.current, 200);
        QVERIFY(dock->statusButton()->text().contains("图片文件 ≈ 200 B"));
        QVERIFY(flashLabel->text() != whole && flashLabel->toolTip().contains("studio_assets.bin"));
        window.doc.undo.undo();
        QTRY_VERIFY_WITH_TIMEOUT(!monitor->pending() && !monitor->result().ram.readImages, 10000);
        QVERIFY(!dock->statusButton()->text().contains("图片文件"));
        QCOMPARE(flashLabel->text().section(' ', 0, 1), whole.section(' ', 0, 1));
    }
    void deviceSettings() {
        {
            Window window;
            window.resize(960, 660);
            window.show();
            auto dock = window.findChild<ResourcePanel *>("resourceAnalysis");
            QVERIFY(dock);
            auto monitor = dock->findChild<ResourceMonitor *>();
            QVERIFY(monitor);
            auto tabs = dock->findChild<QTabBar *>("resourceTabs");
            QVERIFY(tabs);
            auto details = dock->findChild<QTextBrowser *>("usageDetails");
            QVERIFY(details);
            auto config = dock->findChild<QToolButton *>("resourceConfigure");
            QVERIFY(config);
            const auto before = window.doc.revision();
            dock->setCompiled(before, 3840, 256, "");
            dock->show();
            tabs->setCurrentIndex(5);
            QTRY_VERIFY(!monitor->pending());
            QVERIFY(config->isVisible());
            QVERIFY(details->toPlainText().contains("显示缓冲"));
            QVERIFY(dock->statusButton()->text().contains("设备 RAM"));
            const auto flash = monitor->result().flash.total();
            const auto original = monitor->result().ram.device.total();
            config->click();
            QPointer<QDialog> dialog = dock->findChild<QDialog *>("resourceDeviceDialog");
            QVERIFY(dialog);
            auto depth = dialog->findChild<QComboBox *>("deviceDepth");
            auto display = dialog->findChild<QComboBox *>("deviceDisplay");
            auto rows = dialog->findChild<QSpinBox *>("deviceRows");
            auto pool = dialog->findChild<QSpinBox *>("devicePool");
            auto video = dialog->findChild<QComboBox *>("deviceVideo");
            auto preview = dialog->findChild<QLabel *>("devicePreview");
            QVERIFY(depth && display && rows && pool && video && preview);
            QVERIFY(!rows->isEnabled());
            depth->setCurrentIndex(1);
            display->setCurrentIndex(3);
            QVERIFY(rows->isEnabled());
            rows->setValue(24);
            video->setCurrentIndex(2);
            pool->setValue(1);
            QTRY_VERIFY(!monitor->pending());
            QCOMPARE(monitor->result().ram.device.display, 320 * 24 * 4 * 2);
            QVERIFY(monitor->result().ram.poolMissing() > 0);
            QVERIFY(preview->text().contains("LVGL 池少"));
            QVERIFY(details->toPlainText().contains("LVGL 池少"));
            QCOMPARE(monitor->result().flash.total(), flash);
            QVERIFY(!window.doc.dirty());
            QCOMPARE(window.doc.revision(), before);
            QVERIFY(dock->findChild<QLabel *>("measuredSize")->text().contains("实测"));
            if (qEnvironmentVariableIsSet("STUDIO_CAPTURE_UI")) {
                const auto path = QCoreApplication::applicationDirPath() + "/evidence/resources";
                QVERIFY(QDir().mkpath(path));
                QVERIFY(dialog->grab().save(path + "/device-settings.png"));
            }
            dialog->reject();
            QTRY_VERIFY(dialog.isNull());
            QTRY_VERIFY(!monitor->pending());
            QCOMPARE(monitor->result().ram.device.total(), original);
            config->click();
            dialog = dock->findChild<QDialog *>("resourceDeviceDialog");
            QVERIFY(dialog);
            dialog->findChild<QSpinBox *>("deviceStacks")->setValue(128);
            dialog->accept();
            QTRY_VERIFY(dialog.isNull());
            QTRY_VERIFY(!monitor->pending());
            QCOMPARE(monitor->result().ram.device.total(), original + 128 * 1024);
        }
        Window reopened;
        auto monitor = reopened.findChild<ResourceMonitor *>();
        QVERIFY(monitor);
        QCOMPARE(monitor->settings().stacks, 128 * 1024);
        QSettings().remove("resourceDevice");
    }
    void liveAnalysis() {
        Window window;
        window.resize(1320, 884);
        window.show();
        auto dock = window.findChild<ResourcePanel *>("resourceAnalysis");
        QVERIFY(dock);
        auto monitor = dock->findChild<ResourceMonitor *>();
        QVERIFY(monitor);
        auto bar = dock->statusButton();
        QVERIFY(bar && bar->isVisible());
        QTRY_VERIFY_WITH_TIMEOUT(!monitor->pending(), 10000);
        QVERIFY2(monitor->result().flash.error.isEmpty(), qPrintable(monitor->result().flash.error));
        QVERIFY(bar->text().contains("Flash") && bar->text().contains("RAM"));
        QVERIFY(dock->isHidden());
        bar->click();
        QTRY_VERIFY(dock->isVisible());
        auto table = dock->findChild<QTableView *>("resourceTable");
        auto tabs = dock->findChild<QTabBar *>("resourceTabs");
        auto query = dock->findChild<QLineEdit *>("resourceSearch");
        auto current = dock->findChild<QCheckBox *>("resourceCurrent");
        auto measured = dock->findChild<QLabel *>("measuredSize");
        auto detail = dock->findChild<QTextBrowser *>("usageDetails");
        auto flashLabel = dock->findChild<QLabel *>("estimatedFlash");
        auto peakLabel = dock->findChild<QLabel *>("estimatedPeak");
        QVERIFY(table && tabs && query && current && measured && detail && flashLabel && peakLabel);
        auto &doc = window.doc;
        const qint64 flash = monitor->result().flash.total();
        const qint64 ram = monitor->result().ram.total();
        QVERIFY(flash > 0 && ram > 0);
        QCOMPARE(table->model()->rowCount(), 9);
        table->sortByColumn(3, Qt::DescendingOrder);
        for (int i = 1; i < table->model()->rowCount(); ++i) {
            auto amount = [table](int row) {
                return table->model()->index(row, 3).data(Qt::UserRole + 1).toLongLong();
            };
            QVERIFY(amount(i - 1) >= amount(i));
        }
        current->click();
        QCOMPARE(table->model()->rowCount(), 4);
        current->click();
        query->setText("确认告警");
        QCOMPARE(table->model()->rowCount(), 1);
        doc.run();
        QTRY_VERIFY(!monitor->pending());
        table->setCurrentIndex(table->model()->index(0, 0));
        QTest::keyClick(table, Qt::Key_Return);
        QCOMPARE(doc.mode(), Document::Paused);
        QCOMPARE(doc.pageId(), QString("detail"));
        QCOMPARE(doc.selection(), QString("confirm"));
        doc.stop(false);
        QTRY_VERIFY(!monitor->pending());
        query->clear();
        tabs->setCurrentIndex(1);
        QCOMPARE(table->model()->rowCount(), 2);
        tabs->setCurrentIndex(2);
        QVERIFY(table->isColumnHidden(3));
        QVERIFY(table->model()->rowCount() > 0);
        tabs->setCurrentIndex(4);
        QVERIFY(detail->toPlainText().contains("视频帧缓冲"));
        QVERIFY(!doc.dirty());
        const auto before = doc.revision();
        dock->setCompiled(before, 3840, 256, "");
        QVERIFY(measured->text().contains("实测"));
        QVERIFY(detail->toPlainText().contains("3840"));
        QSignalSpy updates(monitor, &ResourceMonitor::updated);
        QVERIFY(doc.select("title"));
        doc.setZoom(110);
        QVERIFY(!monitor->pending());
        QCOMPARE(updates.size(), 0);
        QVERIFY(doc.addWidget("button"));
        QVERIFY(monitor->pending());
        QVERIFY(!measured->text().startsWith("实测"));
        QVERIFY(!detail->isVisible());
        dock->setCompiled(before, 64000, 4096, "");
        QVERIFY(!measured->text().startsWith("实测"));
        QTRY_VERIFY(!monitor->pending());
        QVERIFY(detail->isVisible());
        QVERIFY(!detail->toPlainText().contains("主机编译实测"));
        QVERIFY(monitor->result().flash.total() > flash);
        QVERIFY(monitor->result().ram.total() > ram);
        QVERIFY(flashLabel->text().contains("+"));
        QVERIFY(flashLabel->toolTip().contains("较上次编辑"));
        doc.undo.undo();
        QTRY_VERIFY(!monitor->pending());
        QVERIFY(flashLabel->text().contains("−"));
        QCOMPARE(monitor->result().flash.total(), flash);
        QCOMPARE(monitor->result().ram.total(), ram);
        doc.run();
        doc.click("navigate");
        QTRY_VERIFY(!monitor->pending());
        QCOMPARE(monitor->result().ram.parents, monitor->result().ram.pages.first().objects);
        QCOMPARE(monitor->result().flash.total(), flash);
        doc.stop(false);
        QVERIFY(doc.changeProject({{"lvgl", "8.4.0"}}));
        QVERIFY(doc.changeProject({{"lvgl", "9.5.0"}}));
        QVERIFY(doc.changeProject({{"lvgl", "8.4.0"}}));
        QTRY_VERIFY(!monitor->pending());
        QCOMPARE(monitor->result().version, QString("8.4.0"));
        QCOMPARE(monitor->result().revision, doc.revision());
        tabs->setCurrentIndex(0);
        capture(window, "editor");
        window.resize(820, 600);
        QTest::qWait(60);
        QVERIFY(bar->isVisible() && bar->geometry().right() < window.width());
        QVERIFY(bar->width() >= bar->sizeHint().width());
        QVERIFY(tabs->tabRect(5).right() <= tabs->width());
        capture(window, "compact");
        dock->setFloating(true);
        QVERIFY(dock->isFloating());
        dock->close();
        QVERIFY(!bar->isChecked());
        bar->click();
        QTRY_VERIFY(dock->isVisible());
        dock->setFloating(false);
        const auto previous = monitor->result().flash.total();
        const auto oldSerial = monitor->result().serial;
        QVERIFY(doc.load(blankProject()));
        QTRY_VERIFY(!monitor->pending());
        QVERIFY(monitor->result().serial != oldSerial);
        QVERIFY(monitor->result().flash.total() < previous);
        // A leaked baseline here would be a decrease, not an increase.
        for (auto label : {flashLabel, peakLabel}) {
            QVERIFY(!label->text().contains("+"));
            QVERIFY(!label->text().contains("−"));
            QVERIFY(!label->toolTip().contains("较上次编辑"));
        }
        QVERIFY(flashLabel->toolTip().startsWith(QString::number(monitor->result().flash.total()) + " 字节"));
        QVERIFY(dock->findChild<QLabel *>("resourceEmpty")->isVisible());
    }
    void album() {
        const QString path = qEnvironmentVariable("STUDIO_RESOURCE_ALBUM");
        if (path.isEmpty())
            QSKIP("Optional local HD album");
        Window window;
        window.resize(1400, 940);
        window.show();
        auto dock = window.findChild<ResourcePanel *>();
        QVERIFY(dock);
        auto monitor = dock->findChild<ResourceMonitor *>();
        QVERIFY(monitor);
        auto tabs = dock->findChild<QTabBar *>("resourceTabs");
        QVERIFY(tabs);
        auto &doc = window.doc;
        QString why;
        QVERIFY2(doc.open(path, &why), qPrintable(why));
        doc.setZoom(100);
        window.findChild<QAction *>("appearance_light")->trigger();
        dock->show();
        dock->raise();
        for (auto version : QStringList{"9.5.0", "8.4.0"}) {
            if (doc.version() != version)
                QVERIFY(doc.changeProject({{"lvgl", version}}));
            QElapsedTimer time;
            time.start();
            QTRY_VERIFY_WITH_TIMEOUT(!monitor->pending(), 30000);
            const auto &result = monitor->result();
            QVERIFY2(result.flash.error.isEmpty(), qPrintable(result.flash.error));
            QCOMPARE(result.version, version);
            QCOMPARE(result.flash.pages.size(), doc.project()["pages"].toArray().size());
            QCOMPARE(result.flash.images + result.flash.animations, 83576320LL);
            QVERIFY(qAbs(result.flash.total() - 83682688LL) < 50000);
            QVERIFY(result.ram.peak >= 460800);
            qInfo() << version << "update ms" << time.elapsed() << "Flash" << result.flash.total() << "RAM"
                    << result.ram.total() << "peak" << result.ram.peak << "static" << result.ram.staticBytes
                    << "common" << result.ram.resident << result.ram.peakPath;
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 10000);
            tabs->setCurrentIndex(0);
            capture(window, "controls-" + version);
            tabs->setCurrentIndex(2);
            capture(window, "assets-" + version);
            QTRY_VERIFY(tabs->tabRect(4).right() < tabs->width());
            qint64 sum = 0;
            for (const auto &row : result.assets)
                sum += row.flash;
            QCOMPARE(sum, result.flash.images + result.flash.animations + result.flash.fonts);
            tabs->setCurrentIndex(3);
            capture(window, "advice-" + version);
            tabs->setCurrentIndex(4);
            capture(window, "details-" + version);
            if (qEnvironmentVariableIsSet("STUDIO_RESOURCE_COMPILE")) {
                auto button = dock->findChild<QToolButton *>("resourceCompile");
                QVERIFY(button);
                auto resultLabel = dock->findChild<QLabel *>("measuredSize");
                QVERIFY(resultLabel);
                button->click();
                QTRY_VERIFY_WITH_TIMEOUT(resultLabel->text().startsWith("实测"), 380000);
                qInfo() << version << resultLabel->toolTip();
                QTRY_COMPARE_WITH_TIMEOUT(button->text(), QString("逐页核对"), 120000);
                auto status = window.findChild<QLabel *>("verificationStatus");
                QVERIFY(status);
                QCOMPARE(status->text(), QString("各页首帧一致"));
                capture(window, "measured-" + version);
            }
            doc.run();
            doc.click("works/work2/open");
            doc.click("open");
            doc.click("item1/open");
            QCOMPARE(doc.stackDepth(), 4);
            QTRY_VERIFY_WITH_TIMEOUT(!monitor->pending(), 5000);
            QVERIFY(result.ram.video > 0);
            QVERIFY(result.ram.parents > 0);
            QCOMPARE(result.ram.device.input, 460800);
            QCOMPARE(result.ram.device.display, 614400);
            QCOMPARE(result.ram.device.total(), result.ram.total() + 460800 + 614400);
            QVERIFY(result.ram.devicePeak.total() >= result.ram.device.total());
            QVERIFY(result.ram.devicePeakPath.contains("STUDIO_ROOT"));
            tabs->setCurrentIndex(5);
            capture(window, "device-" + version);
            qInfo() << version << "device" << result.ram.device.total() << "device peak"
                    << result.ram.devicePeak.total() << "pool minimum" << result.ram.heapPeak()
                    << result.ram.devicePeakPath;
            qInfo() << version << "video" << result.ram.video << "page with video" << result.ram.total();
            doc.stop(false);
            QTRY_VERIFY(!monitor->pending());
            window.findChild<QAction *>("appearance_dark")->trigger();
        }
    }
};

QTEST_MAIN(ResourcePanelTests)
#include "resource_panel_tests.moc"
