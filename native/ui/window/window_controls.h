#pragma once

#include "appearance.h"
#include "scene.h"
#include <QColorDialog>
#include <QComboBox>
#include <QDockWidget>
#include <QLayout>
#include <QLineEdit>
#include <QMainWindow>
#include <QPainter>
#include <QPushButton>
#include <QSpinBox>

namespace studio::controls {
inline QString dataPointTitle(const DataPoint &point) {
    return point.name.isEmpty() ? point.id : point.name + "（" + point.id + "）";
}

inline QDockWidget *dock(QMainWindow *w, const char *id, const QString &title, Qt::DockWidgetArea area,
                         QWidget *content) {
    auto *d = new QDockWidget(title, w);
    d->setObjectName(id);
    d->setWidget(content);
    installDockTitle(d);
    w->addDockWidget(area, d);
    return d;
}
inline QPushButton *button(const QString &text, QLayout *layout) {
    auto b = new QPushButton(text);
    layout->addWidget(b);
    return b;
}
inline QComboBox *choices(std::initializer_list<QPair<QString, QString>> values) {
    auto c = new QComboBox;
    for (auto i : values)
        c->addItem(i.first, i.second);
    return c;
}
inline QComboBox *sources() {
    return choices({{"未绑定", ""}, {"高温告警", "alarm"}, {"门开告警", "door"}});
}
inline QComboBox *actionsList() {
    return choices({{"无动作", ""}, {"进入页面", "push"}, {"返回上页", "back"}, {"请求确认告警", "confirm"}});
}
inline QSpinBox *integer(int low, int high) {
    auto input = new QSpinBox;
    input->setRange(low, high);
    input->setKeyboardTracking(false);
    return input;
}
inline void choose(QComboBox *combo, const QString &value) {
    combo->setCurrentIndex(combo->findData(value));
}

inline QLineEdit *colorField(const QString &title) {
    auto edit = new QLineEdit;
    auto action = edit->addAction(QIcon(), QLineEdit::LeadingPosition);
    action->setText("选择" + title);
    action->setToolTip("选择" + title);
    auto update = [action](const QString &text) {
        QPixmap icon(48, 48);
        icon.setDevicePixelRatio(3);
        icon.fill(Qt::transparent);
        QPainter p(&icon);
        p.setRenderHint(QPainter::Antialiasing);
        const auto color = QColor::fromString(text);
        p.setPen(QPen(QColor(128, 128, 128, 140), 1));
        p.setBrush(color.isValid() ? color : Qt::transparent);
        p.drawRoundedRect(QRectF(1, 1, 14, 14), 4, 4);
        if (!color.isValid())
            p.drawLine(3, 13, 13, 3);
        p.end();
        action->setIcon(QIcon(icon));
    };
    update(edit->text());
    QObject::connect(edit, &QLineEdit::textChanged, edit, update);
    QObject::connect(action, &QAction::triggered, edit, [edit, title] {
        const auto previous = QColor::fromString(edit->text());
        const auto color =
            QColorDialog::getColor(previous, edit, "选择" + title, QColorDialog::DontUseNativeDialog);
        if (color.isValid() && color != previous) {
            edit->setText(color.name());
            emit edit->editingFinished();
        }
    });
    return edit;
}
} // namespace studio::controls
