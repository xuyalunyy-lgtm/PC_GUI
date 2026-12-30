#include "window.h"
#include "appearance.h"
#include "draft_store.h"
#include "logging.h"

#include <QDateTime>
#include <QDesktopServices>
#include <QDialogButtonBox>
#include <QDir>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QFileDialog>
#include <QMenuBar>
#include <QMessageBox>
#include <QMimeData>
#include <QSettings>
#include <QStandardPaths>
#include <QVBoxLayout>

namespace studio {
namespace {
constexpr auto recentKey = "files/recent";

void remember(const QString &path) {
    QSettings prefs;
    auto files = prefs.value(recentKey).toStringList();
    const QFileInfo file(path);
    files.removeIf([&](const QString &other) { return QFileInfo(other) == file; });
    files.prepend(file.absoluteFilePath());
    prefs.setValue(recentKey, files.mid(0, 10));
}

QString droppedProject(const QMimeData *data) {
    if (!data || !data->hasUrls())
        return {};
    const auto urls = data->urls();
    if (urls.size() != 1 || !urls.first().isLocalFile())
        return {};
    const QFileInfo file(urls.first().toLocalFile());
    const auto extension = file.suffix().toLower();
    if ((extension != "json" && extension != "lvgs") || !file.isFile())
        return {};
    return file.absoluteFilePath();
}
} // namespace

void Window::setupFiles(QMenu *fileMenu) {
    setAcceptDrops(true);
    // Isolate test and portable profiles with a custom settings location.
    const auto home = QSettings::defaultFormat() == QSettings::IniFormat
                          ? QFileInfo(QSettings().fileName()).absolutePath()
                          : QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
    recovery = new DraftStore(doc, home.isEmpty() ? QString() : QDir(home).filePath("recovery"), this);
    connect(recovery, &DraftStore::failed, this, [this](const QString &error) {
        qWarning().noquote() << "自动保存失败" << error;
        status("草稿自动保存失败，将重试。 " + error);
    });
    auto recent = fileMenu->addMenu("最近打开");
    recent->setObjectName("recentProjects");
    designActions.append(recent->menuAction());
    connect(recent, &QMenu::aboutToShow, this, [this, recent] {
        recent->clear();
        const auto files = QSettings().value(recentKey).toStringList();
        if (files.isEmpty()) {
            recent->addAction("暂无最近工程")->setEnabled(false);
            return;
        }
        for (const auto &file : files) {
            const auto name = QDir::toNativeSeparators(file).replace("&", "&&");
            recent->addAction(name, this, [this, file] { openPath(file); });
        }
        recent->addSeparator();
        recent->addAction("清空记录", this, [] { QSettings().remove(recentKey); });
    });
    auto recover = fileMenu->addAction("恢复草稿…", this, &Window::showRecovery);
    recover->setObjectName("recoverDraft");
    designActions.append(recover);
}

void Window::setupHelp() {
    auto help = menuBar()->addMenu("帮助");
    help->addAction("打开日志目录", this,
                    [this] {
                        const auto path = logDirectory();
                        if (path.isEmpty() || !QDir().mkpath(path) ||
                            !QDesktopServices::openUrl(QUrl::fromLocalFile(path)))
                            QMessageBox::warning(this, "无法打开日志目录", QDir::toNativeSeparators(path));
                    })
        ->setObjectName("openLogFolder");
    connect(&preview, &Preview::fault, this,
            [](const QString &message) { qWarning().noquote() << "预览失败" << message; });
    connect(&verifier, &Verifier::completed, this, [](bool ok, const QString &message) {
        if (!ok)
            qWarning().noquote() << "验证失败" << message;
    });
}

void Window::finishFiles() {
    recovery->discard();
}

void Window::offerRecovery() {
    QTimer::singleShot(0, this, [this] {
        if (recovery && doc.mode() == Document::Design && !recovery->available().isEmpty())
            showRecovery();
    });
}

void Window::showRecovery() {
    const auto files = recovery->available();
    if (files.isEmpty()) {
        status("没有可恢复的工程草稿。");
        return;
    }
    QDialog dialog(this);
    dialog.setObjectName("recoveryDialog");
    dialog.setWindowTitle("恢复工程草稿");
    auto layout = new QVBoxLayout(&dialog);
    spaceDialog(layout);
    layout->addWidget(new QLabel("所选草稿将作为未保存的副本打开，原工程保持不变。"));
    auto list = new QListWidget;
    list->setObjectName("recoveryList");
    layout->addWidget(list);
    for (const auto &file : files) {
        const auto label =
            QString("%1    %2    %3 KiB    · %4")
                .arg(file.completeBaseName().mid(33), file.lastModified().toString("yyyy-MM-dd HH:mm:ss"))
                .arg((file.size() + 1023) / 1024)
                .arg(file.fileName().left(6));
        auto item = new QListWidgetItem(label, list);
        item->setData(Qt::UserRole, file.fileName());
    }
    list->setCurrentRow(0);
    auto buttons = new QDialogButtonBox;
    auto discard = buttons->addButton("删除所选草稿", QDialogButtonBox::DestructiveRole);
    auto restore = buttons->addButton("恢复为副本", QDialogButtonBox::AcceptRole);
    restore->setObjectName("restoreCopy");
    buttons->addButton("稍后再说", QDialogButtonBox::RejectRole)->setDefault(true);
    layout->addWidget(buttons);
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(discard, &QPushButton::clicked, &dialog, [&] {
        if (!list->currentItem() || QMessageBox::question(&dialog, "删除草稿", "确定永久删除所选草稿吗？",
                                                          QMessageBox::Yes | QMessageBox::Cancel,
                                                          QMessageBox::Cancel) != QMessageBox::Yes)
            return;
        QString error;
        if (!recovery->remove(list->currentItem()->data(Qt::UserRole).toString(), &error)) {
            QMessageBox::warning(&dialog, "无法删除草稿", error);
            return;
        }
        delete list->takeItem(list->currentRow());
        if (list->count() == 0)
            dialog.reject();
    });
    connect(restore, &QPushButton::clicked, &dialog, [&] {
        if (!list->currentItem() || !canReplace())
            return;
        QString error;
        if (!recovery->recover(list->currentItem()->data(Qt::UserRole).toString(), &error, true)) {
            QMessageBox::warning(&dialog, "无法恢复草稿", error);
            return;
        }
        drafts.clear();
        pageFilter->clear();
        loadSamples();
        refreshSelection();
        refreshTitle();
        status("已恢复未保存的副本，请另存为工程。");
        qInfo("已恢复工程草稿。");
        dialog.accept();
    });
    dialog.resize(520, 280);
    dialog.exec();
}

void Window::dragEnterEvent(QDragEnterEvent *event) {
    if (!editingDefinition && doc.mode() == Document::Design &&
        event->possibleActions().testFlag(Qt::CopyAction) && !droppedProject(event->mimeData()).isEmpty()) {
        event->setDropAction(Qt::CopyAction);
        event->accept();
    } else
        event->ignore();
}

void Window::dropEvent(QDropEvent *event) {
    const auto path = droppedProject(event->mimeData());
    if (!editingDefinition && doc.mode() == Document::Design &&
        event->possibleActions().testFlag(Qt::CopyAction) && !path.isEmpty() && openPath(path)) {
        // Opening an input file must never invite the source to remove it.
        event->setDropAction(Qt::CopyAction);
        event->accept();
    } else
        event->ignore();
}

bool Window::openPath(const QString &file) {
    if (recovery && recovery->ownsPath(file)) {
        QMessageBox::information(this, "打开草稿", "请通过工程菜单中的“恢复草稿”打开副本。");
        return false;
    }
    if (!canReplace())
        return false;
    QString err;
    if (!doc.open(file, &err)) {
        qWarning().noquote() << "打开工程失败" << err;
        QMessageBox::warning(this, "无法打开", err);
        return false;
    }
    remember(file);
    drafts.clear();
    pageFilter->clear();
    loadSamples();
    refreshSelection();
    refreshTitle();
    return true;
}
bool Window::canReplace() {
    if (!drafts.isEmpty() && QMessageBox::question(this, "未应用的配置", "仍有绑定或事件草稿。放弃这些草稿？",
                                                   QMessageBox::Yes | QMessageBox::Cancel,
                                                   QMessageBox::Cancel) != QMessageBox::Yes)
        return false;
    if (!doc.dirty())
        return true;
    auto answer = QMessageBox::question(this, "工程尚未保存", "是否先保存当前工程？",
                                        QMessageBox::Save | QMessageBox::Discard | QMessageBox::Cancel,
                                        QMessageBox::Save);
    return answer == QMessageBox::Discard || (answer == QMessageBox::Save && save(false));
}
bool Window::save(bool as) {
    QString path = as ? QString() : doc.path();
    if (path.isEmpty()) {
        QFileDialog dialog(this, "保存原生工程");
        dialog.setAcceptMode(QFileDialog::AcceptSave);
        dialog.setNameFilters({"紧凑工程 (*.lvgs)", "JSON 工程，图片另存到 .assets 目录 (*.json)"});
        dialog.setDefaultSuffix("lvgs");
        dialog.selectFile(doc.path().isEmpty() ? "界面工程" : QFileInfo(doc.path()).completeBaseName());
        connect(&dialog, &QFileDialog::filterSelected, &dialog, [&](const QString &filter) {
            dialog.setDefaultSuffix(filter.contains("*.json") ? "json" : "lvgs");
        });
        if (dialog.exec() != QDialog::Accepted)
            return false;
        path = dialog.selectedFiles().value(0);
    }
    if (path.isEmpty())
        return false;
    QString err;
    if (recovery && recovery->ownsPath(path)) {
        QMessageBox::warning(this, "保存失败", "草稿目录由编辑器管理，请选择其他保存位置。");
        return false;
    }
    if (!doc.save(path, &err)) {
        qWarning().noquote() << "保存工程失败" << err;
        QMessageBox::warning(this, "保存失败", err);
        return false;
    }
    remember(path);
    refreshTitle();
    status(drafts.isEmpty() ? "设计稿已保存" : "设计稿已保存，尚未应用的配置草稿除外。");
    return true;
}
} // namespace studio
