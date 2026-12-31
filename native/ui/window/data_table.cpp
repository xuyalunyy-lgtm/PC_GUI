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
QString applyData(QTableWidget *table, QCheckBox *dictionary, const QJsonObject &project,
                  const ApplyProjectPatch &apply) {
    QString issue;
    QJsonArray rows;
    for (int row = 0; row < table->rowCount() && issue.isEmpty(); ++row) {
        const auto id = table->item(row, 0)->text().trimmed();
        const auto type = qobject_cast<QComboBox *>(table->cellWidget(row, 2))->currentData().toString();
        QJsonObject point{{"id", id}, {"type", type}};
        if (!table->item(row, 1)->text().trimmed().isEmpty())
            point["name"] = table->item(row, 1)->text().trimmed();
        auto whole = [&](int column, const char *key) {
            bool ok = false;
            const int number = table->item(row, column)->text().trimmed().toInt(&ok);
            if (!ok)
                issue = QString("第 %1 行“%2”应为整数。")
                            .arg(row + 1)
                            .arg(table->horizontalHeaderItem(column)->text());
            point[key] = number;
        };
        if (type == "int") {
            whole(3, "min");
            whole(4, "max");
        } else if (type == "text" || type == "rows") {
            if (type == "rows")
                whole(4, "max");
            whole(5, "length");
            if (!table->item(row, 6)->text().isEmpty())
                point["chars"] = table->item(row, 6)->text();
        }
        // An empty cell: the data point has no code.
        const auto code = table->item(row, 7)->text().trimmed();
        if (!code.isEmpty()) {
            bool ok = false;
            const int number = code.toInt(&ok);
            if (issue.isEmpty() && (!ok || number < 1 || number > 65535))
                issue = QString("第 %1 行“编号”应为 1 至 65535 的整数，或留空。").arg(row + 1);
            point["code"] = number;
        }
        rows.append(point);
    }
    auto next = project;
    if (rows.isEmpty())
        next.remove("data");
    else
        next["data"] = rows;
    // Null takes the key out. Only a change of the box touches it: a
    // file may say false.
    auto listed = next.contains("dictionary") ? next.value("dictionary") : QJsonValue(QJsonValue::Null);
    if (dictionary->isChecked() != listed.toBool())
        listed = dictionary->isChecked() ? QJsonValue(true) : QJsonValue(QJsonValue::Null);
    if (listed.isNull())
        next.remove("dictionary");
    else
        next["dictionary"] = listed;
    if (issue.isEmpty())
        issue = dataError(next);
    if (issue.isEmpty() && next != project)
        issue = apply({{"data", rows.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(rows)},
                       {"dictionary", listed}});
    return issue;
}

void appendRow(QTableWidget *table, const QJsonObject &row) {
    const int at = table->rowCount();
    table->insertRow(at);
    auto type = choices({{"整数", "int"}, {"开关", "bool"}, {"文本", "text"}, {"按需列表", "rows"}});
    type->setObjectName("type");
    choose(type, row["type"].toString("int"));
    const bool rows = type->currentData() == "rows";
    const bool number = type->currentData() == "int", text = type->currentData() == "text" || rows;
    const QStringList cells{row["id"].toString(),
                            row["name"].toString(),
                            {},
                            number ? QString::number(row["min"].toInt(0)) : QString(),
                            number || rows ? QString::number(row["max"].toInt(100)) : QString(),
                            text ? QString::number(row["length"].toInt(31)) : QString(),
                            text ? row["chars"].toString() : QString(),
                            row["code"].isDouble() ? QString::number(row["code"].toInt()) : QString()};
    for (int column = 0; column < cells.size(); ++column)
        if (column != 2)
            table->setItem(at, column, new QTableWidgetItem(cells.at(column)));
    table->setCellWidget(at, 2, type);
    // Only the columns of the chosen type are part of the data point.
    auto relevant = [table, type] {
        int line = 0;
        while (line < table->rowCount() && table->cellWidget(line, 2) != type)
            ++line;
        const auto kind = type->currentData().toString();
        for (int column = 3; column < 7; ++column) {
            auto item = table->item(line, column);
            const bool used = kind == "rows" ? column >= 4 : column < 5 ? kind == "int" : kind == "text";
            item->setFlags(used ? item->flags() | Qt::ItemIsEditable | Qt::ItemIsEnabled
                                : item->flags() & ~(Qt::ItemIsEditable | Qt::ItemIsEnabled));
            if (used && item->text().isEmpty() && column != 6)
                item->setText(column == 3 ? "0" : column == 4 ? "100" : "31");
        }
    };
    QObject::connect(type, &QComboBox::activated, table, relevant);
    relevant();
}
} // namespace

