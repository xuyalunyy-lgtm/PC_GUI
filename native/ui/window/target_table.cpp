#include "project_dialogs.h"
#include "window_controls.h"
#include "scene.h"

#include <QCheckBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QHeaderView>
#include <QJsonArray>
#include <QLabel>
#include <QTableWidget>
#include <QVBoxLayout>

namespace studio {
using namespace controls;
namespace {
enum { Name, Width, Height, Layout, Lvgl, Format, Access, Depth, Swap, Glyphs };
QString applyTargets(QTableWidget *table, const QJsonObject &project, const ApplyProjectPatch &apply) {
    QString issue;
    QJsonArray rows;
    for (int row = 0; row < table->rowCount() && issue.isEmpty(); ++row) {
        auto target = table->item(row, Name)->data(Qt::UserRole).toJsonObject();
        target["name"] = table->item(row, Name)->text().trimmed();
        for (const auto &cell : {qMakePair(int(Width), "width"), qMakePair(int(Height), "height")}) {
            const auto text = table->item(row, cell.first)->text().trimmed();
            bool ok = false;
            const int number = text.toInt(&ok);
            if (text.isEmpty())
                target.remove(cell.second);
            else if (ok)
                target[cell.second] = number;
            else
                issue = QString("第 %1 行“%2”应为整数，或留空。")
                            .arg(row + 1)
                            .arg(table->horizontalHeaderItem(cell.first)->text());
        }
        auto chosen = [&](int column) {
            return qobject_cast<QComboBox *>(table->cellWidget(row, column))->currentData().toString();
        };
        for (int column = Layout; column < table->columnCount(); ++column) {
            const auto &field = targetFields().at(column);
            const auto value = chosen(column);
            if (value.isEmpty())
                target.remove(field.key);
            else if (field.numeric)
                target[field.key] = value.toInt();
            else if (field.key == "swap16")
                target[field.key] = true;
            else
                target[field.key] = value;
        }
        rows.append(target);
    }
    auto next = project;
    if (rows.isEmpty())
        next.remove("targets");
    else
        next["targets"] = rows;
    if (issue.isEmpty())
        issue = targetsError(next);
    // A target that cannot be built is better found here than at export.
    for (const auto &name : issue.isEmpty() ? targetNames(next) : QStringList()) {
        QString reason;
        resolveProject(targetProject(next, name), &reason);
        if (!reason.isEmpty()) {
            issue = "导出目标 " + name + "：" + reason;
            break;
        }
    }
    if (issue.isEmpty() && next != project)
        issue = apply({{"targets", rows.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(rows)}});
    return issue;
}

void appendRow(QTableWidget *table, const QJsonObject &row) {
    const int at = table->rowCount();
    table->insertRow(at);
    auto name = new QTableWidgetItem(row["name"].toString());
    // Settings this table has no column for stay with the row.
    name->setData(Qt::UserRole, row);
    table->setItem(at, Name, name);
    for (const auto &cell : {qMakePair(int(Width), "width"), qMakePair(int(Height), "height")})
        table->setItem(at, cell.first,
                       new QTableWidgetItem(row[cell.second].isDouble()
                                                ? QString::number(row[cell.second].toInt())
                                                : QString()));
    for (int column = Layout; column < table->columnCount(); ++column) {
        const auto &field = targetFields().at(column);
        auto *box = new QComboBox;
        const int extra = int(field.labels.size() - field.values.size());
        for (int i = 0; i < field.labels.size(); ++i)
            box->addItem(field.labels[i], i == 0 ? QString() : field.values[i - extra]);
        const auto value = row[field.key];
        choose(box, value.isBool() ? QString(value.toBool() ? "true" : "") : value.toVariant().toString());
        table->setCellWidget(at, column, box);
    }
}
} // namespace

// One row per board the design is exported for. An empty cell or "跟随工程"
// leaves that setting as the project has it.
void editTargetTable(QWidget *parent, const QJsonObject &project, const ApplyProjectPatch &apply) {
    QDialog dialog(parent);
    dialog.setObjectName("targets");
    dialog.setWindowTitle("导出目标");
    dialog.resize(1030, 380);
    auto layout = new QVBoxLayout(&dialog);
    auto intro = new QLabel(
        "同一份设计导出给多块板子。每个目标导出到所选目录下以名称命名的子目录，是一份完整、独立的代码。"
        "留空或选“跟随工程”的设置沿用工程的值。没有目标时按工程设置导出到所选目录本身。\n"
        "屏幕尺寸与工程不同时，“按比例缩放”把位置和大小按宽高各自的比例换算，字号、圆角和间距按较小的比例；"
        "宽高比不同会改变控件的形状。应用后在工具栏选一个目标，就能在画布、预览、资源估算、逐页核对和"
        "独立模拟器里只读地查看它，导出后仍请在目标屏上看一遍。");
    intro->setWordWrap(true);
    intro->setProperty("muted", true);
    layout->addWidget(intro);
    QStringList headers;
    for (const auto &field : targetFields())
        if (field.values.isEmpty() || !field.labels.isEmpty())
            headers.append(field.title);
    auto table = new QTableWidget(0, int(headers.size()));
    table->setObjectName("targetTable");
    table->setHorizontalHeaderLabels(headers);
    table->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    table->verticalHeader()->setVisible(false);
    table->setSelectionBehavior(QAbstractItemView::SelectRows);
    table->setSelectionMode(QAbstractItemView::SingleSelection);
    table->horizontalHeaderItem(Name)->setToolTip(
        "子目录的名字。小写字母或数字开头，只含小写字母、数字、下划线和连字符，最多 24 个字符");
    table->horizontalHeaderItem(Depth)->setToolTip(
        "选了以后，生成的代码在编译时核对 lv_conf.h 的 LV_COLOR_DEPTH，接错工程会直接报错");
    table->horizontalHeaderItem(Swap)->setToolTip(
        "只用于 LVGL 8 且 lv_conf.h 里 LV_COLOR_16_SWAP 为 1 的屏：图片按交换后的字节顺序导出。"
        "LVGL 9 的字节交换由显示驱动处理，不用设置");
    table->horizontalHeaderItem(Glyphs)->setToolTip(
        "字形每个像素占多少位。4 位的字库约为 8 位的一半，文字边缘的过渡略粗");
    layout->addWidget(table, 1);
    for (const auto item : project["targets"].toArray())
        appendRow(table, item.toObject());
    auto actions = new QHBoxLayout;
    layout->addLayout(actions);
    auto add = button("+ 添加目标", actions);
    add->setObjectName("addTarget");
    auto remove = button("删除选中项", actions);
    remove->setObjectName("removeTarget");
    actions->addStretch();
    QObject::connect(add, &QPushButton::clicked, table, [table] {
        QSet<QString> used;
        for (int row = 0; row < table->rowCount(); ++row)
            used.insert(table->item(row, Name)->text());
        int n = table->rowCount() + 1;
        while (used.contains(QString("board%1").arg(n)))
            ++n;
        appendRow(table, {{"name", QString("board%1").arg(n)}});
        table->setCurrentCell(table->rowCount() - 1, Name);
        table->editItem(table->item(table->rowCount() - 1, Name));
    });
    QObject::connect(remove, &QPushButton::clicked, table, [table] {
        if (table->currentRow() >= 0)
            table->removeRow(table->currentRow());
    });
    auto problem = new QLabel;
    problem->setObjectName("targetProblem");
    problem->setWordWrap(true);
    problem->setTextFormat(Qt::PlainText);
    problem->setProperty("error", true);
    problem->hide();
    layout->addWidget(problem);
    auto buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel);
    buttons->button(QDialogButtonBox::Ok)->setText("应用");
    buttons->button(QDialogButtonBox::Cancel)->setText("取消");
    layout->addWidget(buttons);
    QObject::connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    QObject::connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        const auto issue = applyTargets(table, project, apply);
        if (!issue.isEmpty()) {
            problem->setText(issue);
            problem->show();
            return;
        }
        dialog.accept();
    });
    dialog.exec();
}
} // namespace studio
