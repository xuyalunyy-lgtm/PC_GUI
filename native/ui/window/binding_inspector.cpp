#include "widget_inspector.h"
#include "window_controls.h"
#include "catalog.h"
#include "document.h"
#include <QDialog>
#include <QDialogButtonBox>
#include <QTabWidget>
#include <QHeaderView>
#include <QJsonArray>
#include <QLabel>
#include <QScopedValueRollback>
#include <QTableWidget>

namespace studio {
using namespace controls;

// Every binding chooses among the data points of the project, so the lists
// follow the project. The three built-in points keep their fixed entries.
void WidgetInspector::refreshDataChoices() {
    if (!signal || !draftSignal || !textSource || !valueSource)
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
            textSource->addItem(point.type == "rows" ? dataPointTitle(point) + " · 按需列表"
                                                     : dataPointTitle(point),
                                point.id);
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
            valueSource->addItem(dataPointTitle(point), point.id);
            signal->addItem(dataPointTitle(point), point.id);
            draftSignal->addItem(dataPointTitle(point), point.id);
        }
    }
    valueSource->setCurrentIndex(valueSource->findData(value));
    signal->setCurrentIndex(signal->findData(shown));
    draftSignal->setCurrentIndex(draftSignal->findData(draft));
    emit dataChanged();
}

QString WidgetInspector::draftKey() const {
    return doc.pageId() + "/" + doc.selection();
}
QDockWidget *WidgetInspector::setupAdvanced() {
    auto panel = new QWidget;
    auto column = new QVBoxLayout(panel);
    auto row = new QHBoxLayout;
    column->addLayout(row);
    column->addStretch();
    draftLabel = new QLabel;
    draftLabel->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
    row->addWidget(draftLabel, 1);
    draftSignal = sources();
    draftAction = actionsList();
    draftTarget = new QComboBox;
    // Both selectors refer to the same page list. The inspector allows
    // editing an existing jump without opening the full draft panel.
    auto target = qobject_cast<QComboBox *>(inputs["target"]);
    target->setModel(draftTarget->model());
    target->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
    draftSignal->setObjectName("draftSignal");
    draftAction->setObjectName("draftAction");
    for (auto w : {draftSignal, draftAction, draftTarget}) {
        w->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
        w->setMinimumWidth(108);
        row->addWidget(w, 1);
    }
    auto save = button("应用", row);
    auto cancel = button("放弃", row);
    advanced = dock(host, "configuration", "事件与数据配置", Qt::BottomDockWidgetArea, panel);
    advanced->hide();
    advanced->setMinimumWidth(580);
    auto draft = [this](QComboBox *sender) {
        if (updating || doc.selection().isEmpty())
            return;
        auto key = draftKey();
        auto patch = drafts.value(key).patch;
        if (sender == signal || sender == draftSignal)
            patch["visibleSignal"] = sender->currentData().toString();
        if (sender == action || sender == draftAction || sender == draftTarget) {
            QString act = sender == draftTarget ? draftAction->currentData().toString()
                                                : sender->currentData().toString();
            patch["action"] = act;
            patch["target"] = act == "push" ? draftTarget->currentData().toString() : QString();
        }
        if (!drafts.contains(key) && (sender == signal || (sender == action && patch["action"] != "push"))) {
            doc.changeWidget(patch);
            return;
        }
        drafts[key] = {patch, doc.projectRevision()};
        advanced->show();
        advanced->raise();
        refreshDraft();
    };
    for (auto combo : {signal, action, draftSignal, draftAction, draftTarget})
        connect(combo, &QComboBox::activated, this, [combo, draft] { draft(combo); });
    connect(save, &QPushButton::clicked, this, [this] {
        auto key = draftKey();
        if (!drafts.contains(key))
            return;
        if (drafts[key].revision != doc.projectRevision()) {
            drafts[key].revision = doc.projectRevision();
            refreshDraft();
            status("工程已变化，请核对后再次应用。");
            return;
        }
        const auto patch = drafts[key].patch;
        auto target = doc.selectedWidget();
        for (auto i = patch.begin(); i != patch.end(); ++i)
            target[i.key()] = i.value();
        if (doc.changeWidget(patch) || target == doc.selectedWidget())
            drafts.remove(key);
        refreshDraft();
    });
    connect(cancel, &QPushButton::clicked, this, [this] {
        drafts.remove(draftKey());
        refreshDraft();
    });
    return advanced;
}

