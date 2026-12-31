#include "window.h"
#include "window_controls.h"
#include "appearance.h"
#include "resource_panel.h"
#include <QTabBar>
#include "catalog.h"
#include "scene.h"
#include <QApplication>
#include <QCloseEvent>
#include <QDockWidget>
#include <QMenuBar>
#include <QPainter>
#include <QPushButton>
#include <QScreen>
#include <QScrollBar>
#include <QSettings>
#include <QStatusBar>
#include <QTabWidget>
#include <QScopedValueRollback>

namespace studio {
namespace {
class Workspace final : public QScrollArea {
    QPixmap tile{20, 20};
    bool lastDark = false, initialized = false;

protected:
    void paintEvent(QPaintEvent *) override {
        const bool dark = palette().window().color().lightness() < 128;
        if (!initialized || lastDark != dark) {
            initialized = true;
            lastDark = dark;
            const auto &colors = theme(dark);
            tile.fill(colors.workspace);
            QPainter p(&tile);
            p.setPen(colors.dot);
            p.drawPoint(10, 10);
        }
        QPainter p(viewport());
        p.drawTiledPixmap(viewport()->rect(), tile);
    }
};
} // namespace
using namespace controls;

Window::Window(QWidget *parent, bool definitionEditor)
    : QMainWindow(parent), preview(doc, QApplication::applicationDirPath()),
      editingDefinition(definitionEditor) {
    if (editingDefinition)
        setWindowFlags(Qt::Widget);
    setObjectName("LVGLStudio");
    resize(1260, 820);
    setMinimumSize(820, 560);
    setDockOptions(AllowTabbedDocks | AllowNestedDocks);
    applyAppearance(this);
    viewport = new Workspace;
    viewport->setObjectName("workspace");
    viewport->setAlignment(Qt::AlignCenter);
    canvas = new Canvas(doc, preview);
    viewport->setWidget(canvas);
    setCentralWidget(viewport);
    canvas->setAutoFillBackground(false);
    setupNavigation();
    setupProperties();
    setupToolbar();
    setupStructureTools();
    setupEditing();
    setupStatus();
    setupViewMenu();
    connectDocument();
    if (editingDefinition) {
        setContextMenuPolicy(Qt::NoContextMenu);
        for (auto d : {left, right, advanced, live})
            d->setFeatures(QDockWidget::NoDockWidgetFeatures);
        advanced->setFeatures(QDockWidget::DockWidgetClosable);
        delivery.showVerification(false);
        resizeDocks({left, right}, {205, 296}, Qt::Horizontal);
    } else
        restoreLayout();
    device.loadSamples();
    refreshAll();
    refreshMode();
    device.displaySample();
    doc.setZoom(175);
    doc.select("warning");
    preview.refresh();
}

void Window::setupStatus() {
    connect(&delivery, &Delivery::status, this, &Window::status);
    delivery.setup(verifyAction, exportAction);
    stateLabel = new QLabel;
    frameLabel = new QLabel;
    stateLabel->setObjectName("modeStatus");
    frameLabel->setObjectName("previewStatus");
    frameLabel->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    statusBar()->insertWidget(0, stateLabel);
    statusBar()->addWidget(frameLabel, 1);
    viewLabel = new QLabel;
    viewLabel->setObjectName("viewTargetStatus");
    viewLabel->setTextFormat(Qt::PlainText);
    statusBar()->insertWidget(1, viewLabel);
    viewLabel->hide();
}

void Window::setupViewMenu() {
    auto view = menuBar()->addMenu("视图");
    addAppearanceMenu(view, this);
    view->addSeparator();
    if (editingDefinition)
        view->menuAction()->setVisible(false);
    for (auto d : {left, right, advanced, live})
        view->addAction(d->toggleViewAction());
    if (!editingDefinition) {
        auto analysis = new ResourcePanel(doc, verifyAction, this);
        resources = analysis;
        tabifyDockWidget(advanced, live);
        tabifyDockWidget(live, resources);
        view->addAction(resources->toggleViewAction());
        connect(&delivery, &Delivery::compiledSize, analysis, &ResourcePanel::setCompiled);
        connect(analysis, &ResourcePanel::locate, this, [this](const QString &page, const QString &id) {
            if (doc.mode() == Document::Running)
                doc.pause();
            if (!doc.switchPage(page))
                return;
            pageFilter->clear();
            left->findChild<QTabWidget *>("navigatorTabs")->setCurrentIndex(0);
            if (!doc.select(id) || id.isEmpty())
                return;
            const auto w = doc.selectedWidget();
            const auto center = canvas->fromDevice(
                {w["x"].toInt() + w["w"].toInt() / 2, w["y"].toInt() + w["h"].toInt() / 2});
            viewport->ensureVisible(center.x(), center.y());
            if (!w["canvasVisible"].toBool())
                status("已定位图层，该控件在画布中隐藏。");
        });
    }
    view->addAction("召回实时数据窗口", this, [this] {
        live->setFloating(false);
        addDockWidget(Qt::BottomDockWidgetArea, live);
        if (resources && !resources->isFloating())
            tabifyDockWidget(resources, live);
        else if (!advanced->isFloating())
            tabifyDockWidget(advanced, live);
        live->show();
        live->raise();
    });
    view->addAction("重启预览进程", &preview, &Preview::restart);
    auto alignment = menuBar()->addMenu("对齐");
    const QPair<QString, Qt::AlignmentFlag> edges[] = {
        {"左对齐", Qt::AlignLeft},  {"水平居中", Qt::AlignHCenter}, {"右对齐", Qt::AlignRight},
        {"顶部对齐", Qt::AlignTop}, {"垂直居中", Qt::AlignVCenter}, {"底部对齐", Qt::AlignBottom}};
    for (const auto &edge : edges)
        alignment->addAction(edge.first, this, [this, edge] {
            if (doc.selections().size() < 2)
                status("按住 Ctrl 多选控件，以最后选中的控件为基准对齐。");
            else
                doc.alignSelection(edge.second);
        });
    editors.append(alignment);
    if (!editingDefinition)
        setupHelp();
}

void Window::connectDocument() {
    connect(&doc, &Document::resetView, this, &Window::refreshAll);
    connect(&doc, &Document::selectionChanged, this, &Window::refreshSelection);
    connect(&doc, &Document::zoomChanged, this, [this] {
        QSignalBlocker guard(zoom);
        zoom->setValue(doc.zoom());
    });
    connect(&doc, &Document::modeChanged, this, &Window::refreshMode);
    connect(&doc, &Document::sampleChanged, &device, &LivePanel::displaySample);
    connect(&doc, &Document::confirmationRequested, &device, &LivePanel::confirmRequest);
    connect(&doc, &Document::message, this, &Window::status);
    connect(&doc.undo, &QUndoStack::indexChanged, this, &Window::refreshTitle);
    connect(&preview, &Preview::updated, this, [this] {
        stateLabel->setVisible(preview.ready());
        frameLabel->setText(preview.ready() ? QString() : preview.status());
        device.updateProgress(preview);
    });
    connect(&preview, &Preview::fault, this, &Window::status);
}

void Window::setupProperties() {
    connect(&inspector, &WidgetInspector::status, this, &Window::status);
    connect(&inspector, &WidgetInspector::refreshSelection, this, &Window::refreshSelection);
    connect(&inspector, &WidgetInspector::editDataPoints, this, &Window::editDataPoints);
    connect(&inspector, &WidgetInspector::dataChanged, &device, &LivePanel::showDataValues);
    connect(&pageInspector, &PageInspector::editTargets, this, &Window::editTargets);
    connect(&pageInspector, &PageInspector::status, this, &Window::status);
    connect(&device, &LivePanel::simulation, this, &Window::simulation);
    connect(&device, &LivePanel::status, this, &Window::status);
    connect(&device, &LivePanel::sampleDisplayed, this, [this](const QString &tip) {
        stateLabel->setToolTip(tip);
        updateLinks();
    });

    auto sheet = inspector.setup();
    inspection = new QStackedWidget;
    inspection->addWidget(sheet);
    inspection->addWidget(device.setupMonitor());
    if (editingDefinition) {
        auto hint = new QLabel("点选组件子项查看属性\n\n可在控件库中添加子项\n在布局菜单中编组和调整顺序");
        hint->setProperty("muted", true);
        hint->setAlignment(Qt::AlignCenter);
        inspection->addWidget(hint);
    } else
        editors.append(pageInspector.setup(inspection));
    right = dock(this, "inspector", "控件属性", Qt::RightDockWidgetArea, inspection);
    right->setMinimumWidth(280);
    inspector.filter();
    advanced = inspector.setupAdvanced();
    live = device.setup(this);
}

void Window::refreshAll() {
    QScopedValueRollback<bool> guard(updating, true);
    device.refreshSamples();
    library.refresh();
    auto pg = doc.project()["pages"].toArray();
    pages->clear();
    inspector.setPages(pg);
    for (auto item : pg) {
        auto obj = item.toObject();
        auto name = obj["name"].toString(), id = obj["id"].toString();
        auto row = new QListWidgetItem(name, pages);
        row->setData(Qt::UserRole, id);
        row->setToolTip(name.trimmed());
        if (id == doc.pageId())
            pages->setCurrentItem(row);
    }
    filterPages();
    updateLinks();
    layers->setUpdatesEnabled(false);
    layers->clear();
    const auto items = doc.widgets();
    for (int i = items.size() - 1; i >= 0; --i) {
        const auto w = items.at(i).toObject();
        auto id = w["id"].toString();
        auto item = new QListWidgetItem(layerName(w), layers);
        item->setToolTip(id);
        item->setData(Qt::UserRole, id);
        item->setData(Qt::UserRole + 1, i);
    }
    layers->setUpdatesEnabled(true);
    refreshViewTarget();
    refreshSelection();
    refreshTitle();
}
void Window::refreshViewTarget() {
    // The list follows the project and the choice follows the document: a
    // viewed target that was removed or renamed has fallen back there already.
    QStringList listed;
    for (int i = 1; i < viewTarget->count(); ++i)
        listed.append(viewTarget->itemData(i).toString());
    const auto names = targetNames(doc.project());
    QSignalBlocker guard(viewTarget);
    if (listed != names) {
        while (viewTarget->count() > 1)
            viewTarget->removeItem(1);
        for (const auto &name : names)
            viewTarget->addItem(name, name);
    }
    viewTarget->setCurrentIndex(qMax(0, viewTarget->findData(doc.viewTarget())));
    viewTargetAction->setVisible(!names.isEmpty() && !editingDefinition);
    const bool viewing = doc.readOnly();
    for (auto container : editors) {
        // A tool button takes its state from its action whenever that changes.
        auto button = qobject_cast<QToolButton *>(container);
        if (button && button->defaultAction())
            button->defaultAction()->setEnabled(!viewing);
        else
            container->setEnabled(!viewing);
    }
    const auto notice = doc.readOnlyNotice();
    if (viewLabel->text() != notice) {
        // The notice takes the place of a message that is still up: the
        // status bar would draw the two on top of each other.
        statusBar()->clearMessage();
        viewLabel->setText(notice);
        viewLabel->setVisible(viewing);
    }
}
void Window::refreshSelection() {
    QScopedValueRollback<bool> guard(updating, true);
    inspector.refreshDataChoices();
    const auto w = doc.selectedWidget();
    right->setWindowTitle(doc.mode() == Document::Running     ? "仿真监视"
                          : w.isEmpty() && !editingDefinition ? "页面属性"
                                                              : "控件属性");
    inspector.setEditable(!w.value("locked").toBool() && !doc.readOnly());
    inspection->setCurrentIndex(doc.mode() == Document::Running ? 1 : w.isEmpty() ? 2 : 0);
    device.updateMonitor();
    // The inspector is behind the empty-selection or simulation pane here.
    // Keep its field layout intact across a page switch for the next click.
    if (w.isEmpty()) {
        if (!editingDefinition)
            pageInspector.refresh();
        layers->setCurrentRow(-1, QItemSelectionModel::Clear);
        inspector.refreshDraft();
        return;
    }
    if (doc.selections().size() > 1 || layers->selectedItems().size() != 1 || !layers->currentItem() ||
        layers->currentItem()->data(Qt::UserRole).toString() != doc.selection()) {
        layers->setCurrentRow(layers->count() - 1 - doc.selectedRow(), QItemSelectionModel::ClearAndSelect);
        if (doc.selections().size() > 1) {
            const auto ids = doc.selections();
            const QSet<QString> selected(ids.begin(), ids.end());
            for (int i = 0; i < layers->count(); ++i)
                if (selected.contains(layers->item(i)->data(Qt::UserRole).toString()))
                    layers->item(i)->setSelected(true);
        }
    }
    inspector.refreshWidget(w);
    inspector.refreshDraft();
}
void Window::refreshTitle() {
    auto name = doc.path().isEmpty()
                    ? (doc.project()["example"] == "album" ? QString("国漫影集") : QString("未命名工程"))
                    : QFileInfo(doc.path()).fileName();
    const auto title = doc.page()["name"].toString().trimmed();
    activePage->setText(" /  " + activePage->fontMetrics().elidedText(title, Qt::ElideRight, 150));
    activePage->setToolTip(title);
    setWindowTitle((doc.dirty() ? "* " : "") + name + "   ·   LVGL Studio");
    // Undoing would change the project behind the export target that is viewed.
    const bool edit = doc.mode() != Document::Running && !doc.readOnly();
    undoAction->setEnabled(edit && doc.undo.canUndo());
    redoAction->setEnabled(edit && doc.undo.canRedo());
    projectSettings->setEnabled(edit);
    stateLabel->setText(doc.mode() == Document::Running  ? "正在仿真"
                        : doc.mode() == Document::Paused ? "暂停编辑"
                                                         : "就绪");
    // The settings of the project, also while an export target is viewed.
    projectSettings->setToolTip(QString("工程设置   LVGL %1   %2 × %3\n修改版本、屏幕尺寸和设备色深")
                                    .arg(doc.project()["lvgl"].toString())
                                    .arg(doc.project()["width"].toInt())
                                    .arg(doc.project()["height"].toInt()));
}
void Window::refreshMode() {
    const bool run = doc.mode() == Document::Running, design = doc.mode() == Document::Design;
    auto tabs = left->findChild<QTabWidget *>("navigatorTabs");
    if (run && !tabs->tabBar()->isHidden()) {
        previousTab = tabs->currentIndex();
        tabs->setCurrentIndex(0);
        tabs->tabBar()->hide();
    } else if (!run && tabs->tabBar()->isHidden()) {
        tabs->tabBar()->show();
        tabs->setCurrentIndex(previousTab);
    }
    left->setWindowTitle(run ? "页面跳转" : "工程");
    layerPanel->setVisible(!run);
    pageTools->setVisible(!run);
    filterPages();
    pages->setVisible(!run);
    links->setVisible(run);
    for (auto a : designActions)
        a->setEnabled(design);
    viewTarget->setEnabled(design);
    stopAction->setEnabled(!design);
    stayAction->setEnabled(!design);
    if (!editingDefinition) {
        stopAction->setVisible(!design);
        stayAction->setVisible(!design);
    }
    runAction->setProperty("glyph", int(run ? Glyph::Pause : Glyph::Play));
    runAction->setIcon(glyph(run ? Glyph::Pause : Glyph::Play));
    runAction->setText(run ? "暂停" : design ? "试运行" : "继续");
    device.refreshMode();
    refreshTitle();
    refreshSelection();
}
void Window::simulation() {
    if (doc.mode() == Document::Running) {
        doc.pause();
        return;
    }
    if (doc.mode() == Document::Design) {
        originScroll = {viewport->horizontalScrollBar()->value(), viewport->verticalScrollBar()->value()};
        device.resetRequests();
    }
    if (inspector.hasDrafts())
        status("试运行仅使用已应用的设置。");
    doc.run();
}
void Window::stopSimulation(bool stay) {
    doc.stop(stay);
    if (!stay) {
        viewport->horizontalScrollBar()->setValue(originScroll.x());
        viewport->verticalScrollBar()->setValue(originScroll.y());
    }
}
void Window::status(const QString &text) {
    statusBar()->showMessage(text, 6500);
}
void Window::startExport(const QString &out) {
    delivery.startExport(out);
}

void Window::restoreLayout() {
    QSettings prefs;
    if (!prefs.contains("layout")) {
        resizeDocks({left, right}, {205, 296}, Qt::Horizontal);
        return;
    }
    restoreGeometry(prefs.value("geometry").toByteArray());
    restoreState(prefs.value("layout").toByteArray(), 1);
    for (auto d : {left, right, advanced, live, resources}) {
        if (!d)
            continue;
        if (!d->isFloating())
            continue;
        bool onScreen = false;
        for (auto *s : QApplication::screens())
            if (s->availableGeometry().contains(d->frameGeometry().center()))
                onScreen = true;
        if (!onScreen)
            d->setFloating(false);
    }
}
void Window::resizeEvent(QResizeEvent *event) {
    QMainWindow::resizeEvent(event);
    if (!resources)
        return;
    delivery.showVerification(width() >= 960);
}
void Window::closeEvent(QCloseEvent *event) {
    if (delivery.deferClose()) {
        event->ignore();
        return;
    }
    if (!canReplace()) {
        event->ignore();
        return;
    }
    if (!editingDefinition)
        finishFiles();
    QSettings prefs;
    prefs.setValue("geometry", saveGeometry());
    prefs.setValue("layout", saveState(1));
    event->accept();
}
} // namespace studio
