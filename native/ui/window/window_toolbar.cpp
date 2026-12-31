#include "window.h"
#include "window_controls.h"
#include "resource_panel.h"
#include "catalog.h"
#include "simulator.h"

#include <QApplication>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QMenuBar>
#include <QMessageBox>
#include <QToolBar>

namespace studio {
using namespace controls;
void Window::setupToolbar() {
    auto bar = addToolBar("项目");
    bar->setMovable(false);
    bar->setObjectName("projectToolbar");
    bar->setIconSize({18, 18});
    bar->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    auto fileMenu = menuBar()->addMenu("工程");
    auto tool = [fileMenu](QString name, const QKeySequence &key, auto callback) {
        return fileMenu->addAction(name, key, fileMenu, callback);
    };
    auto show = [bar](QAction *a, Glyph shape, bool iconOnly = false) {
        a->setProperty("glyph", int(shape));
        a->setIcon(glyph(shape));
        bar->addAction(a);
        if (iconOnly)
            qobject_cast<QToolButton *>(bar->widgetForAction(a))->setToolButtonStyle(Qt::ToolButtonIconOnly);
    };
    auto mark = new QLabel;
    mark->setPixmap(glyph(Glyph::Brand).pixmap(23, 23));
    bar->addWidget(mark);
    auto brand = new QLabel("LVGL Studio");
    brand->setObjectName("brand");
    bar->addWidget(brand);
    activePage = new QLabel;
    activePage->setObjectName("activePage");
    activePage->setTextFormat(Qt::PlainText);
    activePage->setMaximumWidth(190);
    bar->addWidget(activePage);
    bar->addSeparator();
    designActions.append(tool("新建", QKeySequence::New, [this] { replaceDesign(blankProject(), 175); }));
    designActions.append(tool("打开…", QKeySequence::Open, [this] {
        auto path = QFileDialog::getOpenFileName(this, "打开原生工程", {}, "界面工程 (*.lvgs *.json)");
        if (!path.isEmpty())
            openPath(path);
    }));
    if (!editingDefinition)
        setupFiles(fileMenu);
    show(tool("保存", QKeySequence::Save, [this] { save(false); }), Glyph::Save, true);
    fileMenu->addAction("另存为…", QKeySequence::SaveAs, this, [this] { save(true); });
    fileMenu->addSeparator();
    designActions.append(tool("国漫影集", {}, [this] { openAlbum(false); }));
    designActions.append(tool("控件示例", {}, [this] { replaceDesign(galleryProject(), 100); }));
    designActions.append(
        fileMenu->addAction("温控器示例", this, [this] { replaceDesign(exampleProject(), 175); }));
    designActions.append(fileMenu->addAction("从素材目录创建四级影集…", this, [this] { openAlbum(true); }));
    fileMenu->addSeparator();
    undoAction = new QAction("撤销", this);
    redoAction = new QAction("重做", this);
    connect(undoAction, &QAction::triggered, &doc.undo, &QUndoStack::undo);
    connect(redoAction, &QAction::triggered, &doc.undo, &QUndoStack::redo);
    undoAction->setShortcut(QKeySequence::Undo);
    redoAction->setShortcut(QKeySequence::Redo);
    show(undoAction, Glyph::Undo, true);
    show(redoAction, Glyph::Redo, true);
    bar->addSeparator();
    projectSettings = tool("工程设置", {}, [this] { configureProject(); });
    projectSettings->setObjectName("projectSettings");
    show(projectSettings, Glyph::Settings);
    projectSettings->setToolTip("设置 LVGL 版本、屏幕分辨率和设备估算色深");
    zoom = integer(10, 600);
    zoom->setValue(100);
    zoom->setSuffix("%");
    zoom->setSingleStep(25);
    zoom->setToolTip("画布缩放");
    bar->addWidget(zoom);
    connect(zoom, &QSpinBox::valueChanged, &doc, &Document::setZoom);
    auto fit = new QAction("适应画布", this);
    show(fit, Glyph::Fit, true);
    connect(fit, &QAction::triggered, this, [this] {
        auto s = viewport->viewport()->size() - QSize(44, 44);
        doc.setZoom(qMin(s.width() * 100 / doc.size().width(), s.height() * 100 / doc.size().height()));
    });
    viewTarget = new QComboBox;
    viewTarget->setObjectName("viewTarget");
    viewTarget->setAccessibleName("查看导出目标");
    viewTarget->setSizeAdjustPolicy(QComboBox::AdjustToContents);
    viewTarget->addItem("工程本身", QString());
    viewTarget->setToolTip(
        "查看工程本身或它的一个导出目标。选中目标后，画布、预览、试运行、资源估算、逐页核对和"
        "独立模拟器都按该目标的屏幕尺寸、LVGL 版本、图片设置和字库灰度显示，此时只读。"
        "保存的仍是工程，导出的仍是全部目标");
    viewTargetAction = bar->addWidget(viewTarget);
    connect(viewTarget, &QComboBox::activated, this, [this](int row) {
        // The design is resolved again for the target, images included.
        QApplication::setOverrideCursor(Qt::WaitCursor);
        const bool shown = doc.setViewTarget(viewTarget->itemData(row).toString());
        QApplication::restoreOverrideCursor();
        if (!shown)
            refreshViewTarget();
    });
    auto stretch = new QWidget;
    stretch->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Preferred);
    bar->addWidget(stretch);
    auto dataAction = tool("实时数据", QKeySequence("Ctrl+Shift+D"), [this] {
        live->setVisible(!live->isVisible());
        if (live->isVisible())
            live->raise();
    });
    dataAction->setToolTip("实时数据与模拟设备（Ctrl+Shift+D）");
    show(dataAction, Glyph::Data, true);
    runAction = tool("试运行", QKeySequence(Qt::Key_F5), [this] { simulation(); });
    stopAction = tool("停止", QKeySequence("Shift+F5"), [this] { stopSimulation(false); });
    stayAction = tool("留在本页", {}, [this] { stopSimulation(true); });
    stayAction->setToolTip("结束仿真并继续编辑当前页面");
    show(stopAction, Glyph::Stop, true);
    bar->addAction(stayAction);
    show(runAction, Glyph::Play);
    bar->widgetForAction(runAction)->setObjectName("run");
    auto simulate = tool("独立模拟器", QKeySequence("Ctrl+F5"), [this] {
        if (simulator && !simulator->matches(doc)) {
            simulator->close();
            simulator = nullptr;
        }
        if (!simulator) {
            simulator = new SimulatorWindow(doc, this);
            simulator->setAttribute(Qt::WA_DeleteOnClose);
            connect(simulator, &SimulatorWindow::error, this,
                    [this](const QString &why) { status(why.section('\n', 0, 0)); });
            simulator->show();
            simulator->start();
        } else if (simulator->isMinimized())
            simulator->showNormal();
        simulator->raise();
        simulator->activateWindow();
    });
    simulate->setObjectName("openSimulator");
    show(simulate, Glyph::Display);
    bar->widgetForAction(simulate)->setObjectName("openSimulator");
    simulate->setToolTip("编译当前工程的固件代码，在独立窗口中操作真实 LVGL 界面（Ctrl+F5）");
    fileMenu->addSeparator();
    verifyAction = tool("逐页核对", QKeySequence("Ctrl+Shift+F5"), [this] {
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
    });
    verifyAction->setToolTip("后台比对生成代码与画布上每一页的首帧（Ctrl+Shift+F5）");
    exportAction = tool("导出 C", QKeySequence("Ctrl+E"), [this] { exportFiles(); });
    exportAction->setObjectName("exportFirmware");
    auto results = fileMenu->addAction(
        "查看验证结果", this, [this] { QMessageBox::information(this, "独立原生验证", checkResult); });
    auto output = new QToolButton;
    output->setText("导出");
    output->setPopupMode(QToolButton::InstantPopup);
    output->setObjectName("exportMenu");
    auto exportButton = new QAction(glyph(Glyph::Export), "导出", output);
    exportButton->setProperty("glyph", int(Glyph::Export));
    output->setDefaultAction(exportButton);
    output->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    output->setToolTip("验证生成代码或导出 C 固件");
    auto exportMenu = new QMenu(output);
    output->setMenu(exportMenu);
    exportMenu->addAction(verifyAction);
    exportMenu->addAction(results);
    exportMenu->addSeparator();
    exportMenu->addAction(exportAction);
    bar->addWidget(output);
    // Qt keeps the actions that do not fit behind this button. Its stock
    // arrow is dark in both themes and disappears under the button padding.
    if (auto overflow = bar->findChild<QToolButton *>("qt_toolbar_ext_button")) {
        overflow->setProperty("glyph", int(Glyph::Overflow));
        overflow->setIcon(glyph(Glyph::Overflow));
        overflow->setToolTip("更多操作");
    }
    if (editingDefinition) {
        fileMenu->menuAction()->setVisible(false);
        for (auto a : fileMenu->actions()) {
            a->setShortcut({});
            a->setVisible(false);
        }
        for (auto a : bar->actions()) {
            if (a == undoAction || a == redoAction || a->text() == "适应画布" ||
                bar->widgetForAction(a) == zoom)
                continue;
            a->setShortcut({});
            a->setVisible(false);
        }
        bar->addAction("顺序前移", this, [this] { doc.reorder(-1); });
        bar->addAction("顺序后移", this, [this] { doc.reorder(1); });
    }
}