void WidgetInspector::refreshDraft() {
    QScopedValueRollback<bool> guard(updating, true);
    auto w = doc.selectedWidget();
    const QString key = draftKey();
    bool dirty = drafts.contains(key);
    QJsonObject patch = drafts.value(key).patch;
    for (auto i = patch.begin(); i != patch.end(); ++i)
        w[i.key()] = i.value();
    for (auto c : {signal, draftSignal})
        choose(c, w["visibleSignal"].toString());
    for (auto c : {action, draftAction})
        choose(c, w["action"].toString());
    choose(draftTarget, w["target"].toString());
    if (draftTarget->currentIndex() < 0)
        draftTarget->setCurrentIndex(0);
    draftTarget->setEnabled(w["action"] == "push");
    auto target = qobject_cast<QComboBox *>(inputs["target"]);
    target->setCurrentIndex(w["action"] == "push" ? draftTarget->currentIndex() : -1);
    target->setEnabled(w["action"] == "push" && w["type"] == "button");
    const auto name = w.isEmpty() ? QString() : layerName(w);
    draftLabel->setTextFormat(Qt::PlainText);
    selectedName->setTextFormat(Qt::PlainText);
    draftLabel->setText(dirty ? "未应用 · " + name : name);
    selectedName->setText(w.isEmpty() ? "请在画布上选择控件" : name + (dirty ? "  ·  有草稿" : ""));
    if (doc.selections().size() > 1)
        selectedName->setText(QString("已选 %1 项 · 编辑 %2").arg(doc.selections().size()).arg(name));
    const bool locked = w.value("locked").toBool();
    if (locked)
        selectedName->setText(selectedName->text() + "  ·  已锁定");
    if (!w.isEmpty())
        selectedName->setToolTip(key);
    advanced->widget()->setEnabled(!locked && !w.isEmpty() && doc.mode() != Document::Running &&
                                   !doc.readOnly());
}

void WidgetInspector::setPages(const QJsonArray &pages) {
    draftTarget->clear();
    for (const auto value : pages) {
        const auto page = value.toObject();
        draftTarget->addItem(page["name"].toString(), page["id"].toString());
    }
}

namespace {
struct Editor {
    QString key, map;
    QComboBox *source;
    QTableWidget *rows;
};

bool collectMapping(const QList<Editor> &editors, const QJsonObject &w, QJsonObject &patch, QLabel *issue) {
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
                return false;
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
    return true;
}
} // namespace

void WidgetInspector::editStateMaps() {
    if (!doc.viewTarget().isEmpty() || doc.mode() == Document::Running)
        return;
    const auto w = doc.selectedWidget();
    const auto type = kindOf(w);
    QDialog dialog(host);
    dialog.setWindowTitle("状态映射 · " + layerName(w));
    dialog.resize(560, 380);
    auto layout = new QVBoxLayout(&dialog);
    auto tabs = new QTabWidget;
    layout->addWidget(tabs);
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
                combo->addItem(dataPointTitle(p), p.id);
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
        add("文字", "textSignal", "区间包含两端，未命中恢复设计文字。启用后会替代原显示格式和小数位数。",
            "textMap");
    if (reportsEvent(type) && type != "list")
        add("可用状态", "enabledSignal", "数值为 0 时半透明且不可操作，其他值恢复可操作。");
    if (isBasicControl(type) || type == "led")
        add("颜色", "colorSignal", "按升序填写区间和 #RRGGBB。空白的颜色使用设计值。", "colorMap");
    if (type == "image" && !w["frames"].toArray().isEmpty())
        add("图片帧", "frameSignal",
            QString("按序号 0 至 %1 换帧，越界显示首帧。解除绑定后恢复自动播放。")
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
        if (!collectMapping(editors, w, patch, issue))
            return;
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
} // namespace studio
