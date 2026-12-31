#include "live_panel.h"
#include "window_controls.h"
#include "document.h"
#include "preview.h"
#include <QHeaderView>
#include <QJsonArray>
#include <QLabel>
#include <QProgressBar>
#include <QScopedValueRollback>
#include <QTableWidget>
#include <QTime>

namespace studio {
using namespace controls;

QWidget *LivePanel::setupMonitor() {
    auto monitor = new QWidget;
    auto info = new QVBoxLayout(monitor);
    info->setSpacing(7);
    info->setContentsMargins(16, 16, 16, 14);
    auto readout = [info](QString title, QLabel **heading = nullptr) {
        auto caption = new QLabel(title);
        caption->setProperty("caption", true);
        info->addWidget(caption);
        if (heading)
            *heading = caption;
        auto value = new QLabel;
        value->setProperty("monitor", true);
        value->setWordWrap(true);
        value->setTextFormat(Qt::PlainText);
        info->addWidget(value);
        return value;
    };
    sessionPage = readout("当前页面");
    sessionValue = readout("模拟输入", &valueCaption);
    videoProgress = new QProgressBar;
    videoProgress->setObjectName("videoProgress");
    videoProgress->setAccessibleName("视频进度");
    videoProgress->setTextVisible(false);
    videoProgress->setFixedHeight(6);
    videoProgress->hide();
    info->addWidget(videoProgress);
    sessionRequest = readout("设备请求", &requestCaption);
    info->addStretch();
    editSample = button("修改模拟数据", info);
    connect(editSample, &QPushButton::clicked, this, [this] {
        live->show();
        live->raise();
    });
    connect(button("暂停编辑    F5", info), &QPushButton::clicked, this, &LivePanel::simulation);
    return monitor;
}

QDockWidget *LivePanel::setup(QMainWindow *host) {
    auto panel = new QWidget;
    auto layout = new QVBoxLayout(panel);
    auto controls = new QHBoxLayout;
    layout->addLayout(controls);
    manualTemp = integer(-200, 1000);
    manualTemp->setSuffix(" °C");
    manualTemp->setObjectName("temperature");
    auto tri = []() {
        return choices({{"无数据", ""}, {"关", "off"}, {"开", "on"}});
    };
    manualAlarm = tri();
    manualDoor = tri();
    manualAlarm->setObjectName("alarm");
    manualDoor->setObjectName("door");
    controls->addWidget(new QLabel("温度"));
    controls->addWidget(manualTemp);
    controls->addWidget(new QLabel("高温告警"));
    controls->addWidget(manualAlarm);
    controls->addWidget(new QLabel("门开告警"));
    controls->addWidget(manualDoor);
    auto reply = button("模拟确认回执", controls);
    reply->setObjectName("reply");
    connect(reply, &QPushButton::clicked, this, [this] {
        if (!confirmation->property("waiting").toBool()) {
            status("没有待确认的设备请求。");
            return;
        }
        confirmation->setProperty("waiting", false);
        confirmation->setText("设备已关闭告警");
        auto sample = doc.sample();
        sample.alarm = false;
        doc.setSample(sample);
    });
    confirmation = new QLabel("等待界面事件");
    controls->addWidget(confirmation, 1);
    auto manual = [this] {
        if (updating)
            return;
        auto flag = [](QComboBox *c) -> std::optional<bool> {
            if (!c->currentIndex())
                return {};
            return c->currentIndex() == 2;
        };
        play->setChecked(false);
        auto sample = doc.sample();
        sample.temperature = manualTemp->value();
        sample.alarm = flag(manualAlarm);
        sample.door = flag(manualDoor);
        doc.setSample(sample);
    };
    connect(manualTemp, &QSpinBox::valueChanged, this, manual);
    connect(manualAlarm, &QComboBox::activated, this, manual);
    connect(manualDoor, &QComboBox::activated, this, manual);
    auto content = new QHBoxLayout;
    layout->addLayout(content);
    addDataTable(content);
    addSamples(content);
    auto timing = new QVBoxLayout;
    content->addLayout(timing);
    interval = integer(200, 3600000);
    interval->setObjectName("interval");
    interval->setSuffix(" ms");
    interval->setSingleStep(100);
    timing->addWidget(interval);
    play = button("自动轮播", timing);
    play->setObjectName("play");
    play->setCheckable(true);
    connect(button("下一组", timing), &QPushButton::clicked, this, [this] { applySample(sampleIndex + 1); });
    connect(samples, &QTableWidget::cellDoubleClicked, this, [this](int row, int col) {
        if (col != 0)
            applySample(row);
    });
    connect(play, &QPushButton::toggled, this, [this](bool on) {
        remaining = -1;
        cycle.stop();
        if (on && doc.mode() == Document::Running) {
            applySample(sampleIndex + 1);
            cycle.start(interval->value());
        }
        updateMonitor();
    });
    connect(&cycle, &QTimer::timeout, this, [this] {
        if (doc.mode() == Document::Running) {
            applySample(sampleIndex + 1);
            cycle.setInterval(interval->value());
        }
    });
    connect(interval, &QSpinBox::valueChanged, this, [this](int ms) {
        remaining = -1;
        if (cycle.isActive())
            cycle.setInterval(ms);
    });
    live = dock(host, "liveData", "实时数据  ·  模拟设备", Qt::BottomDockWidgetArea, panel);
    live->setMinimumWidth(620);
    live->hide();
    return live;
}

void LivePanel::addDataTable(QHBoxLayout *content) {
    // The data points the project defines. An empty value: not sent yet.
    dataValues = new QTableWidget(0, 2);
    dataValues->setObjectName("dataValues");
    dataValues->setHorizontalHeaderLabels({"数据点", "模拟值"});
    dataValues->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    dataValues->verticalHeader()->setVisible(false);
    dataValues->setShowGrid(false);
    dataValues->setSelectionMode(QAbstractItemView::SingleSelection);
    dataValues->setMinimumHeight(100);
    dataValues->setMaximumHeight(160);
    dataValues->setMinimumWidth(200);
    dataValues->hide();
    content->addWidget(dataValues, 1);
    connect(dataValues, &QTableWidget::itemChanged, this, [this](QTableWidgetItem *item) {
        if (updating || item->column() != 1)
            return;
        const auto id = item->data(Qt::UserRole).toString();
        const auto *point = findData(doc.dataPoints(), id);
        if (!point)
            return;
        auto sample = doc.sample();
        const auto text = item->text();
        bool ok = true;
        if (text.isEmpty()) {
            sample.custom.remove(id);
        } else if (point->type == "text") {
            ok = text.toUtf8().size() <= point->length;
            sample.custom[id] = text;
        } else {
            const int number = text.trimmed().toInt(&ok);
            const int low = point->type == "bool" ? 0 : point->minimum;
            const int high = point->type == "bool" ? 1 : point->maximum;
            ok = ok && number >= low && number <= high;
            sample.custom[id] = number;
        }
        if (!ok) {
            status(point->type == "text"   ? QString("%1 最多 %2 字节。").arg(id).arg(point->length)
                   : point->type == "bool" ? id + " 只能是 0 或 1，留空表示未发送。"
                                           : QString("%1 须为 %2 至 %3 的整数，留空表示未发送。")
                                                 .arg(id)
                                                 .arg(point->minimum)
                                                 .arg(point->maximum));
            showDataValues();
            return;
        }
        play->setChecked(false);
        doc.setSample(sample);
    });
}

void LivePanel::addSamples(QHBoxLayout *content) {
    samples = new QTableWidget(0, 3);
    samples->setObjectName("groups");
    samples->setHorizontalHeaderLabels({"温度 °C", "高温告警", "门开告警"});
    samples->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    samples->verticalHeader()->setVisible(false);
    samples->setShowGrid(false);
    samples->setSelectionBehavior(QAbstractItemView::SelectRows);
    samples->setSelectionMode(QAbstractItemView::SingleSelection);
    samples->setMinimumHeight(100);
    samples->setMaximumHeight(160);
    content->addWidget(samples, 1);
    auto groups = new QVBoxLayout;
    content->addLayout(groups);
    auto append = [this] {
        if (samples->rowCount() >= 64)
            return;
        int row = samples->rowCount();
        samples->insertRow(row);
        auto v = doc.sample();
        samples->setItem(row, 0, new QTableWidgetItem(QString::number(v.temperature)));
        for (int k = 1; k < 3; ++k) {
            auto item = new QTableWidgetItem;
            item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable | Qt::ItemIsUserCheckable);
            item->setCheckState((k == 1 ? v.alarm : v.door).value_or(false) ? Qt::Checked : Qt::Unchecked);
            samples->setItem(row, k, item);
        }
    };
    connect(button("+ 添加当前组", groups), &QPushButton::clicked, this, append);
    connect(button("移除选中组", groups), &QPushButton::clicked, this, [this] {
        if (samples->rowCount() > 2 && samples->currentRow() >= 0) {
            samples->removeRow(samples->currentRow());
            sampleIndex = -1;
        }
    });
    connect(button("保存到工程", groups), &QPushButton::clicked, this, [this] {
        QJsonArray rows;
        for (int i = 0; i < samples->rowCount(); ++i) {
            bool ok = false;
            int t = samples->item(i, 0)->text().toInt(&ok);
            if (!ok || t < -200 || t > 1000) {
                status("温度须为 -200 至 1000 之间的整数。");
                return;
            }
            rows.append(QJsonObject{{"temperature", t},
                                    {"alarm", samples->item(i, 1)->checkState() == Qt::Checked},
                                    {"door", samples->item(i, 2)->checkState() == Qt::Checked}});
        }
        if (doc.mode() == Document::Running) {
            status("请暂停后将模拟设置写入设计稿。");
            return;
        }
        // Refused with its own message while an export target is viewed.
        const bool editable = !doc.readOnly();
        doc.changeProject({{"simulation", QJsonObject{{"interval", interval->value()}, {"groups", rows}}}});
        if (editable)
            status("已应用模拟设置，保存工程后保留。正式 C 不含模拟组。");
    });
}

