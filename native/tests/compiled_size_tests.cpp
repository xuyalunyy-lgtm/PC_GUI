#include "firmware_build.h"
#include "verifier.h"
#include <QFile>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QtEndian>
#include <algorithm>

using namespace studio;

class CompiledSizeTests : public QObject {
    Q_OBJECT

    static QByteArray module()
    {
        constexpr int header = 20, entry = 40, payload = header + 5 * entry;
        QByteArray bytes(payload + 128, '\0');
        qToLittleEndian<quint16>(0x8664, bytes.data());
        qToLittleEndian<quint16>(5, bytes.data() + 2);
        const auto section = [&](int i, QByteArray name, quint32 size, quint32 offset) {
            auto *p = bytes.data() + header + i * entry;
            std::copy(name.cbegin(), name.cend(), p);
            qToLittleEndian(size, p + 16);
            qToLittleEndian(offset, p + 20);
        };
        section(0, ".rdata$z", 16, payload);
        section(1, ".bss", 4096, 0);
        section(2, ".data", 16, payload + 16);
        section(3, ".text", 32, payload + 32);
        section(4, ".rdata", 64, payload + 64);
        return bytes;
    }

private slots:
    void sections()
    {
        QTemporaryDir work;
        QVERIFY(work.isValid());
        QFile file(work.filePath("studio_ui.o"));
        auto read = [&](const QByteArray &bytes) {
            if(!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size())
                return CompiledSize{};
            file.close();
            return compiledModuleSize(file.fileName());
        };
        const auto absent = compiledModuleSize(file.fileName());
        QCOMPARE(absent.flash, -1);
        QCOMPARE(absent.staticRam, -1);
        QVERIFY(!absent.message.isEmpty());
        const auto good = read(module());
        QCOMPARE(good.flash, 32 + 64 + 16);
        QCOMPARE(good.staticRam, 4096 + 16);
        auto unknown = module();
        unknown[1] = '\0';
        auto duplicate = module();
        duplicate.replace(20, 8, QByteArray(".text\0\0\0", 8));
        for (const auto &bytes : {unknown, duplicate, module().left(17), module().left(80),
                                  module().chopped(1)}) {
            const auto skipped = read(bytes);
            QCOMPARE(skipped.flash, -1);
            QCOMPARE(skipped.staticRam, -1);
            QVERIFY(!skipped.message.isEmpty());
        }
    }

    void verification_data()
    {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }

    void verification()
    {
        QFETCH(QString, version);
        Document doc;
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        QSignalSpy measured(&verifier, &Verifier::compiledSize);
        if (doc.version() != version) QVERIFY(doc.changeProject({{"lvgl", version}}));
        QVERIFY(doc.select("title"));
        QVERIFY(doc.changeWidget({{"text", "原始标题"}}));
        doc.undo.undo();
        doc.undo.redo();
        const auto revision = doc.revision();
        QVERIFY(revision != doc.verificationSnapshot()->revision());
        doc.setSample({58, true, false});
        doc.setZoom(125);
        QVERIFY(doc.switchPage("detail"));
        QCOMPARE(doc.revision(), revision);
        QCOMPARE(measured.size(), 0);

        verifier.start(doc);
        verifier.cancel();
        QCOMPARE(results.size(), 1);
        QVERIFY(!results.takeFirst()[0].toBool());
        QCOMPARE(measured.size(), 1);
        const auto skipped = measured.takeFirst();
        QCOMPARE(skipped[0].toULongLong(), revision);
        QCOMPARE(skipped[1].toLongLong(), -1);
        QCOMPARE(skipped[2].toLongLong(), -1);
        QVERIFY(!skipped[3].toString().isEmpty());

        // Edit the live document while the immutable snapshot is compiling.
        verifier.start(doc);
        QVERIFY(doc.select("title"));
        QVERIFY(doc.changeWidget({{"text", "新标题"}}));
        QVERIFY(doc.revision() > revision);
        QTRY_COMPARE_WITH_TIMEOUT(results.size(), 1, 90000);
        QVERIFY2(results.first()[0].toBool(), qPrintable(results.first()[1].toString()));
        QCOMPARE(measured.size(), 1);
        const auto size = measured.first();
        QCOMPARE(size[0].toULongLong(), revision);
        QVERIFY(size[1].toLongLong() > 0);
        QVERIFY(size[2].toLongLong() > 0);
        QVERIFY(!size[3].toString().isEmpty());
        qInfo() << version << "generated UI bytes" << size[1].toLongLong() << size[2].toLongLong();
    }
};

QTEST_MAIN(CompiledSizeTests)
#include "compiled_size_tests.moc"
