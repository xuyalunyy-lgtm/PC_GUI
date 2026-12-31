#include <QEvent>
#include "window.h"
#include "window_controls.h"
#include "../../export/firmware_assets.h"

#include <QMessageBox>
#include <algorithm>
#include <QScopedValueRollback>
#include <QScrollBar>
#include <QSettings>
#include <QTabBar>

namespace studio {
using namespace controls;
namespace {
// The star's space is reserved, so entering a row never moves its editor.
class Favorite final : public QToolButton {
public:
    Favorite(QWidget *row, QWidget *label, QWidget *input) : QToolButton(row), editor(input) {
        setCheckable(true);
        setIconSize({15, 15});
        setProperty("favorite", true);
        setFixedSize(20, 22);
        auto policy = sizePolicy();
        policy.setRetainSizeWhenHidden(true);
        setSizePolicy(policy);
        row->installEventFilter(this);
        if (label)
            label->installEventFilter(this);
        input->installEventFilter(this);
        connect(this, &QToolButton::toggled, this, [this] { refresh(); });
        refresh();
    }

protected:
    bool eventFilter(QObject *object, QEvent *event) override {
        switch (event->type()) {
        case QEvent::Enter:
            if (object != editor)
                hover = true;
            break;
        case QEvent::Leave:
            if (object != editor)
                hover = false;
            break;
        case QEvent::FocusIn:
            focus = true;
            break;
        case QEvent::FocusOut:
            focus = false;
            break;
        default:
            return QToolButton::eventFilter(object, event);
        }
        refresh();
        return false;
    }

private:
    void refresh() {
        const auto mark = isChecked() ? Glyph::Favorite : Glyph::Unpinned;
        if (icon().isNull() || property("glyph").toInt() != int(mark)) {
            setProperty("glyph", int(mark));
            setIcon(glyph(mark));
        }
        setVisible(isChecked() || hover || focus);
    }
    QWidget *editor;
    bool hover = false, focus = false;
};
} // namespace

void Window::setupProperties() {
    auto scroll = new QScrollArea;
    scroll->setObjectName("propertyScroll");
    scroll->setWidgetResizable(true);
    scroll->setFrameStyle(QFrame::NoFrame);
    properties = new QWidget;
    properties->setObjectName("propertyPane");
    auto layout = new QVBoxLayout(properties);
    selectedName = new QLabel;
    selectedName->setObjectName("documentName");
    layout->addWidget(selectedName);
    selectedName->setWordWrap(true);
    instanceLabel = new QLabel;
    instanceLabel->setProperty("muted", true);
    instanceLabel->setWordWrap(true);
    layout->addWidget(instanceLabel);
    propertyTabs = new QTabBar;
    propertyTabs->setObjectName("propertyTabs");
    propertyTabs->addTab("设计");
    propertyTabs->addTab("数据");
    propertyTabs->addTab("事件");
    layout->addWidget(propertyTabs);
    contentButton = button("编辑内容", layout);
    contentButton->setObjectName("editControl");
    connect(contentButton, &QPushButton::clicked, this, &Window::editControl);
    layoutButton = button("容器布局", layout);
    connect(layoutButton, &QPushButton::clicked, this, [this] { changeLayout(false); });
    detachButton = button("解除组件关联", layout);
    connect(detachButton, &QPushButton::clicked, &doc, &Document::detachComponent);
    auto publishBar = new QHBoxLayout;
    layout->addLayout(publishBar);
    publishButton = button("更新定义", publishBar);
    resetButton = button("恢复默认值", publishBar);
    connect(resetButton, &QPushButton::clicked, &doc, &Document::clearOverride);
    connect(publishButton, &QPushButton::clicked, this, [this] {
        auto owner = doc.instanceParent(doc.selection());
        auto paths = doc.componentUsers(doc.widgetById(owner).value("componentId").toString());
        if (QMessageBox::question(this, "更新组件定义",
                                  QString("将此子项的修改应用到 %1 个实例，保留其他实例的局部覆写。\n%2")
                                      .arg(paths.size())
                                      .arg(paths.mid(0, 10).join("\n"))) == QMessageBox::Yes)
            doc.publishOverride();
    });
    auto searchBar = new QHBoxLayout;
    layout->addLayout(searchBar);
    search = new QLineEdit;
    search->setPlaceholderText("搜索属性");
    search->setClearButtonEnabled(true);
    searchBar->addWidget(search, 1);
    auto favOnly = new QCheckBox("收藏");
    favOnly->setToolTip("只看收藏的属性");
    favOnly->setObjectName("favOnly");
    searchBar->addWidget(favOnly);
    search->setObjectName("propertySearch");
    connect(search, &QLineEdit::textChanged, this, &Window::filter);
    fields = new QFormLayout;
    fields->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
    fields->setLabelAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    fields->setVerticalSpacing(7);
    layout->addLayout(fields);
    QSettings settings;
    for (const auto &key : settings.value("favorites").toStringList())
        pinned.insert(key);
    QString category;
    auto section = [this, &category](QString title) {
        category = title;
        auto header = new QPushButton;
        sections.insert(title, header);
        header->setText(title);
        header->setIconSize({14, 14});
        header->setProperty("section", true);
        header->setCheckable(true);
        header->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
        header->setChecked(QSettings().value("expanded/" + title, title != "弹性尺寸").toBool());
        fields->addRow(header);
        connect(header, &QPushButton::toggled, this, [this, title](bool on) {
            QSettings().setValue("expanded/" + title, on);
            filter();
        });
    };
    QHBoxLayout *pair = nullptr;
    auto field = [this, &category, &pair](QString key, QString name, QWidget *widget) {
        auto group = new QWidget;
        auto row = new QHBoxLayout(group);
        row->setContentsMargins(0, 0, 0, 0);
        row->setSpacing(3);
        const bool paired = key == "x" || key == "y" || key == "w" || key == "h";
        QWidget *label = nullptr;
        if (paired) {
            if (key == "x" || key == "w") {
                // QFormLayout shows every child of a spanning layout on
                // setRowVisible(). Keep the two axes independently filterable.
                auto coordinates = new QWidget;
                pair = new QHBoxLayout(coordinates);
                pair->setContentsMargins(0, 0, 0, 0);
                pair->setSpacing(8);
                fields->addRow(coordinates);
            }
            group->setProperty("coordinate", true);
            label = new QLabel(key.toUpper());
            label->setToolTip(name);
            label->setMinimumWidth(13);
            row->addWidget(label);
            pair->addWidget(group, 1);
            widget->setProperty("paired", true);
            // The native spin box hint reserves a full set of buttons even
            // when the style sheet has already reserved its own arrows.
            widget->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Fixed);
            widget->setMinimumWidth(78);
            widget->setAccessibleName(name);
            widget->setToolTip(name);
        } else {
            fields->addRow(name, group);
            label = fields->labelForField(group);
        }
        auto star = new Favorite(group, label, widget);
        star->setObjectName("favorite_" + key);
        star->setChecked(pinned.contains(key));
        widget->setProperty("sectionName", category);
        star->setToolTip("收藏" + name);
        star->setAccessibleName(star->toolTip());
        favorites.insert(key, star);
        row->addWidget(widget, 1);
        row->addWidget(star);
        widget->setObjectName(key);
        inputs.insert(key, widget);
        widget->setProperty("label", name);
        widget->setProperty("row", fields->rowCount() - 1);
        connect(star, &QToolButton::toggled, this, [this, key](bool checked) {
            if (checked)
                pinned.insert(key);
            else
                pinned.remove(key);
            QSettings().setValue("favorites", QStringList(pinned.begin(), pinned.end()));
            filter();
        });
    };
    for (const QString &key : QStringList{"canvasVisible", "initialHidden"}) {
        auto flag = new QCheckBox;
        field(key, key == "canvasVisible" ? "画布可见" : "初始隐藏", flag);
        flag->setToolTip(key == "canvasVisible" ? "编辑时在画布上显示控件"
                                                : "在首次有效显隐信号到达前隐藏控件");
        connect(flag, &QCheckBox::toggled, this, [this, key](bool checked) {
            if (!updating && !doc.changeWidget({{key, checked}}))
                refreshSelection();
        });
    }
    for (auto key : {"text", "bg", "fg"}) {
        if (QString(key) == "bg")
            section("外观");
        const QString title = QString(key) == "text" ? "文字" : QString(key) == "bg" ? "背景色" : "前景色";
        auto input = QString(key) == "text" ? new QLineEdit : colorField(title);
        field(key, title, input);
        connect(input, &QLineEdit::editingFinished, this, [this, key, input] {
            if (updating)
                return;
            if (!doc.changeWidget({{key, input->text()}}))
                refreshSelection();
        });
    }
    const QMap<QString, QString> names{
        {"x", "水平偏移"},  {"y", "垂直偏移"},        {"w", "宽度"}, {"h", "高度"}, {"fontSize", "字号"},
        {"radius", "圆角"}, {"opacity", "背景透明度"}};
    for (const QString &key : QStringList{"fontSize", "radius", "opacity", "x", "y", "w", "h"}) {
        if (key == "x")
            section("位置与尺寸");
        auto box = (key == "x" || key == "y") ? integer(-32768, 32767)
                   : key == "fontSize"        ? integer(6, 128)
                   : key == "radius"          ? integer(0, 2048)
                   : key == "opacity"         ? integer(0, 255)
                                              : integer(1, 4096);
        field(key, names.value(key), box);
        connect(box, &QSpinBox::valueChanged, this, [this, key](int value) {
            if (!updating && !doc.changeWidget({{key, value}}))
                refreshSelection();
        });
    }
    auto ax = choices({{"左侧", "start"}, {"水平居中", "center"}, {"右侧", "end"}});
    auto ay = choices({{"顶部", "start"}, {"垂直居中", "center"}, {"底部", "end"}});
    field("anchorX", "横向锚点", ax);
    field("anchorY", "纵向锚点", ay);
    for (auto combo : {ax, ay})
        connect(combo, &QComboBox::activated, this, [this, ax, ay] {
            if (!doc.setAnchor(ax->currentData().toString(), ay->currentData().toString()))
                refreshSelection();
        });
    section("弹性尺寸");
    for (const QString &key : QStringList{"widthPercent", "heightPercent", "grow"}) {
        auto box = integer(0, 100);
        box->setSpecialValueText("不启用");
        if (key != "grow")
            box->setSuffix("%");
        field(key,
              key == "widthPercent"    ? "相对宽度"
              : key == "heightPercent" ? "相对高度"
                                       : "伸展权重",
              box);
        connect(box, &QSpinBox::valueChanged, this, [this, key](int n) {
            if (!updating && !doc.changeWidget({{key, n}}))
                refreshSelection();
        });
    }
    category.clear();
    auto textBinding = textSource = choices({{"设计文字", ""}, {"温度读数", "temperature"}});
    field("textSignal", "显示内容", textBinding);
    textBinding->setToolTip("由数据点决定显示的文字。数据到达前显示设计文字");
    connect(textBinding, &QComboBox::activated, this, [this, textBinding] {
        if (!doc.changeWidget({{"textSignal", textBinding->currentData().toString()}}))
            refreshSelection();
    });
    auto format = new QLineEdit;
    format->setPlaceholderText("{} 表示数值，例如 {} km/h");
    field("textFormat", "显示格式", format);
    format->setToolTip("数值前后的固定文字，用 {} 标出数值的位置。留空时只显示数值");
    connect(format, &QLineEdit::editingFinished, this, [this, format] {
        if (!updating && !doc.changeWidget({{"textFormat", format->text()}}))
            refreshSelection();
    });
    auto decimals = integer(0, 3);
    field("textDecimals", "小数位数", decimals);
    decimals->setToolTip("整数数据点按定点数显示。1 位小数时 235 显示为 23.5");
    connect(decimals, &QSpinBox::valueChanged, this, [this](int digits) {
        if (!updating && !doc.changeWidget({{"textDecimals", digits}}))
            refreshSelection();
    });
    valueSource = choices({{"设计数值", ""}});
    field("valueSignal", "数值来源", valueSource);
    valueSource->setToolTip("由数据点写入控件的数值、开关状态或选中项。数据到达前保持设计值");
    connect(valueSource, &QComboBox::activated, this, [this] {
        if (!doc.changeWidget({{"valueSignal", valueSource->currentData().toString()}}))
            refreshSelection();
    });
    auto event = new QLineEdit;
    event->setPlaceholderText("例如 volume，留空不上报");
    field("event", "操作事件", event);
    event->setToolTip("用户操作该控件时上报给业务层的事件名，导出为 STUDIO_EVENT_<事件名>。"
                      "小写字母开头，只含小写字母、数字和下划线");
    connect(event, &QLineEdit::editingFinished, this, [this, event] {
        if (!updating && !doc.changeWidget({{"event", event->text().trimmed()}}))
            refreshSelection();
    });
    signal = sources();
    action = actionsList();
    field("visibleSignal", "显隐信号", signal);
    field("action", "点击动作", action);
    auto targetPage = new QComboBox;
    field("target", "目标页面", targetPage);
    targetPage->setProperty("tab", 2);
    connect(targetPage, &QComboBox::activated, this, [this, targetPage] {
        if (updating || action->currentData() != "push")
            return;
        if (!drafts.contains(draftKey())) {
            if (!doc.changeWidget({{"target", targetPage->currentData().toString()}}))
                refreshDraft();
        } else {
            drafts[draftKey()].patch["target"] = targetPage->currentData().toString();
            refreshDraft();
            advanced->show();
            advanced->raise();
        }
    });
    textBinding->setProperty("tab", 1);
    format->setProperty("tab", 1);
    decimals->setProperty("tab", 1);
    valueSource->setProperty("tab", 1);
    event->setProperty("tab", 2);
    signal->setProperty("tab", 1);
    action->setProperty("tab", 2);
    noResults = new QLabel;
    noResults->setProperty("muted", true);
    noResults->setWordWrap(true);
    layout->addWidget(noResults);
    connect(propertyTabs, &QTabBar::currentChanged, this, [this, scroll, favOnly] {
        search->clear();
        favOnly->setChecked(false);
        filter();
        scroll->verticalScrollBar()->setValue(0);
    });
    connect(favOnly, &QCheckBox::toggled, this, &Window::filter);
    stateMaps = button("状态映射…", layout);
    stateMaps->setObjectName("stateMaps");
    stateMaps->setToolTip("按数据切换文字、颜色、可用状态或图片帧");
    connect(stateMaps, &QPushButton::clicked, this, &Window::editStateMaps);
    auto manage = button("管理数据点…", layout);
    manage->setObjectName("manageData");
    manage->setToolTip("定义业务层写给界面的数据点：标识、类型和取值范围");
    connect(manage, &QPushButton::clicked, this, &Window::editDataPoints);
    advancedButton = button("展开事件与数据配置", layout);
    connect(advancedButton, &QPushButton::clicked, this, [this] {
        advanced->show();
        advanced->raise();
        refreshDraft();
    });
    layout->addStretch();
    scroll->setWidget(properties);
    inspection = new QStackedWidget;
    inspection->addWidget(scroll);
    auto monitor = new QWidget;
    auto info = new QVBoxLayout(monitor);
    info->setSpacing(7);
    info->setContentsMargins(16, 16, 16, 14);
    auto readout = [info](QString title, QLabel **heading = nullptr) {
        auto caption = new QLabel(title);
        caption->setProperty("caption", true);
        info->addWidget(caption);
        if (heading)
            *heading = caption;
        auto value = new QLabel;
        value->setProperty("monitor", true);
        value->setWordWrap(true);
        value->setTextFormat(Qt::PlainText);
        info->addWidget(value);
        return value;
    };
    sessionPage = readout("当前页面");
    sessionValue = readout("模拟输入", &valueCaption);
    videoProgress = new QProgressBar;
    videoProgress->setObjectName("videoProgress");
    videoProgress->setAccessibleName("视频进度");
    videoProgress->setTextVisible(false);
    videoProgress->setFixedHeight(6);
    videoProgress->hide();
    info->addWidget(videoProgress);
    sessionRequest = readout("设备请求", &requestCaption);
    info->addStretch();
    editSample = button("修改模拟数据", info);
    connect(editSample, &QPushButton::clicked, this, [this] {
        live->show();
        live->raise();
    });
    connect(button("暂停编辑    F5", info), &QPushButton::clicked, this, &Window::simulation);
    inspection->addWidget(monitor);
    if (editingDefinition) {
        auto hint = new QLabel("点选组件子项查看属性\n\n可在控件库中添加子项\n在布局菜单中编组和调整顺序");
        hint->setProperty("muted", true);
        hint->setAlignment(Qt::AlignCenter);
        inspection->addWidget(hint);
    } else
        setupPageInspector();
    right = dock(this, "inspector", "控件属性", Qt::RightDockWidgetArea, inspection);
    right->setMinimumWidth(280);
    filter();
}
void Window::filter() {
    const QString term = search->text().trimmed();
    bool only = properties->findChild<QCheckBox *>("favOnly")->isChecked();
    const int tab = propertyTabs->currentIndex();
    const bool all = only || !term.isEmpty();
    int count = 0;
    for (auto i = sections.begin(); i != sections.end(); ++i) {
        const auto arrow = i.value()->isChecked() ? Glyph::Expanded : Glyph::Collapsed;
        if (i.value()->property("glyph").toInt() != int(arrow)) {
            i.value()->setProperty("glyph", int(arrow));
            i.value()->setIcon(glyph(arrow));
        }
        fields->setRowVisible(i.value(), !all && tab == 0);
    }
    QMap<int, bool> visibleRows;
    for (auto w : inputs) {
        const auto section = sections.value(w->property("sectionName").toString());
        const bool favorite = pinned.contains(w->objectName());
        const bool matches = w->property("label").toString().contains(term) ||
                             w->objectName().contains(term, Qt::CaseInsensitive) ||
                             w->property("sectionName").toString().contains(term) ||
                             w->toolTip().contains(term);
        const bool show = (all || tab == w->property("tab").toInt()) && !w->property("irrelevant").toBool() &&
                          (!only || favorite) && matches &&
                          (!section || section->isChecked() || favorite || all);
        const int row = w->property("row").toInt();
        visibleRows[row] = visibleRows.value(row) || show;
        if (w->property("paired").toBool())
            w->parentWidget()->setVisible(show);
        count += show;
    }
    for (auto it = visibleRows.cbegin(); it != visibleRows.cend(); ++it)
        fields->setRowVisible(it.key(), it.value());
    noResults->setVisible(count == 0);
    if (!count)
        noResults->setText(only && term.isEmpty() ? "点亮属性右侧的星标即可收藏" : "没有匹配的属性");
    if (stateMaps) {
        const auto w = doc.selectedWidget();
        const auto type = kindOf(w);
        const bool available = isBasicControl(type) || (reportsEvent(type) && type != "list") ||
                               type == "led" || (type == "image" && !w["frames"].toArray().isEmpty());
        stateMaps->setVisible(available && (tab == 1 || (all && QString("状态映射").contains(term))));
    }
    advancedButton->setVisible(!all && tab != 0);
}
void Window::setupPageInspector() {
    auto page = new QWidget;
    page->setObjectName("pageInspector");
    auto layout = new QVBoxLayout(page);
    auto title = new QLabel("当前页面");
    title->setObjectName("pageTitle");
    layout->addWidget(title);
    auto form = new QFormLayout;
    form->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
    form->setLabelAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    form->setSpacing(8);
    layout->addLayout(form);
    pageName = new QLineEdit;
    pageName->setObjectName("pageName");
    pageColor = colorField("页面背景色");
    pageColor->setObjectName("pageColor");
    pageInitial = new QCheckBox("设为起始页");
    pageInitial->setObjectName("pageInitial");
    form->addRow("页面名称", pageName);
    form->addRow("背景色", pageColor);
    form->addRow("", pageInitial);
    auto settings = new QLabel("所有页面");
    settings->setProperty("caption", true);
    form->addRow(settings);
    pageWidth = integer(1, 2048);
    pageHeight = integer(1, 2048);
    pageWidth->setObjectName("pageWidth");
    pageHeight->setObjectName("pageHeight");
    pageWidth->setSuffix(" px");
    pageHeight->setSuffix(" px");
    form->addRow("屏幕宽度", pageWidth);
    form->addRow("屏幕高度", pageHeight);
    depth = integer(0, 16);
    depth->setObjectName("keepParents");
    form->addRow("保留父页层数", depth);
    depth->setToolTip("切页后保留在内存里的父页面层数，0 表示不保留");
    imageFormat = new QComboBox; // one list per LVGL version, see refreshPageInspector
    imageFormat->setObjectName("imageFormat");
    form->addRow("图片格式", imageFormat);
    imageFormat->setToolTip(
        "图片、动图和视频封面导出成什么像素格式。没有透明像素且控件透明度为 255 的图用不透明格式，"
        "其余的用带透明度的格式。\n"
        "RGB565：每像素 2 字节，透明图 3 字节（RGB565 + A8）。16 位屏选它，Flash、RAM 和绘制耗时都最少。\n"
        "RGB565（透明图用 ARGB8888）：透明图每像素 4 字节，半透明边缘按 8 位颜色混合。\n"
        "RGB888：每像素 3 字节，透明图 4 字节。24 位或 32 位屏选它，保留 8 位颜色。\n"
        "ARGB8888：所有图每像素 4 字节。\n"
        "LVGL 8.4 的图片格式跟随 LV_COLOR_DEPTH，只有 RGB565。预览会按所选格式绘制");
    imageAccess = choices({{"直接寻址 Flash", "direct"},
                           {"读入 RAM（SD 卡 / 外部 Flash）", "read"},
                           {"读入 RAM，动图后台预读", "readahead"}});
    imageAccess->setObjectName("imageAccess");
    form->addRow("图片读取", imageAccess);
    imageAccess->setToolTip(
        "图片放在 SD 卡或不能直接寻址的外部 Flash 时选“读入 RAM”：导出一个图片文件和读取回调，"
        "片内 Flash 只放代码和字库。页面创建时把图片读入 RAM，动图逐帧读取，设备 RAM 估算随之变化。\n"
        "“动图后台预读”由另一个任务提前读好下一帧，播放动图时界面不等存储，每个动图多占一帧 RAM，"
        "需要 RTOS");
    imageCompression = choices({{"不压缩", "none"}, {"LZ4 无损压缩", "lz4"}});
    imageCompression->setObjectName("imageCompression");
    imageCompression->setToolTip("仅用于读入 RAM。图片、动图各帧和视频封面独立压缩，节省不足 1/8 的帧保留原样。");
    form->addRow("图片压缩", imageCompression);
    imageSwap = choices({{"先读完再替换（不花屏）", "staged"}, {"原地读取（最省 RAM）", "inplace"}});
    imageSwap->setObjectName("imageSwap");
    form->addRow("换帧方式", imageSwap);
    imageSwap->setToolTip(
        "图片读入 RAM 时，动图换帧和恢复视频封面如何读取。\n"
        "“先读完再替换”把新画面读到临时缓冲，读完整才显示，读取失败时保留上一幅完整画面，"
        "换帧瞬间多占一帧 RAM 并多一次拷贝。\n"
        "“原地读取”直接读进正在显示的缓冲，不多占内存也不拷贝，读取失败时可能短暂出现半帧画面。"
        "RAM 紧张、存储可靠的板子选这一项");
    fontBpp = choices({{"8 位（256 级）", "8"}, {"4 位（16 级，字库约减半）", "4"}});
    fontBpp->setObjectName("fontBpp");
    form->addRow("字库灰度", fontBpp);
    fontBpp->setToolTip(
        "导出的字形每个像素占多少位。\n"
        "8 位：256 级灰度，文字边缘最平滑。\n"
        "4 位：16 级灰度，字形数据约为 8 位的一半，文字边缘的过渡略粗，小字号和细笔画上更容易看出来。"
        "格式与 LVGL 自带的 4 位字体相同，LVGL 8 和 9 都能直接绘制。\n"
        "预览、逐页核对和 Flash 估算都按所选的灰度计算");
    diagnostics = new QCheckBox("导出日志和运行统计");
    diagnostics->setObjectName("diagnostics");
    form->addRow("诊断信息", diagnostics);
    diagnostics->setToolTip(
        "板子上出问题时，让生成的界面说出原因：平台回调 studio_port_t.log 逐行收到英文文本，"
        "包括启动失败、页面创建失败、存储读取失败和重试、请求被丢弃、数据被拒绝，以及业务代码违反接口约定"
        "（级别 FAULT，可在回调里打断点或复位）。studio_stats 读取数据写入、事件、页面创建、队列、存储读取、"
        "最长耗时和 LVGL 堆峰值的计数。\n"
        "勾选后生成代码约多 4 KB、RAM 约多 0.3 KB（Cortex-M，-Os）。不勾选时这些代码、文本和计数器都不参与编译；"
        "已经导出的代码也可以用编译选项 -DSTUDIO_DIAGNOSTICS=1 临时打开。所有导出目标共用这一项");
    auto apply = [this] {
        if (updating || !doc.selection().isEmpty())
            return;
        if (pageName->text().trimmed().isEmpty()) {
            status("页面名称不能为空。");
            refreshPageInspector();
            return;
        }
        if (!doc.configurePage(pageName->text(), pageColor->text(), pageInitial->isChecked(),
                               {pageWidth->value(), pageHeight->value()}))
            refreshPageInspector();
    };
    for (auto edit : {pageName, pageColor})
        connect(edit, &QLineEdit::editingFinished, this, apply);
    for (auto box : {pageWidth, pageHeight})
        connect(box, &QSpinBox::valueChanged, this, apply);
    connect(pageInitial, &QCheckBox::clicked, this, apply);
    connect(depth, &QSpinBox::valueChanged, this, [this](int n) {
        if (!updating && !doc.changeProject({{"keepParents", n}}))
            refreshPageInspector();
    });
    connect(imageFormat, &QComboBox::activated, this, [this] {
        const auto value = imageFormat->currentData().toString();
        // Against what is shown, like the font depth below.
        if (value != firmware::imageFormat(doc.shownProject()).id &&
            !doc.changeProject({{"imageFormat", value}}))
            refreshPageInspector();
    });
    connect(imageAccess, &QComboBox::activated, this, [this] {
        const auto value = imageAccess->currentData().toString();
        if (value != doc.shownProject()["imageAccess"].toString("direct") &&
            !doc.changeProject({{"imageAccess", value}}))
            refreshPageInspector();
    });
    connect(imageCompression, &QComboBox::activated, this, [this] {
        const auto value = imageCompression->currentData().toString();
        if (!updating && value != readSettings(doc.shownProject()).imageCompression &&
            !doc.changeProject({{"imageCompression", value == "none" ? QJsonValue(QJsonValue::Null)
                                                                    : QJsonValue(value)}}))
            refreshPageInspector();
    });
    connect(imageSwap, &QComboBox::activated, this, [this] {
        const auto value = imageSwap->currentData().toString();
        // The default is not written, so older projects stay as they are.
        if (value != doc.shownProject()["imageSwap"].toString("staged") &&
            !doc.changeProject(
                {{"imageSwap", value == "staged" ? QJsonValue(QJsonValue::Null) : QJsonValue(value)}}))
            refreshPageInspector();
    });
    connect(fontBpp, &QComboBox::activated, this, [this] {
        const int value = fontBpp->currentData().toInt();
        // The default is not written, so older projects stay as they are.
        // Against what is shown: a choice made in the view of an export target
        // reaches the document, which refuses it, and the box shows the target again.
        if (value != firmware::glyphBits(doc.shownProject()) &&
            !doc.changeProject({{"fontBpp", value == 8 ? QJsonValue(QJsonValue::Null) : QJsonValue(value)}}))
            refreshPageInspector();
    });
    connect(diagnostics, &QCheckBox::clicked, this, [this](bool on) {
        // Off is not written, so a project that never used it stays as it is.
        if (!updating && on != doc.project()["diagnostics"].toBool() &&
            !doc.changeProject({{"diagnostics", on ? QJsonValue(true) : QJsonValue(QJsonValue::Null)}}))
            refreshPageInspector();
    });
    auto targets = button("导出目标…", layout);
    targets->setObjectName("manageTargets");
    targets->setToolTip(
        "同一份设计导出给多块板子：每个目标可以有自己的屏幕尺寸、LVGL 版本、图片格式、读取方式和字库灰度，"
        "导出时各占一个子目录");
    connect(targets, &QPushButton::clicked, this, &Window::editTargets);
    auto hint = new QLabel("点选画布上的控件可编辑属性，按住 Ctrl 可多选。");
    hint->setWordWrap(true);
    hint->setProperty("muted", true);
    layout->addSpacing(8);
    layout->addWidget(hint);
    layout->addStretch();
    auto scroll = new QScrollArea;
    scroll->setWidgetResizable(true);
    scroll->setWidget(page);
    inspection->addWidget(scroll);
    editors.append(page);
}