void LivePanel::loadSamples() {
    play->setChecked(false);
    sampleIndex = -1;
    remaining = -1;
    auto simulator = doc.project()["simulation"].toObject();
    loadedSimulation = simulator;
    auto groups = simulator["groups"].toArray();
    if (groups.isEmpty())
        groups = {QJsonObject{{"temperature", 36}}, QJsonObject{{"temperature", 88}, {"alarm", true}},
                  QJsonObject{{"temperature", 88}, {"door", true}}};
    interval->setValue(simulator["interval"].toInt(2000));
    samples->setRowCount(0);
    for (auto group : groups) {
        const auto v = group.toObject();
        int row = samples->rowCount();
        samples->insertRow(row);
        samples->setItem(row, 0, new QTableWidgetItem(QString::number(v["temperature"].toInt())));
        for (int k = 1; k < 3; ++k) {
            auto item = new QTableWidgetItem;
            item->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable | Qt::ItemIsUserCheckable);
            item->setCheckState(v[k == 1 ? "alarm" : "door"].toBool() ? Qt::Checked : Qt::Unchecked);
            samples->setItem(row, k, item);
        }
    }
    if (doc.mode() == Document::Design) {
        resetRequests();
    }
}

void LivePanel::applySample(int n) {
    if (!samples->rowCount())
        return;
    int row = n % samples->rowCount();
    bool ok = false;
    int t = samples->item(row, 0)->text().toInt(&ok);
    if (!ok || t < -200 || t > 1000) {
        play->setChecked(false);
        status("模拟温度无效，轮播已停止。");
        return;
    }
    sampleIndex = row;
    samples->selectRow(row);
    // A group carries the three built-in values. The others stay as they are.
    auto sample = doc.sample();
    sample.temperature = t;
    sample.alarm = samples->item(row, 1)->checkState() == Qt::Checked;
    sample.door = samples->item(row, 2)->checkState() == Qt::Checked;
    doc.setSample(sample);
}

