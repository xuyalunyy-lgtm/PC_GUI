#include "media.h"
#include "window.h"
#include <QApplication>
#include <QFile>
#include <QFileDialog>
#include <QDir>
#include <QDialogButtonBox>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QSettings>
#include <QSignalSpy>
#include <QSpinBox>
#include <QTemporaryDir>
#include <QTest>
#include <QEventLoop>
#include <QElapsedTimer>
#include <QWheelEvent>
#include <algorithm>

using namespace studio;
class AlbumTests : public QObject {
    Q_OBJECT
    QTemporaryDir home;
    QSet<QString> visited;
    int animated = 0, stills = 0, videos = 0;
    QString output;

    void press(Window &window, const QJsonObject &w, const QString &destination, int depth) {
        auto &doc = window.doc;
        QVERIFY(!destination.isEmpty());
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
        auto canvas = window.findChild<Canvas *>("designCanvas");
        QVERIFY(canvas);
        const QPoint point(w["x"].toInt() + w["w"].toInt() / 2, w["y"].toInt() + w["h"].toInt() / 2);
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice(point));
        QTRY_COMPARE_WITH_TIMEOUT(doc.pageId(), destination, 4000);
        QCOMPARE(doc.stackDepth(), depth);
    }

    void visit(Window &window, int depth) {
        auto &doc = window.doc;
        const auto id = doc.pageId();
        QVERIFY(!visited.contains(id));
        visited.insert(id);
        QVERIFY(depth <= 4);
        QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
        QTRY_COMPARE(window.preview.frameContext()["page"].toString(), id);
        const auto image = window.preview.image();
        if (!output.isEmpty()) {
            QVERIFY(image.save(output + "/" + id + ".png"));
            if (id == "home")
                QVERIFY(window.grab().save(output + "/workspace.png"));
        }
        QList<QJsonObject> actions;
        int back = 0;
        for (auto value : doc.widgets()) {
            const auto w = value.toObject();
            if (w["action"] == "push")
                actions << w;
            if (w["action"] == "back")
                ++back;
        }
        QCOMPARE(back, depth == 1 ? 0 : 1);
        if (id == "overview") {
            QCOMPARE(depth, 2);
            QVERIFY(actions.isEmpty());
            const auto list = doc.widgetById("workList");
            const auto assets = doc.widgetById("assetList");
            const auto table = doc.widgetById("assetTable");
            QCOMPARE(list["type"].toString(), QString("list"));
            QCOMPARE(list["event"].toString(), QString("work_selected"));
            QCOMPARE(table["type"].toString(), QString("table"));
            const auto rows = table["text"].toString().split('\n');
            const auto items = assets["text"].toString().split('\n');
            QCOMPARE(assets["type"].toString(), QString("list"));
            QCOMPARE(assets["event"].toString(), QString("asset_selected"));
            QCOMPARE(rows.size(), 6);
            QCOMPARE(rows.first(), QString("类型\t作品数\t素材数"));
            if (output.isEmpty()) {
                QCOMPARE(list["text"].toString(), QString("01   示例"));
                QCOMPARE(items, QStringList({"01   示例 · 海报", "02   示例 · 动图"}));
                QCOMPARE(rows, QStringList({"类型\t作品数\t素材数", "海报\t1\t1", "壁纸\t0\t0", "动图\t1\t1",
                                            "视频\t0\t0", "合计\t1\t2"}));
            } else {
                QCOMPARE(list["text"].toString().split('\n').size(), 6);
                QCOMPARE(items.size(), 21);
                QVERIFY(items.first().startsWith("01   ") && items.last().startsWith("21   "));
                QCOMPARE(rows.last(), QString("合计\t6\t21"));
                auto *canvas = window.findChild<Canvas *>("designCanvas");
                QVERIFY(canvas);
                const QRect viewport(assets["x"].toInt(), assets["y"].toInt(), assets["w"].toInt(),
                                     assets["h"].toInt());
                const auto p = canvas->fromDevice(viewport.center());
                const int zoom = doc.zoom();
                auto wheel = [&](int dy) {
                    QWheelEvent e(p, canvas->mapToGlobal(p), {}, QPoint(0, dy), Qt::NoButton, Qt::NoModifier,
                                  Qt::NoScrollPhase, false);
                    QApplication::sendEvent(canvas, &e);
                };
                wheel(-120);
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.image().copy(viewport) != image.copy(viewport), 3000);
                const auto sidebar = image.rect().adjusted(viewport.right() + 1, 0, 0, 0);
                QCOMPARE(window.preview.image().copy(sidebar), image.copy(sidebar));
                wheel(120);
                QTRY_COMPARE_WITH_TIMEOUT(window.preview.image(), image, 3000);
                QCOMPARE(doc.zoom(), zoom);
                QCOMPARE(doc.pageId(), id);
            }
            return;
        }
        if (depth == 4) {
            QVERIFY(actions.isEmpty());
            const auto media = doc.widgetById("media");
            QCOMPARE(media["type"].toString(), QString("image"));
            if (!media["videoId"].toString().isEmpty()) {
                ++videos;
                const auto position = [&] {
                    return window.preview.frameContext().value("videoMs").toInteger(-1);
                };
                QTRY_VERIFY_WITH_TIMEOUT(position() > 400, 10000);
                if (doc.project()["example"] == "album") {
                    auto progress = window.findChild<QProgressBar *>("videoProgress");
                    QVERIFY(progress && !progress->isHidden());
                    QTRY_VERIFY_WITH_TIMEOUT(progress->value() > 400, 2000);
                    if (!output.isEmpty())
                        QVERIFY(window.grab().save(output + "/" + id + "-window.png"));
                }
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.image() != image, 5000);
                const auto beforePause = position();
                doc.pause();
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
                const auto paused = window.preview.image();
                QTest::qWait(220);
                QCOMPARE(window.preview.image(), paused);
                doc.run();
                QTRY_VERIFY_WITH_TIMEOUT(position() > beforePause + 100, 5000);
                QTRY_VERIFY_WITH_TIMEOUT(window.preview.image() != paused, 5000);
                if (!output.isEmpty())
                    QVERIFY(window.preview.image().save(output + "/" + id + "-play.png"));
                return;
            }
            if (media["frames"].toArray().isEmpty()) {
                ++stills;
                return;
            }
            ++animated;
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.image() != image, 4000);
            doc.pause();
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
            const auto paused = window.preview.image();
            QTest::qWait(media["frameMs"].toInt() + 60);
            QCOMPARE(window.preview.image(), paused);
            doc.run();
            QTRY_VERIFY_WITH_TIMEOUT(window.preview.ready(), 8000);
            return;
        }
        QVERIFY(!actions.isEmpty());
        for (const auto &action : actions) {
            press(window, action, action["target"].toString(), depth + 1);
            if (QTest::currentTestFailed())
                return;
            visit(window, depth + 1);
            if (QTest::currentTestFailed())
                return;
            press(window, doc.widgetById("header/back"), id, depth);
            if (QTest::currentTestFailed())
                return;
        }
    }
