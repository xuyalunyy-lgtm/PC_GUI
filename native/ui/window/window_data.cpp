#include "window.h"
#include "window_controls.h"
#include "scene.h"

#include <QTableWidget>
#include <QTabWidget>
#include "catalog.h"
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
    const auto widget = doc.selectedWidget();
    const auto type = kindOf(widget);
    const bool mapped = widget.contains("textMap");
    const int scope = mapped ? 3 : type == "list" ? 2 : acceptsContent(type) ? 1 : 0;
    const bool changed = current != loadedData;
    if (!changed && textSource->property("scope").toInt() == scope)
        return;
    textSource->setProperty("scope", scope);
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
    const auto text = refill(textSource, {{"设计文字", ""}});
    for (const auto &point : doc.dataPoints()) {
        const bool available = mapped ? point.type == "int" || point.type == "bool"
                               : acceptsContent(type)
                                   ? point.type == "text" || (type == "list" && point.type == "rows")
                                   : point.type == "int" || point.type == "text";
        if (available)
            textSource->addItem(point.type == "rows" ? title(point) + " · 按需列表" : title(point), point.id);
    }
    textSource->setCurrentIndex(textSource->findData(text));
    if (!changed)
        return;
    const auto value =
        refill(valueSource,
               {{"设计数值", ""}, {"温度读数", "temperature"}, {"高温告警", "alarm"}, {"门开告警", "door"}});
    const auto shown = refill(signal, {{"未绑定", ""}, {"高温告警", "alarm"}, {"门开告警", "door"}});
    const auto draft = refill(draftSignal, {{"未绑定", ""}, {"高温告警", "alarm"}, {"门开告警", "door"}});
    for (const auto &point : doc.dataPoints()) {
        if (point.builtin)
            continue;
        if (point.type != "text" && point.type != "rows") {
            valueSource->addItem(title(point), point.id);
            signal->addItem(title(point), point.id);
            draftSignal->addItem(title(point), point.id);
        }
    }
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
        const auto hint = point.type == "rows" ? QString("按需列表，0 至 %1 行，每行 %2 字节").arg(point.maximum).arg(point.length)
                          : point.type == "text" ? QString("文本，最多 %1 字节").arg(point.length)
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
void Window::editStateMaps() {
    if (!doc.viewTarget().isEmpty() || doc.mode() == Document::Running)
        return;
    const auto w = doc.selectedWidget();
    const auto type = kindOf(w);
    QDialog dialog(this);
    dialog.setWindowTitle("状态映射 · " + layerName(w));
    dialog.resize(560, 380);
    auto layout = new QVBoxLayout(&dialog);
    auto tabs = new QTabWidget;
    layout->addWidget(tabs);
    struct Editor {
        QString key, map;
        QComboBox *source;
        QTableWidget *rows;
    };
    QList<Editor> editors;
    auto add = [&](QString caption, QString key, QString hint, QString map = {}) {
        auto page = new QWidget;
        tabs->addTab(page, caption);
        auto column = new QVBoxLayout(page);
        auto combo = new QComboBox;
        combo->setObjectName("state_" + key);
        combo->addItem("不映射", "");
        for (const auto &p : doc.dataPoints())
            if (p.type == "int" || p.type == "bool")
                combo->addItem(title(p), p.id);
        if (map.isEmpty() || w.contains(map))
            combo->setCurrentIndex(qMax(0, combo->findData(w[key].toString())));
        column->addWidget(combo);
        auto note = new QLabel(hint);
        note->setWordWrap(true);
        column->addWidget(note);
        editors.append({key, map, combo, nullptr});
        if (map.isEmpty()) {
            column->addStretch();
            return;
        }
        QStringList labels{"起始值", "结束值"};
        if (map == "textMap")
            labels << "显示文字";
        else {
            labels << "前景色";
            if (type != "led")
                labels << "背景色";
        }
        auto rows = new QTableWidget(0, int(labels.size()));
        rows->setObjectName(map);
        rows->setHorizontalHeaderLabels(labels);
        rows->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
        rows->setSelectionBehavior(QAbstractItemView::SelectRows);
        rows->setSelectionMode(QAbstractItemView::SingleSelection);
        column->addWidget(rows);
        editors.last().rows = rows;
        for (const auto &entry : w[map].toArray()) {
            const auto row = entry.toObject();
            int i = rows->rowCount();
            rows->insertRow(i);
            const QStringList keys{"from", "to", map == "textMap" ? "text" : "fg", "bg"};
            for (int j = 0; j < rows->columnCount(); ++j)
                rows->setItem(i, j, new QTableWidgetItem(row[keys[j]].toVariant().toString()));
        }
        auto bar = new QHBoxLayout;
        column->addLayout(bar);
        auto insert = button("添加区间", bar);
        auto remove = button("删除所选", bar);
        bar->addStretch();
        connect(insert, &QPushButton::clicked, rows, [rows] {
            int i = rows->rowCount();
            if (i >= 32)
                return;
            qint64 next = i && rows->item(i - 1, 1) ? rows->item(i - 1, 1)->text().toInt() + 1LL : 0;
            rows->insertRow(i);
            for (int j = 0; j < rows->columnCount(); ++j)
                rows->setItem(i, j, new QTableWidgetItem(j < 2 ? QString::number(next) : QString()));
            rows->setCurrentCell(i, 2);
            rows->editItem(rows->item(i, 2));
        });
        connect(remove, &QPushButton::clicked, rows, [rows] { rows->removeRow(rows->currentRow()); });
        auto toggle = [=] {
            const bool active = combo->currentIndex() > 0;
            rows->setEnabled(active);
            insert->setEnabled(active);
            remove->setEnabled(active);
        };
        connect(combo, &QComboBox::currentIndexChanged, rows, toggle);
        toggle();
    };
    if (isBasicControl(type))
        add("文字", "textSignal", "区间包含两端，未命中恢复设计文字。启用后会替代原显示格式和小数位数。", "textMap");
    if (reportsEvent(type) && type != "list")
        add("可用状态", "enabledSignal", "数值为 0 时半透明且不可操作，其他值恢复可操作。");
    if (isBasicControl(type) || type == "led")
        add("颜色", "colorSignal", "按升序填写区间和 #RRGGBB。空白的颜色使用设计值。", "colorMap");
    if (type == "image" && !w["frames"].toArray().isEmpty())
        add("图片帧", "frameSignal", QString("按序号 0 至 %1 换帧，越界显示首帧。解除绑定后恢复自动播放。")
                                     .arg(w["frames"].toArray().size()));
    if (editors.isEmpty())
        return;
    auto issue = new QLabel;
    issue->setTextFormat(Qt::PlainText);
    issue->setWordWrap(true);
    layout->addWidget(issue);
    auto actions = new QDialogButtonBox;
    actions->addButton("应用", QDialogButtonBox::AcceptRole);
    actions->addButton("取消", QDialogButtonBox::RejectRole);
    layout->addWidget(actions);
    connect(actions, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(actions, &QDialogButtonBox::accepted, &dialog, [&] {
        QJsonObject patch;
        for (const auto &e : editors) {
            const auto id = e.source->currentData().toString();
            const bool text = e.map == "textMap";
            if (id.isEmpty()) {
                if (text && !w.contains(e.map))
                    continue;
                if (w.contains(e.key))
                    patch[e.key] = text ? QJsonValue("") : QJsonValue(QJsonValue::Null);
                if (!e.map.isEmpty() && w.contains(e.map))
                    patch[e.map] = QJsonValue::Null;
                continue;
            }
            if (id != w[e.key].toString())
                patch[e.key] = id;
            if (!e.rows)
                continue;
            QJsonArray values;
            for (int i = 0; i < e.rows->rowCount(); ++i) {
                auto cell = [&](int j) {
                    auto item = e.rows->item(i, j);
                    return item ? item->text() : QString();
                };
                bool a, b;
                const int from = cell(0).toInt(&a), to = cell(1).toInt(&b);
                if (!a || !b) {
                    issue->setText(QString("第 %1 行的起始值和结束值须为整数").arg(i + 1));
                    return;
                }
                QJsonObject row{{"from", from}, {"to", to}};
                if (text)
                    row["text"] = cell(2);
                else {
                    if (!cell(2).trimmed().isEmpty())
                        row["fg"] = cell(2).trimmed();
                    if (e.rows->columnCount() == 4 && !cell(3).trimmed().isEmpty())
                        row["bg"] = cell(3).trimmed();
                }
                values.append(row);
            }
            if (values != w[e.map].toArray() || !w.contains(e.map))
                patch[e.map] = values;
            if (text && !w["textFormat"].toString().isEmpty())
                patch["textFormat"] = "";
            if (text && w["textDecimals"].toInt())
                patch["textDecimals"] = 0;
        }
        issue->clear();
        const auto report = connect(&doc, &Document::message, issue, &QLabel::setText);
        if (patch.isEmpty() || doc.changeWidget(patch))
            dialog.accept();
        else if (issue->text().isEmpty())
            issue->setText("状态映射未保存，请检查设置。");
        disconnect(report);
    });
    dialog.exec();
}

void Window::editDataPoints() {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    QDialog dialog(this);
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
    table->horizontalHeaderItem(5)->setToolTip(
        "文本数据点最多容纳的 UTF-8 字节数，1 至 1024。一个汉字占 3 字节。列表、表格的内容按行书写，需要留够长度");
    table->horizontalHeaderItem(6)->setToolTip(
        "文本数据点除英文、数字和常用符号外还会出现的字符，用于生成字库");
    table->horizontalHeaderItem(7)->setToolTip(
        "串口、蓝牙、HTTP 等链路上代表这个数据点的数值，1 至 65535，工程内不能重复，留空表示没有。"
        "对端按编号收发，所以分配后不要改动，也不要把删掉的编号给别的数据点用");
    auto rowsHint = QStringLiteral("按需列表的最大值为总行数上限，长度为每行 UTF-8 字节数。实时数据填总行数。");
    if (doc.project()["lvgl"] == "8.4.0")
        rowsHint += QString(" LVGL 8.4 上限为 32767 ÷ 行距，16 像素字体最多 %1 行。").arg(rowLimit(16, true));
    auto *rowsNote = new QLabel(rowsHint);
    rowsNote->setWordWrap(true);
    layout->addWidget(rowsNote);
    layout->addWidget(table, 1);
    auto append = [table](const QJsonObject &row) {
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
    };
    for (const auto item : doc.project()["data"].toArray())
        append(item.toObject());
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
    connect(up, &QPushButton::clicked, table, [move] { move(-1); });
    connect(down, &QPushButton::clicked, table, [move] { move(1); });
    actions->addStretch();
    auto dictionary = new QCheckBox("导出数据字典");
    dictionary->setObjectName("dataDictionary");
    dictionary->setToolTip(
        "导出时另外生成按标识或编号访问数据点的函数，给链路另一端使用的 CSV、JSON 和头文件，"
        "以及文本行、定长帧两个通信示例。不勾选时导出的代码和以前完全一样");
    dictionary->setChecked(doc.project()["dictionary"].toBool());
    actions->addWidget(dictionary);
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
        auto next = doc.project();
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
        if (issue.isEmpty() && next != doc.project()) {
            // A binding that still refers to a removed data point is
            // reported by the document. Show it here, next to the table.
            const auto listen =
                connect(&doc, &Document::message, &dialog, [&issue](const QString &text) { issue = text; });
            const bool done =
                doc.changeProject({{"data", rows.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(rows)},
                                   {"dictionary", listed}});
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

namespace studio {
// One row per board the design is exported for. An empty cell or "跟随工程"
// leaves that setting as the project has it.
void Window::editTargets() {
    if (doc.mode() == Document::Running) {
        status("请先暂停仿真。");
        return;
    }
    QDialog dialog(this);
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
    enum { Name, Width, Height, Layout, Lvgl, Format, Access, Depth, Swap, Glyphs, Columns };
    auto table = new QTableWidget(0, Columns);
    table->setObjectName("targetTable");
    table->setHorizontalHeaderLabels({"名称", "宽度", "高度", "布局", "LVGL", "图片格式", "图片读取",
                                      "屏幕色深", "RGB565 字节交换", "字库灰度"});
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
    const QString follow = "跟随工程";
    auto append = [table, follow](const QJsonObject &row) {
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
        auto combo = [&](int column, const char *key, std::initializer_list<QPair<QString, QString>> list) {
            auto box = choices(list);
            const auto value = row[key];
            choose(box, value.isBool()     ? QString(value.toBool() ? "true" : "")
                        : value.isDouble() ? QString::number(value.toInt())
                                           : value.toString());
            table->setCellWidget(at, column, box);
        };
        combo(Layout, "layout", {{"按比例缩放", ""}, {"保持原样", "keep"}});
        combo(Lvgl, "lvgl", {{follow, ""}, {"8.4.0", "8.4.0"}, {"9.5.0", "9.5.0"}});
        combo(Format, "imageFormat",
              {{follow, ""},
               {"RGB565", "rgb565"},
               {"RGB565（透明图 ARGB8888）", "rgb565-argb8888"},
               {"RGB888", "rgb888"},
               {"ARGB8888", "argb8888"}});
        combo(Access, "imageAccess",
              {{follow, ""}, {"直接寻址 Flash", "direct"}, {"读入 RAM", "read"}, {"读入 RAM，后台预读", "readahead"}});
        combo(Depth, "colorDepth", {{"不核对", ""}, {"8 位", "8"}, {"16 位", "16"}, {"24 位", "24"}, {"32 位", "32"}});
        combo(Swap, "swap16", {{"否", ""}, {"是", "true"}});
        combo(Glyphs, "fontBpp", {{follow, ""}, {"8 位", "8"}, {"4 位", "4"}});
    };
    for (const auto item : doc.project()["targets"].toArray())
        append(item.toObject());
    auto actions = new QHBoxLayout;
    layout->addLayout(actions);
    auto add = button("+ 添加目标", actions);
    add->setObjectName("addTarget");
    auto remove = button("删除选中项", actions);
    remove->setObjectName("removeTarget");
    actions->addStretch();
    connect(add, &QPushButton::clicked, table, [table, append] {
        QSet<QString> used;
        for (int row = 0; row < table->rowCount(); ++row)
            used.insert(table->item(row, Name)->text());
        int n = table->rowCount() + 1;
        while (used.contains(QString("board%1").arg(n)))
            ++n;
        append({{"name", QString("board%1").arg(n)}});
        table->setCurrentCell(table->rowCount() - 1, Name);
        table->editItem(table->item(table->rowCount() - 1, Name));
    });
    connect(remove, &QPushButton::clicked, table, [table] {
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
    connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    connect(buttons, &QDialogButtonBox::accepted, &dialog, [&] {
        QJsonArray rows;
        QString issue;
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
            for (const auto &cell : {qMakePair(int(Layout), "layout"), qMakePair(int(Lvgl), "lvgl"),
                                     qMakePair(int(Format), "imageFormat"),
                                     qMakePair(int(Access), "imageAccess")}) {
                if (chosen(cell.first).isEmpty())
                    target.remove(cell.second);
                else
                    target[cell.second] = chosen(cell.first);
            }
            if (chosen(Depth).isEmpty())
                target.remove("colorDepth");
            else
                target["colorDepth"] = chosen(Depth).toInt();
            if (chosen(Swap).isEmpty())
                target.remove("swap16");
            else
                target["swap16"] = true;
            if (chosen(Glyphs).isEmpty())
                target.remove("fontBpp");
            else
                target["fontBpp"] = chosen(Glyphs).toInt();
            rows.append(target);
        }
        auto next = doc.project();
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
        if (issue.isEmpty() && next != doc.project() &&
            !doc.changeProject({{"targets", rows.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(rows)}}))
            issue = "无法应用导出目标。";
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