void Window::configureProject() {
    auto analysis = qobject_cast<ResourcePanel *>(resources);
    if (!analysis)
        return;
    QDialog dialog(this);
    dialog.setWindowTitle("工程设置");
    dialog.setMinimumWidth(356);
    auto form = new QFormLayout(&dialog);
    spaceDialog(form);
    auto version = new QComboBox;
    version->setObjectName("lvglVersion");
    version->addItems({"8.4.0", "9.5.0"});
    version->setCurrentText(doc.version());
    auto width = integer(1, 2048), height = integer(1, 2048);
    width->setObjectName("projectWidth");
    height->setObjectName("projectHeight");
    width->setValue(doc.size().width());
    height->setValue(doc.size().height());
    auto color = new QComboBox;
    color->setObjectName("projectDepth");
    color->addItems({"16 位", "32 位"});
    color->setCurrentIndex(analysis->displayDepth() == 32);
    form->addRow("LVGL 版本", version);
    form->addRow("屏幕宽度", width);
    form->addRow("屏幕高度", height);
    form->addRow("设备色深", color);
    auto help = new QLabel(
        "尺寸应用到所有页面。色深与资源分析的设备参数同步，仅用于本机 RAM 估算，不修改固件的 lv_conf.h。");
    help->setProperty("muted", true);
    help->setWordWrap(true);
    form->addRow(help);
    auto error = new QLabel;
    error->setObjectName("settingsError");
    error->setTextFormat(Qt::PlainText);
    error->setWordWrap(true);
    error->hide();
    form->addRow(error);
    auto buttons = new QDialogButtonBox;
    buttons->addButton("应用", QDialogButtonBox::AcceptRole);
    buttons->addButton("取消", QDialogButtonBox::RejectRole);
    form->addRow(buttons);
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(&doc, &Document::message, error, &QLabel::setText);
    connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        const QSize size(width->value(), height->value());
        if ((size != doc.size() || version->currentText() != doc.version()) &&
            !doc.changeProject(
                {{"width", size.width()}, {"height", size.height()}, {"lvgl", version->currentText()}})) {
            error->show();
            return;
        }
        analysis->setDisplayDepth(color->currentIndex() ? 32 : 16);
        dialog.accept();
    });
    dialog.exec();
}
} // namespace studio
