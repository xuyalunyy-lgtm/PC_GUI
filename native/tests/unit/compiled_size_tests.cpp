#include "firmware_build.h"
#include "verifier.h"
#include <QDir>
#include <QFile>
#include <QProcess>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QtEndian>
#include <algorithm>

using namespace studio;

class CompiledSizeTests : public QObject {
    Q_OBJECT

    static QByteArray module() {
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
    void sourceList() {
        QTemporaryDir work;
        QVERIFY(work.isValid());
        const auto dir = QDir(work.filePath("output/firmware"));
        QVERIFY(dir.mkpath("pages"));
        QVERIFY(dir.mkpath("assets"));
        auto write = [&](const QString &name, const QByteArray &bytes) {
            QFile file(dir.filePath(name));
            return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size();
        };
        QVERIFY(write("studio_ui.h", "#pragma once\n"));
        // Same basename in two different folders. Both must be compiled and
        // measured, without pulling in any unlisted C files.
        const QByteArray page = "extern const char image[];\nint state[20];\n"
                                "int read_pixel(void) {return image[0]+state[0];}\n";
        const QByteArray data = "const char image[512]={1};\n";
        QVERIFY(write("pages/home.c", page));
        QVERIFY(write("assets/home.c", data));
        QVERIFY(write("unrelated.c", "#error unexpected file\n"));
        QString cc, error;
        QStringList args, module;
        qint64 size = 0;
        auto prepare = [&](bool simulator) {
            return firmwareBuild("9.5.0", work.path(), simulator, &cc, &args, &error, &module, &size);
        };
        QVERIFY(!prepare(false));
        for (const auto &line :
             {"", "pages/home.c\npages/home.c\n", "../outside.c\n", "-o bad.c\n", "@other.c\n",
              "pages\\home.c\n", "pages/home.c\nmissing.c\n", "pages/home.c\n\n", "assets/home.h\n"}) {
            QVERIFY(write("ui_sources.txt", line));
            QVERIFY(!prepare(false));
            QVERIFY(!error.isEmpty());
            QVERIFY(module.isEmpty() && args.isEmpty());
        }
        QVERIFY(write("ui_sources.txt", "pages/home.c\r\nassets/home.c\r\n"));
        QVERIFY2(prepare(true), qPrintable(error));
        QVERIFY(args.contains("@studio_sources.rsp"));
        QVERIFY(module.isEmpty());
        QVERIFY2(prepare(false), qPrintable(error));
        QCOMPARE(size, page.size() + data.size());
        QVERIFY(args.contains("studio_ui.o"));
        QVERIFY(module.contains("@studio_sources.rsp"));
        for (const auto &flag : {"-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror"})
            QVERIFY(module.contains(flag));
        QProcess process;
        process.setWorkingDirectory(work.path());
        process.start(cc, module);
        QVERIFY(process.waitForFinished(30000));
        QVERIFY2(process.exitCode() == 0, process.readAllStandardError().constData());
        const auto usage = compiledModuleSize(work.filePath("studio_ui.o"));
        QVERIFY2(usage.flash >= 512 && usage.staticRam >= 80, qPrintable(usage.message));
        QVERIFY(write("assets/home.c", data + "static int unused;\n"));
        process.start(cc, module);
        QVERIFY(process.waitForFinished(30000));
        QVERIFY(process.exitCode() != 0);
        QVERIFY(process.readAllStandardError().contains("unused"));
    }

    void sections() {
        QTemporaryDir work;
        QVERIFY(work.isValid());
        QFile file(work.filePath("studio_ui.o"));
        auto read = [&](const QByteArray &bytes) {
            if (!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size())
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
        for (const auto &bytes :
             {unknown, duplicate, module().left(17), module().left(80), module().chopped(1)}) {
            const auto skipped = read(bytes);
            QCOMPARE(skipped.flash, -1);
            QCOMPARE(skipped.staticRam, -1);
            QVERIFY(!skipped.message.isEmpty());
        }
    }

    void elfSections_data() {
        QTest::addColumn<bool>("wide");
        QTest::newRow("ELF32") << false;
        QTest::newRow("ELF64") << true;
    }

    void elfSections() {
        QFETCH(bool, wide);
        QTemporaryDir work;
        QVERIFY(work.isValid());
        QFile file(work.filePath("studio_ui.o"));
        const auto measure = [&](const QByteArray &bytes) {
            if (!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size())
                return CompiledSize{};
            file.close();
            return compiledModuleSize(file.fileName());
        };
        const int header = wide ? 64 : 52, stride = wide ? 64 : 40;
        const int table = header + 96;
        QByteArray bytes(table + 5 * stride, '\0');
        bytes.replace(0, 4, "\177ELF");
        bytes[4] = wide ? 2 : 1;
        bytes[5] = 1;
        bytes[6] = 1;
        auto p = bytes.data();
        qToLittleEndian<quint16>(1, p + 16);
        qToLittleEndian<quint32>(1, p + 20);
        qToLittleEndian<quint32>(table, p + (wide ? 40 : 32));
        qToLittleEndian<quint16>(header, p + (wide ? 52 : 40));
        qToLittleEndian<quint16>(stride, p + (wide ? 58 : 46));
        qToLittleEndian<quint16>(5, p + (wide ? 60 : 48));
        auto section = [&](int index, quint32 type, quint32 flags, int start, int size) {
            auto entry = p + table + index * stride;
            qToLittleEndian(type, entry + 4);
            qToLittleEndian(flags, entry + 8);
            qToLittleEndian<quint32>(start, entry + (wide ? 24 : 16));
            qToLittleEndian<quint32>(size, entry + (wide ? 32 : 20));
        };
        section(1, 1, 6, header, 64);      // Executable.
        section(2, 1, 3, header + 64, 16); // Initialized globals.
        section(3, 8, 3, 0, 8192);         // .bss
        section(4, 1, 0, header + 80, 16); // Debug data.
        auto size = measure(bytes);
        QCOMPARE(size.flash, 80);
        QCOMPARE(size.staticRam, 8208);
        QCOMPARE(measure(bytes.chopped(1)).flash, -1);
        section(1, 1, 6, header, bytes.size());
        QCOMPARE(measure(bytes).flash, -1);
        section(1, 1, 6, header, 64);
        bytes[5] = 2; // Unsupported byte order.
        QCOMPARE(measure(bytes).flash, -1);
    }

    void verification_data() {
        QTest::addColumn<QString>("version");
        QTest::newRow("8.4") << QString("8.4.0");
        QTest::newRow("9.5") << QString("9.5.0");
    }

    void verification() {
        QFETCH(QString, version);
        Document doc;
        Verifier verifier;
        QSignalSpy results(&verifier, &Verifier::completed);
        QSignalSpy measured(&verifier, &Verifier::compiledSize);
        if (doc.version() != version)
            QVERIFY(doc.changeProject({{"lvgl", version}}));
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