void Window::refreshPageInspector() {
    if (editingDefinition)
        return;
    QScopedValueRollback<bool> guard(updating, true);
    pageName->setText(doc.page()["name"].toString());
    pageColor->setText(doc.page()["bg"].toString());
    pageInitial->setChecked(doc.pageId() == doc.project()["initialPage"].toString());
    pageInitial->setEnabled(!pageInitial->isChecked());
    pageWidth->setValue(doc.size().width());
    pageHeight->setValue(doc.size().height());
    depth->setValue(doc.project()["keepParents"].toInt());
    // What is shown: an export target can have image settings of its own.
    const auto &project = doc.shownProject();
    const auto settings = readSettings(project);
    // An older project can have a layout that is no longer offered.
    auto formats = firmware::imageFormats(doc.version());
    const auto format = firmware::imageFormat(project);
    const bool listed = std::any_of(formats.cbegin(), formats.cend(),
                                    [&](const firmware::ImageFormat &f) { return f.id == format.id; });
    if (!listed)
        formats.append(format);
    bool same = imageFormat->count() == formats.size();
    for (int i = 0; same && i < formats.size(); ++i)
        same = imageFormat->itemData(i) == formats.at(i).id;
    if (!same) {
        imageFormat->clear();
        for (const auto &choice : formats)
            imageFormat->addItem(choice.label, choice.id);
    }
    choose(imageFormat, format.id);
    imageFormat->setEnabled(formats.size() > 1);
    choose(imageAccess, settings.imageAccess);
    choose(imageCompression, settings.imageCompression);
    imageCompression->setEnabled(settings.readsImages());
    choose(imageSwap, settings.imageSwap);
    // Pixels that the display reads straight from Flash are never replaced.
    imageSwap->setEnabled(imageAccess->currentData() != "direct");
    choose(fontBpp, QString::number(settings.fontBpp));
    diagnostics->setChecked(settings.diagnostics);
}
} // namespace studio
