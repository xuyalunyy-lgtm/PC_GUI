#include "document.h"
#include "draft_store.h"
#include "logging.h"
#include "project_store.h"

#include <QFile>
#include <QProcess>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <cstdlib>

using namespace studio;

namespace {
QStringList snapshots(const QString &directory) {
    return QDir(directory).entryList({"*.lvgs"}, QDir::Files);
}
} // namespace

class RecoveryTests : public QObject {
    Q_OBJECT
private slots:
    void interruptedWriter() {
        // Spawned only by recoverAfterProcessExit. Leave the lease on disk
        // as it would be after process termination, without killing a GUI.
        const auto path = qEnvironmentVariable("STUDIO_RECOVERY_TEST_DIR");
        if (path.isEmpty())
            return;
        Document doc;
        DraftStore store(doc, path);
        QSignalSpy saved(&store, &DraftStore::saved);
        QVERIFY(doc.addPage());
        store.saveNow();
        QTRY_COMPARE(saved.size(), 1);
        std::_Exit(0);
    }

    void recoverAfterProcessExit() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        QProcess child;
        auto env = QProcessEnvironment::systemEnvironment();
        env.insert("STUDIO_RECOVERY_TEST_DIR", dir.path());
        child.setProcessEnvironment(env);
        child.start(QCoreApplication::applicationFilePath(), {"interruptedWriter"});
        QVERIFY(child.waitForFinished(20000));
        QCOMPARE(child.exitStatus(), QProcess::NormalExit);
        QCOMPARE(child.exitCode(), 0);
        QCOMPARE(QDir(dir.path()).entryList({"*.lock"}, QDir::Files).size(), 1);
        Document doc;
        const auto before = doc.project().value("pages").toArray().size();
        DraftStore recovery(doc, dir.path());
        const auto files = recovery.available();
        QCOMPARE(files.size(), 1);
        QString error;
        QVERIFY2(recovery.recover(files.first().fileName(), &error), qPrintable(error));
        QCOMPARE(doc.project().value("pages").toArray().size(), before + 1);
        QVERIFY(doc.path().isEmpty());
        QVERIFY(doc.dirty());
    }

    void multipleLeasesAndOriginal() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto root = dir.filePath("recovery");
        const auto path = dir.filePath("原始 工程.lvgs");
        QString error, firstName, secondName;
        QJsonObject firstProject, original;
        Document current;
        DraftStore recovery(current, root);
        {
            Document first, second;
            DraftStore a(first, root), b(second, root);
            QVERIFY(first.save(path, &error));
            original = first.project();
            QVERIFY(second.open(path, &error));
            QSignalSpy saved(&a, &DraftStore::saved);
            QSignalSpy alsoSaved(&b, &DraftStore::saved);
            QVERIFY(first.addPage());
            firstProject = first.project();
            a.saveNow();
            QTRY_COMPARE(saved.size(), 1);
            QCOMPARE(snapshots(root).size(), 1);
            firstName = snapshots(root).first();
            second.undo.resetClean(); // A new unsaved import has no undo entries.
            QTRY_COMPARE(alsoSaved.size(), 1);
            auto names = snapshots(root);
            QCOMPARE(names.size(), 2);
            names.removeAll(firstName);
            secondName = names.first();
            QVERIFY(recovery.available().isEmpty());
            QVERIFY(!recovery.remove(firstName, &error));
            QVERIFY(!recovery.recover(secondName, &error));
        }
        QCOMPARE(recovery.available().size(), 2);
        QVERIFY(recovery.recover(firstName, &error));
        QCOMPARE(current.project(), firstProject);
        QVERIFY(current.dirty() && current.path().isEmpty());
        QVERIFY(!recovery.recover(secondName, &error));
        QCOMPARE(current.project(), firstProject);
        QCOMPARE(snapshots(root).size(), 2);
        QVERIFY(!current.save(dir.filePath("不存在/失败.lvgs"), &error));
        QCOMPARE(snapshots(root).size(), 2);
        QVERIFY(current.save(dir.filePath("恢复副本.lvgs"), &error));
        QTRY_COMPARE(snapshots(root), QStringList{secondName});
        Document check;
        QVERIFY(check.open(path, &error));
        QCOMPARE(check.project(), original);
        QVERIFY(recovery.recover(secondName, &error));
        QCOMPARE(current.project(), original);
        QVERIFY(current.dirty() && current.path().isEmpty());
    }

    void failedRecoveryPreservesWork() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto name = QString(32, 'a') + "-broken.lvgs";
        QFile corrupt(dir.filePath(name));
        QVERIFY(corrupt.open(QIODevice::WriteOnly));
        corrupt.write("incomplete");
        corrupt.close();
        QString error;
        Document doc;
        DraftStore recovery(doc, dir.path());
        QVERIFY(doc.addPage());
        auto before = doc.project();
        QVERIFY(!recovery.recover(name, &error, true));
        QVERIFY(doc.dirty());
        QCOMPARE(doc.project(), before);
        QVERIFY(!recovery.remove("../" + name, &error));
        QVERIFY(!recovery.remove(corrupt.fileName(), &error));
        QVERIFY(recovery.ownsPath(corrupt.fileName()));
        QVERIFY(corrupt.exists());
        QVERIFY(recovery.remove(name, &error));
        QVERIFY(!corrupt.exists());
    }

    void coalescingAndCleanDuringWrite() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        Document doc;
        {
            DraftStore recovery(doc, dir.path());
            QSignalSpy saved(&recovery, &DraftStore::saved);
            for (int i = 0; i < 3; ++i) {
                QVERIFY(doc.addPage());
                recovery.saveNow();
            }
            QTRY_COMPARE(saved.size(), 2);
            QCOMPARE(snapshots(dir.path()).size(), 1);
            QJsonObject latest;
            QString error;
            QVERIFY(readProjectFile(dir.filePath(snapshots(dir.path()).first()), latest, &error));
            QCOMPARE(latest, doc.project());
            QVERIFY(doc.addPage());
            recovery.saveNow();
            doc.undo.setIndex(0);
            QVERIFY(!doc.dirty());
            QVERIFY(doc.addPage());
            recovery.saveNow();
            QVERIFY(doc.load(exampleProject(), &error));
        }
        QVERIFY(snapshots(dir.path()).isEmpty());
    }

    void retryWithoutFurtherEdits() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto root = dir.filePath("blocked");
        QFile blocker(root);
        QVERIFY(blocker.open(QIODevice::WriteOnly));
        blocker.close();
        Document doc;
        DraftStore recovery(doc, root);
        QSignalSpy failed(&recovery, &DraftStore::failed);
        QSignalSpy saved(&recovery, &DraftStore::saved);
        QVERIFY(doc.addPage());
        recovery.saveNow();
        QCOMPARE(failed.size(), 1);
        QVERIFY(blocker.remove());
        QTRY_COMPARE_WITH_TIMEOUT(saved.size(), 1, 9000);
        QVERIFY(doc.dirty());
        recovery.discard();
        QTRY_VERIFY(snapshots(root).isEmpty());
    }

    void boundedLogs() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto log = dir.filePath("studio.log");
        installLogging(dir.path());
        struct Cleanup {
            ~Cleanup() { stopLogging(); }
        } cleanup;
        for (int i = 0; i < 3; ++i) {
            QFile full(log);
            QVERIFY(full.open(QIODevice::WriteOnly));
            QVERIFY(full.resize(2 * 1024 * 1024));
            full.close();
            qInfo("rotation %d", i);
        }
        QCOMPARE(QDir(dir.path()).entryList({"studio.log*"}, QDir::Files).size(), 3);
        QFile latest(log);
        QVERIFY(latest.open(QIODevice::ReadOnly));
        QVERIFY(latest.readAll().contains("rotation 2"));
    }
};

QTEST_GUILESS_MAIN(RecoveryTests)
#include "recovery_tests.moc"
