#include "window.h"
#include "window_controls.h"
#include "appearance.h"
#include "resource_panel.h"
#include <QTabBar>
#include <QShortcut>
#include "simulator.h"
#include "exporter.h"
#include "catalog.h"
#include "scene.h"
#include <QApplication>
#include <QCloseEvent>
#include <QDockWidget>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QHeaderView>
#include <QMenuBar>
#include <QPainter>
#include <QMessageBox>
#include <QPushButton>
#include <QScreen>
#include <QScrollBar>
#include <QSplitter>
#include <QSettings>
#include <QStatusBar>
#include <QTabWidget>
#include <QTime>
#include <QToolBar>
#include <QVBoxLayout>
#include <QRegularExpressionValidator>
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
    setupAdvanced();
    setupData();
    setupToolbar();
    setupStructureTools();
    setupEditing();
    checkLabel = new QLabel;
    checkLabel->setObjectName("verificationStatus");
    statusBar()->addWidget(checkLabel);
    cancelClose = new QPushButton("取消关闭");
    cancelClose->setObjectName("cancelCloseAfterExport");
    cancelClose->setToolTip("继续导出，完成后保留编辑器窗口");
    statusBar()->addPermanentWidget(cancelClose);
    cancelClose->hide();
    connect(cancelClose, &QPushButton::clicked, this, [this] {
        cancelClose->hide();
        status("已取消关闭，导出继续进行。");
    });
    connect(&verifier, &Verifier::progress, this, [this](const QString &msg) {
        statusBar()->showMessage(msg);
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
    });
    connect(&doc, &Document::contentChanged, this, &Window::expireVerification);
    connect(&doc, &Document::viewTargetChanged, this, &Window::expireForView);
    connect(&doc, &Document::sampleChanged, this, &Window::expireVerification);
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
        connect(&verifier, &Verifier::compiledSize, analysis, &ResourcePanel::setCompiled);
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
    connect(&doc, &Document::resetView, this, &Window::refreshAll);
    connect(&doc, &Document::selectionChanged, this, &Window::refreshSelection);
    connect(&doc, &Document::zoomChanged, this, [this] {
        QSignalBlocker guard(zoom);
        zoom->setValue(doc.zoom());
    });
    connect(&doc, &Document::modeChanged, this, &Window::refreshMode);
    connect(&doc, &Document::sampleChanged, this, &Window::displaySample);
    connect(&doc, &Document::confirmationRequested, this, [this] {
        confirmation->setProperty("waiting", true);
        confirmations.append("confirm");
        confirmation->setText(QString("收到确认请求 × %1，等待设备回执").arg(confirmations.size()));
        updateMonitor();
        status(confirmation->text());
    });
    connect(&doc, &Document::message, this, &Window::status);
    connect(&doc.undo, &QUndoStack::indexChanged, this, &Window::refreshTitle);
    connect(&preview, &Preview::updated, this, [this] {
        stateLabel->setVisible(preview.ready());
        frameLabel->setText(preview.ready() ? QString() : preview.status());
        if (!videoProgress->isHidden() && preview.ready()) {
            const auto position = preview.frameContext().value("videoMs").toInt(-1);
            if (position >= 0)
                videoProgress->setValue(position);
        }
    });
    connect(&preview, &Preview::fault, this, &Window::status);
    if (editingDefinition) {
        setContextMenuPolicy(Qt::NoContextMenu);
        for (auto d : {left, right, advanced, live})
            d->setFeatures(QDockWidget::NoDockWidgetFeatures);
        advanced->setFeatures(QDockWidget::DockWidgetClosable);
        checkLabel->hide();
        resizeDocks({left, right}, {205, 296}, Qt::Horizontal);
    } else
        restoreLayout();
    loadSamples();
    refreshAll();
    refreshMode();
    displaySample();
    doc.setZoom(175);
    doc.select("warning");
    preview.refresh();
}