private slots:
    void initTestCase() {
        QVERIFY(home.isValid());
        QApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, home.path());
        QCoreApplication::setOrganizationName("StudioQA");
        QCoreApplication::setApplicationName("AlbumQA");
    }
    void invalidMovie() {
        QTemporaryDir input;
        QVERIFY(input.isValid());
        QFile file(input.filePath("作品-预告.mp4"));
        QVERIFY(file.open(QIODevice::WriteOnly));
        file.write("invalid");
        file.close();
        QString error;
        QVERIFY(mediaProject(input.path(), &error).isEmpty());
        QVERIFY(error.contains("作品-预告.mp4"));
    }
    void longAnimationSamplesOnlyNeededFrames() {
        QTemporaryDir input;
        QVERIFY(input.isValid());
        const auto path = input.filePath("示例-动图.gif");
        auto writeGif = [&](int count) {
            QFile gif(path);
            QVERIFY(gif.open(QIODevice::WriteOnly));
            gif.write(QByteArray::fromHex("47494638396101000100800000ff00000000ff"));
            for (int i = 0; i < count; ++i)
                gif.write(QByteArray::fromHex(i % 2 ? "21f904000a0000002c00000000010001000002024c0100"
                                                    : "21f904000a0000002c0000000001000100000202440100"));
            gif.write(";");
        };
        writeGif(172);
        QString error;
        auto project = mediaProject(input.path(), &error);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        Document doc;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QVERIFY(doc.switchPage("work1_group2_item1"));
        const auto image = doc.widgetById("media");
        QCOMPARE(image["frames"].toArray().size(), 31);
        QCOMPARE(image["frameMs"].toInt(), 538);
        QVERIFY(image["frames"].toArray().first() != image["pixels"]);
        writeGif(400);
        const auto replacement = imageReplacement(path, {20, 10}, &error);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(replacement["frames"].toArray().size(), 31);
        QCOMPARE(replacement["frameMs"].toInt(), 1250);
        writeGif(401);
        QVERIFY(mediaProject(input.path(), &error).isEmpty());
        QVERIFY2(error.contains("示例-动图.gif") && error.contains("401") && error.contains("400"),
                 qPrintable(error));
    }
    void importContinuesAfterMalformedAndUnreadableFiles() {
        QTemporaryDir input;
        QVERIFY(input.isValid());
        QImage photo(40, 25, QImage::Format_RGB32);
        photo.fill(Qt::blue);
        QVERIFY(photo.save(input.filePath("-无作品名.png")));
        QVERIFY(photo.save(input.filePath("无分隔符.png")));
        QVERIFY(photo.save(input.filePath("系列-.png")));
        QVERIFY(photo.save(input.filePath("系列-海报.png")));
        QVERIFY(QDir(input.path()).mkdir("子目录"));
        QFile corrupt(input.filePath("子目录/作品-损坏.png"));
        QVERIFY(corrupt.open(QIODevice::WriteOnly));
        corrupt.write("bad");
        corrupt.close();
        QString error;
        const auto project = mediaProject(input.path(), &error);
        QCOMPARE(project["pages"].toArray().size(), 5);
        QVERIFY2(error.contains("-无作品名.png") && error.contains("无分隔符.png") &&
                     error.contains("系列-.png") && error.contains("子目录/作品-损坏.png"),
                 qPrintable(error));
        QVERIFY(!error.contains("系列-海报.png"));
        QVERIFY(validate(project).isEmpty());
        QVERIFY(
            mediaProject(input.path(), &error, [](int i, int, const QString &) { return i < 2; }).isEmpty());
        QVERIFY(error.isEmpty());
    }
    void lastVideoReferenceIsUndoable() {
        auto project = exampleProject();
        const QJsonObject video{{"id", "movie"}, {"durationMs", 5000}, {"mp4", "AAAA"}};
        auto cover = makeWidget("movie", "image", {0, 0, 1, 1});
        cover["videoId"] = "movie";
        cover["pixels"] = "AAAA/w==";
        auto pages = project["pages"].toArray();
        for (int i = 0; i < pages.size(); ++i) {
            auto page = pages.at(i).toObject();
            page["widgets"] = QJsonArray{cover};
            pages[i] = page;
        }
        project["pages"] = pages;
        project["videos"] = QJsonArray{video};
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QVERIFY(doc.select("movie"));
        QVERIFY(doc.changeWidget({{"videoId", ""}, {"pixels", "/wAA/w=="}}));
        QCOMPARE(doc.project()["videos"], project["videos"]);
        QVERIFY(doc.switchPage("detail"));
        QVERIFY(doc.removePage());
        QVERIFY(doc.project()["videos"].toArray().isEmpty());
        QVERIFY(doc.resolvedProject()["videos"].toArray().isEmpty());
        doc.undo.undo();
        QCOMPARE(doc.project()["videos"], project["videos"]);
        QVERIFY(doc.select("movie"));
        QVERIFY(doc.changeWidget({{"videoId", ""}}));
        QVERIFY(doc.project()["videos"].toArray().isEmpty());
        doc.undo.undo();
        QCOMPARE(doc.project()["videos"], project["videos"]);
        doc.undo.redo();
        const auto saved = home.filePath("without-video.lvgs");
        QVERIFY2(doc.save(saved, &error), qPrintable(error));
        QVERIFY2(doc.open(saved, &error), qPrintable(error));
        QVERIFY(doc.project()["videos"].toArray().isEmpty());
    }
    void componentAndOverrideRetainIndependentVideos() {
        auto poster = makeWidget("art", "image", {0, 0, 1, 1});
        poster["pixels"] = "AAAA/w==";
        poster["videoId"] = "original";
        auto instance = makeWidget("card", "component", {0, 0, 10, 10});
        instance["componentId"] = "template";
        instance["overrides"] = QJsonObject{{"art", QJsonObject{{"videoId", "other"}}}};
        auto project = exampleProject();
        auto pages = project["pages"].toArray();
        auto first = pages.first().toObject();
        first["widgets"] = QJsonArray{instance};
        pages[0] = first;
        project["pages"] = pages;
        project["components"] =
            QJsonArray{QJsonObject{{"id", "template"}, {"name", "卡片"}, {"widgets", QJsonArray{poster}}}};
        project["videos"] = QJsonArray{QJsonObject{{"id", "original"}, {"durationMs", 400}, {"mp4", "AAAA"}},
                                       QJsonObject{{"id", "other"}, {"durationMs", 400}, {"mp4", "AAAB"}}};
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QVERIFY(doc.select("card/art"));
        QVERIFY(doc.clearOverride());
        QCOMPARE(doc.project()["videos"].toArray().size(), 1);
        QCOMPARE(doc.selectedWidget()["videoId"].toString(), QString("original"));
        doc.undo.undo();
        QCOMPARE(doc.project()["videos"].toArray().size(), 2);
        QVERIFY(doc.removePage());
        QCOMPARE(doc.project()["videos"].toArray().size(), 1);
        QVERIFY(doc.removeDefinition("template"));
        QVERIFY(doc.project()["videos"].toArray().isEmpty());
    }
    void optionIndexRange_data() {
        QTest::addColumn<QString>("kind");
        QTest::addColumn<int>("rowCount");
        QTest::newRow("list") << QString("list") << 128;
        QTest::newRow("dropdown") << QString("dropdown") << 64;
        QTest::newRow("roller") << QString("roller") << 64;
        QTest::newRow("tabview") << QString("tabview") << 16;
        QTest::newRow("tileview") << QString("tileview") << 16;
    }
    void optionIndexRange() {
        QFETCH(QString, kind);
        QFETCH(int, rowCount);
        Window window;
        auto &doc = window.doc;
        QVERIFY(doc.addWidget(kind));
        QStringList rows;
        for (int i = 0; i < rowCount; ++i)
            rows << QString::number(i);
        const int initial = rowCount / 2;
        QVERIFY(doc.changeWidget({{"text", rows.join('\n')}, {"value", initial}}));
        const auto before = doc.project();
        auto edit = window.findChild<QPushButton *>("editControl");
        QVERIFY(edit);
        int opened = -1, maximum = -1;
        QTimer::singleShot(0, &window, [&] {
            auto dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget());
            if (!dialog)
                return;
            auto index = dialog->findChild<QSpinBox *>("controlValue");
            auto buttons = dialog->findChild<QDialogButtonBox *>();
            if (index && buttons) {
                opened = index->value();
                maximum = index->maximum();
                index->setValue(rowCount - 1);
                for (auto button : buttons->buttons()) {
                    if (buttons->buttonRole(button) == QDialogButtonBox::AcceptRole) {
                        button->click();
                        break;
                    }
                }
            }
            if (dialog->isVisible())
                dialog->reject();
        });
        edit->click();
        QCOMPARE(opened, initial);
        QCOMPARE(maximum, rowCount - 1);
        QCOMPARE(doc.selectedWidget()["value"].toInt(), rowCount - 1);
        const auto after = doc.project();
        doc.undo.undo();
        QCOMPARE(doc.project(), before);
        doc.undo.redo();
        QCOMPARE(doc.project(), after);
        QVERIFY(!doc.changeWidget({{"value", rowCount}}));
        QCOMPARE(doc.project(), after);
    }
    void invalidControlSettingsStayEditable() {
        Window window;
        auto &doc = window.doc;
        QVERIFY(doc.addWidget("chart"));
        auto edit = window.findChild<QPushButton *>("editControl");
        QVERIFY(edit);
        const auto rev = doc.revision();
        bool retained = false;
        QTimer::singleShot(0, &window, [&] {
            auto dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget());
            if (!dialog)
                return;
            auto text = dialog->findChild<QPlainTextEdit *>("itemsText");
            auto buttons = dialog->findChild<QDialogButtonBox *>();
            auto issue = dialog->findChild<QLabel *>("settingsError");
            if (!text || !buttons || !issue) {
                dialog->reject();
                return;
            }
            auto apply = buttons->buttons().first();
            for (auto b : buttons->buttons())
                if (buttons->buttonRole(b) == QDialogButtonBox::AcceptRole)
                    apply = b;
            text->setPlainText("30,201,10");
            apply->click();
            retained = dialog->isVisible() && issue->isVisible() && !issue->text().isEmpty() &&
                       text->toPlainText() == "30,201,10" && doc.revision() == rev;
            text->setPlainText("30,21,10");
            apply->click();
            if (dialog->isVisible()) {
                retained = false;
                dialog->reject();
            }
        });
        edit->click();
        QVERIFY(retained);
        QCOMPARE(doc.revision(), rev + 1);
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("30,21,10"));
    }
    void importedAlbumNeedsSave() {
        QTemporaryDir input;
        QVERIFY(input.isValid());
        QImage photo(110, 160, QImage::Format_RGB32);
        photo.fill(QColor("#365888"));
        QVERIFY(photo.save(input.filePath("示例-海报.jpg")));
        Window window;
        window.show();
        auto &doc = window.doc;
        auto action = [&](const QString &title) -> QAction * {
            for (auto item : window.findChildren<QAction *>())
                if (item->text() == title)
                    return item;
            return nullptr;
        };
        auto create = action("从素材目录创建四级影集…"), fresh = action("新建");
        QVERIFY(create && fresh);
        auto importAlbum = [&] {
            QTimer::singleShot(0, &window, [&] {
                auto picker = qobject_cast<QFileDialog *>(QApplication::activeModalWidget());
                if (!picker)
                    return;
                picker->setDirectory(input.path());
                picker->QDialog::accept();
            });
            create->trigger();
        };
        auto answer = [&](QMessageBox::StandardButton choice) {
            QTimer::singleShot(0, &window, [choice] {
                auto box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                if (!box)
                    return;
                if (auto button = box->button(choice))
                    button->click();
                else
                    box->reject();
            });
        };
        const auto path = home.filePath("saved.lvgs");
        QString error;
        QVERIFY(doc.save(path, &error));
        importAlbum();
        QVERIFY(doc.project()["example"] == "album");
        QVERIFY(doc.path().isEmpty() && doc.dirty() && !doc.undo.canUndo());
        QVERIFY(window.windowTitle().startsWith("* "));
        const auto album = doc.project();
        answer(QMessageBox::Cancel);
        QVERIFY(!window.close());
        answer(QMessageBox::Cancel);
        fresh->trigger();
        QCOMPARE(doc.project(), album);
        answer(QMessageBox::Cancel);
        QVERIFY(!window.openPath(path));
        QCOMPARE(doc.project(), album);
        answer(QMessageBox::Discard);
        fresh->trigger();
        QVERIFY(!doc.dirty());
        importAlbum();
        QVERIFY(doc.addPage());
        doc.undo.undo();
        QVERIFY(doc.dirty() && !doc.undo.canUndo());
        QVERIFY(!doc.save(home.filePath("missing/no.lvgs"), &error));
        QVERIFY(doc.dirty());
        QVERIFY2(doc.save(home.filePath("album.lvgs"), &error), qPrintable(error));
        QVERIFY(!doc.dirty());
        doc.undo.redo();
        QVERIFY(doc.dirty());
        doc.undo.undo();
        QVERIFY(!doc.dirty());
        QVERIFY(window.openPath(path));
        QVERIFY(!doc.dirty());
    }
    void playbackRate() {
        const auto path = qEnvironmentVariable("STUDIO_ALBUM");
        if (path.isEmpty() || !qEnvironmentVariableIsSet("STUDIO_PROFILE_PLAYBACK"))
            QSKIP("Set STUDIO_ALBUM and STUDIO_PROFILE_PLAYBACK to time all local MP4 clips.");
        Window window;
        window.resize(1350, 810);
        window.show();
        auto &doc = window.doc;
        auto &preview = window.preview;
        QString error;
        QVERIFY2(doc.open(path, &error), qPrintable(error));
        doc.setZoom(100);
        for (auto version : QStringList{"8.4.0", "9.5.0"}) {
            if (doc.version() != version)
                QVERIFY(doc.changeProject({{"lvgl", version}}));
            int movies = 0;
            for (auto value : doc.project()["pages"].toArray()) {
                const auto page = value.toObject();
                bool movie = false;
                for (auto w : page["widgets"].toArray())
                    if (!w.toObject().value("videoId").toString().isEmpty())
                        movie = true;
                if (!movie)
                    continue;
                ++movies;
                const auto id = page["id"].toString();
                QVERIFY(doc.switchPage(id));
                doc.run();
                const auto time = [&] {
                    auto ctx = preview.frameContext();
                    return ctx["page"] == id ? ctx["videoMs"].toInt(-1) : -1;
                };
                QTRY_VERIFY_WITH_TIMEOUT(time() >= 400, 12000);
                // Count only native responses with a new media timestamp.
                // Use the normal event loop rather than QtTest's polling sleep.
                QEventLoop loop;
                QList<qint64> gaps;
                QElapsedTimer clock;
                clock.start();
                int lastPosition = time();
                qint64 last = 0;
                connect(&preview, &Preview::presented, &loop, [&] {
                    const auto position = time();
                    if (position < 0 || position == lastPosition)
                        return;
                    const auto now = clock.nsecsElapsed();
                    if (last)
                        gaps << now - last;
                    last = now;
                    lastPosition = position;
                });
                QTimer::singleShot(3000, &loop, &QEventLoop::quit);
                loop.exec();
                QVERIFY(!gaps.isEmpty());
                qint64 sum = 0;
                for (auto ns : gaps)
                    sum += ns;
                std::sort(gaps.begin(), gaps.end());
                qInfo() << version << id << gaps.size() << "intervals, fps" << 1e9 * gaps.size() / sum
                        << "P95 ms" << gaps[(gaps.size() * 95 - 1) / 100] / 1e6;
                doc.stop(false);
            }
            QCOMPARE(movies, 3);
        }
    }
    void navigation_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }
    void navigation() {
        QFETCH(QString, version);
        visited.clear();
        stills = animated = videos = 0;
        output.clear();
        Window window;
        window.resize(1350, 810);
        window.show();
        auto &doc = window.doc;
        QSignalSpy faults(&window.preview, &Preview::fault);
        QString error;
        const auto path = qEnvironmentVariable("STUDIO_ALBUM");
        if (path.isEmpty()) {
            // Deterministic offline fixture. No private source images in the tests.
            QTemporaryDir input;
            QVERIFY(input.isValid());
            QImage photo(110, 160, QImage::Format_RGB32);
            photo.fill(QColor("#365888"));
            const auto jpg = input.filePath("示例-海报.jpg");
            QVERIFY(photo.save(jpg));
            QFile gif(input.filePath("示例-动图.gif"));
            QVERIFY(gif.open(QIODevice::WriteOnly));
            const auto raw = QByteArray::fromHex("47494638396101000100800000ff00000000ff"
                                                 "21f904000a0000002c0000000001000100000202440100"
                                                 "21f904000a0000002c00000000010001000002024c01003b");
            QCOMPARE(gif.write(raw), raw.size());
            gif.close();
            auto data = mediaProject(input.path(), &error);
            QVERIFY2(!data.isEmpty(), qPrintable(error));
            auto dark = albumForAppearance(data, true);
            QCOMPARE(albumForAppearance(data, false), data);
            QVERIFY(dark["pages"].toArray().first().toObject()["bg"] !=
                    data["pages"].toArray().first().toObject()["bg"]);
            QVERIFY(doc.load(dark, &error));
            QVERIFY(doc.load(data, &error));
            auto replacement = imageReplacement(gif.fileName(), {20, 12}, &error);
            QCOMPARE(replacement.value("frames").toArray().size(), 1);
            QCOMPARE(replacement.value("frameMs").toInt(), 100);
            replacement = imageReplacement(jpg, {20, 12}, &error);
            QCOMPARE(replacement.value("frameMs").toInt(), 0);
            QVERIFY(replacement.value("frames").toArray().isEmpty());
            QVERIFY(mediaProject(input.path(), &error, [](int, int, const QString &) {
                        return false;
                    }).isEmpty());
            QVERIFY(error.isEmpty());
        } else {
            QVERIFY2(doc.open(path, &error), qPrintable(error));
            if (version == "8.4.0") {
                window.findChild<QAction *>("appearance_dark")->trigger();
                QVERIFY2(doc.load(albumForAppearance(doc.project(), true), &error), qPrintable(error));
            } else
                window.findChild<QAction *>("appearance_light")->trigger();
            output = QCoreApplication::applicationDirPath() + "/evidence/album-" + version;
            QVERIFY(QDir().mkpath(output));
        }
        if (doc.version() != version)
            QVERIFY(doc.changeProject({{"lvgl", version}}));
        doc.setZoom(qMin(200, 64000 / doc.size().width()));
        auto original = doc.project();
        doc.run();
        visit(window, 1);
        if (QTest::currentTestFailed())
            return;
        QCOMPARE(doc.stackDepth(), 1);
        QCOMPARE(visited.size(), original["pages"].toArray().size());
        if (path.isEmpty())
            QVERIFY(visited.contains("overview"));
        QVERIFY(window.findChild<QProgressBar *>("videoProgress")->isHidden());
        QCOMPARE(stills, path.isEmpty() ? 1 : 10);
        QCOMPARE(animated, path.isEmpty() ? 1 : 8);
        QCOMPARE(videos, original.value("videos").toArray().size());
        if (!path.isEmpty() && videos) {
            QCOMPARE(videos, 3);
            QCOMPARE(visited.size(), visited.contains("overview") ? 39 : 38);
        }
        doc.stop(false);
        QCOMPARE(doc.pageId(), QString("home"));
        QVERIFY(doc.project() == original);
        QCOMPARE(faults.size(), 0);
        qInfo() << "Visited" << visited.size() << "pages," << stills << "stills," << animated << "animations,"
                << videos << "videos";
    }
};
QTEST_MAIN(AlbumTests)
#include "album_tests.moc"
