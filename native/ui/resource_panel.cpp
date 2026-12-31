#include "resource_panel.h"
#include "appearance.h"
#include "document.h"
#include "../export/firmware_assets.h"
#include <QAction>
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QGridLayout>
#include <QHeaderView>
#include <QLabel>
#include <QLineEdit>
#include <QMainWindow>
#include <QPainter>
#include <QPushButton>
#include <QSettings>
#include <QSortFilterProxyModel>
#include <QSpinBox>
#include <QStackedWidget>
#include <QStatusBar>
#include <QStyledItemDelegate>
#include <QTabBar>
#include <QTableView>
#include <QTextBrowser>
#include <QToolButton>

namespace studio {
namespace {
enum View { Controls, Pages, Assets, Advice, Details, Device };
const QStringList fullTabs{"控件排行", "页面排行", "图片与字体", "优化建议", "用量明细", "设备 RAM"};
const QStringList shortTabs{"控件", "页面", "素材", "建议", "明细", "设备"};
enum Column { Object, Page, Flash, Ram, Explanation };
enum Role { SortValue = Qt::UserRole + 1, Fraction };
QString sizeText(qint64 bytes) {
    if (bytes < 1024)
        return QString::number(bytes) + " B";
    const bool mib = bytes >= 1024 * 1024;
    const double value = double(bytes) / (mib ? 1048576 : 1024);
    return QString::number(value, 'f', value == qint64(value) ? 0 : 2) + (mib ? " MiB" : " KiB");
}
QString exact(qint64 bytes) {
    return QString::number(bytes) + " 字节";
}
const QStringList displays{"全屏单缓冲", "全屏双缓冲", "局部单缓冲", "局部双缓冲"};
QStringList videoModes(const QJsonObject &project) {
    const QString format = firmware::pixelName(firmware::imageFormat(project).alpha);
    return {"RGB565", format + " · 全不透明", format + " · 含透明像素"};
}
constexpr int maxKiB = 4194304;
RamSettings loadSettings() {
    QSettings prefs;
    prefs.beginGroup("resourceDevice");
    RamSettings s;
    s.display = RamSettings::Display(qBound(0, prefs.value("display").toInt(), 3));
    s.video = RamSettings::Video(qBound(0, prefs.value("video").toInt(), 2));
    s.depth = prefs.value("depth").toInt() == 32 ? 32 : 16;
    s.rows = qBound(1, prefs.value("rows", 40).toInt(), 2048);
    auto bytes = [&](const char *key) {
        return qBound(0, prefs.value(key).toInt(), maxKiB) * 1024LL;
    };
    s.pool = bytes("poolKiB");
    s.decoder = bytes("decoderKiB");
    s.stacks = bytes("stacksKiB");
    s.reserve = bytes("reserveKiB");
    return s;
}
void saveSettings(const RamSettings &s) {
    QSettings prefs;
    prefs.beginGroup("resourceDevice");
    prefs.setValue("display", int(s.display));
    prefs.setValue("video", int(s.video));
    prefs.setValue("depth", s.depth);
    prefs.setValue("rows", s.rows);
    prefs.setValue("poolKiB", s.pool / 1024);
    prefs.setValue("decoderKiB", s.decoder / 1024);
    prefs.setValue("stacksKiB", s.stacks / 1024);
    prefs.setValue("reserveKiB", s.reserve / 1024);
}
// A project that reads its images delivers their pixels as a file for an SD
// card or an external flash. Only the rest is part of the firmware image.
qint64 imageFile(const ResourceResult &r) {
    return r.ram.readImages ? r.flash.images + r.flash.animations : 0;
}
qint64 firmwareFlash(const ResourceResult &r) {
    return r.flash.total() - imageFile(r);
}
QString shortage(const RamReport &r) {
    return r.poolMissing() ? "LVGL 池少 " + sizeText(r.poolMissing()) + "，预算已按所需容量补足。"
                           : QString();
}
QString delta(qint64 value, qint64 base) {
    if (!base || value == base)
        return {};
    return QString(value > base ? "  +" : "  −") + sizeText(qAbs(value - base));
}
QLabel *plain(const QString &text, QWidget *parent = nullptr) {
    auto label = new QLabel(text, parent);
    label->setTextFormat(Qt::PlainText);
    return label;
}
class AmountBar final : public QStyledItemDelegate {
public:
    using QStyledItemDelegate::QStyledItemDelegate;
    void paint(QPainter *p, const QStyleOptionViewItem &opt, const QModelIndex &index) const override {
        QStyledItemDelegate::paint(p, opt, index);
        const double ratio = index.data(Fraction).toDouble();
        if (ratio <= 0)
            return;
        auto bar = opt.rect.adjusted(7, 0, -7, -2);
        bar.setTop(bar.bottom() - 2);
        bar.setWidth(qMax(2, qRound(bar.width() * ratio)));
        const auto &colors = theme(opt.palette.window().color().lightness() < 128);
        p->fillRect(bar, index.column() == Flash ? colors.flashBar : colors.success);
    }
};
} // namespace

// The table keeps only visible row indices. No QWidget per item, even in a
// project with thousands of resolved component children.
class UsageTable final : public QAbstractTableModel {
public:
    explicit UsageTable(QObject *parent) : QAbstractTableModel(parent) {}
    void reset(const QList<ResourceRow> &source, int mode, const QString &page, const QString &search) {
        beginResetModel();
        rows = source;
        matches.clear();
        maxFlash = maxRam = 1;
        view = mode;
        const auto term = search.trimmed();
        auto found = [&](const QString &s) {
            return s.contains(term, Qt::CaseInsensitive);
        };
        for (int i = 0; i < rows.size(); ++i) {
            const auto &r = rows.at(i);
            if ((mode == Pages) != r.widgetId.isEmpty() || (!page.isEmpty() && r.pageId != page))
                continue;
            if (mode == Advice && r.advice.isEmpty())
                continue;
            if (!term.isEmpty() && !found(r.name) && !found(r.pageName) && !found(r.widgetId) &&
                !found(r.pageId) && !found(r.detail) && !found(r.advice))
                continue;
            matches.append(i);
            maxFlash = qMax(maxFlash, r.flash);
            maxRam = qMax(maxRam, r.ram);
        }
        endResetModel();
    }
    const ResourceRow &row(int i) const { return rows.at(matches.at(i)); }
    int rowCount(const QModelIndex &parent = {}) const override {
        return parent.isValid() ? 0 : matches.size();
    }
    int columnCount(const QModelIndex &parent = {}) const override { return parent.isValid() ? 0 : 5; }
    QVariant headerData(int col, Qt::Orientation direction, int role) const override {
        if (direction != Qt::Horizontal)
            return {};
        if (role == Qt::TextAlignmentRole && (col == Flash || col == Ram))
            return int(Qt::AlignCenter);
        if (role != Qt::DisplayRole)
            return {};
        switch (col) {
        case Object:
            return view == Pages ? "页面" : view == Assets ? "资源" : "控件";
        case Page:
            return view == Assets ? "首次引用页面" : "所属页面";
        case Flash:
            return "Flash";
        case Ram:
            return "RAM";
        default:
            return view == Advice ? "优化建议与节省预估" : "用量说明";
        }
    }
    QVariant data(const QModelIndex &i, int role) const override {
        if (!i.isValid())
            return {};
        const auto &r = row(i.row());
        const int col = i.column();
        const bool amount = col == Flash || col == Ram;
        const auto n = col == Flash ? r.flash : r.ram;
        const auto note = view == Advice ? r.advice : r.detail;
        if (role == Fraction && amount)
            return double(n) / (col == Flash ? maxFlash : maxRam);
        if (role == Qt::ToolTipRole) {
            QString text = r.pageName + "  /  " + r.name + "\n" + r.pageId;
            if (!r.widgetId.isEmpty())
                text += "/" + r.widgetId;
            text += "\nFlash  " + exact(r.flash);
            if (view != Assets)
                text += "    RAM  " + exact(r.ram);
            if (r.media)
                text += "\n完整像素数据  " + sizeText(r.media) + "，共享资源只在首处计入";
            if (!r.detail.isEmpty())
                text += "\n" + r.detail;
            if (!r.advice.isEmpty())
                text += "\n" + r.advice;
            return text.toHtmlEscaped().replace("\n", "<br>");
        }
        if (role == Qt::TextAlignmentRole && amount)
            return int(Qt::AlignCenter);
        if (role != Qt::DisplayRole && role != SortValue)
            return {};
        if (amount)
            return role == SortValue ? QVariant(n) : QVariant(sizeText(n));
        return col == Object ? r.name : col == Page ? r.pageName : note;
    }

private:
    QList<ResourceRow> rows;
    QList<int> matches;
    qint64 maxFlash = 1, maxRam = 1;
    int view = Controls;
};

ResourcePanel::ResourcePanel(Document &source, QAction *verify, QMainWindow *window)
    : QDockWidget("资源分析", window), doc(source), monitor(source, this) {
    setObjectName("resourceAnalysis");
    installDockTitle(this);
    setMinimumWidth(680);
    setAllowedAreas(Qt::TopDockWidgetArea | Qt::BottomDockWidgetArea);
    toggleViewAction()->setShortcut(QKeySequence("Ctrl+Shift+R"));
    auto panel = new QWidget;
    panel->setAutoFillBackground(true);
    auto layout = new QHBoxLayout(panel);
    layout->setContentsMargins(12, 6, 12, 8);
    layout->setSpacing(14);
    auto left = new QWidget;
    left->setObjectName("usageSummary");
    auto metrics = new QGridLayout(left);
    metrics->setContentsMargins(12, 9, 12, 10);
    metrics->setVerticalSpacing(3);
    metrics->setHorizontalSpacing(9);
    edition = plain("正在估算…");
    edition->setProperty("caption", true);
    metrics->addWidget(edition, 0, 0, 1, 2);
    auto metric = [&](int row, const QString &label, const char *id) {
        auto amount = plain("—");
        amount->setObjectName(id);
        amount->setProperty("metric", true);
        amount->setAlignment(Qt::AlignRight | Qt::AlignVCenter);
        metrics->addWidget(plain(label), row, 0);
        metrics->addWidget(amount, row, 1);
        return amount;
    };
    flashValue = metric(1, "工程 Flash", "estimatedFlash");
    ramValue = metric(2, "UI 当前", "estimatedRam");
    peakValue = metric(3, "UI 峰值", "estimatedPeak");
    deviceValue = metric(4, "设备当前", "estimatedDevice");
    devicePeakValue = metric(5, "设备峰值", "estimatedDevicePeak");
    metrics->setRowStretch(6, 1);
    measured = plain("尚未编译");
    measured->setObjectName("measuredSize");
    measured->setProperty("caption", true);
    metrics->addWidget(measured, 7, 0, 1, 2);
    auto compile = new QToolButton;
    compile->setObjectName("resourceCompile");
    compile->setDefaultAction(verify);
    compile->setToolButtonStyle(Qt::ToolButtonTextOnly);
    compile->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    metrics->addWidget(compile, 8, 0, 1, 2);
    left->setMinimumWidth(244);
    layout->addWidget(left);
    auto body = new QVBoxLayout;
    body->setSpacing(5);
    layout->addLayout(body, 1);
    auto tools = new QHBoxLayout;
    tools->setSpacing(8);
    body->addLayout(tools);
    tabs = new QTabBar;
    tabs->setObjectName("resourceTabs");
    tabs->setExpanding(false);
    for (const auto &title : fullTabs)
        tabs->addTab(title);
    // Give the tab bar spare space for the bold active title in both themes.
    tools->addWidget(tabs, 1);
    currentOnly = new QCheckBox("仅当前页");
    currentOnly->setObjectName("resourceCurrent");
    tools->addWidget(currentOnly);
    search = new QLineEdit;
    search->setObjectName("resourceSearch");
    search->setPlaceholderText("搜索页面或控件");
    search->setClearButtonEnabled(true);
    search->setMaximumWidth(220);
    search->setMinimumWidth(96);
    tools->addWidget(search);
    configure = new QToolButton;
    configure->setObjectName("resourceConfigure");
    configure->setText("设备参数");
    configure->setToolTip("设置显示缓冲、视频输入和固定内存预留");
    configure->hide();
    tools->addWidget(configure);
    connect(configure, &QToolButton::clicked, this, &ResourcePanel::configureDevice);
    content = new QStackedWidget;
    body->addWidget(content, 1);
    model = new UsageTable(this);
    sorted = new QSortFilterProxyModel(this);
    sorted->setSourceModel(model);
    sorted->setSortRole(SortValue);
    table = new QTableView;
    table->setObjectName("resourceTable");
    table->setModel(sorted);
    table->setShowGrid(false);
    table->setSortingEnabled(true);
    table->setSelectionBehavior(QAbstractItemView::SelectRows);
    table->setSelectionMode(QAbstractItemView::SingleSelection);
    table->setEditTriggers(QAbstractItemView::NoEditTriggers);
    table->setWordWrap(false);
    table->setHorizontalScrollMode(QAbstractItemView::ScrollPerPixel);
    table->verticalHeader()->hide();
    table->verticalHeader()->setDefaultSectionSize(32);
    table->horizontalHeader()->setDefaultAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    table->horizontalHeader()->setStretchLastSection(true);
    table->setColumnWidth(Object, 132);
    table->setColumnWidth(Page, 164);
    for (int col : {Flash, Ram}) {
        table->setColumnWidth(col, 112);
        table->setItemDelegateForColumn(col, new AmountBar(table));
    }
    table->setColumnWidth(Explanation, 182);
    table->sortByColumn(Flash, Qt::DescendingOrder);
    content->addWidget(table);
    details = new QTextBrowser;
    details->setObjectName("usageDetails");
    details->setFrameStyle(QFrame::NoFrame);
    content->addWidget(details);
    auto empty = plain("");
    empty->setObjectName("resourceEmpty");
    empty->setAlignment(Qt::AlignCenter);
    empty->setProperty("muted", true);
    content->addWidget(empty);
    hint = plain("");
    hint->setProperty("caption", true);
    hint->setObjectName("resourceHint");
    hint->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Fixed);
    body->addWidget(hint);
    panel->setMinimumHeight(206);
    setWidget(panel);
    window->addDockWidget(Qt::BottomDockWidgetArea, this);
    hide();
    summary = new QToolButton;
    summary->setObjectName("resourceStatus");
    summary->setText("资源分析  ·  正在估算…");
    summary->setCursor(Qt::PointingHandCursor);
    summary->setCheckable(true);
    summary->setAccessibleName("资源分析");
    summary->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
    window->statusBar()->addPermanentWidget(summary);
    connect(summary, &QToolButton::clicked, this, [this] {
        if (isVisible() && !visibleRegion().isEmpty())
            hide();
        else {
            show();
            raise();
            if (isFloating())
                activateWindow();
        }
    });
    connect(this, &QDockWidget::visibilityChanged, this, [this](bool on) {
        summary->setChecked(on);
        if (on && dirty)
            populate();
    });
    connect(&monitor, &ResourceMonitor::updating, this, &ResourcePanel::markPending);
    connect(&monitor, &ResourceMonitor::updated, this, &ResourcePanel::refresh);
    connect(tabs, &QTabBar::currentChanged, this, &ResourcePanel::filter);
    connect(search, &QLineEdit::textChanged, this, &ResourcePanel::filter);
    connect(currentOnly, &QCheckBox::toggled, this, &ResourcePanel::filter);
    connect(table, &QTableView::activated, this, &ResourcePanel::activate);
    connect(&doc, &Document::modeChanged, this, [this] {
        if (isVisible() && !monitor.pending())
            filter();
    });
    monitor.setSettings(loadSettings());
    markPending();
}