QString Window::draftKey() const {
    return doc.pageId() + "/" + doc.selection();
}
void Window::setupAdvanced() {
    auto panel = new QWidget;
    auto column = new QVBoxLayout(panel);
    auto row = new QHBoxLayout;
    column->addLayout(row);
    column->addStretch();
    draftLabel = new QLabel;
    draftLabel->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    row->addWidget(draftLabel, 1);
    draftSignal = sources();
    draftAction = actionsList();
    draftTarget = new QComboBox;
    // Both selectors refer to the same page list. The inspector allows
    // editing an existing jump without opening the full draft panel.
    auto target = qobject_cast<QComboBox *>(inputs["target"]);
    target->setModel(draftTarget->model());
    target->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
    draftSignal->setObjectName("draftSignal");
    draftAction->setObjectName("draftAction");
    for (auto w : {draftSignal, draftAction, draftTarget}) {
        w->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
        w->setMinimumWidth(108);
        row->addWidget(w, 1);
    }
    auto save = button("应用", row);
    auto cancel = button("放弃", row);
    advanced = dock(this, "configuration", "事件与数据配置", Qt::BottomDockWidgetArea, panel);
    advanced->hide();
    advanced->setMinimumWidth(580);
    auto draft = [this](QComboBox *sender) {
        if (updating || doc.selection().isEmpty())
            return;
        auto key = draftKey();
        auto patch = drafts.value(key).patch;
        if (sender == signal || sender == draftSignal)
            patch["visibleSignal"] = sender->currentData().toString();
        if (sender == action || sender == draftAction || sender == draftTarget) {
            QString act = sender == draftTarget ? draftAction->currentData().toString()
                                                : sender->currentData().toString();
            patch["action"] = act;
            patch["target"] = act == "push" ? draftTarget->currentData().toString() : QString();
        }
        if (!drafts.contains(key) && (sender == signal || (sender == action && patch["action"] != "push"))) {
            doc.changeWidget(patch);
            return;
        }
        drafts[key] = {patch, doc.projectRevision()};
        advanced->show();
        advanced->raise();
        refreshDraft();
    };
    for (auto combo : {signal, action, draftSignal, draftAction, draftTarget})
        connect(combo, &QComboBox::activated, this, [combo, draft] { draft(combo); });
    connect(save, &QPushButton::clicked, this, [this] {
        auto key = draftKey();
        if (!drafts.contains(key))
            return;
        if (drafts[key].revision != doc.projectRevision()) {
            drafts[key].revision = doc.projectRevision();
            refreshDraft();
            status("工程已变化，请核对后再次应用。");
            return;
        }
        const auto patch = drafts[key].patch;
        auto target = doc.selectedWidget();
        for (auto i = patch.begin(); i != patch.end(); ++i)
            target[i.key()] = i.value();
        if (doc.changeWidget(patch) || target == doc.selectedWidget())
            drafts.remove(key);
        refreshDraft();
    });
    connect(cancel, &QPushButton::clicked, this, [this] {
        drafts.remove(draftKey());
        refreshDraft();
    });
}
void Window::refreshDraft() {
    QScopedValueRollback<bool> guard(updating, true);
    auto w = doc.selectedWidget();
    const QString key = draftKey();
    bool dirty = drafts.contains(key);
    QJsonObject patch = drafts.value(key).patch;
    for (auto i = patch.begin(); i != patch.end(); ++i)
        w[i.key()] = i.value();
    for (auto c : {signal, draftSignal})
        choose(c, w["visibleSignal"].toString());
    for (auto c : {action, draftAction})
        choose(c, w["action"].toString());
    choose(draftTarget, w["target"].toString());
    if (draftTarget->currentIndex() < 0)
        draftTarget->setCurrentIndex(0);
    draftTarget->setEnabled(w["action"] == "push");
    auto target = qobject_cast<QComboBox *>(inputs["target"]);
    target->setCurrentIndex(w["action"] == "push" ? draftTarget->currentIndex() : -1);
    target->setEnabled(w["action"] == "push" && w["type"] == "button");
    const auto name = w.isEmpty() ? QString() : layerName(w);
    draftLabel->setTextFormat(Qt::PlainText);
    selectedName->setTextFormat(Qt::PlainText);
    draftLabel->setText(dirty ? "未应用 · " + name : name);
    selectedName->setText(w.isEmpty() ? "请在画布上选择控件" : name + (dirty ? "  ·  有草稿" : ""));
    if (doc.selections().size() > 1)
        selectedName->setText(QString("已选 %1 项 · 编辑 %2").arg(doc.selections().size()).arg(name));
    const bool locked = w.value("locked").toBool();
    if (locked)
        selectedName->setText(selectedName->text() + "  ·  已锁定");
    if (!w.isEmpty())
        selectedName->setToolTip(key);
    advanced->widget()->setEnabled(!locked && !w.isEmpty() && doc.mode() != Document::Running &&
                                   !doc.readOnly());
}

