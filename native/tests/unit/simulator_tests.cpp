#include "simulator.h"
#include "catalog.h"

#include <QDir>
#include <QHash>
#include <QLabel>
#include <QPushButton>
#include <QSignalSpy>
#include <QTest>
#include <QWheelEvent>

using namespace studio;

class SimulatorTests : public QObject {
    Q_OBJECT
    struct Link {
        QString parent;
        QRect button;
    };
    QHash<QString, Link> incoming;
    QHash<QString, QRect> returns;
    QString movie, animation, output;
    int interval = 0;

    static QRect area(const QJsonObject &w) {
        return {w["x"].toInt(), w["y"].toInt(), w["w"].toInt(), w["h"].toInt()};
    }

    QPoint pointOnSurface(SimulatorWindow &win, QPointF p) {
        auto *surface = win.findChild<QWidget *>("firmwareSurface");
        const auto device = win.image().size();
        const auto scaled = device.scaled(surface->size(), Qt::KeepAspectRatio);
        const QPoint origin((surface->width() - scaled.width()) / 2,
                            (surface->height() - scaled.height()) / 2);
        return origin + QPoint(qRound(p.x() * scaled.width() / device.width()),
                               qRound(p.y() * scaled.height() / device.height()));
    }

    void click(SimulatorWindow &win, const QRect &button) {
        auto *surface = win.findChild<QWidget *>("firmwareSurface");
        QVERIFY(surface && surface->isVisible() && !win.image().isNull() && !button.isEmpty());
        const auto p = pointOnSurface(win, QRectF(button).center());
        QVERIFY(surface->rect().contains(p));
        QTest::mouseClick(surface, Qt::LeftButton, Qt::NoModifier, p);
    }

    void scrollList(SimulatorWindow &win, const QRect &list, int lastIndex) {
        auto *surface = win.findChild<QWidget *>("firmwareSurface");
        auto *event = win.findChild<QLabel *>("simEvent");
        QVERIFY(surface && event && !win.image().isNull() && !list.isEmpty());
        const auto report = event->text();
        const auto initial = win.image().copy(list);
        auto pos = [&](int y) { return pointOnSurface(win, {double(list.center().x()), double(y)}); };
        QTest::mousePress(surface, Qt::LeftButton, Qt::NoModifier, pos(list.bottom() - 20));
        QTest::mouseMove(surface, pos(list.center().y()), 35);
        QTest::mouseMove(surface, pos(list.top() + 20), 35);
        QTest::mouseRelease(surface, Qt::LeftButton, Qt::NoModifier, pos(list.top() + 20));
        QTRY_VERIFY_WITH_TIMEOUT(win.image().copy(list) != initial, 4000);
        const QPoint p = pos(list.center().y());
        auto wheel = [&](int dy) {
            QWheelEvent e(p, surface->mapToGlobal(p), {}, QPoint(0, dy), Qt::NoButton, Qt::NoModifier,
                          Qt::NoScrollPhase, false);
            QApplication::sendEvent(surface, &e);
        };
        // Verify the drag moved the viewport even after the pressed style is gone.
        QTest::qWait(200);
        QVERIFY(win.image().copy(list) != initial);
        QCOMPARE(event->text(), report);
        // Reverse direction during inertia. Two wheel packets are needed
        // for a full 128-row list, even when both arrive before the next frame.
        wheel(12000);
        wheel(12000);
        QTRY_COMPARE_WITH_TIMEOUT(win.image().copy(list), initial, 4000);
        QTest::qWait(100);
        QCOMPARE(win.image().copy(list), initial);
        wheel(-12000);
        wheel(-12000);
        QTRY_VERIFY_WITH_TIMEOUT(win.image().copy(list) != initial, 4000);
        QCOMPARE(event->text(), report);
        click(win, {list.left(), list.bottom() - 23, list.width(), 20});
        QTRY_VERIFY_WITH_TIMEOUT(event->text().contains("STUDIO_EVENT_ASSET_SELECTED") &&
                                     event->text().endsWith("值 " + QString::number(lastIndex)),
                                 4000);
    }