void LivePanel::displaySample() {
    showDataValues();
    QScopedValueRollback<bool> guard(updating, true);
    auto v = doc.sample();
    manualTemp->setValue(v.temperature);
    auto index = [](std::optional<bool> b) {
        return b ? (*b ? 2 : 1) : 0;
    };
    manualAlarm->setCurrentIndex(index(v.alarm));
    manualDoor->setCurrentIndex(index(v.door));
    emit sampleDisplayed(
        doc.project()["example"] == "album"
            ? "国漫影集"
            : QString("  模拟设备    %1 °C    告警 %2  ").arg(v.temperature).arg(manualAlarm->currentText()));
    updateMonitor();
}

void LivePanel::updateMonitor() {
    if (doc.mode() != Document::Running)
        return;
    sessionPage->setText(doc.page()["name"].toString().trimmed());
    const bool album = doc.project()["example"] == "album";
    editSample->setVisible(!album);
    videoProgress->hide();
    valueCaption->setText(album ? "浏览位置" : "模拟输入");
    requestCaption->setText(album ? "快捷键" : "设备请求");
    if (album) {
        const auto id = doc.widgetById("media").value("videoId").toString();
        const QStringList steps{"首页", doc.pageId() == "overview" ? "总览" : "作品", "分类", "详情"};
        sessionValue->setText(
            QString("%1 / 4    %2").arg(doc.stackDepth()).arg(steps.value(doc.stackDepth() - 1)));
        if (!id.isEmpty())
            for (auto value : doc.project()["videos"].toArray()) {
                const auto clip = value.toObject();
                if (clip["id"] != id)
                    continue;
                const int ms = clip["durationMs"].toInt();
                valueCaption->setText("视频播放");
                sessionValue->setText("静音循环    " + QTime::fromMSecsSinceStartOfDay(ms).toString(
                                                           ms >= 3600000 ? "hh:mm:ss" : "mm:ss"));
                videoProgress->setRange(0, ms);
                videoProgress->setValue(0);
                videoProgress->show();
                break;
            }
        sessionRequest->setText("F5                 暂停或继续\nShift + F5     结束仿真");
        return;
    }
    auto origin = play->isChecked() ? QString("轮播   %1 / %2").arg(sampleIndex + 1).arg(samples->rowCount())
                                    : QString("当前读数");
    sessionValue->setText(QString("%1\n\n温度        %2 °C\n高温告警    %3\n门开告警    %4")
                              .arg(origin)
                              .arg(doc.sample().temperature)
                              .arg(manualAlarm->currentText(), manualDoor->currentText()));
    sessionRequest->setText(confirmation->text());
}