void Window::setupData() {
    auto panel = new QWidget;
    auto layout = new QVBoxLayout(panel);
    auto controls = new QHBoxLayout;
    layout->addLayout(controls);
    manualTemp = integer(-200, 1000);
    manualTemp->setSuffix(" °C");
    manualTemp->setObjectName("temperature");
    auto tri = []() {
        return choices({{"无数据", ""}, {"关", "off"}, {"开", "on"}});
    };
    manualAlarm = tri();
    manualDoor = tri();
    manualAlarm->setObjectName("alarm");
    manualDoor->setObjectName("door");
    controls->addWidget(new QLabel("温度"));
    controls->addWidget(manualTemp);
    controls->addWidget(new QLabel("高温告警"));
    controls->addWidget(manualAlarm);
    controls->addWidget(new QLabel("门开告警"));
    controls->addWidget(manualDoor);
    auto reply = button("模拟确认回执", controls);
    reply->setObjectName("reply");
    connect(reply, &QPushButton::clicked, this, [this] {
        if (!confirmation->property("waiting").toBool()) {
            status("没有待确认的设备请求。");
            return;
        }
        confirmation->setProperty("waiting", false);
        confirmation->setText("设备已关闭告警");
        auto sample = doc.sample();
        sample.alarm = false;
        doc.setSample(sample);
    });
    confirmation = new QLabel("等待界面事件");
    controls->addWidget(confirmation, 1);
    auto manual = [this] {
        if (updating)
            return;
        auto flag = [](QComboBox *c) -> std::optional<bool> {
            if (!c->currentIndex())
                return {};
            return c->currentIndex() == 2;
        };
        play->setChecked(false);
        auto sample = doc.sample();
        sample.temperature = manualTemp->value();
        sample.alarm = flag(manualAlarm);
        sample.door = flag(manualDoor);
        doc.setSample(sample);
    };
    connect(manualTemp, &QSpinBox::valueChanged, this, manual);
    connect(manualAlarm, &QComboBox::activated, this, manual);
    connect(manualDoor, &QComboBox::activated, this, manual);
    auto content = new QHBoxLayout;
    layout->addLayout(content);
    // The data points the project defines. An empty value: not sent yet.
    dataValues = new QTableWidget(0, 2);
    dataValues->setObjectName("dataValues");
    dataValues->setHorizontalHeaderLabels({"数据点", "模拟值"});
    dataValues->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    dataValues->verticalHeader()->setVisible(false);
    dataValues->setShowGrid(false);
    dataValues->setSelectionMode(QAbstractItemView::SingleSelection);
    dataValues->setMinimumHeight(100);
    dataValues->setMaximumHeight(160);
    dataValues->setMinimumWidth(200);
    dataValues->hide();
    content->addWidget(dataValues, 1);
    connect(dataValues, &QTableWidget::itemChanged, this, [this](QTableWidgetItem *item) {
        if (updating || item->column() != 1)
            return;
        const auto id = item->data(Qt::UserRole).toString();
        const auto *point = findData(doc.dataPoints(), id);
        if (!point)
            return;
        auto sample = doc.sample();
        const auto text = item->text();
        bool ok = true;
        if (text.isEmpty()) {
            sample.custom.remove(id);
        } else if (point->type == "text") {
            ok = text.toUtf8().size() <= point->length;
            sample.custom[id] = text;
        } else {
            const int number = text.trimmed().toInt(&ok);
            const int low = point->type == "bool" ? 0 : point->minimum;
            const int high = point->type == "bool" ? 1 : point->maximum;
            ok = ok && number >= low && number <= high;
            sample.custom[id] = number;
        }
        if (!ok) {
            status(point->type == "text"   ? QString("%1 最多 %2 字节。").arg(id).arg(point->length)
                   : point->type == "bool" ? id + " 只能是 0 或 1，留空表示未发送。"
                                           : QString("%1 须为 %2 至 %3 的整数，留空表示未发送。")
                                                 .arg(id)
                                                 .arg(point->minimum)
                                                 .arg(point->maximum));
            showDataValues();
            return;
        }
        play->setChecked(false);
        doc.setSample(sample);
    });
    samples = new QTableWidget(0, 3);
    samples->setObjectName("groups");
    samples->setHorizontalHeaderLabels({"温度 °C", "高温告警", "门开告警"});
    samples->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    samples->verticalHeader()->setVisible(false);
    samples->setShowGrid(false);
    samples->setSelectionBehavior(QAbstractItemView::SelectRows);
    samples->setSelectionMode(QAbstractItemView::SingleSelection);
    samples->setMinimumHeight(100);
    samples->setMaximumHeight(160);
    content->addWidget(samples, 1);
    auto groups = new QVBoxLayout;
    content->addLayout(groups);
    auto append = [this] {
        if (samples->rowCount() >= 64)
            return;
        int row = samples->rowCount();
        samples->insertRow(row);
        auto v = doc.sample();
        samples->setItem(row, 0, new QTableWidgetItem(QString::number(v.temperature)));
        for (int k = 1; k < 3; ++k) {
            auto item = new QTableWidgetItem;
            item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable | Qt::ItemIsUserCheckable);
            item->setCheckState((k == 1 ? v.alarm : v.door).value_or(false) ? Qt::Checked : Qt::Unchecked);
            samples->setItem(row, k, item);
        }
    };
    connect(button("+ 添加当前组", groups), &QPushButton::clicked, this, append);
    connect(button("移除选中组", groups), &QPushButton::clicked, this, [this] {
        if (samples->rowCount() > 2 && samples->currentRow() >= 0) {
            samples->removeRow(samples->currentRow());
            sampleIndex = -1;
        }
    });
    connect(button("保存到工程", groups), &QPushButton::clicked, this, [this] {
        QJsonArray rows;
        for (int i = 0; i < samples->rowCount(); ++i) {
            bool ok = false;
            int t = samples->item(i, 0)->text().toInt(&ok);
            if (!ok || t < -200 || t > 1000) {
                status("温度须为 -200 至 1000 之间的整数。");
                return;
            }
            rows.append(QJsonObject{{"temperature", t},
                                    {"alarm", samples->item(i, 1)->checkState() == Qt::Checked},
                                    {"door", samples->item(i, 2)->checkState() == Qt::Checked}});
        }
        if (doc.mode() == Document::Running) {
            status("请暂停后将模拟设置写入设计稿。");
            return;
        }
        // Refused with its own message while an export target is viewed.
        const bool editable = !doc.readOnly();
        doc.changeProject({{"simulation", QJsonObject{{"interval", interval->value()}, {"groups", rows}}}});
        if (editable)
            status("已应用模拟设置，保存工程后保留。正式 C 不含模拟组。");
    });
    auto timing = new QVBoxLayout;
    content->addLayout(timing);
    interval = integer(200, 3600000);
    interval->setObjectName("interval");
    interval->setSuffix(" ms");
    interval->setSingleStep(100);
    timing->addWidget(interval);
    play = button("自动轮播", timing);
    play->setObjectName("play");
    play->setCheckable(true);
    connect(button("下一组", timing), &QPushButton::clicked, this, [this] { applySample(sampleIndex + 1); });
    connect(samples, &QTableWidget::cellDoubleClicked, this, [this](int row, int col) {
        if (col != 0)
            applySample(row);
    });
    connect(play, &QPushButton::toggled, this, [this](bool on) {
        remaining = -1;
        cycle.stop();
        if (on && doc.mode() == Document::Running) {
            applySample(sampleIndex + 1);
            cycle.start(interval->value());
        }
        updateMonitor();
    });
    connect(&cycle, &QTimer::timeout, this, [this] {
        if (doc.mode() == Document::Running) {
            applySample(sampleIndex + 1);
            cycle.setInterval(interval->value());
        }
    });
    connect(interval, &QSpinBox::valueChanged, this, [this](int ms) {
        remaining = -1;
        if (cycle.isActive())
            cycle.setInterval(ms);
    });
    live = dock(this, "liveData", "实时数据  ·  模拟设备", Qt::BottomDockWidgetArea, panel);
    live->setMinimumWidth(620);
    live->hide();
}
void Window::loadSamples() {
    play->setChecked(false);
    sampleIndex = -1;
    remaining = -1;
    auto simulator = doc.project()["simulation"].toObject();
    loadedSimulation = simulator;
    auto groups = simulator["groups"].toArray();
    if (groups.isEmpty())
        groups = {QJsonObject{{"temperature", 36}}, QJsonObject{{"temperature", 88}, {"alarm", true}},
                  QJsonObject{{"temperature", 88}, {"door", true}}};
    interval->setValue(simulator["interval"].toInt(2000));
    samples->setRowCount(0);
    for (auto group : groups) {
        const auto v = group.toObject();
        int row = samples->rowCount();
        samples->insertRow(row);
        samples->setItem(row, 0, new QTableWidgetItem(QString::number(v["temperature"].toInt())));
        for (int k = 1; k < 3; ++k) {
            auto item = new QTableWidgetItem;
            item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable | Qt::ItemIsUserCheckable);
            item->setCheckState(v[k == 1 ? "alarm" : "door"].toBool() ? Qt::Checked : Qt::Unchecked);
            samples->setItem(row, k, item);
        }
    }
    if (doc.mode() == Document::Design) {
        confirmations.clear();
        confirmation->setText("等待界面事件");
    }
}
void Window::applySample(int n) {
    if (!samples->rowCount())
        return;
    int row = n % samples->rowCount();
    bool ok = false;
    int t = samples->item(row, 0)->text().toInt(&ok);
    if (!ok || t < -200 || t > 1000) {
        play->setChecked(false);
        status("模拟温度无效，轮播已停止。");
        return;
    }
    sampleIndex = row;
    samples->selectRow(row);
    // A group carries the three built-in values. The others stay as they are.
    auto sample = doc.sample();
    sample.temperature = t;
    sample.alarm = samples->item(row, 1)->checkState() == Qt::Checked;
    sample.door = samples->item(row, 2)->checkState() == Qt::Checked;
    doc.setSample(sample);
}
void Window::displaySample() {
    showDataValues();
    QScopedValueRollback<bool> guard(updating, true);
    auto v = doc.sample();
    manualTemp->setValue(v.temperature);
    auto index = [](std::optional<bool> b) {
        return b ? (*b ? 2 : 1) : 0;
    };
    manualAlarm->setCurrentIndex(index(v.alarm));
    manualDoor->setCurrentIndex(index(v.door));
    stateLabel->setToolTip(
        doc.project()["example"] == "album"
            ? "国漫影集"
            : QString("  模拟设备    %1 °C    告警 %2  ").arg(v.temperature).arg(manualAlarm->currentText()));
    updateLinks();
    updateMonitor();
}
void Window::updateMonitor() {
    if (doc.mode() != Document::Running)
        return;
    sessionPage->setText(doc.page()["name"].toString().trimmed());
    const bool album = doc.project()["example"] == "album";
    editSample->setVisible(!album);
    videoProgress->hide();
    valueCaption->setText(album ? "浏览位置" : "模拟输入");
    requestCaption->setText(album ? "快捷键" : "设备请求");
    if (album) {
        const auto id = doc.widgetById("media").value("videoId").toString();
        const QStringList steps{"首页", doc.pageId() == "overview" ? "总览" : "作品", "分类", "详情"};
        sessionValue->setText(
            QString("%1 / 4    %2").arg(doc.stackDepth()).arg(steps.value(doc.stackDepth() - 1)));
        if (!id.isEmpty())
            for (auto value : doc.project()["videos"].toArray()) {
                const auto clip = value.toObject();
                if (clip["id"] != id)
                    continue;
                const int ms = clip["durationMs"].toInt();
                valueCaption->setText("视频播放");
                sessionValue->setText("静音循环    " + QTime::fromMSecsSinceStartOfDay(ms).toString(
                                                           ms >= 3600000 ? "hh:mm:ss" : "mm:ss"));
                videoProgress->setRange(0, ms);
                videoProgress->setValue(0);
                videoProgress->show();
                break;
            }
        sessionRequest->setText("F5                 暂停或继续\nShift + F5     结束仿真");
        return;
    }
    auto origin = play->isChecked() ? QString("轮播   %1 / %2").arg(sampleIndex + 1).arg(samples->rowCount())
                                    : QString("当前读数");
    sessionValue->setText(QString("%1\n\n温度        %2 °C\n高温告警    %3\n门开告警    %4")
                              .arg(origin)
                              .arg(doc.sample().temperature)
                              .arg(manualAlarm->currentText(), manualDoor->currentText()));
    sessionRequest->setText(confirmation->text());
}
void Window::refreshAll() {
    QScopedValueRollback<bool> guard(updating, true);
    if (loadedSimulation != doc.project()["simulation"].toObject())
        loadSamples();
    updateLibrary();
    auto pg = doc.project()["pages"].toArray();
    pages->clear();
    draftTarget->clear();
    for (auto item : pg) {
        auto obj = item.toObject();
        auto name = obj["name"].toString(), id = obj["id"].toString();
        auto row = new QListWidgetItem(name, pages);
        row->setData(Qt::UserRole, id);
        row->setToolTip(name.trimmed());
        draftTarget->addItem(name, id);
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
    refreshDataChoices();
    const auto w = doc.selectedWidget();
    right->setWindowTitle(doc.mode() == Document::Running     ? "仿真监视"
                          : w.isEmpty() && !editingDefinition ? "页面属性"
                                                              : "控件属性");
    properties->setEnabled(!w.value("locked").toBool() && !doc.readOnly());
    inspection->setCurrentIndex(doc.mode() == Document::Running ? 1 : w.isEmpty() ? 2 : 0);
    updateMonitor();
    // The inspector is behind the empty-selection or simulation pane here.
    // Keep its field layout intact across a page switch for the next click.
    if (w.isEmpty()) {
        refreshPageInspector();
        layers->setCurrentRow(-1, QItemSelectionModel::Clear);
        refreshDraft();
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
    auto raw = doc.selection().contains('/') || w.contains("widthPercent") || w.contains("heightPercent") ||
                       w.contains("anchorX") || w.contains("anchorY") ||
                       doc.page().value("padding").toInt() ||
                       doc.page().value("layout").toString("absolute") != "absolute"
                   ? doc.sourceWidget(doc.selection())
                   : w;
    for (auto i = inputs.begin(); i != inputs.end(); ++i) {
        auto value = raw.value(i.key());
        if (auto input = qobject_cast<QLineEdit *>(i.value()))
            input->setText(value.toString());
        if (auto box = qobject_cast<QSpinBox *>(i.value()))
            box->setValue(value.toInt());
        if (auto flag = qobject_cast<QCheckBox *>(i.value()))
            flag->setChecked(value.toBool());
        if (auto combo = qobject_cast<QComboBox *>(i.value()))
            choose(combo, value.toString(i.key().startsWith("anchor") ? "start" : ""));
    }
    action->setEnabled(w["type"] == "button");
    draftAction->setEnabled(w["type"] == "button");
    updateStructureTools();
    refreshDraft();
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
    if (!run) {
        if (cycle.isActive())
            remaining = cycle.remainingTime();
        cycle.stop();
    } else if (play->isChecked()) {
        if (sampleIndex < 0)
            applySample(0);
        cycle.start(remaining >= 0 ? qMax(1, remaining) : interval->value());
        remaining = -1;
    }
    if (design) {
        remaining = -1;
        confirmation->setProperty("waiting", false);
        confirmation->setText("等待界面事件");
    }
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
        confirmations.clear();
        confirmation->setText("等待界面事件");
    }
    if (!drafts.isEmpty())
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
void Window::expireVerification() {
    if (checkResult == "尚未验证")
        return;
    stale = true;
    checked = false;
    viewExpired = false;
    checkResult = "工程或模拟输入已改变，请重新验证。";
    checkLabel->setText("验证已过期");
    checkLabel->setToolTip(checkResult);
}
void Window::expireForView() {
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
void Window::exportFiles() {
    const auto msg = checked ? checkResult + "交互与动态过程尚未验证。" : checkResult;
    if (QMessageBox::question(this, "导出 LVGL C", msg + "\n只导出已应用的设计，继续？") != QMessageBox::Yes)
        return;
    QString out = QFileDialog::getExistingDirectory(this, "选择空目录或上次的独立导出目录");
    if (out.isEmpty())
        return;
    startExport(out);
}
void Window::startExport(const QString &out) {
    if (out.isEmpty() || editingDefinition || exporting)
        return;
    exporting = true;
    exportAction->setEnabled(false);
    exportAction->setText("正在导出…");
    statusBar()->showMessage("正在后台导出当前设计…");
    // Copy-on-write snapshot. A later edit, undo, or project replacement
    // must not change the files being built or make this result look current.
    exportPool.start([this, out, project = doc.project(), revision = doc.projectRevision()] {
        QString error;
        const bool ok = exportTargets(project, out, &error);
        QMetaObject::invokeMethod(
            this,
            [this, out, revision, ok, error] {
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
                        QMessageBox::warning(this, "生成失败", error);
                        return;
                    }
                    QMessageBox failure(QMessageBox::Warning, "生成失败", error, QMessageBox::NoButton, this);
                    failure.setObjectName("exportFailedBeforeClose");
                    failure.setTextFormat(Qt::PlainText);
                    failure.setInformativeText("导出没有完成，仍要关闭编辑器吗？");
                    auto stay = failure.addButton("留在编辑器", QMessageBox::RejectRole);
                    auto leave = failure.addButton("继续关闭", QMessageBox::AcceptRole);
                    failure.setDefaultButton(stay);
                    failure.setEscapeButton(stay);
                    failure.exec();
                    if (failure.clickedButton() == leave)
                        close();
                    return;
                }
                status((doc.projectRevision() == revision ? QString("生成完成：")
                                                          : QString("已导出开始时的设计，当前工程已变化：")) +
                       out + "/firmware");
                if (pending)
                    close();
            },
            Qt::QueuedConnection);
    });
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
    checkLabel->setVisible(width() >= 960);
}
void Window::closeEvent(QCloseEvent *event) {
    if (exporting) {
        cancelClose->show();
        statusBar()->showMessage("导出仍在进行，完成后将继续关闭窗口。");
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
