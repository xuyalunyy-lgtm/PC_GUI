#include "window.h"
#include "appearance.h"
#include "catalog.h"
#include "scene.h"
#include "media.h"
#include "project_store.h"
#include <QCoreApplication>
#include <QDir>
#include <QFileInfo>
#include <QProgressDialog>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QInputDialog>
#include <QMenuBar>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QVBoxLayout>

namespace studio {
namespace {
QSpinBox *counter(int low, int high, int value) {
    auto c = new QSpinBox;
    c->setRange(low, high);
    c->setValue(value);
    return c;
}
QComboBox *pick(const QString &value, std::initializer_list<QPair<QString, QString>> items) {
    auto c = new QComboBox;
    for (auto i : items)
        c->addItem(i.first, i.second);
    c->setCurrentIndex(qMax(0, c->findData(value)));
    return c;
}
void applyDialog(QDialog &dialog, QFormLayout *form, Document &doc,
                 const std::function<QJsonObject()> &fields, bool page = false) {
    auto issue = new QLabel;
    issue->setObjectName("settingsError");
    issue->setTextFormat(Qt::PlainText);
    issue->setWordWrap(true);
    issue->hide();
    form->addRow(issue);
    auto buttons = new QDialogButtonBox;
    buttons->addButton("取消", QDialogButtonBox::RejectRole);
    buttons->addButton("应用", QDialogButtonBox::AcceptRole);
    QObject::connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        const auto patch = fields();
        const auto original = page ? doc.page() : doc.sourceWidget(doc.selection());
        bool changed = false;
        for (auto it = patch.begin(); it != patch.end(); ++it)
            if (it.value() != original.value(it.key())) {
                changed = true;
                break;
            }
        if (!changed) {
            dialog.accept();
            return;
        }
        issue->clear();
        const auto report = QObject::connect(&doc, &Document::message, issue, &QLabel::setText);
        const bool applied = page ? doc.setPageLayout(patch) : doc.changeWidget(patch);
        QObject::disconnect(report);
        if (applied) {
            dialog.accept();
            return;
        }
        if (issue->text().isEmpty())
            issue->setText("无法应用当前设置，请检查后重试。");
        issue->show();
    });
    QObject::connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    form->addRow(buttons);
    dialog.setMinimumWidth(350);
    dialog.exec();
}
} // namespace
bool Window::replaceDesign(const QJsonObject &project, int scale) {
    if (!canReplace())
        return false;
    QString error;
    if (!doc.load(project, &error)) {
        QMessageBox::warning(this, "无法载入示例", error);
        return false;
    }
    drafts.clear();
    pageFilter->clear();
    doc.setZoom(scale);
    if (!doc.widgetById("warning").isEmpty())
        doc.select("warning");
    loadSamples();
    refreshSelection();
    refreshTitle();
    return true;
}
bool Window::runAlbum() {
    if (!openAlbum(false))
        return false;
    simulation();
    return true;
}
bool Window::openAlbum(bool chooseDirectory) {
    const auto base = QCoreApplication::applicationDirPath() + "/examples/album";
    const auto path = QFileInfo::exists(base + ".lvgs") ? base + ".lvgs" : base + ".json";
    auto showAlbum = [this](const QJsonObject &project) {
        return replaceDesign(albumForAppearance(project, darkAppearance()),
                             qMin(200, 64000 / qMax(1, project["width"].toInt())));
    };
    if (!chooseDirectory && QFileInfo::exists(path)) {
        QJsonObject sample;
        QString error;
        if (!readProjectFile(path, sample, &error)) {
            QMessageBox::warning(this, "无法打开影集", error);
            return false;
        }
        // Load a copy without a filename. Saving edits must never overwrite the sample.
        return showAlbum(sample);
    }
    auto folder =
        QFileDialog::getExistingDirectory(this, "选择素材目录（作品名-素材名，支持图片、GIF 和 MP4）");
    if (folder.isEmpty())
        return false;
    QProgressDialog progress("读取图片、动图和视频…", "取消", 0, 1, this);
    progress.setWindowTitle("创建四级影集");
    progress.setWindowModality(Qt::WindowModal);
    progress.setMinimumDuration(0);
    QString error;
    const auto project = mediaProject(folder, &error, [&](int i, int count, const QString &name) {
        progress.setMaximum(count);
        progress.setValue(i);
        progress.setLabelText(name);
        return !progress.wasCanceled();
    });
    progress.close();
    if (!error.isEmpty()) {
        QMessageBox report(QMessageBox::Warning, project.isEmpty() ? "无法创建影集" : "部分素材未导入", {},
                           QMessageBox::Ok, this);
        report.setTextFormat(Qt::PlainText);
        report.setText(project.isEmpty() ? "没有可导入的素材。" : "已保留可用素材，以下文件未导入。");
        const auto count = error.count('\n') + 1;
        if (count <= 5)
            report.setInformativeText(error);
        else {
            report.setInformativeText(error.section('\n', 0, 2) +
                                      QString("\n共 %1 个文件，展开详细信息查看全部。").arg(count));
            report.setDetailedText(error);
        }
        report.exec();
    }
    if (project.isEmpty() || !showAlbum(project))
        return false;
    // An import has no saved revision, even after undoing its first edit.
    doc.undo.resetClean();
    refreshTitle();
    return true;
}
void Window::setupLibrary(QTabWidget *tabs) {
    tabs->setObjectName("navigatorTabs");
    auto library = new QWidget;
    auto layout = new QVBoxLayout(library);
    layout->setContentsMargins(0, 6, 0, 0);
    auto searchBox = new QLineEdit;
    searchBox->setPlaceholderText("搜索控件");
    searchBox->setToolTip("按名称、分类或 LVGL 类型查找");
    searchBox->setObjectName("catalogSearch");
    searchBox->setClearButtonEnabled(true);
    layout->addWidget(searchBox);
    auto list = createCatalog();
    layout->addWidget(list);
    auto insert = new QPushButton("添加到画布");
    layout->addWidget(insert);
    auto add = [this, list, tabs] {
        auto entry = list->currentItem();
        if (!entry || entry->isHidden()) {
            status("请先选择一种控件。");
            return;
        }
        if (doc.addWidget(entry->data(Qt::UserRole).toString())) {
            tabs->setCurrentIndex(0);
            canvas->setFocus();
        }
    };
    connect(list, &QListWidget::itemActivated, this, add);
    connect(insert, &QPushButton::clicked, this, add);
    connect(searchBox, &QLineEdit::textChanged, this, [list](const QString &term) {
        QListWidgetItem *first = nullptr;
        const auto query = term.trimmed();
        for (int i = 0; i < list->count(); ++i) {
            auto item = list->item(i);
            const bool match = item->text().contains(query, Qt::CaseInsensitive) ||
                               item->data(Qt::UserRole).toString().contains(query, Qt::CaseInsensitive) ||
                               item->data(Qt::UserRole + 1).toString().contains(query, Qt::CaseInsensitive);
            item->setHidden(!match);
            if (match && !first)
                first = item;
        }
        list->setCurrentItem(first);
    });
    connect(searchBox, &QLineEdit::returnPressed, this, add);
    tabs->addTab(library, "控件库");
    auto components = new QWidget;
    auto column = new QVBoxLayout(components);
    column->setContentsMargins(0, 6, 0, 0);
    auto help = new QLabel("多选控件后创建组件。选中实例内的子项即可局部修改。");
    help->setWordWrap(true);
    help->setProperty("muted", true);
    column->addWidget(help);
    componentList = new QListWidget;
    componentList->setObjectName("components");
    column->addWidget(componentList, 1);
    auto insertInstance = [this, tabs] {
        if (!componentList->currentItem())
            return;
        if (doc.insertComponent(componentList->currentItem()->data(Qt::UserRole).toString()))
            tabs->setCurrentIndex(0);
    };
    connect(componentList, &QListWidget::itemActivated, this, insertInstance);
    auto row = new QHBoxLayout;
    column->addLayout(row);
    auto use = new QPushButton("插入实例");
    row->addWidget(use, 1);
    connect(use, &QPushButton::clicked, this, insertInstance);
    tabs->addTab(components, "组件");
    editors.append(library);
    editors.append(components);
    if (editingDefinition) {
        help->setText("可嵌套其他组件。保存时会检查循环引用。");
        return;
    }
    auto more = new QToolButton;
    more->setIcon(glyph(Glyph::More));
    more->setToolTip("更多组件操作");
    more->setObjectName("componentActions");
    more->setPopupMode(QToolButton::InstantPopup);
    row->addWidget(more);
    auto menu = new QMenu(more);
    more->setMenu(menu);
    menu->addAction("将选区建为组件", this, &Window::makeComponent);
    menu->addAction("编辑组件定义…", this, &Window::editDefinition)->setObjectName("editDefinition");
    menu->addAction("查看所有实例", this, [this] {
        if (!componentList->currentItem())
            return;
        auto paths = doc.componentUsers(componentList->currentItem()->data(Qt::UserRole).toString());
        QMessageBox::information(this, "受影响的页面和实例", paths.isEmpty() ? "暂无实例" : paths.join("\n"));
    });
    menu->addSeparator();
    menu->addAction("移除未使用的定义", this, [this] {
        if (!componentList->currentItem())
            return;
        auto id = componentList->currentItem()->data(Qt::UserRole).toString();
        if (!doc.componentUsers(id).isEmpty()) {
            status("仍有实例使用该组件，请先解除关联。");
            return;
        }
        doc.removeDefinition(id);
    });
}
void Window::editDefinition() {
    if (doc.mode() == Document::Running || !componentList->currentItem()) {
        status("请先在设计或暂停状态选择组件。");
        return;
    }
    const auto id = componentList->currentItem()->data(Qt::UserRole).toString();
    QJsonObject def;
    for (auto item : doc.project()["components"].toArray())
        if (item.toObject()["id"] == id)
            def = item.toObject();
    if (def.isEmpty())
        return;
    // Draft pages keep the original navigation targets. Only the selected
    // definition's children are editable, in their own local coordinate space.
    const auto root = def.value("root").toObject();
    auto draft = doc.project();
    QJsonArray pages;
    for (auto value : doc.project()["pages"].toArray()) {
        const auto source = value.toObject();
        QJsonObject p{
            {"id", source["id"]}, {"name", source["name"]}, {"bg", source["bg"]}, {"widgets", QJsonArray{}}};
        if (source["id"] == doc.pageId()) {
            for (auto key :
                 {"layout", "align", "justify", "padding", "gap", "columns", "bg", "wrap", "reverse"})
                if (root.contains(key))
                    p[key] = root[key];
            p["widgets"] = def.value("widgets");
        }
        pages.append(p);
    }
    draft["pages"] = pages;
    draft["initialPage"] = doc.pageId();
    draft["width"] = qBound(1, root["w"].toInt(doc.size().width()), 2048);
    draft["height"] = qBound(1, root["h"].toInt(doc.size().height()), 2048);
    QDialog dialog(this);
    dialog.setWindowTitle("编辑组件定义");
    dialog.setObjectName("definitionDialog");
    auto stack = new QVBoxLayout(&dialog);
    spaceDialog(stack);
    auto header = new QHBoxLayout;
    stack->addLayout(header);
    auto name = new QLineEdit(def.value("name").toString());
    name->setMaxLength(256);
    header->addWidget(new QLabel("组件名称"));
    header->addWidget(name);
    auto paths = doc.componentUsers(id);
    auto info = new QLabel(
        QString("将在 %1 个实例中生效，已有局部覆写保留。外层布局在各实例中设置。").arg(paths.size()));
    info->setToolTip(paths.join("\n"));
    header->addWidget(info, 1);
    auto editor = new Window(&dialog, true);
    stack->addWidget(editor, 1);
    QString error;
    if (!editor->doc.load(draft, &error)) {
        QMessageBox::warning(this, "无法打开组件", error);
        return;
    }
    auto buttons = new QDialogButtonBox;
    auto apply = buttons->addButton("应用到全部实例", QDialogButtonBox::AcceptRole);
    apply->setObjectName("applyDefinition");
    buttons->addButton("取消", QDialogButtonBox::RejectRole);
    for (auto b : buttons->buttons())
        if (auto pb = qobject_cast<QPushButton *>(b))
            pb->setAutoDefault(false);
    stack->addWidget(buttons);
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(&doc, &Document::message, editor, &Window::status);
    connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        if (!editor->drafts.isEmpty()) {
            editor->status("请先应用或取消未确认的事件和数据草稿。");
            return;
        }
        if (doc.updateDefinition(id, name->text(), editor->doc.page().value("widgets").toArray()))
            dialog.accept();
    });
    dialog.resize(size());
    dialog.exec();
}
void Window::updateLibrary() {
    auto selection = componentList->currentItem()
                         ? componentList->currentItem()->data(Qt::UserRole).toString()
                         : QString();
    componentList->clear();
    for (auto value : doc.project()["components"].toArray()) {
        const auto definition = value.toObject();
        auto item = new QListWidgetItem(definition["name"].toString(), componentList);
        item->setData(Qt::UserRole, definition["id"].toString());
        if (definition["id"] == selection)
            componentList->setCurrentItem(item);
    }
    if (!componentList->currentItem() && componentList->count())
        componentList->setCurrentRow(0);
}
void Window::makeComponent() {
    if (doc.mode() == Document::Running || doc.selections().isEmpty()) {
        status("请先在设计或暂停状态选中控件。");
        return;
    }
    bool ok = false;
    auto name = QInputDialog::getText(this, "创建组件", "组件名称", QLineEdit::Normal, "", &ok).trimmed();
    if (!ok || name.isEmpty())
        return;
    for (auto v : doc.project()["components"].toArray())
        if (v.toObject()["name"] == name) {
            status("该组件名称已被使用。");
            return;
        }
    if (doc.groupSelection("absolute", name))
        componentList->setCurrentRow(componentList->count() - 1);
}
void Window::setupStructureTools() {
    auto menu = menuBar()->addMenu("布局");
    if (!editingDefinition)
        menu->addAction("页面布局…", this, [this] { changeLayout(true); });
    menu->addAction("选中容器的布局…", this, [this] { changeLayout(false); });
    menu->addSeparator();
    for (auto key : QStringList{"absolute", "row", "column", "grid"}) {
        const auto title = key == "absolute" ? "编组为自由容器"
                           : key == "row"    ? "编组为横排"
                           : key == "column" ? "编组为纵排"
                                             : "编组为网格";
        menu->addAction(title, this, [this, key] { doc.groupSelection(key); });
    }
    menu->addAction("顺序前移", this, [this] { doc.reorder(-1); });
    menu->addAction("顺序后移", this, [this] { doc.reorder(1); });
    menu->addSeparator();
    if (!editingDefinition)
        menu->addAction("将选区建为组件…", this, &Window::makeComponent);
    menu->addAction("解除组件关联", this, [this] {
        if (!doc.detachComponent())
            status("请先选中独立的组件实例。");
    });
    menu->addAction("取消选择", this, [this] { doc.select({}); });
    editors.append(menu);
}
void Window::updateStructureTools() {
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
        const auto detail = w.contains("frameSignal")
                                ? QString("动图 %1 帧 · 由 %2 选择帧").arg(frames).arg(w["frameSignal"].toString())
                                : QString("动图 %1 帧 · 每帧 %2 毫秒 · 按 F5 播放")
                                      .arg(frames).arg(w["frameMs"].toInt());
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
                                       (w.contains("textMap") ? "-mapped" : "") : type;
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
void Window::changeLayout(bool page) {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    if (!page && (!isGroup(kindOf(doc.selectedWidget())) || !doc.instanceParent(doc.selection()).isEmpty())) {
        status("请先选中独立容器或组件实例。");
        return;
    }
    auto params = page ? doc.page() : doc.sourceWidget(doc.selection());
    QDialog dialog(this);
    dialog.setWindowTitle(page ? "页面布局" : "容器布局");
    auto form = new QFormLayout(&dialog);
    spaceDialog(form);
    auto mode =
        pick(params.value("layout").toString(),
             {{"自由定位", "absolute"}, {"弹性横排", "row"}, {"弹性纵排", "column"}, {"等分网格", "grid"}});
    mode->setObjectName("flowMode");
    form->addRow("布局方式", mode);
    auto gap = counter(0, 256, params.value("gap").toInt(6));
    auto pad = counter(0, 256, params.value("padding").toInt());
    auto columns = counter(1, 64, params.value("columns").toInt(2));
    auto align = pick(params.value("align").toString(),
                      {{"起点", "start"}, {"居中", "center"}, {"末端", "end"}, {"拉伸", "stretch"}});
    auto justify = pick(params.value("justify").toString(), {{"起点", "start"},
                                                             {"居中", "center"},
                                                             {"末端", "end"},
                                                             {"两端对齐", "between"},
                                                             {"两侧留半间距", "around"},
                                                             {"所有间距相等", "evenly"}});
    auto wrap = new QCheckBox("空间不足时换行或换列");
    wrap->setChecked(params.value("wrap").toBool());
    auto reverse = new QCheckBox("从主轴末端开始排列");
    reverse->setChecked(params.value("reverse").toBool());
    form->addRow("内边距", pad);
    form->addRow("间距", gap);
    form->addRow("列数", columns);
    form->addRow("主轴分布", justify);
    form->addRow("交叉轴对齐", align);
    form->addRow(wrap);
    form->addRow(reverse);
    auto update = [&] {
        bool flex = mode->currentIndex() == 1 || mode->currentIndex() == 2;
        align->setEnabled(flex);
        justify->setEnabled(flex);
        columns->setEnabled(mode->currentIndex() == 3);
        wrap->setEnabled(flex);
        reverse->setEnabled(flex);
        gap->setEnabled(mode->currentIndex() != 0);
    };
    connect(mode, &QComboBox::currentIndexChanged, &dialog, update);
    update();
    applyDialog(
        dialog, form, doc,
        [&] {
            return QJsonObject{{"layout", mode->currentData().toString()},
                               {"columns", columns->value()},
                               {"padding", pad->value()},
                               {"gap", gap->value()},
                               {"align", align->currentData().toString()},
                               {"justify", justify->currentData().toString()},
                               {"wrap", wrap->isChecked()},
                               {"reverse", reverse->isChecked()}};
        },
        page);
}
void Window::editControl() {
    const auto w = doc.sourceWidget(doc.selection());
    const auto type = w["type"].toString();
    const auto *info = widgetType(type);
    if (!info)
        return;
    if (type == "image") {
        auto path =
            QFileDialog::getOpenFileName(this, "导入图片或 GIF", {}, "图片 (*.png *.bmp *.jpg *.jpeg *.gif)");
        if (path.isEmpty())
            return;
        const auto item = doc.selectedWidget();
        QString error;
        auto patch = imageReplacement(path, {item["w"].toInt(), item["h"].toInt()}, &error);
        if (patch.isEmpty()) {
            QMessageBox::warning(this, "导入失败", error);
            return;
        }
        if (!item["videoId"].toString().isEmpty())
            patch["videoId"] = "";
        if (item.contains("frameSignal") && patch["frames"].toArray().isEmpty())
            patch["frameSignal"] = QJsonValue::Null;
        doc.changeWidget(patch);
        return;
    }
    QDialog dialog(this);
    dialog.setWindowTitle(controlName(type) + "设置");
    auto form = new QFormLayout(&dialog);
    spaceDialog(form);
    QPlainTextEdit *text = nullptr;
    if (info->multiline) {
        text = new QPlainTextEdit(w["text"].toString());
        text->setObjectName("itemsText");
        auto help = type == "table"       ? "每行一条记录，按制表键分列"
                    : type == "chart"     ? "用半角逗号分隔 2 至 64 个采样值，范围为 0 至 100"
                    : type == "spangroup" ? "按制表键切换颜色，按回车键换行"
                    : type == "textarea"  ? "初始文字"
                                          : "每行一个选项，序号从 0 开始";
        form->addRow(new QLabel(help));
        form->addRow(text);
    }
    QSpinBox *low = nullptr, *high = nullptr, *val = nullptr;
    if (info->range) {
        low = counter(-32768, 32767, w["min"].toInt());
        high = counter(-32768, 32767, w["max"].toInt(100));
        form->addRow("最小值", low);
        form->addRow("最大值", high);
        val = counter(-32768, 32767, w["value"].toInt());
        form->addRow("当前值", val);
    } else if (info->indexed) {
        val = counter(0, info->maxRows - 1, w["value"].toInt());
        form->addRow("选中序号", val);
    }
    QComboBox *flag = nullptr;
    auto current = QString::number(w["value"].toInt());
    QComboBox *destination = nullptr;
    if (type == "keyboard") {
        flag = pick(current, {{"英文小写", "0"}, {"英文大写", "1"}, {"数字", "2"}});
        destination = new QComboBox;
        destination->addItem("不关联", QString());
        auto scope = doc.selection().section('/', 0, -2);
        for (auto item : doc.widgets()) {
            const auto object = item.toObject();
            const auto path = object["id"].toString();
            if (object["type"] == "textarea" && path.section('/', 0, -2) == scope)
                destination->addItem(layerName(object), path.section('/', -1));
        }
        destination->setCurrentIndex(qMax(0, destination->findData(w["inputId"].toString())));
        form->addRow("同级输入框", destination);
    }
    if (type == "switch")
        flag = pick(current, {{"关闭", "0"}, {"开启", "1"}});
    if (type == "checkbox")
        flag = pick(current, {{"未选中", "0"}, {"已选中", "1"}});
    if (flag)
        form->addRow(type == "keyboard" ? "键盘布局" : "初始状态", flag);
    if (val)
        val->setObjectName("controlValue");
    applyDialog(dialog, form, doc, [&] {
        QJsonObject patch;
        if (text)
            patch["text"] = text->toPlainText();
        if (low) {
            patch["min"] = low->value();
            patch["max"] = high->value();
        }
        if (val)
            patch["value"] = val->value();
        if (flag)
            patch["value"] = flag->currentData().toInt();
        if (destination)
            patch["inputId"] = destination->currentData().toString();
        return patch;
    });
}
} // namespace studio
