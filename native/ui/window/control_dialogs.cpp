#include "widget_inspector.h"
#include "appearance.h"
#include "catalog.h"
#include "document.h"
#include "media.h"
#include <QCheckBox>
#include <QComboBox>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QFormLayout>
#include <QLabel>
#include <QMainWindow>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QSpinBox>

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
void WidgetInspector::changeLayout(bool page) {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    if (!page && (!isGroup(kindOf(doc.selectedWidget())) || !doc.instanceParent(doc.selection()).isEmpty())) {
        status("请先选中独立容器或组件实例。");
        return;
    }
    auto params = page ? doc.page() : doc.sourceWidget(doc.selection());
    QDialog dialog(host);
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
void WidgetInspector::editControl() {
    const auto w = doc.sourceWidget(doc.selection());
    const auto type = w["type"].toString();
    const auto *info = widgetType(type);
    if (!info)
        return;
    if (type == "image") {
        auto path =
            QFileDialog::getOpenFileName(host, "导入图片或 GIF", {}, "图片 (*.png *.bmp *.jpg *.jpeg *.gif)");
        if (path.isEmpty())
            return;
        const auto item = doc.selectedWidget();
        QString error;
        auto patch = imageReplacement(path, {item["w"].toInt(), item["h"].toInt()}, &error);
        if (patch.isEmpty()) {
            QMessageBox::warning(host, "导入失败", error);
            return;
        }
        if (!item["videoId"].toString().isEmpty())
            patch["videoId"] = "";
        if (item.contains("frameSignal") && patch["frames"].toArray().isEmpty())
            patch["frameSignal"] = QJsonValue::Null;
        doc.changeWidget(patch);
        return;
    }
    QDialog dialog(host);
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
