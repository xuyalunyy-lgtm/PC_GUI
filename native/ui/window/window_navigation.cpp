#include "window.h"
#include "control_list.h"
#include "window_controls.h"

#include <QDialogButtonBox>
#include <QMenu>
#include <QMessageBox>
#include <QRegularExpression>
#include <QShortcut>
#include <QSplitter>
#include <QTabBar>

namespace studio {
using namespace controls;
void Window::setupNavigation() {
    auto panel = new QWidget;
    auto layout = new QVBoxLayout(panel);
    layout->setContentsMargins(9, 4, 9, 8);
    auto tabs = new QTabWidget;
    // Span the panel like the inspector tabs, so the underline is not cut short.
    tabs->setDocumentMode(true);
    tabs->tabBar()->setExpanding(true);
    layout->addWidget(tabs);
    auto project = new QWidget;
    auto list = new QVBoxLayout(project);
    list->setContentsMargins(0, 6, 0, 0);
    auto splitter = new QSplitter(Qt::Vertical);
    list->addWidget(splitter, 1);
    splitter->setChildrenCollapsible(false);
    auto pagePanel = new QWidget;
    auto pgLayout = new QVBoxLayout(pagePanel);
    pgLayout->setContentsMargins(0, 0, 0, 0);
    splitter->addWidget(pagePanel);
    pagePanel->setVisible(!editingDefinition);
    auto control = [this](QHBoxLayout *row, Glyph shape, const QString &title) {
        auto button = new QToolButton;
        button->setProperty("compact", true);
        auto action = new QAction(glyph(shape), title, button);
        action->setProperty("glyph", int(shape));
        button->setDefaultAction(action);
        button->setAccessibleName(title);
        row->addWidget(button);
        // Add page, page actions, delete layer: each of them edits the design.
        editors.append(button);
        return button;
    };
    pageTools = new QWidget;
    auto tools = new QHBoxLayout(pageTools);
    tools->setContentsMargins(0, 0, 0, 0);
    pgLayout->addWidget(pageTools);
    pageFilter = new QLineEdit;
    pageFilter->setPlaceholderText("搜索页面");
    pageFilter->setClearButtonEnabled(true);
    pageFilter->setObjectName("pageFilter");
    tools->addWidget(pageFilter, 1);
    connect(pageFilter, &QLineEdit::textChanged, this, &Window::filterPages);
    connect(control(tools, Glyph::Plus, "添加页面"), &QToolButton::clicked, this, [this] {
        pageFilter->clear();
        doc.addPage();
    });
    auto more = control(tools, Glyph::More, "页面操作");
    auto menu = new QMenu(more);
    more->setMenu(menu);
    more->setPopupMode(QToolButton::InstantPopup);
    menu->addAction("页面与屏幕设置…", this, &Window::configurePage);
    menu->addAction("删除当前页", this, [this] {
        if (QMessageBox::question(this, "删除页", "删除当前页面并移除指向它的跳转？") == QMessageBox::Yes)
            doc.removePage();
    });
    pages = new QListWidget;
    pages->setObjectName("pages");
    pgLayout->addWidget(pages, 1);
    pages->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    links = new QListWidget;
    links->setObjectName("simulationLinks");
    pgLayout->addWidget(links, 1);
    links->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    links->setCursor(Qt::PointingHandCursor);
    auto follow = [this](QListWidgetItem *item) {
        if (!item || doc.mode() != Document::Running)
            return;
        const auto id = item->data(Qt::UserRole).toString(), page = doc.pageId();
        // Page changes repopulate the list. Let the view finish handling the
        // current mouse event before dropping its items.
        QTimer::singleShot(0, this, [this, id, page] {
            if (doc.pageId() == page)
                doc.click(id);
        });
    };
    connect(links, &QListWidget::itemClicked, this, follow);
    for (auto key : {Qt::Key_Return, Qt::Key_Enter}) {
        auto shortcut = new QShortcut(QKeySequence(key), links);
        shortcut->setContext(Qt::WidgetShortcut);
        connect(shortcut, &QShortcut::activated, this, [this, follow] { follow(links->currentItem()); });
    }
    layerPanel = new QWidget;
    auto layerLayout = new QVBoxLayout(layerPanel);
    layerLayout->setContentsMargins(0, 5, 0, 0);
    splitter->addWidget(layerPanel);
    auto layerBar = new QHBoxLayout;
    layerLayout->addLayout(layerBar);
    auto heading = new QLabel("图层");
    heading->setProperty("caption", true);
    layerBar->addWidget(heading, 1);
    connect(control(layerBar, Glyph::Trash, "删除选中控件"), &QToolButton::clicked, &doc,
            &Document::removeWidget);
    layers = new QListWidget;
    layers->setObjectName("layers");
    layerLayout->addWidget(layers, 1);
    setupLayerDelegate(layers, doc);
    splitter->setSizes({260, 245});
    tabs->addTab(project, editingDefinition ? "图层" : "页面");
    connect(&library, &WidgetLibrary::status, this, &Window::status);
    connect(&library, &WidgetLibrary::inserted, this, [this] { canvas->setFocus(); });
    connect(&library, &WidgetLibrary::editDefinition, this, &Window::editDefinition);
    library.setup(tabs, editors, editingDefinition);
    connect(pages, &QListWidget::currentRowChanged, this, [this](int row) {
        if (!updating && row >= 0 && doc.mode() != Document::Running)
            doc.switchPage(pages->item(row)->data(Qt::UserRole).toString());
    });
    layers->setSelectionMode(QAbstractItemView::ExtendedSelection);
    connect(layers, &QListWidget::itemSelectionChanged, this, [this] {
        if (updating)
            return;
        QStringList ids;
        for (auto item : layers->selectedItems())
            if (item != layers->currentItem())
                ids << item->data(Qt::UserRole).toString();
        if (auto item = layers->currentItem(); item && item->isSelected())
            ids << item->data(Qt::UserRole).toString();
        doc.selectMany(ids);
    });
    left = dock(this, "navigator", "工程", Qt::LeftDockWidgetArea, panel);
    left->setMinimumWidth(184);
}
void Window::filterPages() {
    const auto term = doc.mode() == Document::Running ? QString() : pageFilter->text().trimmed();
    for (int i = 0; i < pages->count(); ++i) {
        auto item = pages->item(i);
        item->setHidden(!item->text().contains(term, Qt::CaseInsensitive));
    }
}
void Window::updateLinks() {
    // Follow the same visible navigation buttons as the canvas, so links
    // respect the current page stack and do not bypass bindings.
    if (doc.mode() != Document::Running)
        return;
    links->clear();
    QHash<QString, QString> names;
    for (const auto &item : doc.project()["pages"].toArray()) {
        const auto page = item.toObject();
        names.insert(page["id"].toString(), page["name"].toString().trimmed());
    }
    for (const auto &item : doc.widgets()) {
        auto widget = item.toObject();
        const bool back = widget["action"] == "back";
        if ((back ? doc.stackDepth() < 2 : widget["action"] != "push") || !doc.isVisible(widget))
            continue;
        const auto label = back ? QString("返回上页") : names.value(widget["target"].toString());
        auto link = new QListWidgetItem(glyph(back ? Glyph::Undo : Glyph::Page), label, links);
        link->setData(Qt::UserRole, widget["id"].toString());
        link->setToolTip(label);
    }
    if (!links->count()) {
        auto empty = new QListWidgetItem("当前页没有跳转", links);
        empty->setFlags(Qt::NoItemFlags);
    }
}
void Window::configurePage() {
    QDialog dialog(this);
    dialog.setWindowTitle("页面与屏幕设置");
    auto form = new QFormLayout(&dialog);
    spaceDialog(form);
    auto name = new QLineEdit(doc.page()["name"].toString());
    auto bg = colorField("页面背景色");
    bg->setText(doc.page()["bg"].toString());
    auto initial = new QCheckBox("设为固件起始页");
    initial->setChecked(doc.pageId() == doc.project()["initialPage"].toString());
    initial->setEnabled(!initial->isChecked());
    auto width = integer(1, 2048), height = integer(1, 2048);
    width->setValue(doc.size().width());
    height->setValue(doc.size().height());
    form->addRow("页面名称", name);
    form->addRow("背景色", bg);
    form->addRow(initial);
    form->addRow("所有页面宽度", width);
    form->addRow("所有页面高度", height);
    auto issue = new QLabel;
    issue->setTextFormat(Qt::PlainText);
    issue->setWordWrap(true);
    issue->setObjectName("settingsError");
    issue->hide();
    form->addRow(issue);
    connect(&doc, &Document::message, issue, &QLabel::setText);
    auto buttons = new QDialogButtonBox;
    buttons->addButton("应用", QDialogButtonBox::AcceptRole);
    buttons->addButton("取消", QDialogButtonBox::RejectRole);
    form->addRow(buttons);
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        if (name->text().trimmed().isEmpty() ||
            !QRegularExpression("^#[0-9a-fA-F]{6}$").match(bg->text()).hasMatch()) {
            QMessageBox::warning(&dialog, "参数无效", "请填写页面名称，并使用 #RRGGBB 格式的背景色。");
            return;
        }
        issue->clear();
        doc.configurePage(name->text(), bg->text(), initial->isChecked(), {width->value(), height->value()});
        if (!issue->text().isEmpty()) {
            issue->show();
            return;
        }
        dialog.accept();
    });
    dialog.exec();
}

} // namespace studio
