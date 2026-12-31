#include "widget_library.h"
#include "control_list.h"
#include "appearance.h"
#include "document.h"
#include <QInputDialog>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QMenu>
#include <QMessageBox>
#include <QPushButton>
#include <QTabWidget>
#include <QToolButton>
#include <QVBoxLayout>

namespace studio {
void WidgetLibrary::setup(QTabWidget *navigation, QList<QWidget *> &editors, bool editingDefinition) {
    tabs = navigation;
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
    auto add = [this, list] {
        auto entry = list->currentItem();
        if (!entry || entry->isHidden()) {
            status("请先选择一种控件。");
            return;
        }
        if (doc.addWidget(entry->data(Qt::UserRole).toString())) {
            tabs->setCurrentIndex(0);
            emit inserted();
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
    auto insertInstance = [this] {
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
    menu->addAction("将选区建为组件", this, &WidgetLibrary::makeComponent);
    menu->addAction("编辑组件定义…", this, &WidgetLibrary::requestDefinition)
        ->setObjectName("editDefinition");
    menu->addAction("查看所有实例", this, [this] {
        if (!componentList->currentItem())
            return;
        auto paths = doc.componentUsers(componentList->currentItem()->data(Qt::UserRole).toString());
        QMessageBox::information(host, "受影响的页面和实例", paths.isEmpty() ? "暂无实例" : paths.join("\n"));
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

void WidgetLibrary::requestDefinition() {
    if (doc.mode() == Document::Running || !componentList->currentItem()) {
        status("请先在设计或暂停状态选择组件。");
        return;
    }
    const auto id = componentList->currentItem()->data(Qt::UserRole).toString();
    emit editDefinition(id);
}

void WidgetLibrary::refresh() {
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

void WidgetLibrary::makeComponent() {
    if (doc.mode() == Document::Running || doc.selections().isEmpty()) {
        status("请先在设计或暂停状态选中控件。");
        return;
    }
    bool ok = false;
    auto name = QInputDialog::getText(host, "创建组件", "组件名称", QLineEdit::Normal, "", &ok).trimmed();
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
} // namespace studio