void ResourcePanel::setDisplayDepth(int depth) {
    auto settings = monitor.settings();
    if (settings.depth == depth || (depth != 16 && depth != 32))
        return;
    settings.depth = depth;
    monitor.setSettings(settings);
    saveSettings(settings);
}
void ResourcePanel::resizeEvent(QResizeEvent *event) {
    QDockWidget::resizeEvent(event);
    if (compact == (width() < 1060))
        return;
    compact = width() < 1060;
    const auto &titles = compact ? shortTabs : fullTabs;
    for (int i = 0; i < titles.size(); ++i)
        tabs->setTabText(i, titles.at(i));
    table->setColumnWidth(Object, compact ? 90 : 132);
    table->setColumnWidth(Page, compact ? 108 : 164);
    for (int col : {Flash, Ram})
        table->setColumnWidth(col, compact ? 90 : 112);
    table->setColumnWidth(Explanation, compact ? 124 : 182);
    search->setMaximumWidth(compact ? 116 : 220);
}
void ResourcePanel::markPending() {
    const bool edit = revision != doc.revision();
    if (serial != doc.projectSerial()) {
        compiledRevision = 0;
        search->clear();
        currentOnly->setChecked(false);
    }
    summary->setText(edit ? "资源分析  ·  正在估算…"
                          : "资源分析    Flash ≈ " + sizeText(firmwareFlash(monitor.result())) + "    RAM …");
    summary->setToolTip("正在更新资源预估");
    edition->setText("LVGL " + doc.version() + "    正在估算…");
    if (edit)
        flashValue->setText("—");
    ramValue->setText("—");
    peakValue->setText("—");
    deviceValue->setText("—");
    devicePeakValue->setText("—");
    table->setEnabled(false);
    hint->setText("正在更新资源预估");
    if (edit) {
        qobject_cast<QLabel *>(content->widget(2))->setText("正在分析…");
        content->setCurrentIndex(2);
    }
    presentCompiled();
}