// The simulated device: one row per data point the project defines.
void LivePanel::showDataValues() {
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
        name->setText(dataPointTitle(point));
        cell->setData(Qt::UserRole, point.id);
        const auto hint =
            point.type == "rows"
                ? QString("按需列表，0 至 %1 行，每行 %2 字节").arg(point.maximum).arg(point.length)
            : point.type == "text" ? QString("文本，最多 %1 字节").arg(point.length)
            : point.type == "bool" ? QString("0 或 1")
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

void LivePanel::refreshMode() {
    const bool run = doc.mode() == Document::Running, design = doc.mode() == Document::Design;
    if (!run) {
        if (cycle.isActive())
            remaining = cycle.remainingTime();
        cycle.stop();
    } else if (play->isChecked()) {
        if (sampleIndex < 0)
            applySample(0);
        cycle.start(remaining >= 0 ? qMax(1, remaining) : interval->value());
        remaining = -1;
    }
    if (design) {
        remaining = -1;
        confirmation->setProperty("waiting", false);
        confirmation->setText("等待界面事件");
    }
}

void LivePanel::refreshSamples() {
    if (loadedSimulation != doc.project()["simulation"].toObject())
        loadSamples();
}

void LivePanel::updateProgress(const Preview &preview) {
    if (!videoProgress->isHidden() && preview.ready()) {
        const auto position = preview.frameContext().value("videoMs").toInt(-1);
        if (position >= 0)
            videoProgress->setValue(position);
    }
}

void LivePanel::resetRequests() {
    confirmations.clear();
    confirmation->setText("等待界面事件");
}

void LivePanel::confirmRequest() {
    confirmation->setProperty("waiting", true);
    confirmations.append("confirm");
    confirmation->setText(QString("收到确认请求 × %1，等待设备回执").arg(confirmations.size()));
    updateMonitor();
    status(confirmation->text());
}
} // namespace studio
