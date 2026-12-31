#include "publish.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QTemporaryDir>
#include <filesystem>

#undef NDEBUG
#include <cassert>

using namespace studio::delivery;

namespace {
const QString record = ".studio-export.json";
const QString header = "firmware/studio_ui.h";
const QString oldSource = "firmware/studio_ui.c";
const QString image = "firmware/assets/images/studio_icon.c";
const QString firstPage = "firmware/pages/studio_home.c";
const QString secondPage = "firmware/pages/studio_more.c";

QByteArray read(const QString &path) {
    QFile f(path);
    assert(f.open(QIODevice::ReadOnly));
    return f.readAll();
}

void write(const QString &path, const QByteArray &data) {
    QFile f(path);
    assert(f.open(QIODevice::WriteOnly | QIODevice::Truncate));
    assert(f.write(data) == data.size() && f.flush());
}

Files withManifest(Files files) {
    if (files.contains("firmware/ui_sources.txt")) {
        QByteArray list;
        for (const auto &name : files.keys())
            if (name.endsWith(".c"))
                list += name.mid(9).toLatin1() + '\n';
        files["firmware/ui_sources.txt"] = list;
    }
    QJsonObject hashes;
    for (auto it = files.constBegin(); it != files.constEnd(); ++it)
        hashes.insert(it.key(), digest(it.value()));
    files.insert(record, QJsonDocument(QJsonObject{{"files", hashes}}).toJson());
    return files;
}

bool deliver(const QDir &out, const Files &files) {
    QJsonObject previous;
    QString error;
    const bool ok =
        ownedFiles(out, files, previous, &error) && publish(out, withManifest(files), previous, &error);
    assert(ok || !error.isEmpty());
    return ok;
}

// Recreate the durable states seen after process termination, without relying
// on scheduling a kill at a specific filesystem call.
void interrupted(const QDir &out, const Files &previous, const Files &next) {
    const auto before = previous.isEmpty() ? Files{} : withManifest(previous);
    const auto after = withManifest(next);
    const QDir stage(out.filePath(".studio-export.pending"));
    assert(stage.mkpath("new/firmware"));
    if (!previous.isEmpty())
        assert(stage.mkpath("old/firmware"));
    write(stage.filePath("transaction.json"),
          QJsonDocument(QJsonObject{{"before", QString::fromUtf8(before.value(record))},
                                    {"after", QString::fromUtf8(after.value(record))}})
              .toJson(QJsonDocument::Compact));
    for (const auto &name : after.keys())
        if (before.value(name) != after.value(name))
            write(stage.filePath("new/" + name), after[name]);
}

void abandonedStagingTest(const QDir &out) {
    assert(out.mkpath("."));
    const Files first{{header, "original"}, {oldSource, "first"}, {"更新清单.md", "one"}};
    const Files second{{header, "changed"}, {oldSource, QByteArray(90000, 'z')}, {"更新清单.md", "two"}};
    const auto a = withManifest(first);
    const auto b = withManifest(second);
    const QByteArray transaction = QJsonDocument(QJsonObject{{"before", QString::fromUtf8(a[record])},
                                                             {"after", QString::fromUtf8(b[record])}})
                                       .toJson(QJsonDocument::Compact);
    assert(deliver(out, first));
    auto scratch = [&](int id) {
        const QDir stage(out.filePath(QString(".studio-%1").arg(id, 32, 16, QChar('0'))));
        assert(stage.mkpath("."));
        return stage;
    };

    // Interrupted before journal creation, during legacy preparation, and
    // during detached cleanup. None of these remnants owns the live files.
    const auto empty = scratch(1);
    const auto preparing = scratch(2);
    assert(preparing.mkpath("new/firmware"));
    write(preparing.filePath("new/" + header), first[header]);
    const auto staged = scratch(3);
    assert(staged.mkpath("new/firmware"));
    write(staged.filePath("new/" + record), b[record]);
    write(staged.filePath("new/" + oldSource), b[oldSource]);
    const auto detached = scratch(4);
    assert(detached.mkpath("old/firmware"));
    write(detached.filePath("transaction.json"), transaction);
    write(detached.filePath("old/" + oldSource), first[oldSource]);
    const auto pendingWrite = scratch(5);
    assert(pendingWrite.mkpath("new/firmware"));
    write(pendingWrite.filePath("transaction.json"), transaction);
    write(pendingWrite.filePath("new/" + header), b[header]);
    const auto partial = digest(b[oldSource]) + ".part";
    write(pendingWrite.filePath(partial), b[oldSource].left(70000));
    const auto journalWrite = scratch(6);
    write(journalWrite.filePath(digest(transaction) + ".part"), transaction.left(100));
    const auto awaitingRename = scratch(10);
    write(awaitingRename.filePath("transaction.json"), transaction);
    write(awaitingRename.filePath(partial), b[oldSource]);

    // A directory name alone proves nothing. Leave modified files, malformed
    // records, unrelated directories and links untouched.
    const auto edited = scratch(7);
    assert(edited.mkpath("new/firmware"));
    write(edited.filePath("new/" + header), "manual");
    write(edited.filePath("other.txt"), "keep");
    write(edited.filePath("transaction.json"), transaction);
    write(edited.filePath(partial), "not a prefix");
    const auto malformed = scratch(8);
    assert(malformed.mkpath("new/firmware"));
    write(malformed.filePath("transaction.json"), "truncated");
    write(malformed.filePath("new/" + header), a[header]);
    const QDir unrelated(out.filePath(".studio-custom"));
    assert(unrelated.mkpath("new/firmware"));
    write(unrelated.filePath("new/" + header), a[header]);
    const auto linkParent = scratch(9);
    std::error_code ec;
    const auto alias = std::filesystem::u8path(linkParent.filePath("new").toStdString());
    std::filesystem::create_directory_symlink(
        std::filesystem::u8path(unrelated.filePath("new").toStdString()), alias, ec);

    // Also collect orphans on successful exports with zero changed files.
    assert(deliver(out, first));
    assert(!empty.exists() && !preparing.exists() && !staged.exists() && !detached.exists());
    assert(!awaitingRename.exists());
    assert(read(out.filePath(oldSource)) == first[oldSource]);
    assert(read(pendingWrite.filePath(partial)) == b[oldSource].left(70000));
    assert(read(pendingWrite.filePath("transaction.json")) == transaction);
    assert(deliver(out, second));
    assert(!pendingWrite.exists() && !journalWrite.exists());
    assert(read(out.filePath(oldSource)) == b[oldSource]);
    assert(read(edited.filePath("new/" + header)) == "manual");
    assert(read(edited.filePath("other.txt")) == "keep");
    assert(read(edited.filePath(partial)) == "not a prefix");
    assert(read(malformed.filePath("new/" + header)) == a[header]);
    assert(read(unrelated.filePath("new/" + header)) == a[header]);
    if (!ec)
        assert(std::filesystem::remove(alias));
}

void recoveryTest(const QDir &out) {
    assert(out.mkpath("firmware"));
    const Files first{{header, "original"}, {oldSource, "first"}, {"更新清单.md", "one"}};
    const Files second{{header, "changed"}, {oldSource, "second"}, {"更新清单.md", "two"}};
    const QDir stage(out.filePath(".studio-export.pending"));
    auto backup = [&](const QString &name) {
        assert(QFile::rename(out.filePath(name), stage.filePath("old/" + name)));
    };
    auto install = [&](const QString &name) {
        assert(QFile::rename(stage.filePath("new/" + name), out.filePath(name)));
    };
    QString error;
    QJsonObject previous;
    // Initial export was interrupted. A partially installed header must not
    // become an unknown permanent resident in firmware/.
    interrupted(out, {}, first);
    install(header);
    assert(ownedFiles(out, second, previous, &error) && previous.isEmpty());
    assert(!stage.exists() && !QFile::exists(out.filePath(header)));
    assert(deliver(out, first));

    interrupted(out, first, second);
    backup(header);
    install(header);
    backup(oldSource);
    write(out.filePath(header), "manual change");
    assert(!ownedFiles(out, second, previous, &error));
    assert(read(out.filePath(header)) == "manual change");
    assert(read(stage.filePath("old/" + header)) == "original");
    write(out.filePath(header), "changed");
    assert(ownedFiles(out, second, previous, &error));
    assert(read(out.filePath(header)) == "original" && read(out.filePath(oldSource)) == "first");
    assert(!stage.exists());

    // The old manifest was moved but the new one has not yet been committed.
    interrupted(out, first, second);
    for (const auto &name : first.keys()) {
        backup(name);
        install(name);
    }
    backup(record);
    assert(ownedFiles(out, second, previous, &error));
    assert(read(out.filePath(record)) == withManifest(first)[record]);
    assert(!stage.exists());

    // The last rename completed. Only cleanup is pending.
    interrupted(out, first, second);
    for (const auto &name : first.keys()) {
        backup(name);
        install(name);
    }
    backup(record);
    install(record);
    assert(ownedFiles(out, first, previous, &error));
    assert(read(out.filePath(header)) == "changed" &&
           read(out.filePath(record)) == withManifest(second)[record]);
    assert(deliver(out, first));
    assert(out.entryList({".studio-*"}, QDir::Dirs | QDir::Hidden).isEmpty());

    // Legacy export left verified sibling .part files and a matching backup.
    const QDir legacy(out.filePath(".studio-bN84kP"));
    assert(legacy.mkpath("firmware"));
    const auto next = withManifest(second);
    const QString suffix = ".studio-bN84kP.part";
    for (const auto &name : next.keys())
        write(out.filePath(name + suffix), next[name]);
    assert(QFile::rename(out.filePath(header), legacy.filePath(header)));
    assert(QFile::rename(out.filePath(header + suffix), out.filePath(header)));
    write(out.filePath(oldSource + suffix), "changed externally");
    assert(!ownedFiles(out, first, previous, &error));
    assert(read(out.filePath(oldSource + suffix)) == "changed externally");
    write(out.filePath(oldSource + suffix), next[oldSource]);
    assert(ownedFiles(out, first, previous, &error));
    assert(read(out.filePath(header)) == "original" && !legacy.exists());
    assert(!QFile::exists(out.filePath(oldSource + suffix)));
    assert(deliver(out, first));

    assert(stage.mkpath("."));
    write(stage.filePath("transaction.json"), "not a delivery");
    assert(!deliver(out, second));
    assert(read(stage.filePath("transaction.json")) == "not a delivery");
    assert(read(out.filePath(header)) == "original");
}
} // namespace

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    QTemporaryDir tmp;
    assert(tmp.isValid());
    recoveryTest(QDir(tmp.filePath("中断恢复")));
    abandonedStagingTest(QDir(tmp.filePath("清理临时目录")));
    const QDir out(tmp.filePath("分层 交付"));
    assert(out.mkpath("."));
    const auto outside = tmp.filePath("custom.c");
    write(outside, "user");
    Files legacy{{header, "API"}, {oldSource, "old"}, {"更新清单.md", "v1"}};
    assert(deliver(out, legacy));
    Files files{{header, "API"},
                {"更新清单.md", "v2"},
                {"firmware/ui_sources.txt", "list"},
                {"firmware/ui_sources.cmake", "sources"},
                {"firmware/core/studio_runtime.c", "runtime"},
                {"firmware/assets/studio_assets.h", "assets"},
                {firstPage, "home"},
                {image, "icon"}};
    write(out.filePath(oldSource), "user edits");
    assert(!deliver(out, files) && read(out.filePath(oldSource)) == "user edits");
    write(out.filePath(oldSource), "old");
    assert(deliver(out, files));
    assert(!QFile::exists(out.filePath(oldSource)));
    assert(read(out.filePath(firstPage)) == "home" && read(out.filePath(image)) == "icon");

    // The exporter was killed inside mkpath(), before it reached images/.
    auto partialFiles = files;
    partialFiles.remove("firmware/assets/studio_assets.h");
    const auto after = withManifest(partialFiles);
    const QDir intermediate(out.filePath(".studio-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"));
    assert(intermediate.mkpath("new/firmware/assets"));
    write(intermediate.filePath("transaction.json"),
          QJsonDocument(QJsonObject{{"before", ""}, {"after", QString::fromUtf8(after[record])}})
              .toJson(QJsonDocument::Compact));
    assert(deliver(out, files) && !intermediate.exists());

    // A changed page should not touch unchanged asset timestamps. A missing
    // generated file, on the other hand, must be restored even on a no-op.
    QFile icon(out.filePath(image));
    assert(icon.open(QIODevice::ReadWrite));
    assert(icon.setFileTime(QDateTime::fromSecsSinceEpoch(1234567890), QFileDevice::FileModificationTime));
    icon.close();
    const auto modified = QFileInfo(icon).lastModified();
    files[firstPage] = "home edited";
    files[secondPage] = "details";
    assert(deliver(out, files));
    assert(QFileInfo(icon).lastModified() == modified);
    assert(QFile::remove(out.filePath(firstPage)));
    assert(QFile::remove(out.filePath("firmware/ui_sources.txt")));
    assert(deliver(out, files) && read(out.filePath(firstPage)) == "home edited");
    assert(read(out.filePath("firmware/ui_sources.txt")).contains("pages/studio_home.c\n"));
    assert(QFileInfo(icon).lastModified() == modified);

    const auto extra = out.filePath("firmware/assets/images/user.c");
    write(extra, "custom");
    assert(!deliver(out, files) && read(extra) == "custom");
    assert(QFile::remove(extra));
    auto fewer = files;
    fewer.remove(secondPage);
    fewer.remove(image);
    fewer[firstPage] = "next";
    const auto manifest = read(out.filePath(record));
    write(out.filePath(secondPage), "local");
    assert(!deliver(out, fewer));
    assert(read(out.filePath(image)) == "icon" && read(out.filePath(secondPage)) == "local");
    write(out.filePath(secondPage), "details");

    // Race after preflight. Detect the edit after moving the old version to
    // backup, including when earlier new files are already in place.
    QString error;
    QJsonObject previous;
    assert(ownedFiles(out, fewer, previous, &error));
    write(out.filePath(secondPage), "late edit");
    assert(!publish(out, withManifest(fewer), previous, &error));
    assert(read(out.filePath(secondPage)) == "late edit");
    assert(read(out.filePath(image)) == "icon" && read(out.filePath(firstPage)) == "home edited");
    assert(read(out.filePath(record)) == manifest);
    write(out.filePath(secondPage), "details");
    assert(deliver(out, fewer));
    assert(!QFile::exists(out.filePath(secondPage)) && !icon.exists());
    assert(read(out.filePath(firstPage)) == "next");
    assert(deliver(out, fewer));

    const QString forgedName = "firmware/pages/studio_custom.c";
    write(out.filePath(forgedName), "user");
    auto forged = QJsonDocument::fromJson(read(out.filePath(record))).object()["files"].toObject();
    forged.insert(forgedName, digest("user"));
    write(out.filePath(record), QJsonDocument(QJsonObject{{"files", forged}}).toJson());
    assert(!deliver(out, fewer) && read(out.filePath(forgedName)) == "user");
    assert(QFile::remove(out.filePath(forgedName)));

    for (const auto &path :
         QStringList{"../custom.c", "firmware/../../custom.c", "firmware/pages/../../../custom.c",
                     "firmware/pages/CON.c", "firmware/pages/user.c", "firmware/pages/studio_home.c:stream",
                     "firmware/pages/STUDIO_HOME.c", outside}) {
        Files tampered = fewer;
        tampered.insert(path, "user");
        write(out.filePath(record), withManifest(tampered).value(record));
        assert(!deliver(out, fewer) && read(outside) == "user");
    }
    write(out.filePath(record), withManifest(fewer).value(record));
    // A project that reads its images delivers one binary file and its
    // offsets. No other name is accepted next to them.
    {
        const QDir reading(tmp.filePath("读取"));
        assert(reading.mkpath("."));
        Files assets{{header, "API"},
                     {"更新清单.md", "v1"},
                     {"firmware/ui_sources.txt", "list"},
                     {"firmware/ui_sources.cmake", "sources"},
                     {"firmware/assets/studio_assets.h", "offsets"},
                     {"firmware/assets/studio_assets.c", "table"},
                     {"firmware/assets/studio_assets.bin", QByteArray("\0pixels\r\n", 9)}};
        assert(deliver(reading, assets));
        assert(read(reading.filePath("firmware/assets/studio_assets.bin")) == QByteArray("\0pixels\r\n", 9));
        assert(read(reading.filePath("firmware/ui_sources.txt")) == "assets/studio_assets.c\n");
        for (const auto *name : {"firmware/assets/studio_other.bin", "firmware/assets/images/studio_a.bin",
                                 "firmware/studio_assets.bin"}) {
            auto wrong = assets;
            wrong.insert(name, "pixels");
            assert(!deliver(reading, wrong));
        }
        assets.remove("firmware/assets/studio_assets.c");
        assets.remove("firmware/assets/studio_assets.bin");
        assert(deliver(reading, assets));
        assert(!QFile::exists(reading.filePath("firmware/assets/studio_assets.bin")));
    }
    // The data dictionary is delivered beside firmware/: three names and no
    // other. They are recorded, replaced and removed like the files of the
    // firmware, and a file of that name which no delivery wrote stays.
    {
        const QDir named(tmp.filePath("字典"));
        assert(named.mkpath("."));
        const Files plain{{header, "API"},
                          {"更新清单.md", "v1"},
                          {"firmware/ui_sources.txt", "list"},
                          {"firmware/ui_sources.cmake", "sources"},
                          {"firmware/core/studio_runtime.c", "runtime"}};
        auto with = plain;
        with.insert("studio_dictionary.csv", "list");
        with.insert("studio_dictionary.json", "{}");
        with.insert("studio_dictionary.h", "codes");
        with.insert("firmware/core/studio_dictionary.c", "tables");
        with.insert("firmware/examples/bridge.h", "bridge");
        const QStringList beside{"studio_dictionary.csv", "studio_dictionary.json", "studio_dictionary.h"};
        assert(deliver(named, with));
        assert(read(named.filePath("studio_dictionary.csv")) == "list" &&
               read(named.filePath("studio_dictionary.json")) == "{}" &&
               read(named.filePath("studio_dictionary.h")) == "codes");
        for (const auto *name : {"studio_dictionary.txt", "studio_dictionary.H", "Studio_Dictionary.h",
                                 "dictionary.csv", "studio_dictionary.h.bak", "studio_dictionary.csv/x",
                                 "firmware/studio_dictionary.h", "notes.md", "studio_codes.h"}) {
            auto wrong = with;
            wrong.insert(name, "other");
            assert(!deliver(named, wrong));
        }
        // Two of these names are the header's own where case does not count.
        assert(named.entryList(QDir::Files | QDir::Hidden).size() == 5 &&
               !QFile::exists(named.filePath("firmware/studio_dictionary.h")) &&
               read(named.filePath("studio_dictionary.h")) == "codes");
        with["studio_dictionary.h"] = "codes 2";
        assert(deliver(named, with) && read(named.filePath("studio_dictionary.h")) == "codes 2");
        // The project drops the dictionary.
        assert(deliver(named, plain));
        for (const auto &name : beside)
            assert(!QFile::exists(named.filePath(name)));
        assert(!QFile::exists(named.filePath("firmware/core/studio_dictionary.c")) &&
               !QFile::exists(named.filePath("firmware/examples/bridge.h")));
        // Somebody else's file: left alone while the project has no
        // dictionary, and in the way of one.
        for (const auto &name : beside) {
            write(named.filePath(name), "mine");
            assert(deliver(named, plain) && read(named.filePath(name)) == "mine");
            assert(!deliver(named, with) && read(named.filePath(name)) == "mine");
            assert(!QFile::exists(named.filePath("firmware/core/studio_dictionary.c")));
            assert(QFile::remove(named.filePath(name)));
        }
        std::error_code failed;
        const auto alias = named.filePath("studio_dictionary.h");
        std::filesystem::create_symlink(std::filesystem::u8path(outside.toStdString()),
                                        std::filesystem::u8path(alias.toStdString()), failed);
        if (!failed) {
            assert(!deliver(named, with) && read(outside) == "user");
            assert(std::filesystem::remove(std::filesystem::u8path(alias.toStdString())));
        }
        assert(deliver(named, with));
        // A file that a delivery wrote and somebody changed stops the next
        // one, with or without the dictionary. A missing one is written again.
        write(named.filePath("studio_dictionary.csv"), "edited");
        assert(!deliver(named, with) && !deliver(named, plain));
        assert(read(named.filePath("studio_dictionary.csv")) == "edited");
        assert(QFile::remove(named.filePath("studio_dictionary.csv")));
        assert(deliver(named, with) && read(named.filePath("studio_dictionary.csv")) == "list");
    }
    std::error_code ec;
    const auto alias = out.filePath("firmware/assets/fonts");
    const auto unrelated = tmp.filePath("unrelated");
    assert(QDir().mkpath(unrelated));
    std::filesystem::create_directory_symlink(std::filesystem::u8path(unrelated.toStdString()),
                                              std::filesystem::u8path(alias.toStdString()), ec);
    if (!ec) {
        assert(!deliver(out, fewer));
        assert(std::filesystem::remove(std::filesystem::u8path(alias.toStdString())));
    }
    assert(deliver(out, fewer));
    assert(read(outside) == "user");
}
