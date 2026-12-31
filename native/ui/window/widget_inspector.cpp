#include "widget_inspector.h"
#include "window_controls.h"
#include "catalog.h"
#include "document.h"
#include <QCheckBox>
#include <QEvent>
#include <QFormLayout>
#include <QJsonArray>
#include <QLabel>
#include <QMessageBox>
#include <QScopedValueRollback>
#include <QScrollArea>
#include <QScrollBar>
#include <QSettings>
#include <QTabBar>
#include <QToolButton>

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

QWidget *WidgetInspector::setup() {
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
    connect(contentButton, &QPushButton::clicked, this, &WidgetInspector::editControl);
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
        if (QMessageBox::question(host, "更新组件定义",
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
    connect(search, &QLineEdit::textChanged, this, &WidgetInspector::filter);
    fields = new QFormLayout;
    fields->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
    fields->setLabelAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    fields->setVerticalSpacing(7);
    layout->addLayout(fields);
    QSettings settings;
    for (const auto &key : settings.value("favorites").toStringList())
        pinned.insert(key);
    addDesignFields();
    addBindingFields();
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
    connect(favOnly, &QCheckBox::toggled, this, &WidgetInspector::filter);
    stateMaps = button("状态映射…", layout);
    stateMaps->setObjectName("stateMaps");
    stateMaps->setToolTip("按数据切换文字、颜色、可用状态或图片帧");
    connect(stateMaps, &QPushButton::clicked, this, &WidgetInspector::editStateMaps);
    auto manage = button("管理数据点…", layout);
    manage->setObjectName("manageData");
    manage->setToolTip("定义业务层写给界面的数据点：标识、类型和取值范围");
    connect(manage, &QPushButton::clicked, this, &WidgetInspector::editDataPoints);
    advancedButton = button("展开事件与数据配置", layout);
    connect(advancedButton, &QPushButton::clicked, this, [this] {
        advanced->show();
        advanced->raise();
        refreshDraft();
    });
    layout->addStretch();
    scroll->setWidget(properties);
    return scroll;
}

void WidgetInspector::filter() {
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

void WidgetInspector::addSection(RowContext &row, const QString &title) {
    row.category = title;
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
}

void WidgetInspector::addField(RowContext &context, const QString &key, const QString &name,
                               QWidget *widget) {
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
            context.pair = new QHBoxLayout(coordinates);
            context.pair->setContentsMargins(0, 0, 0, 0);
            context.pair->setSpacing(8);
            fields->addRow(coordinates);
        }
        group->setProperty("coordinate", true);
        label = new QLabel(key.toUpper());
        label->setToolTip(name);
        label->setMinimumWidth(13);
        row->addWidget(label);
        context.pair->addWidget(group, 1);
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
    widget->setProperty("sectionName", context.category);
    star->setToolTip("收藏" + name);
    star->setAccessibleName(star->toolTip());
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
}

void WidgetInspector::addDesignFields() {
    RowContext row;
    for (const QString &key : QStringList{"canvasVisible", "initialHidden"}) {
        auto flag = new QCheckBox;
        addField(row, key, key == "canvasVisible" ? "画布可见" : "初始隐藏", flag);
        flag->setToolTip(key == "canvasVisible" ? "编辑时在画布上显示控件"
                                                : "在首次有效显隐信号到达前隐藏控件");
        connect(flag, &QCheckBox::toggled, this, [this, key](bool checked) {
            if (!updating && !doc.changeWidget({{key, checked}}))
                refreshSelection();
        });
    }
    for (auto key : {"text", "bg", "fg"}) {
        if (QString(key) == "bg")
            addSection(row, "外观");
        const QString title = QString(key) == "text" ? "文字" : QString(key) == "bg" ? "背景色" : "前景色";
        auto input = QString(key) == "text" ? new QLineEdit : colorField(title);
        addField(row, key, title, input);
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
            addSection(row, "位置与尺寸");
        auto box = (key == "x" || key == "y") ? integer(-32768, 32767)
                   : key == "fontSize"        ? integer(6, 128)
                   : key == "radius"          ? integer(0, 2048)
                   : key == "opacity"         ? integer(0, 255)
                                              : integer(1, 4096);
        addField(row, key, names.value(key), box);
        connect(box, &QSpinBox::valueChanged, this, [this, key](int value) {
            if (!updating && !doc.changeWidget({{key, value}}))
                refreshSelection();
        });
    }
    auto ax = choices({{"左侧", "start"}, {"水平居中", "center"}, {"右侧", "end"}});
    auto ay = choices({{"顶部", "start"}, {"垂直居中", "center"}, {"底部", "end"}});
    addField(row, "anchorX", "横向锚点", ax);
    addField(row, "anchorY", "纵向锚点", ay);
    for (auto combo : {ax, ay})
        connect(combo, &QComboBox::activated, this, [this, ax, ay] {
            if (!doc.setAnchor(ax->currentData().toString(), ay->currentData().toString()))
                refreshSelection();
        });
    addSection(row, "弹性尺寸");
    for (const QString &key : QStringList{"widthPercent", "heightPercent", "grow"}) {
        auto box = integer(0, 100);
        box->setSpecialValueText("不启用");
        if (key != "grow")
            box->setSuffix("%");
        addField(row, key,
                 key == "widthPercent"    ? "相对宽度"
                 : key == "heightPercent" ? "相对高度"
                                          : "伸展权重",
                 box);
        connect(box, &QSpinBox::valueChanged, this, [this, key](int n) {
            if (!updating && !doc.changeWidget({{key, n}}))
                refreshSelection();
        });
    }
}

void WidgetInspector::addBindingFields() {
    RowContext row;
    auto textBinding = textSource = choices({{"设计文字", ""}, {"温度读数", "temperature"}});
    addField(row, "textSignal", "显示内容", textBinding);
    textBinding->setToolTip("由数据点决定显示的文字。数据到达前显示设计文字");
    connect(textBinding, &QComboBox::activated, this, [this, textBinding] {
        if (!doc.changeWidget({{"textSignal", textBinding->currentData().toString()}}))
            refreshSelection();
    });
    auto format = new QLineEdit;
    format->setPlaceholderText("{} 表示数值，例如 {} km/h");
    addField(row, "textFormat", "显示格式", format);
    format->setToolTip("数值前后的固定文字，用 {} 标出数值的位置。留空时只显示数值");
    connect(format, &QLineEdit::editingFinished, this, [this, format] {
        if (!updating && !doc.changeWidget({{"textFormat", format->text()}}))
            refreshSelection();
    });
    auto decimals = integer(0, 3);
    addField(row, "textDecimals", "小数位数", decimals);
    decimals->setToolTip("整数数据点按定点数显示。1 位小数时 235 显示为 23.5");
    connect(decimals, &QSpinBox::valueChanged, this, [this](int digits) {
        if (!updating && !doc.changeWidget({{"textDecimals", digits}}))
            refreshSelection();
    });
    valueSource = choices({{"设计数值", ""}});
    addField(row, "valueSignal", "数值来源", valueSource);
    valueSource->setToolTip("由数据点写入控件的数值、开关状态或选中项。数据到达前保持设计值");
    connect(valueSource, &QComboBox::activated, this, [this] {
        if (!doc.changeWidget({{"valueSignal", valueSource->currentData().toString()}}))
            refreshSelection();
    });
    auto event = new QLineEdit;
    event->setPlaceholderText("例如 volume，留空不上报");
    addField(row, "event", "操作事件", event);
    event->setToolTip("用户操作该控件时上报给业务层的事件名，导出为 STUDIO_EVENT_<事件名>。"
                      "小写字母开头，只含小写字母、数字和下划线");
    connect(event, &QLineEdit::editingFinished, this, [this, event] {
        if (!updating && !doc.changeWidget({{"event", event->text().trimmed()}}))
            refreshSelection();
    });
    signal = sources();
    action = actionsList();
    addField(row, "visibleSignal", "显隐信号", signal);
    addField(row, "action", "点击动作", action);
    auto targetPage = new QComboBox;
    addField(row, "target", "目标页面", targetPage);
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
}

void WidgetInspector::setEditable(bool enabled) {
    properties->setEnabled(enabled);
}

void WidgetInspector::refreshWidget(const QJsonObject &w) {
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
}

void WidgetInspector::updateStructureTools() {
    const auto w = doc.selectedWidget();
    const auto type = kindOf(w);
    const auto instance = doc.instanceParent(doc.selection());
    const bool child = !instance.isEmpty();
    const bool group = isGroup(type);
    const auto *info = widgetType(type);
    const bool form = info && (info->range || info->multiline || type == "switch" || type == "checkbox" ||
                               type == "keyboard" || type == "image");
    contentButton->setVisible(form);
    const bool isVideo = type == "image" && !w["videoId"].toString().isEmpty();
    if (form)
        contentButton->setText(type == "image" ? (isVideo ? "改为图片或 GIF…" : "替换图片或 GIF…")
                                               : controlName(type) + " · 内容与初值…");
    layoutButton->setVisible(group && !child);
    if (group)
        layoutButton->setText("布局与间距…");
    detachButton->setVisible(type == "component" && !child);
    publishButton->setVisible(child && !editingDefinition);
    resetButton->setVisible(child);
    instanceLabel->setVisible(child || group);
    if (child) {
        auto o = doc.sourceWidget(instance).value("overrides").toObject();
        bool modified = o.contains(doc.selection().mid(instance.size() + 1));
        instanceLabel->setText(modified ? "实例已覆写 · 仅在此处生效" : "组件子项 · 修改会保存在当前实例");
        publishButton->setEnabled(modified);
        resetButton->setEnabled(modified);
    } else if (group) {
        instanceLabel->setText(controlName(type) + " · 从控件库添加子项或设置布局");
        if (type == "component")
            instanceLabel->setText("组件实例 · 选中子项可局部覆写");
    }
    const auto parent = doc.sourceWidget(doc.selection().section('/', 0, -2));
    if (isVideo) {
        instanceLabel->setText((child ? instanceLabel->text() + "\n" : QString()) +
                               "视频 · 按 F5 静音循环播放");
        instanceLabel->show();
    } else if (type == "image" && !w["frames"].toArray().isEmpty()) {
        const int frames = 1 + int(w["frames"].toArray().size());
        const auto detail =
            w.contains("frameSignal")
                ? QString("动图 %1 帧 · 由 %2 选择帧").arg(frames).arg(w["frameSignal"].toString())
                : QString("动图 %1 帧 · 每帧 %2 毫秒 · 按 F5 播放").arg(frames).arg(w["frameMs"].toInt());
        instanceLabel->setText((child ? instanceLabel->text() + "\n" : QString()) + detail);
        instanceLabel->show();
    }
    const auto mode = parent["layout"].toString("absolute");
    if (mode != "absolute" || w["widthPercent"].toInt() || w["heightPercent"].toInt()) {
        auto detail = QString("布局后 %1 × %2   坐标 (%3, %4)")
                          .arg(w["w"].toInt())
                          .arg(w["h"].toInt())
                          .arg(w["x"].toInt())
                          .arg(w["y"].toInt());
        instanceLabel->setText((!instanceLabel->isHidden() ? instanceLabel->text() + "\n" : QString()) +
                               detail);
        instanceLabel->show();
    }
    const bool stretch = parent["align"] == "stretch" && !parent["wrap"].toBool();
    const bool width = !child && mode != "grid" && !(stretch && mode == "column");
    const bool height = !child && mode != "grid" && !(stretch && mode == "row");
    for (auto key : {"x", "y", "anchorX", "anchorY"})
        inputs.value(key)->setEnabled(!child && mode == "absolute");
    inputs["w"]->setEnabled(width && !w["widthPercent"].toInt());
    inputs["h"]->setEnabled(height && !w["heightPercent"].toInt());
    inputs["widthPercent"]->setEnabled(width);
    inputs["heightPercent"]->setEnabled(height);
    inputs["grow"]->setEnabled(!child && (mode == "row" || mode == "column"));
    if (stateMaps) {
        stateMaps->setEnabled(doc.viewTarget().isEmpty() && doc.mode() != Document::Running);
        if (type == "image")
            filter();
    }
    const bool simple = info && info->basic;
    // A button is the one basic control that reports an event.
    const auto category = simple ? QString(type == "button" ? "basic-button" : "basic") +
                                       (w.contains("textMap") ? "-mapped" : "")
                                 : type;
    if (propertyType != category) {
        propertyType = category;
        inputs["text"]->setProperty("irrelevant", !(simple || type == "checkbox"));
        // A list, a table and a chart take their content from a text data
        // point as it is, without a format.
        inputs["textSignal"]->setProperty("irrelevant", !simple && !(info && info->content));
        for (auto key : {"textFormat", "textDecimals"})
            inputs.value(key)->setProperty("irrelevant", !simple || w.contains("textMap"));
        inputs["valueSignal"]->setProperty("irrelevant", !(info && info->value));
        inputs["event"]->setProperty("irrelevant", !(info && info->event));
        for (auto key : {"fg", "bg", "fontSize", "radius"})
            inputs.value(key)->setProperty("irrelevant", type == "image");
        filter();
    }
}
} // namespace studio