void ResourcePanel::refresh() {
    const auto &result = monitor.result();
    const auto &ram = result.ram;
    const auto &flash = result.flash;
    if (!flash.error.isEmpty()) {
        summary->setText("资源分析  ·  无法估算");
        summary->setToolTip(flash.error);
        edition->setText("无法估算");
        hint->setText(flash.error);
        qobject_cast<QLabel *>(content->widget(2))->setText("请检查工程资源");
        content->setCurrentIndex(2);
        dirty = false;
        return;
    }
    if (revision != result.revision) {
        const bool same = serial == result.serial;
        baselineFlash = same ? previousFlash : 0;
        baselinePeak = same && previousSettings == ram.settings ? previousPeak : 0;
        previousFlash = firmwareFlash(result);
        previousPeak = ram.peak;
    } else if (!(previousSettings == ram.settings)) {
        baselinePeak = 0;
        previousPeak = ram.peak;
    }
    previousSettings = ram.settings;
    serial = result.serial;
    revision = result.revision;
    const qint64 firmware = firmwareFlash(result), file = imageFile(result);
    const auto total = sizeText(firmware), active = sizeText(ram.total()), peak = sizeText(ram.peak);
    summary->setText("资源分析   Flash ≈ " + total + (file ? "   图片文件 ≈ " + sizeText(file) : QString()) +
                     "   设备 RAM ≈ " + sizeText(ram.device.total()));
    summary->setToolTip("UI 当前 " + active + "，峰值 " + peak + "。\n设备峰值约 " +
                        sizeText(ram.devicePeak.total()) + "，仅含已设项目。" + shortage(ram) +
                        "\n点击展开明细，或按 Ctrl+Shift+R。");
    edition->setText("LVGL " + result.version + "   ·   32 位目标 RAM 预估");
    auto amount = [](QLabel *label, qint64 value, const QString &change, const QString &note) {
        label->setText(sizeText(value) + change);
        label->setToolTip(
            (exact(value) + "\n" + note + (change.isEmpty() ? QString() : "\n较上次编辑" + change))
                .toHtmlEscaped()
                .replace("\n", "<br>"));
    };
    amount(flashValue, firmware, delta(firmware, baselineFlash),
           file ? "字体、代码与常量。图片和动图另有 " + sizeText(file) +
                      "，在 studio_assets.bin 里，放在 SD 卡或外部 Flash"
                : QString("图片、动图、字体、代码与常量，跨页去重"));
    amount(ramValue, ram.total(), {}, "当前页、保留父页、常驻开销与一帧视频");
    amount(peakValue, ram.peak, delta(ram.peak, baselinePeak), ram.peakPath);
    amount(deviceValue, ram.device.total(), {}, "含 UI、显示缓冲、独立输入和已设预留。未设置项另计。");
    amount(devicePeakValue, ram.devicePeak.total(), {},
           ram.devicePeakPath + "\n" + shortage(ram) + "仅计已设项目。");
    presentCompiled();
    dirty = true;
    if (isVisible())
        populate();
}
void ResourcePanel::populate() {
    if (monitor.pending() || !monitor.result().flash.error.isEmpty())
        return;
    dirty = false;
    table->setEnabled(true);
    filter();
}
void ResourcePanel::filter() {
    const int view = tabs->currentIndex();
    const bool breakdown = view == Details || view == Device;
    currentOnly->setVisible(view == Controls || view == Advice);
    search->setPlaceholderText(view == Assets ? "搜索图片或字体" : "搜索页面或控件");
    search->setVisible(!breakdown);
    configure->setVisible(view == Device);
    if (monitor.pending() || dirty || !monitor.result().flash.error.isEmpty())
        return;
    if (breakdown) {
        if (view == Device)
            updateDevice();
        else {
            updateDetails();
            hint->setText("设备 RAM 另计显示缓冲与视频输入。编译实测只覆盖生成模块。");
        }
        content->setCurrentIndex(1);
        return;
    }
    const auto &result = monitor.result();
    const bool single = currentOnly->isChecked() && (view == Controls || view == Advice);
    if (view == Assets && table->horizontalHeader()->sortIndicatorSection() == Ram)
        table->sortByColumn(Flash, Qt::DescendingOrder);
    model->reset(view == Assets ? result.assets : result.rows, view, single ? doc.pageId() : QString(),
                 search->text());
    table->setColumnHidden(Page, view == Pages);
    table->setColumnHidden(Ram, view == Assets);
    if (!model->rowCount()) {
        auto empty = qobject_cast<QLabel *>(content->widget(2));
        empty->setText(!search->text().isEmpty() ? "没有匹配项"
                       : view == Advice          ? "当前范围暂无优化建议"
                                                 : "当前范围没有控件");
        content->setCurrentIndex(2);
    } else
        content->setCurrentIndex(0);
    const QString action = doc.mode() == Document::Running ? "双击暂停并定位" : "双击定位";
    const auto info = view == Assets   ? "相同像素只计一次，字体按字号合并"
                      : view == Advice ? "建议为单项试算，不会修改工程"
                      : view == Pages  ? "页面 RAM 不含常驻和父页"
                                       : "共享资源在首次引用处计入 Flash";
    hint->setText(QString("%1 项    ·    %2    ·    %3").arg(model->rowCount()).arg(action, info));
}
void ResourcePanel::activate(const QModelIndex &index) {
    if (!index.isValid() || monitor.pending() || doc.revision() != revision)
        return;
    const auto item = model->row(sorted->mapToSource(index).row());
    emit locate(item.pageId, item.widgetId);
}
void ResourcePanel::setCompiled(quint64 rev, qint64 flash, qint64 ram, const QString &message) {
    if (rev != doc.revision())
        return;
    compiledRevision = rev;
    compiledProject = doc.projectRevision();
    measuredFlash = flash;
    measuredRam = ram;
    measurementNote = message;
    presentCompiled();
    if (!monitor.pending() && tabs->currentIndex() == Details)
        updateDetails();
}
void ResourcePanel::presentCompiled() {
    const bool current = compiledRevision == doc.revision();
    if (current && measuredFlash >= 0 && measuredRam >= 0) {
        measured->setText("实测 Flash   " + sizeText(measuredFlash) + "\n静态 RAM    " +
                          sizeText(measuredRam));
        measured->setToolTip("主机生成模块 Flash / 静态 RAM\n" + exact(measuredFlash) + " / " +
                             exact(measuredRam));
    } else {
        const bool known = compiledRevision && serial == doc.projectSerial();
        measured->setText(current                                             ? "编译数据不可用"
                          : known && compiledProject == doc.projectRevision() ? "查看的对象已切换，请重新核对"
                          : known                                             ? "工程已变更，请重新核对"
                                                                              : "尚无编译实测");
        measured->setToolTip(current ? measurementNote : "逐页核对时统计生成模块 Flash 与静态 RAM");
    }
}
void ResourcePanel::updateDetails() {
    const auto &result = monitor.result();
    const auto &f = result.flash;
    const auto &r = result.ram;
    auto pair = [](const QString &title, qint64 value) {
        return "<tr><td>" + title + "</td><td align='right'><b>" + sizeText(value) + "</b></td></tr>";
    };
    auto col = [](const QString &title, const QString &rows) {
        return "<td width='48%' valign='top'><b>" + title + "</b><table width='100%' cellspacing='3'>" +
               rows + "</table></td>";
    };
    const QString pictures = pair("静图与视频封面", f.images) + pair("动图全部帧", f.animations);
    const QString program =
        pair("字体字形", f.fonts) + pair("控件与页面常量", f.metadata) + pair("生成代码", f.code);
    // The file of a project that reads its images is listed apart from the
    // firmware image that has to fit the chip.
    const QString flash =
        r.readImages
            ? program + "<tr><td colspan='2'><br><b>图片文件（SD 卡或外部 Flash）</b></td></tr>" + pictures
            : pictures + program;
    const QString ram = pair("生成模块静态区", r.staticBytes) + pair("LVGL 常驻", r.resident) +
                        pair("当前页对象", r.current) + pair("保留父页对象", r.parents) +
                        pair("视频帧缓冲", r.video);
    QString html = "<table width='100%' cellspacing='4'><tr>" +
                   col(r.readImages ? "片内 Flash" : "工程 Flash", flash) + "<td width='4%'></td>" +
                   col("UI 当前 RAM", ram) + "</tr></table>";
    html += "<p><b>UI 峰值 " + sizeText(r.peak) + "</b>　" + r.peakPath.toHtmlEscaped() + "</p>";
    if (compiledRevision == revision && measuredFlash >= 0 && measuredRam >= 0)
        html += "<p><b>主机编译实测</b>　Flash " + exact(measuredFlash) + "　静态 RAM " + exact(measuredRam) +
                "。主机指针宽度和链接方式与目标板不同，最终以目标板的链接映射文件为准。</p>";
    html += "<p>" + f.note.toHtmlEscaped() + "</p><p>" + r.note.toHtmlEscaped() + "</p>";
    details->setHtml(html);
}
void ResourcePanel::updateDevice() {
    const auto &result = monitor.result();
    const auto &r = result.ram;
    const auto &s = r.settings;
    const auto &now = r.device;
    const auto &peak = r.devicePeak;
    auto table = [](const QString &name, const QString &rows) {
        return "<td width='48%' valign='top'><table width='100%' cellspacing='3'>"
               "<tr><td><b>" +
               name + "</b></td><td align='right'>当前</td><td align='right'>峰值场景</td></tr>" + rows +
               "</table></td>";
    };
    auto row = [](const QString &title, qint64 a, qint64 b, bool unset = false) {
        auto cell = [unset](qint64 value) {
            return "<td align='right'>" + (unset ? QString("未设") : sizeText(value)) + "</td>";
        };
        return "<tr><td>" + title + "</td>" + cell(a) + cell(b) + "</tr>";
    };
    const auto ui = row("UI 静态区", now.ui - now.heap, peak.ui - peak.heap) +
                    row("LVGL 已用堆", now.heap, peak.heap) +
                    row("池内剩余预留", now.poolUnused, peak.poolUnused, !s.pool) +
                    row("显示缓冲", now.display, peak.display);
    const auto other = row("视频输入", now.input, peak.input) +
                       row("解码器额外", now.decoder, peak.decoder, !s.decoder) +
                       row("任务栈", now.stacks, peak.stacks, !s.stacks) +
                       row("其他预留", now.reserve, peak.reserve, !s.reserve);
    QString html = "<table width='100%' cellspacing='3'><tr>" + table("UI 与显示", ui) +
                   "<td width='4%'></td>" + table("输入与预留", other) + "</tr></table>";
    html += "<p><b>设备峰值 " + sizeText(peak.total()) + "</b>　" + r.devicePeakPath.toHtmlEscaped() + "</p>";
    if (r.poolMissing())
        html += "<p><b>" + shortage(r) + "</b></p>";
    const auto project = doc.shownProject();
    const int height = project["height"].toInt();
    auto mode = displays.at(int(s.display));
    if (s.display == RamSettings::Display::PartialSingle || s.display == RamSettings::Display::PartialDouble)
        mode += QString(" %1 行").arg(qMin(s.rows, height));
    html += QString("<p>%1 × %2 · %3 位%4 · 视频输入 %5</p>")
                .arg(project["width"].toInt())
                .arg(height)
                .arg(s.depth)
                .arg(mode, videoModes(project).at(int(s.video)));
    // The depth is a device setting of this computer. What an export target
    // says about its display checks the lv_conf.h of the board, and can differ.
    const auto board = project["target"].toObject();
    if (const int declared = board["colorDepth"].toInt(); declared && declared != s.depth)
        html += QString("<p>导出目标 %1 填写的屏幕色深是 %2 位。显示缓冲按“设备参数”里的 %3 位估算，"
                        "两者各自设置。</p>")
                    .arg(board["name"].toString().toHtmlEscaped())
                    .arg(declared)
                    .arg(s.depth);
    if (r.readImages)
        html += QString("<p>图片从 SD 卡或外部 Flash 读入 LVGL 堆，%1。"
                        "视频帧不大于封面时复用封面缓冲，%2。"
                        "可在页面属性的“图片读取”和“换帧方式”里更改。</p>")
                    .arg(project["imageAccess"] == "readahead" ? "动图按两帧估算，含后台预读的下一帧"
                         : project["imageSwap"] == "inplace"   ? "动图常驻一帧，换帧时原地读取"
                                                               : "动图常驻一帧，峰值另计换帧临时缓冲",
                         project["imageSwap"] == "inplace" ? "恢复封面时原地读回" : "恢复封面时临时再读一帧");
    html += "<p>LVGL 堆峰值 " + sizeText(r.heapPeak()) + "。" +
            (s.pool ? "固定池 " + sizeText(s.pool) + " 已包含用量，额外只计剩余预留。"
                    : QString("未指定固定池，按实际场景所需的堆容量估算。")) +
            "UI 与设备可能在不同页面达到峰值。</p>";
    html +=
        "<p>播放期间按一帧 UI 副本、一帧独立输入及所设解码内存估算，切页按旧帧仍在计算。"
        "显示缓冲按紧密排列估算。未计入临时绘制、碎片、对齐和未设置的系统开销。请结合板端实测留出余量。</p>";
    details->setHtml(html);
    hint->setText(shortage(r) + "仅合计已设项目。显示和输入参数只用于估算。");
}
void ResourcePanel::configureDevice() {
    const auto previous = monitor.settings();
    auto dialog = new QDialog(this);
    dialog->setObjectName("resourceDeviceDialog");
    dialog->setWindowTitle("设备 RAM 参数");
    dialog->setAttribute(Qt::WA_DeleteOnClose);
    auto body = new QVBoxLayout(dialog);
    body->setContentsMargins(18, 16, 18, 16);
    body->setSpacing(12);
    const auto project = doc.shownProject();
    const int height = project["height"].toInt();
    auto header = plain(QString("%1  %2 × %3　·　LVGL %4")
                            .arg(doc.readOnly() ? "导出目标 " + doc.viewTarget() : QString("工程分辨率"))
                            .arg(project["width"].toInt())
                            .arg(height)
                            .arg(doc.version()));
    header->setProperty("metric", true);
    body->addWidget(header);
    auto form = new QGridLayout;
    form->setHorizontalSpacing(12);
    form->setVerticalSpacing(10);
    body->addLayout(form);
    auto field = [&](int row, int col, const QString &label, QWidget *control, const char *id) {
        control->setObjectName(id);
        form->addWidget(plain(label), row, col);
        form->addWidget(control, row, col + 1);
    };
    auto depth = new QComboBox;
    depth->addItems({"16 位", "32 位"});
    auto display = new QComboBox;
    display->addItems(displays);
    auto rows = new QSpinBox;
    rows->setRange(1, height);
    rows->setSuffix(" 行");
    auto video = new QComboBox;
    video->addItems(videoModes(project));
    field(0, 0, "显示色深", depth, "deviceDepth");
    field(1, 0, "刷新方式", display, "deviceDisplay");
    field(2, 0, "局部缓冲", rows, "deviceRows");
    field(3, 0, "视频输入", video, "deviceVideo");
    auto allocation = [&](int index, const QString &name, const char *id, const QString &note) {
        auto spin = new QSpinBox;
        spin->setRange(0, maxKiB);
        spin->setSuffix(" KiB");
        spin->setSpecialValueText(index == 0 ? "按需估算" : "未设置");
        spin->setToolTip(note);
        field(index, 2, name, spin, id);
        return spin;
    };
    auto pool = allocation(0, "LVGL 固定池", "devicePool", "包含已用堆。若容量不足，预算会补上缺口。");
    auto decoder =
        allocation(1, "解码器额外", "deviceDecoder", "视频播放时的解码器工作区，不含一帧独立输入。");
    auto stacks = allocation(2, "任务栈", "deviceStacks", "所有任务的栈预留总和。");
    auto reserve = allocation(3, "其他预留", "deviceReserve", "可包含系统、业务、临时绘制和堆碎片余量。");
    auto explanation = plain("数值为 0 时，LVGL 堆按需估算，其余项不计入。参数仅保存在本机。");
    explanation->setWordWrap(true);
    explanation->setProperty("caption", true);
    body->addWidget(explanation);
    auto preview = plain("正在估算…");
    preview->setObjectName("devicePreview");
    preview->setProperty("metric", true);
    preview->setWordWrap(true);
    preview->setMinimumHeight(42);
    body->addWidget(preview);
    auto buttons = new QDialogButtonBox;
    auto reset = buttons->addButton("恢复默认", QDialogButtonBox::ResetRole);
    buttons->addButton("取消", QDialogButtonBox::RejectRole);
    buttons->addButton("保存", QDialogButtonBox::AcceptRole)->setDefault(true);
    body->addWidget(buttons);
    auto load = [=](const RamSettings &s) {
        depth->setCurrentIndex(s.depth == 32);
        display->setCurrentIndex(int(s.display));
        rows->setValue(s.rows);
        rows->setEnabled(display->currentIndex() >= 2);
        video->setCurrentIndex(int(s.video));
        pool->setValue(int(s.pool / 1024));
        decoder->setValue(int(s.decoder / 1024));
        stacks->setValue(int(s.stacks / 1024));
        reserve->setValue(int(s.reserve / 1024));
    };
    load(previous);
    auto change = [=] {
        RamSettings s;
        s.depth = depth->currentIndex() ? 32 : 16;
        s.display = RamSettings::Display(display->currentIndex());
        rows->setEnabled(display->currentIndex() >= 2);
        s.rows = rows->value();
        s.video = RamSettings::Video(video->currentIndex());
        s.pool = 1024LL * pool->value();
        s.decoder = 1024LL * decoder->value();
        s.stacks = 1024LL * stacks->value();
        s.reserve = 1024LL * reserve->value();
        monitor.setSettings(s);
    };
    auto refreshPreview = [this, preview] {
        const auto &r = monitor.result();
        if (monitor.pending())
            preview->setText("正在估算…");
        else if (!r.flash.error.isEmpty())
            preview->setText("无法估算，请检查工程资源。");
        else
            preview->setText("当前 " + sizeText(r.ram.device.total()) + "　设备峰值 " +
                             sizeText(r.ram.devicePeak.total()) + "　LVGL 堆峰值 " +
                             sizeText(r.ram.heapPeak()) + "\n" + shortage(r.ram));
    };
    for (auto c : {depth, display, video})
        connect(c, &QComboBox::currentIndexChanged, dialog, change);
    for (auto sb : {rows, pool, decoder, stacks, reserve})
        connect(sb, &QSpinBox::valueChanged, dialog, change);
    connect(&monitor, &ResourceMonitor::updating, dialog, refreshPreview);
    connect(&monitor, &ResourceMonitor::updated, dialog, refreshPreview);
    connect(reset, &QPushButton::clicked, dialog, [load] { load(RamSettings{}); });
    connect(buttons, &QDialogButtonBox::accepted, dialog, &QDialog::accept);
    connect(buttons, &QDialogButtonBox::rejected, dialog, &QDialog::reject);
    connect(dialog, &QDialog::finished, this, [this, previous](int code) {
        if (code == QDialog::Accepted)
            saveSettings(monitor.settings());
        else
            monitor.setSettings(previous);
    });
    refreshPreview();
    dialog->open();
}
} // namespace studio