    void thermostat(SimulatorWindow &win) {
        // Input goes to the compiled firmware. No Document::click or
        // simulated page switch may contribute to the assertion.
        const auto start = win.image();
        click(win, {20, 166, 280, 38});
        QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), QString("detail"), 4000);
        QCOMPARE(win.depth(), 2);
        auto *event = win.findChild<QLabel *>("simEvent");
        auto *state = win.findChild<QLabel *>("simStatus");
        auto *pause = win.findChild<QPushButton *>("firmwarePause");
        QVERIFY(event && event->isVisible() && state && pause);
        QVERIFY(event->text().contains("STUDIO_EVENT_DETAILS") && event->text().endsWith("值 0"));
        const auto report = event->text();
        QSignalSpy frames(&win, &SimulatorWindow::presented);
        QTRY_VERIFY_WITH_TIMEOUT(frames.count() >= 2, 4000);
        QVERIFY(state->text().contains("第 2 层"));
        QCOMPARE(event->text(), report);
        QTest::mouseClick(pause, Qt::LeftButton);
        QVERIFY(state->text().contains("已暂停"));
        QCOMPARE(event->text(), report);
        QTest::mouseClick(pause, Qt::LeftButton);
        const QRect warning(20, 105, 280, 38);
        const auto alarm = win.image().copy(warning);
        QCOMPARE(alarm, start.copy(warning));
        click(win, {20, 146, 280, 34});
        QTRY_VERIFY_WITH_TIMEOUT(win.image().copy(warning) != alarm, 4000);
        QVERIFY(event->text().contains("STUDIO_EVENT_ACKNOWLEDGE"));
        const auto acknowledged = win.image().copy(warning);
        click(win, {20, 184, 280, 38});
        QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), QString("home"), 4000);
        QCOMPARE(win.depth(), 1);
        QCOMPARE(win.image().copy(warning), acknowledged);
        for (const auto name : {"firmwareBack", "firmwareHome"}) {
            click(win, {20, 166, 280, 38});
            QTRY_COMPARE_WITH_TIMEOUT(win.depth(), 2, 4000);
            auto *control = win.findChild<QPushButton *>(name);
            QVERIFY(control && control->isEnabled());
            QTest::mouseClick(control, Qt::LeftButton);
            QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), QString("home"), 4000);
            QCOMPARE(win.depth(), 1);
        }
    }

    void indexAlbum(Document &doc) {
        incoming.clear();
        returns.clear();
        movie.clear();
        animation.clear();
        const auto pages = doc.project()["pages"].toArray();
        QCOMPARE(pages.size(), doc.widgetById("showOverview").isEmpty() ? 38 : 39);
        for (const auto &value : pages) {
            const auto page = value.toObject()["id"].toString();
            QVERIFY(doc.switchPage(page));
            for (const auto &entry : doc.widgets()) {
                // Read resolved positions, including component and grid offsets.
                const auto w = entry.toObject();
                if (w["action"] == "push")
                    incoming.insert(w["target"].toString(), {page, area(w)});
                if (w["action"] == "back")
                    returns.insert(page, area(w));
                if (w["type"] != "image")
                    continue;
                if (movie.isEmpty() && !w["videoId"].toString().isEmpty())
                    movie = page;
                if (animation.isEmpty() && !w["frames"].toArray().isEmpty()) {
                    animation = page;
                    interval = w["frameMs"].toInt();
                }
            }
        }
        QVERIFY(!movie.isEmpty() && !animation.isEmpty() && interval > 0);
        QVERIFY(doc.switchPage(doc.project()["initialPage"].toString()));
    }

    void play(SimulatorWindow &win, const QString &target) {
        const auto home = win.pageId();
        QStringList chain{target};
        while (chain.first() != home) {
            QVERIFY(chain.size() < 4 && incoming.contains(chain.first()));
            chain.prepend(incoming.value(chain.first()).parent);
        }
        QCOMPARE(chain.size(), 4);
        for (int i = 1; i < chain.size(); ++i) {
            click(win, incoming.value(chain[i]).button);
            QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), chain[i], 5000);
            QCOMPARE(win.depth(), i + 1);
        }
        const auto poster = win.image();
        QTRY_VERIFY_WITH_TIMEOUT(win.image() != poster, 12000);
        auto *pause = win.findChild<QPushButton *>("firmwarePause");
        QVERIFY(pause && pause->isEnabled());
        QTest::mouseClick(pause, Qt::LeftButton);
        QTest::qWait(180); // Allow an already submitted frame to drain.
        const auto paused = win.image();
        QTest::qWait(target == movie ? 350 : qMax(300, interval + 100));
        QCOMPARE(win.image(), paused);
        QTest::mouseClick(pause, Qt::LeftButton);
        QTRY_VERIFY_WITH_TIMEOUT(win.image() != paused, 12000);
        QVERIFY(win.grab().save(output + (target == movie ? "/video.png" : "/animation.png")));
        // One path exercises every generated Back button. The other checks
        // the host's Back and Home controls, including clearing two levels.
        if (target == movie) {
            for (int i = 3; i > 0; --i) {
                click(win, returns.value(chain[i]));
                QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), chain[i - 1], 5000);
                QCOMPARE(win.depth(), i);
            }
        } else {
            auto *back = win.findChild<QPushButton *>("firmwareBack");
            auto *root = win.findChild<QPushButton *>("firmwareHome");
            QVERIFY(back && root && back->isEnabled() && root->isEnabled());
            QTest::mouseClick(back, Qt::LeftButton);
            QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), chain[2], 5000);
            QCOMPARE(win.depth(), 3);
            QTest::mouseClick(root, Qt::LeftButton);
            QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), home, 5000);
            QCOMPARE(win.depth(), 1);
        }
    }

