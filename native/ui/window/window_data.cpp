#include "window.h"
#include "window_controls.h"
#include "scene.h"

#include <QDialog>
#include <QDialogButtonBox>
#include <QHeaderView>
#include <QJsonArray>
#include <QScopedValueRollback>
#include <QVBoxLayout>

namespace studio {
using namespace controls;
namespace {
QString title(const DataPoint &point) {
    return point.name.isEmpty() ? point.id : point.name + "（" + point.id + "）";
}
} // namespace

// Every binding chooses among the data points of the project, so the lists
// follow the project. The three built-in points keep their fixed entries.
void Window::refreshDataChoices() {
    if (!signal || !draftSignal || !textSource || !valueSource || !dataValues)
        return;
    const auto current = doc.project()["data"];
    if (current == loadedData)
        return;
    loadedData = current;
    QScopedValueRollback<bool> guard(updating, true);
    auto refill = [](QComboBox *combo, std::initializer_list<QPair<QString, QString>> fixed) {
        QSignalBlocker quiet(combo);
        const auto chosen = combo->currentData();
        combo->clear();
        for (const auto &entry : fixed)
            combo->addItem(entry.first, entry.second);
        return chosen;
    };
    const auto text = refill(textSource, {{"设计文字", ""}, {"温度读数", "temperature"}});
    const auto value =
        refill(valueSource,
               {{"设计数值", ""}, {"温度读数", "temperature"}, {"高温告警", "alarm"}, {"门开告警", "door"}});
    const auto shown = refill(signal, {{"未绑定", ""}, {"高温告警", "alarm"}, {"门开告警", "door"}});
    const auto draft = refill(draftSignal, {{"未绑定", ""}, {"高温告警", "alarm"}, {"门开告警", "door"}});
    for (const auto &point : doc.dataPoints()) {
        if (point.builtin)
            continue;
        if (point.type != "bool")
            textSource->addItem(title(point), point.id);
        if (point.type != "text") {
            valueSource->addItem(title(point), point.id);
            signal->addItem(title(point), point.id);
            draftSignal->addItem(title(point), point.id);
        }
    }
    textSource->setCurrentIndex(textSource->findData(text));
    valueSource->setCurrentIndex(valueSource->findData(value));
    signal->setCurrentIndex(signal->findData(shown));
    draftSignal->setCurrentIndex(draftSignal->findData(draft));
    showDataValues();
}

// The simulated device: one row per data point the project defines.
void Window::showDataValues() {
    if (!dataValues)
        return;
    QScopedValueRollback<bool> guard(updating, true);
    const auto sample = doc.sample();
    int rows = 0;
    for (const auto &point : doc.dataPoints()) {
        if (point.builtin)
            continue;
        if (dataValues->rowCount() <= rows)
            dataValues->insertRow(rows);
        auto name = dataValues->item(rows, 0);
        if (!name) {
            name = new QTableWidgetItem;
            name->setFlags(Qt::ItemIsEnabled);
            dataValues->setItem(rows, 0, name);
            dataValues->setItem(rows, 1, new QTableWidgetItem);
        }
        auto cell = dataValues->item(rows, 1);
        name->setText(title(point));
        cell->setData(Qt::UserRole, point.id);
        const auto hint = point.type == "text" ? QString("文本，最多 %1 字节").arg(point.length)
                          : point.type == "bool"
                              ? QString("0 或 1")
                              : QString("%1 至 %2 的整数").arg(point.minimum).arg(point.maximum);
        name->setToolTip(hint + "。留空表示设备还没有发送");
        cell->setToolTip(name->toolTip());
        const auto value = doc.dataValue(point);
        cell->setText(value.isUndefined() ? QString()
                      : value.isString()  ? value.toString()
                                          : QString::number(qint64(value.toDouble())));
        ++rows;
    }
    dataValues->setRowCount(rows);
    dataValues->setVisible(rows > 0);
}

// Defines the data points. Their order is the order of the firmware IDs.
void Window::editDataPoints() {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    QDialog dialog(this);
    dialog.setObjectName("dataPoints");
    dialog.setWindowTitle("数据点");
    dialog.resize(760, 420);
    auto layout = new QVBoxLayout(&dialog);
    auto intro =
        new QLabel("数据点是业务层写给界面的值。界面只保留每个数据点的最新值，控件通过“显示内容”“数值来源”"
                   "“显隐信号”绑定它。temperature、alarm、door 三个内置数据点始终存在，不在此列出。\n"
                   "标识导出为 STUDIO_DATA_<标识>，按表中顺序编号。改名或删除前请先解除控件上的绑定。");
    intro->setWordWrap(true);
    intro->setProperty("muted", true);
    layout->addWidget(intro);
    auto table = new QTableWidget(0, 7);
    table->setObjectName("dataTable");
    table->setHorizontalHeaderLabels(
        {"标识", "名称", "类型", "最小值", "最大值", "文本字节数", "可能出现的字符"});
    table->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    table->verticalHeader()->setVisible(false);
    table->setSelectionBehavior(QAbstractItemView::SelectRows);
    table->setSelectionMode(QAbstractItemView::SingleSelection);
    table->horizontalHeaderItem(0)->setToolTip("小写字母开头，只含小写字母、数字和下划线，最多 24 个字符");
    table->horizontalHeaderItem(5)->setToolTip(
        "文本数据点最多容纳的 UTF-8 字节数，1 至 120。一个汉字占 3 字节");
    table->horizontalHeaderItem(6)->setToolTip(
        "文本数据点除英文、数字和常用符号外还会出现的字符，用于生成字库");
    layout->addWidget(table, 1);
    auto append = [table](const QJsonObject &row) {
        const int at = table->rowCount();
        table->insertRow(at);
        auto type = choices({{"整数", "int"}, {"开关", "bool"}, {"文本", "text"}});
        type->setObjectName("type");
        choose(type, row["type"].toString("int"));
        const bool number = type->currentData() == "int", text = type->currentData() == "text";
        const QStringList cells{row["id"].toString(),
                                row["name"].toString(),
                                {},
                                number ? QString::number(row["min"].toInt(0)) : QString(),
                                number ? QString::number(row["max"].toInt(100)) : QString(),
                                text ? QString::number(row["length"].toInt(31)) : QString(),
                                text ? row["chars"].toString() : QString()};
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
                const bool used = column < 5 ? kind == "int" : kind == "text";
                item->setFlags(used ? item->flags() | Qt::ItemIsEditable | Qt::ItemIsEnabled
                                    : item->flags() & ~(Qt::ItemIsEditable | Qt::ItemIsEnabled));
                if (used && item->text().isEmpty() && column != 6)
                    item->setText(column == 3 ? "0" : column == 4 ? "100" : "31");
            }
        };
        QObject::connect(type, &QComboBox::activated, table, relevant);
        relevant();
    };
    for (const auto item : doc.project()["data"].toArray())
        append(item.toObject());
    auto actions = new QHBoxLayout;
    layout->addLayout(actions);
    auto add = button("+ 添加数据点", actions);
    add->setObjectName("addData");
    auto remove = button("删除选中项", actions);
    remove->setObjectName("removeData");
    actions->addStretch();
    connect(add, &QPushButton::clicked, table, [table, append] {
        QSet<QString> used;
        for (int row = 0; row < table->rowCount(); ++row)
            used.insert(table->item(row, 0)->text());
        int n = table->rowCount() + 1;
        while (used.contains(QString("data%1").arg(n)))
            ++n;
        append({{"id", QString("data%1").arg(n)}, {"type", "int"}});
        table->setCurrentCell(table->rowCount() - 1, 0);
        table->editItem(table->item(table->rowCount() - 1, 0));
    });
    connect(remove, &QPushButton::clicked, table, [table] {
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
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        QJsonArray rows;
        QString issue;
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
            } else if (type == "text") {
                whole(5, "length");
                if (!table->item(row, 6)->text().isEmpty())
                    point["chars"] = table->item(row, 6)->text();
            }
            rows.append(point);
        }
        auto next = doc.project();
        if (rows.isEmpty())
            next.remove("data");
        else
            next["data"] = rows;
        if (issue.isEmpty())
            issue = dataError(next);
        if (issue.isEmpty() && next != doc.project()) {
            // A binding that still refers to a removed data point is
            // reported by the document. Show it here, next to the table.
            const auto listen =
                connect(&doc, &Document::message, &dialog, [&issue](const QString &text) { issue = text; });
            const bool done = doc.changeProject(
                {{"data", rows.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(rows)}});
            disconnect(listen);
            if (!done && issue.isEmpty())
                issue = "未能应用数据点。";
        }
        if (!issue.isEmpty()) {
            problem->setText(issue);
            problem->show();
            return;
        }
        dialog.accept();
    });
    if (dialog.exec() == QDialog::Accepted)
        status("已更新数据点。导出后 studio_ui.h 的 studio_data_t 随之变化。");
}
} // namespace studio