bool editDataTable(QWidget *parent, const QJsonObject &project, const ApplyProjectPatch &apply) {
    QDialog dialog(parent);
    dialog.setObjectName("dataPoints");
    dialog.setWindowTitle("数据点");
    dialog.resize(860, 420);
    auto layout = new QVBoxLayout(&dialog);
    auto intro =
        new QLabel("数据点是业务层写给界面的值。界面只保留每个数据点的最新值，控件通过“显示内容”“数值来源”"
                   "“显隐信号”绑定它。temperature、alarm、door 三个内置数据点始终存在，不在此列出。\n"
                   "标识导出为 STUDIO_DATA_<标识>，枚举值按表中顺序排列。改名或删除前请先解除控件上的绑定。\n"
                   "编号是链路上代表数据点的固定数值，可以留空。移动、增删数据点都不会改变已填的编号。");
    intro->setWordWrap(true);
    intro->setProperty("muted", true);
    layout->addWidget(intro);
    auto table = new QTableWidget(0, 8);
    table->setObjectName("dataTable");
    table->setHorizontalHeaderLabels(
        {"标识", "名称", "类型", "最小值", "最大值", "文本字节数", "可能出现的字符", "编号"});
    table->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    table->verticalHeader()->setVisible(false);
    table->setSelectionBehavior(QAbstractItemView::SelectRows);
    table->setSelectionMode(QAbstractItemView::SingleSelection);
    table->horizontalHeaderItem(0)->setToolTip("小写字母开头，只含小写字母、数字和下划线，最多 24 个字符");
    table->horizontalHeaderItem(5)->setToolTip("文本数据点最多容纳的 UTF-8 字节数，1 至 1024。一个汉字占 3 "
                                               "字节。列表、表格的内容按行书写，需要留够长度");
    table->horizontalHeaderItem(6)->setToolTip(
        "文本数据点除英文、数字和常用符号外还会出现的字符，用于生成字库");
    table->horizontalHeaderItem(7)->setToolTip(
        "串口、蓝牙、HTTP 等链路上代表这个数据点的数值，1 至 65535，工程内不能重复，留空表示没有。"
        "对端按编号收发，所以分配后不要改动，也不要把删掉的编号给别的数据点用");
    auto rowsHint =
        QStringLiteral("按需列表的最大值为总行数上限，长度为每行 UTF-8 字节数。实时数据填总行数。");
    if (studio::lvglMajor(project["lvgl"].toString()) == studio::LvglMajor::V8)
        rowsHint += QString(" LVGL 8.4 上限为 32767 ÷ 行距，16 像素字体最多 %1 行。").arg(rowLimit(16, true));
    auto *rowsNote = new QLabel(rowsHint);
    rowsNote->setWordWrap(true);
    layout->addWidget(rowsNote);
    layout->addWidget(table, 1);
    for (const auto item : project["data"].toArray())
        appendRow(table, item.toObject());
    auto actions = new QHBoxLayout;
    layout->addLayout(actions);
    auto add = button("+ 添加数据点", actions);
    add->setObjectName("addData");
    auto remove = button("删除选中项", actions);
    remove->setObjectName("removeData");
    // The order of the rows is the order of the enumerators. A row moves
    // as a whole, so its code goes with it.
    auto move = [table](int step) {
        const int from = table->currentRow(), to = from + step, column = table->currentColumn();
        if (from < 0 || to < 0 || to >= table->rowCount())
            return;
        table->setCurrentCell(-1, -1); // commits an open editor before its row moves
        for (int cell = 0; cell < table->columnCount(); ++cell) {
            if (cell == 2) {
                auto first = qobject_cast<QComboBox *>(table->cellWidget(from, cell));
                auto second = qobject_cast<QComboBox *>(table->cellWidget(to, cell));
                const int kind = first->currentIndex();
                first->setCurrentIndex(second->currentIndex());
                second->setCurrentIndex(kind);
                continue;
            }
            auto first = table->takeItem(from, cell), second = table->takeItem(to, cell);
            table->setItem(from, cell, second);
            table->setItem(to, cell, first);
        }
        table->setCurrentCell(to, column);
    };
    auto up = button("上移", actions);
    up->setObjectName("moveDataUp");
    auto down = button("下移", actions);
    down->setObjectName("moveDataDown");
    QObject::connect(up, &QPushButton::clicked, table, [move] { move(-1); });
    QObject::connect(down, &QPushButton::clicked, table, [move] { move(1); });
    actions->addStretch();
    auto dictionary = new QCheckBox("导出数据字典");
    dictionary->setObjectName("dataDictionary");
    dictionary->setToolTip(
        "导出时另外生成按标识或编号访问数据点的函数，给链路另一端使用的 CSV、JSON 和头文件，"
        "以及文本行、定长帧两个通信示例。不勾选时导出的代码和以前完全一样");
    dictionary->setChecked(project["dictionary"].toBool());
    actions->addWidget(dictionary);
    QObject::connect(add, &QPushButton::clicked, table, [table] {
        QSet<QString> used;
        for (int row = 0; row < table->rowCount(); ++row)
            used.insert(table->item(row, 0)->text());
        int n = table->rowCount() + 1;
        while (used.contains(QString("data%1").arg(n)))
            ++n;
        appendRow(table, {{"id", QString("data%1").arg(n)}, {"type", "int"}});
        table->setCurrentCell(table->rowCount() - 1, 0);
        table->editItem(table->item(table->rowCount() - 1, 0));
    });
    QObject::connect(remove, &QPushButton::clicked, table, [table] {
        if (table->currentRow() >= 0)
            table->removeRow(table->currentRow());
    });
    auto problem = new QLabel;
    problem->setObjectName("dataProblem");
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
        const auto issue = applyData(table, dictionary, project, apply);
        if (!issue.isEmpty()) {
            problem->setText(issue);
            problem->show();
            return;
        }
        dialog.accept();
    });
    return dialog.exec() == QDialog::Accepted;
}
} // namespace studio