private slots:
    void longList_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }

    void longList() {
        QFETCH(QString, version);
        auto project = blankProject();
        project["lvgl"] = version;
        const QRect area(10, 12, 260, 180);
        QStringList lines;
        for (int i = 0; i < 128; ++i)
            lines << QString("Item %1").arg(i);
        auto list = makeWidget("assets", "list", area, lines.join('\n'));
        list["event"] = "asset_selected";
        auto page = project["pages"].toArray().first().toObject();
        page["widgets"] = QJsonArray{list};
        project["pages"] = QJsonArray{page};
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QVERIFY(doc.select("assets"));
        QVERIFY(!doc.changeWidget({{"text", lines.join('\n') + "\nOverflow"}}));
        SimulatorWindow win(doc);
        connect(&win, &SimulatorWindow::error, &win, [&](const QString &what) { error = what; });
        win.show();
        win.start();
        QTRY_VERIFY_WITH_TIMEOUT(win.ready() || !error.isEmpty(), 120000);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        scrollList(win, area, 127);
        QCOMPARE(win.depth(), 1);
        QVERIFY2(error.isEmpty(), qPrintable(error));
    }

    void interaction_data() {
        QTest::addColumn<QString>("version");
        QTest::addColumn<bool>("read");
        QTest::newRow("8.4") << QString("8.4.0") << false;
        QTest::newRow("9.5") << QString("9.5.0") << false;
        // The example has no image. An album also runs as a project whose
        // images are read through the port, as on a board with external flash.
        if (!qEnvironmentVariable("STUDIO_ALBUM").isEmpty()) {
            QTest::newRow("8.4 read") << QString("8.4.0") << true;
            QTest::newRow("9.5 read") << QString("9.5.0") << true;
        }
    }

    void interaction() {
        QFETCH(QString, version);
        QFETCH(bool, read);
        Document doc;
        QString error;
        const auto album = qEnvironmentVariable("STUDIO_ALBUM");
        if (album.isEmpty()) {
            auto thermostat = exampleProject();
            thermostat["lvgl"] = version;
            thermostat["data"] = QJsonArray{
                QJsonObject{{"id", "caption"}, {"type", "text"}, {"length", 1024}, {"chars", "厨"}}};
            QVERIFY2(doc.load(thermostat, &error), qPrintable(error));
            QVERIFY(doc.select("title"));
            QVERIFY(doc.changeWidget({{"textSignal", "caption"}}));
            QVERIFY(doc.select("navigate"));
            QVERIFY(doc.changeWidget({{"event", "details"}}));
            QVERIFY(doc.switchPage("detail"));
            QVERIFY(doc.select("confirm"));
            QVERIFY(doc.changeWidget({{"event", "acknowledge"}}));
            QVERIFY(doc.switchPage("home"));
            doc.setSample({87, true, false});
        } else {
            QVERIFY2(doc.open(album, &error), qPrintable(error));
            if (doc.version() != version)
                QVERIFY(doc.changeProject({{"lvgl", version}}));
            if (read)
                QVERIFY(doc.changeProject({{"imageAccess", "read"}}));
            indexAlbum(doc);
            if (QTest::currentTestFailed())
                return;
            output = QCoreApplication::applicationDirPath() + "/evidence/simulator-" + version +
                     (read ? "-read" : "");
            QVERIFY(QDir().mkpath(output));
        }
        const auto original = doc.project();
        SimulatorWindow win(doc);
        connect(&win, &SimulatorWindow::error, &win, [&](const QString &what) { error = what; });
        win.show();
        win.start();
        QTRY_VERIFY_WITH_TIMEOUT(win.ready() || !error.isEmpty(), 120000);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(win.image().size(), doc.size());
        QCOMPARE(win.pageId(), doc.pageId());
        QCOMPARE(win.depth(), 1);
        if (album.isEmpty()) {
            thermostat(win);
            if (QTest::currentTestFailed())
                return;
            // Cross the former 127-byte buffer limit, then send a full
            // 1024-byte UTF-8 sample and a short command on the same pipe.
            const QRect title(20, 12, 280, 28);
            for (const auto &text :
                 {QString(127, 'A'), QString(128, 'B'), QString(341, u'厨') + "C", QStringLiteral("OK")}) {
                const auto before = win.image().copy(title);
                auto sample = doc.sample();
                sample.custom["caption"] = text;
                doc.setSample(sample);
                QTRY_VERIFY_WITH_TIMEOUT(win.image().copy(title) != before || !error.isEmpty(), 4000);
                QVERIFY2(error.isEmpty(), qPrintable(error));
            }
        } else {
            QVERIFY(win.grab().save(output + "/home.png"));
            if (incoming.contains("overview")) {
                click(win, incoming.value("overview").button);
                QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), QString("overview"), 5000);
                QCOMPARE(win.depth(), 2);
                QVERIFY(win.grab().save(output + "/overview.png"));
                auto *event = win.findChild<QLabel *>("simEvent");
                QVERIFY(event && event->isVisible());
                QVERIFY(doc.switchPage("overview"));
                const auto works = area(doc.widgetById("workList"));
                const auto assets = area(doc.widgetById("assetList"));
                QVERIFY(doc.switchPage("home"));
                if (!assets.isEmpty()) {
                    scrollList(win, assets, 20);
                    if (QTest::currentTestFailed())
                        return;
                    QVERIFY(win.grab().save(output + "/overview-end.png"));
                }
                click(win, {works.x(), works.y() + 44, works.width(), 22});
                QTRY_VERIFY_WITH_TIMEOUT(event->text().contains("STUDIO_EVENT_WORK_SELECTED") &&
                                             event->text().endsWith("值 1"),
                                         4000);
                click(win, returns.value("overview"));
                QTRY_COMPARE_WITH_TIMEOUT(win.pageId(), QString("home"), 5000);
                QCOMPARE(win.depth(), 1);
            }
            play(win, movie);
            if (QTest::currentTestFailed())
                return;
            play(win, animation);
        }
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(doc.mode(), Document::Design);
        QCOMPARE(doc.pageId(), original["initialPage"].toString());
        QVERIFY(doc.project() == original);
    }
};

QTEST_MAIN(SimulatorTests)
#include "simulator_tests.moc"
