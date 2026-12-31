#include "delivery.h"
#include "exporter.h"
#include "scene.h"
#include <QAction>
#include <QDebug>
#include <QFileDialog>
#include <QLabel>
#include <QMainWindow>
#include <QMessageBox>
#include <QPushButton>
#include <QStatusBar>

namespace studio {
void Delivery::setup(QAction *check, QAction *generate) {
    verifyAction = check;
    exportAction = generate;
    connect(&verifier, &Verifier::compiledSize, this, &Delivery::compiledSize);
    checkLabel = new QLabel;
    checkLabel->setObjectName("verificationStatus");
    host->statusBar()->addWidget(checkLabel);
    cancelClose = new QPushButton("取消关闭");
    cancelClose->setObjectName("cancelCloseAfterExport");
    cancelClose->setToolTip("继续导出，完成后保留编辑器窗口");
    host->statusBar()->addPermanentWidget(cancelClose);
    cancelClose->hide();
    connect(cancelClose, &QPushButton::clicked, this, [this] {
        cancelClose->hide();
        status("已取消关闭，导出继续进行。");
    });
    connect(&verifier, &Verifier::progress, this, [this](const QString &msg) {
        host->statusBar()->showMessage(msg);
        checkLabel->setToolTip(msg);
    });
    connect(&verifier, &Verifier::completed, this, [this](bool success, const QString &msg) {
        verifyAction->setText("逐页核对");
        checked = success && !stale;
        // Not stale: what is viewed is still what was verified. With export
        // targets the result says which of them that is, as the export
        // writes them all.
        const QString subject = doc.readOnly() ? QString("导出目标 %1：").arg(doc.viewTarget())
                                : targetNames(doc.project()).isEmpty() ? QString()
                                                                       : QString("工程本身：");
        checkResult = !stale        ? subject + msg
                      : viewExpired ? QString("查看的对象已切换，本次验证已过期。")
                                    : QString("工程或模拟输入已改变，本次验证已过期。");
        checkLabel->setText(stale                    ? "核对已过期"
                            : checked                ? "各页首帧一致"
                            : msg.contains("已取消") ? "已取消核对"
                                                     : "核对失败");
        checkLabel->setToolTip(checkResult);
        status(checkResult.left(120));
        if (!success && !editingDefinition)
            qWarning().noquote() << "验证失败" << msg;
    });
    connect(&doc, &Document::contentChanged, this, &Delivery::expireVerification);
    connect(&doc, &Document::viewTargetChanged, this, &Delivery::expireForView);
    connect(&doc, &Document::sampleChanged, this, &Delivery::expireVerification);
}

void Delivery::verify() {
    if (verifier.busy()) {
        verifier.cancel();
        return;
    }
    checked = false;
    stale = false;
    checkResult = "验证进行中";
    checkLabel->setText(checkResult);
    verifyAction->setText("取消验证");
    verifier.start(doc);
}

void Delivery::showResult() {
    QMessageBox::information(host, "独立原生验证", checkResult);
}

void Delivery::showVerification(bool show) {
    checkLabel->setVisible(show);
}

bool Delivery::deferClose() {
    if (!exporting)
        return false;
    cancelClose->show();
    host->statusBar()->showMessage("导出仍在进行，完成后将继续关闭窗口。");
    return true;
}

void Delivery::expireVerification() {
    if (checkResult == "尚未验证")
        return;
    stale = true;
    checked = false;
    viewExpired = false;
    checkResult = "工程或模拟输入已改变，请重新验证。";
    checkLabel->setText("验证已过期");
    checkLabel->setToolTip(checkResult);
}

void Delivery::expireForView() {
    // A target that went with a change of the project comes after that
    // change, which has ended the verification already and stays the reason.
    if (stale)
        return;
    expireVerification();
    if (!stale)
        return;
    viewExpired = true;
    checkResult = "查看的对象已切换，请重新验证。";
    checkLabel->setToolTip(checkResult);
}

void Delivery::exportFiles() {
    const auto msg = checked ? checkResult + "交互与动态过程尚未验证。" : checkResult;
    if (QMessageBox::question(host, "导出 LVGL C", msg + "\n只导出已应用的设计，继续？") != QMessageBox::Yes)
        return;
    QString out = QFileDialog::getExistingDirectory(host, "选择空目录或上次的独立导出目录");
    if (out.isEmpty())
        return;
    startExport(out);
}

void Delivery::startExport(const QString &out) {
    if (out.isEmpty() || editingDefinition || exporting)
        return;
    exporting = true;
    exportAction->setEnabled(false);
    exportAction->setText("正在导出…");
    host->statusBar()->showMessage("正在后台导出当前设计…");
    // Copy-on-write snapshot. A later edit, undo, or project replacement
    // must not change the files being built or make this result look current.
    exportPool.start([this, out, project = doc.project(), revision = doc.projectRevision()] {
        QString error;
        const bool ok = exportTargets(project, out, &error);
        QMetaObject::invokeMethod(
            this, [this, out, revision, ok, error] { finishExport(out, revision, ok, error); },
            Qt::QueuedConnection);
    });
}

void Delivery::finishExport(const QString &out, quint64 revision, bool ok, const QString &error) {
    exporting = false;
    exportAction->setEnabled(true);
    exportAction->setText("导出 C");
    // isHidden tracks the explicit show/hide above, even if the
    // whole window has been minimized while the worker was running.
    const bool pending = !cancelClose->isHidden();
    cancelClose->hide();
    if (!ok) {
        status("导出失败");
        if (!pending) {
            QMessageBox::warning(host, "生成失败", error);
            return;
        }
        QMessageBox failure(QMessageBox::Warning, "生成失败", error, QMessageBox::NoButton, host);
        failure.setObjectName("exportFailedBeforeClose");
        failure.setTextFormat(Qt::PlainText);
        failure.setInformativeText("导出没有完成，仍要关闭编辑器吗？");
        auto stay = failure.addButton("留在编辑器", QMessageBox::RejectRole);
        auto leave = failure.addButton("继续关闭", QMessageBox::AcceptRole);
        failure.setDefaultButton(stay);
        failure.setEscapeButton(stay);
        failure.exec();
        if (failure.clickedButton() == leave)
            host->close();
        return;
    }
    status((doc.projectRevision() == revision ? QString("生成完成：")
                                              : QString("已导出开始时的设计，当前工程已变化：")) +
           out + "/firmware");
    if (pending)
        host->close();
}
} // namespace studio
