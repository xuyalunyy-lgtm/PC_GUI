#include "window.h"
#include "appearance.h"
#include <QDialogButtonBox>
#include <QMenuBar>
#include <QMessageBox>
#include <QVBoxLayout>

namespace studio {
void Window::editDefinition(const QString &id) {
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
        if (editor->inspector.hasDrafts()) {
            editor->status("请先应用或取消未确认的事件和数据草稿。");
            return;
        }
        if (doc.updateDefinition(id, name->text(), editor->doc.page().value("widgets").toArray()))
            dialog.accept();
    });
    dialog.resize(size());
    dialog.exec();
}

void Window::setupStructureTools() {
    auto menu = menuBar()->addMenu("布局");
    if (!editingDefinition)
        menu->addAction("页面布局…", this, [this] { inspector.changeLayout(true); });
    menu->addAction("选中容器的布局…", this, [this] { inspector.changeLayout(false); });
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
        menu->addAction("将选区建为组件…", &library, &WidgetLibrary::makeComponent);
    menu->addAction("解除组件关联", this, [this] {
        if (!doc.detachComponent())
            status("请先选中独立的组件实例。");
    });
    menu->addAction("取消选择", this, [this] { doc.select({}); });
    editors.append(menu);
}
} // namespace studio
