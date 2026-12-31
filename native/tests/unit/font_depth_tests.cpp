#include "window.h"
#include "catalog.h"
#include "exporter.h"
#include "resource_estimate.h"
#include <QApplication>
#include <QDialog>
#include <QDialogButtonBox>
#include <QDir>
#include <QFile>
#include <QSettings>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <functional>

// Glyphs with 4 bits a pixel ("fontBpp": 4): the editor's two places to
// choose it, the Flash estimate, and the page-by-page verification.
using namespace studio;
class FontDepthTests : public QObject {
    Q_OBJECT
    QTemporaryDir home;

    // The frame the verification compares the first page with: the preview
    // of the paused snapshot.
    static QImage reference(const QJsonObject &project) {
        Document source;
        if (!source.load(project))
            return {};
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
    // The bytes of all glyphs in the font files of an export.
    static qint64 storedGlyphBytes(const QJsonObject &project, const QString &dir, int *files) {
        QString error;
        if (!exportFirmware(project, dir, &error)) {
            qWarning().noquote() << error;
            return -1;
        }
        qint64 bytes = 0;
        const QDir fonts(dir + "/firmware/assets/fonts");
        const auto names = fonts.entryList({"studio_font_*.c"}, QDir::Files);
        for (const auto &name : names) {
            QFile file(fonts.filePath(name));
            if (!file.open(QIODevice::ReadOnly))
                return -1;
            bytes += file.readAll().count("0x"); // only the pixels are written in hexadecimal
        }
        *files = int(names.size());
        return bytes;
    }
private slots:
    void initTestCase() {
        QVERIFY(home.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, home.path());
        QCoreApplication::setOrganizationName("Test");
        QCoreApplication::setApplicationName("StudioFontDepth");
    }
    void compressionInspector() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.select({}));
        auto *box = window.findChild<QComboBox *>("imageCompression");
        QVERIFY(box && !box->isEnabled());
        QVERIFY(doc.changeProject({{"imageAccess", "read"}}));
        const auto before = doc.project();
        QVERIFY(box->isEnabled());
        box->setCurrentIndex(box->findData("lz4"));
        emit box->activated(box->currentIndex());
        const auto after = doc.project();
        QCOMPARE(after["imageCompression"].toString(), "lz4");
        doc.undo.undo();
        QCOMPARE(doc.project(), before);
        QCOMPARE(box->currentData().toString(), "none");
        doc.undo.redo();
        QCOMPARE(doc.project(), after);
        QCOMPARE(box->currentData().toString(), "lz4");
        box->setCurrentIndex(box->findData("none"));
        emit box->activated(box->currentIndex());
        QCOMPARE(doc.project(), before);
    }

    void pageInspector() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.select({}));
        auto pane = window.findChild<QWidget *>("pageInspector");
        QVERIFY(pane && pane->isVisible());
        auto depth = pane->findChild<QComboBox *>("fontBpp");
        QVERIFY(depth && depth->isVisible());
        QCOMPARE(depth->count(), 2);
        QCOMPARE(depth->itemText(0), QString("8 位（256 级）"));
        QCOMPARE(depth->itemText(1), QString("4 位（16 级，字库约减半）"));
        bool labelled = false;
        for (const auto label : pane->findChildren<QLabel *>())
            labelled |= label->text() == "字库灰度" && label->isVisible();
        QVERIFY(labelled);
        // A project says nothing: 8 bits, and choosing them again is no edit.
        const auto initial = doc.project();
        QVERIFY(!initial.contains("fontBpp"));
        QCOMPARE(depth->currentData().toString(), QString("8"));
        emit depth->activated(depth->currentIndex());
        QVERIFY(!doc.dirty() && doc.project() == initial);
        depth->setCurrentIndex(depth->findData("4"));
        emit depth->activated(depth->currentIndex());
        QVERIFY(doc.project()["fontBpp"].isDouble());
        QCOMPARE(doc.project()["fontBpp"].toInt(), 4);
        QVERIFY(doc.dirty());
        // Saved and opened again.
        QString error;
        const auto file = home.filePath("depth.lvgs");
        QVERIFY2(doc.save(file, &error), qPrintable(error));
        {
            Window second;
            second.show();
            QVERIFY(second.openPath(file));
            QCOMPARE(second.doc.project()["fontBpp"].toInt(), 4);
            QVERIFY(second.doc.select({}));
            auto shown = second.findChild<QComboBox *>("fontBpp");
            QVERIFY(shown);
            QCOMPARE(shown->currentData().toString(), QString("4"));
        }
        // Undo and redo, and the combo box follows.
        doc.undo.undo();
        QCOMPARE(doc.project(), initial);
        QCOMPARE(depth->currentData().toString(), QString("8"));
        doc.undo.redo();
        QCOMPARE(doc.project()["fontBpp"].toInt(), 4);
        QCOMPARE(depth->currentData().toString(), QString("4"));
        // The default is not stored.
        depth->setCurrentIndex(depth->findData("8"));
        emit depth->activated(depth->currentIndex());
        QCOMPARE(doc.project(), initial);
        // A file may say 8. What is neither 4 nor 8 is refused.
        QVERIFY(doc.changeProject({{"fontBpp", 8}}));
        QCOMPARE(depth->currentData().toString(), QString("8"));
        QVERIFY(doc.changeProject({{"fontBpp", 4}}));
        QCOMPARE(depth->currentData().toString(), QString("4"));
        for (const QJsonValue &bad :
             {QJsonValue(2), QJsonValue(16), QJsonValue(4.5), QJsonValue("4"), QJsonValue(true)}) {
            QVERIFY(!doc.changeProject({{"fontBpp", bad}}));
            QCOMPARE(doc.project()["fontBpp"].toInt(), 4);
            auto wrong = exampleProject();
            wrong["fontBpp"] = bad;
            Document other;
            error.clear();
            QVERIFY(!other.load(wrong, &error));
            QVERIFY2(error.contains("fontBpp"), qPrintable(error));
        }
    }
    void targetsDialog() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto manage = window.findChild<QPushButton *>("manageTargets");
        QVERIFY(manage);
        QString problem;
        bool accepted = false;
        // The dialog is modal: drive it from its own event loop.
        auto dialogDo = [&](std::function<void(QTableWidget *, QPushButton *)> act) {
            bool reached = false;
            QTimer::singleShot(0, &window, [&] {
                auto dialog = window.findChild<QDialog *>("targets");
                QVERIFY(dialog);
                auto table = dialog->findChild<QTableWidget *>("targetTable");
                auto add = dialog->findChild<QPushButton *>("addTarget");
                auto buttons = dialog->findChild<QDialogButtonBox *>();
                auto label = dialog->findChild<QLabel *>("targetProblem");
                if (table && add && buttons && label) {
                    act(table, add);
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
        const int column = 9; // after the nine columns the dialog had
        auto box = [](QTableWidget *table, int row) {
            return qobject_cast<QComboBox *>(table->cellWidget(row, column));
        };
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *add) {
            QCOMPARE(table->columnCount(), column + 2);
            QCOMPARE(table->horizontalHeaderItem(column + 1)->text(), QString("图片压缩"));
            QCOMPARE(table->horizontalHeaderItem(column)->text(), QString("字库灰度"));
            QVERIFY(!table->horizontalHeaderItem(column)->toolTip().isEmpty());
            for (const auto name : {"fine", "half", "same"}) {
                add->click();
                table->item(table->rowCount() - 1, 0)->setText(name);
            }
            QVERIFY(box(table, 0) && box(table, 0)->count() == 3);
            auto *compression = qobject_cast<QComboBox *>(table->cellWidget(0, column + 1));
            QVERIFY(compression && compression->count() == 3);
            QCOMPARE(compression->currentText(), QString("跟随工程"));
            QCOMPARE(compression->itemData(2).toString(), QString("lz4"));
            QCOMPARE(box(table, 0)->currentText(), QString("跟随工程"));
            box(table, 0)->setCurrentIndex(box(table, 0)->findData("8"));
            box(table, 1)->setCurrentIndex(box(table, 1)->findData("4"));
        }));
        QVERIFY2(accepted, qPrintable(problem));
        // Numbers, as in the project. A row that follows the project has no key.
        const QJsonArray expected{QJsonObject{{"name", "fine"}, {"fontBpp", 8}},
                                  QJsonObject{{"name", "half"}, {"fontBpp", 4}},
                                  QJsonObject{{"name", "same"}}};
        QCOMPARE(doc.project()["targets"].toArray(), expected);
        QCOMPARE(targetProject(doc.project(), "half")["fontBpp"].toInt(), 4);
        QVERIFY(!targetProject(doc.project(), "same").contains("fontBpp"));
        const auto stored = doc.project();
        // Opened again, the dialog shows what was stored, and applying it changes nothing.
        const int steps = doc.undo.count();
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *) {
            QCOMPARE(table->rowCount(), 3);
            QCOMPARE(box(table, 0)->currentData().toString(), QString("8"));
            QCOMPARE(box(table, 1)->currentData().toString(), QString("4"));
            QCOMPARE(box(table, 2)->currentData().toString(), QString());
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(doc.project(), stored);
        QCOMPARE(doc.undo.count(), steps);
        // Saved and opened again.
        QString error;
        const auto file = home.filePath("targets.lvgs");
        QVERIFY2(doc.save(file, &error), qPrintable(error));
        Document other;
        QVERIFY2(other.open(file, &error), qPrintable(error));
        QCOMPARE(other.project()["targets"].toArray(), expected);
        // Undo and redo.
        doc.undo.undo();
        QVERIFY(!doc.project().contains("targets"));
        doc.undo.redo();
        QCOMPARE(doc.project(), stored);
        // Back to the project's choice: the key goes.
        QVERIFY(dialogDo([&](QTableWidget *table, QPushButton *) {
            box(table, 1)->setCurrentIndex(box(table, 1)->findData(""));
        }));
        QVERIFY2(accepted, qPrintable(problem));
        QCOMPARE(doc.project()["targets"].toArray().at(1).toObject(), QJsonObject({{"name", "half"}}));
        // Each target is exported with its own glyphs.
        QVERIFY(doc.changeProject({{"fontBpp", 4}}));
        QTemporaryDir out;
        QVERIFY2(studio::exportTargets(doc.project(), out.path(), &error), qPrintable(error));
        const auto switches = [&](const QString &name) {
            QFile file(out.filePath(name + "/firmware/core/studio_features.h"));
            return file.open(QIODevice::ReadOnly) ? file.readAll()
                                                  : QByteArray("unreadable STUDIO_GLYPH_BITS");
        };
        QVERIFY(!switches("fine").contains("STUDIO_GLYPH_BITS"));
        QVERIFY(switches("half").contains("#define STUDIO_GLYPH_BITS 4\n"));
        QVERIFY(switches("same").contains("#define STUDIO_GLYPH_BITS 4\n"));
    }
    void flashEstimate_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }
    // The estimate follows the bytes the export writes, as it does at 8 bits.
    void flashEstimate() {
        QFETCH(QString, version);
        auto project = galleryProject();
        project["lvgl"] = version;
        QString error;
        QTemporaryDir out;
        FlashEstimator estimator;
        const auto plain = estimator.estimate(resolveProject(project, &error));
        QVERIFY2(plain.error.isEmpty() && error.isEmpty(), qPrintable(plain.error + error));
        int files8 = 0, files4 = 0;
        const auto stored8 = storedGlyphBytes(project, out.filePath("plain"), &files8);
        project["fontBpp"] = 4;
        // The same estimator: what it remembers of a glyph serves both depths.
        const auto half = estimator.estimate(resolveProject(project, &error));
        QVERIFY2(half.error.isEmpty() && error.isEmpty(), qPrintable(half.error + error));
        const auto stored4 = storedGlyphBytes(project, out.filePath("half"), &files4);
        QVERIFY(stored8 > 4000 && stored4 > 0 && files8 > 1 && files4 == files8);
        // About half, rounded up glyph by glyph.
        QVERIFY(stored4 * 2 >= stored8 && stored4 * 2 < stored8 + stored8 / 20);
        QCOMPARE(plain.fonts - half.fonts, stored8 - stored4);
        QCOMPARE(half.fonts - stored4, plain.fonts - stored8); // the tables are the same
        QCOMPARE(half.code - plain.code, qint64(version == "8.4.0" ? 0 : 72));
        QCOMPARE(half.images + half.animations + half.metadata,
                 plain.images + plain.animations + plain.metadata);
        QCOMPARE(FlashEstimator().estimate(resolveProject(project, &error)).fonts, half.fonts);
        QVERIFY(half.note.contains("4 位") && plain.note.contains("A8") && !plain.note.contains("4 位"));
        int rows = 0;
        QCOMPARE(half.assets.size(), plain.assets.size());
        for (int i = 0; i < half.assets.size(); ++i) {
            if (!half.assets.at(i).name.startsWith("字体"))
                continue;
            ++rows;
            QVERIFY(half.assets.at(i).detail.contains("（4 位灰度）"));
            QVERIFY(!plain.assets.at(i).detail.contains("4 位"));
            QVERIFY(half.assets.at(i).bytes < plain.assets.at(i).bytes);
        }
        QCOMPARE(rows, files4);
        // Saying 8 is the estimate of a project that says nothing.
        project["fontBpp"] = 8;
        const auto stated = estimator.estimate(resolveProject(project, &error));
        QCOMPARE(stated.total(), plain.total());
        QCOMPARE(stated.note, plain.note);
    }
    void verification_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }
    // Every page of the control gallery with 4-bit glyphs: the compiled export
    // and the preview give the same pixels.
    void verification() {
        QFETCH(QString, version);
        auto project = galleryProject();
        project["lvgl"] = version;
        project["fontBpp"] = 4;
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        verifier.start(doc);
        QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 120000);
        const auto result = results.takeFirst();
        QVERIFY2(result.at(0).toBool(), qPrintable(result.at(1).toString()));
        QVERIFY(result.at(1).toString().contains("全部 4 页"));
        // That would not pass if the preview left the glyphs at 256 levels:
        // the frame it compares with differs from the one of an 8-bit project.
        const auto half = reference(project);
        project.remove("fontBpp");
        const auto full = reference(project);
        QVERIFY(!half.isNull() && !full.isNull());
        QCOMPARE(half.size(), doc.size());
        project["fontBpp"] = 4;
        QCOMPARE(reference(project), half); // the preview is repeatable
        QVERIFY(half != full);
        const QByteArray firmware(reinterpret_cast<const char *>(half.constBits()), half.sizeInBytes());
        QVERIFY(Verifier::compare(half, firmware, doc).isEmpty());
        const auto difference = Verifier::compare(full, firmware, doc);
        QVERIFY2(difference.contains("个像素不同"), qPrintable(difference));
    }
};
QTEST_MAIN(FontDepthTests)
#include "font_depth_tests.moc"
