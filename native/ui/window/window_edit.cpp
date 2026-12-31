#include "window.h"
#include "appearance.h"
#include "catalog.h"

#include <QApplication>
#include <QDrag>
#include <QHelpEvent>
#include <QMenuBar>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPlainTextEdit>
#include <QStyledItemDelegate>
#include <QTextEdit>
#include <QToolTip>

namespace studio {
namespace {
// Logical 16 px line icons share the row's palette and device pixel ratio.
void drawIcon(QPainter &p, QPoint origin, const QString &type, QColor color) {
    p.save();
    p.translate(origin);
    p.setRenderHint(QPainter::Antialiasing);
    p.setBrush(Qt::NoBrush);
    p.setPen(QPen(color, 1.35, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    auto line = [&](int x, int y, int u, int v) {
        p.drawLine(x, y, u, v);
    };
    auto box = [&](int x, int y, int w, int h, int r = 2) {
        p.drawRoundedRect(x, y, w, h, r, r);
    };
    if (type == "label" || type == "spangroup") {
        line(3, 3, 13, 3);
        line(8, 3, 8, 12);
        line(6, 12, 10, 12);
        if (type == "spangroup")
            line(3, 15, 13, 15);
    } else if (type == "image") {
        box(1, 2, 14, 12);
        p.drawEllipse(QPoint(5, 6), 1, 1);
        line(3, 12, 6, 9);
        line(6, 9, 8, 11);
        line(8, 11, 12, 6);
        line(12, 6, 15, 10);
    } else if (type == "checkbox") {
        box(2, 2, 12, 12);
        line(5, 8, 7, 10);
        line(7, 10, 11, 6);
    } else if (type == "switch") {
        box(1, 4, 14, 8, 4);
        p.setBrush(color);
        p.drawEllipse(QPoint(11, 8), 1, 1);
    } else if (type == "button" || type == "bar") {
        box(1, type == "bar" ? 5 : 3, 14, type == "bar" ? 6 : 10);
        if (type == "bar")
            p.fillRect(3, 7, 6, 2, color);
        else
            line(5, 8, 11, 8);
    } else if (type == "line" || type == "slider") {
        line(1, 8, 15, 8);
        if (type == "slider") {
            p.setBrush(color);
            p.drawEllipse(QPoint(10, 8), 2, 2);
        }
    } else if (type == "spinner" || type == "arc" || type == "meter" || type == "scale") {
        p.drawArc(2, 2, 12, 12, type == "spinner" ? 0 : -45 * 16, (type == "spinner" ? 290 : 270) * 16);
        if (type == "meter" || type == "arc")
            line(8, 8, 11, 5);
        if (type == "scale" || type == "arc")
            for (auto pt : {QPoint(5, 4), QPoint(8, 3), QPoint(11, 4)})
                p.drawPoint(pt);
    } else if (type == "led") {
        p.drawEllipse(QPoint(8, 8), 6, 6);
        p.setBrush(color);
        p.drawEllipse(QPoint(8, 8), 2, 2);
    } else if (type == "list" || type == "roller") {
        for (int y : {4, 8, 12}) {
            line(5, y, 13, y);
            if (type == "list")
                p.drawPoint(2, y);
        }
        if (type == "roller")
            box(2, 6, 13, 4);
    } else if (type == "chart") {
        line(2, 2, 2, 14);
        line(2, 14, 14, 14);
        line(4, 10, 7, 6);
        line(7, 6, 10, 9);
        line(10, 9, 14, 3);
    } else if (type == "keyboard") {
        box(1, 3, 14, 10);
        for (int y : {6, 8})
            for (int x : {4, 7, 10, 13})
                p.drawPoint(x, y);
        line(6, 11, 10, 11);
    } else if (type == "textarea" || type == "spinbox" || type == "dropdown") {
        box(1, 3, 14, 10);
        if (type == "textarea")
            line(5, 6, 5, 10);
        if (type == "dropdown") {
            line(8, 7, 10, 9);
            line(10, 9, 12, 7);
        }
        if (type == "spinbox") {
            line(3, 8, 6, 8);
            line(9, 8, 13, 8);
            line(11, 6, 11, 10);
        }
    } else if (type == "component" || type == "tileview") {
        if (type == "component") {
            p.translate(8, 8);
            p.rotate(45);
            p.scale(0.8, 0.8);
            p.translate(-8, -8);
        }
        for (int y : {2, 9})
            for (int x : {2, 9})
                box(x, y, 5, 5, 1);
    } else if (type == "locked" || type == "unlocked") {
        box(3, 7, 10, 7);
        line(8, 10, 8, 11);
        p.drawArc(type == "locked" ? 5 : 8, 1, 6, 7, 0, 180 * 16);
        if (type == "locked") {
            line(5, 4, 5, 7);
            line(11, 4, 11, 7);
        } else
            line(8, 4, 8, 7);
    } else if (type == "visible" || type == "hidden") {
        QPainterPath eye;
        eye.moveTo(1, 8);
        eye.quadTo(8, -2, 15, 8);
        eye.quadTo(8, 18, 1, 8);
        p.drawPath(eye);
        p.drawEllipse(QPoint(8, 8), 2, 2);
        if (type == "hidden")
            line(2, 2, 14, 14);
    } else {
        if (type == "custom_container")
            p.setPen(QPen(color, 1.3, Qt::DashLine));
        box(1, 2, 14, 12);
        if (type == "container" || type == "custom_container")
            box(4, 5, 8, 6, 1);
        if (type == "table" || type == "tabview") {
            line(1, 6, 15, 6);
            line(8, 2, 8, type == "table" ? 14 : 6);
        }
        if (type == "table")
            line(1, 10, 15, 10);
    }
    p.restore();
}

constexpr int actionWidth = 24;
class ControlDelegate final : public QStyledItemDelegate {
    QListWidget *list;
    // The list destroys its viewport before this child delegate, and the
    // viewport still delivers events to its filter on the way out.
    QWidget *viewport;
    Document *doc;
    QPersistentModelIndex pressed;
    QString pressedKey;
    QString fieldAt(const QModelIndex &index, QPoint pos) const {
        if (!index.isValid())
            return {};
        const int d = list->visualRect(index).right() - pos.x();
        if (d < 0 || d >= 2 * actionWidth)
            return {};
        return d < actionWidth ? "locked" : "canvasVisible";
    }

public:
    explicit ControlDelegate(QListWidget *view, Document *document = nullptr)
        : QStyledItemDelegate(view), list(view), viewport(view->viewport()), doc(document) {
        list->setMouseTracking(true);
        viewport->setAttribute(Qt::WA_Hover);
        if (doc)
            viewport->installEventFilter(this);
    }
    QSize sizeHint(const QStyleOptionViewItem &style, const QModelIndex &) const override {
        return doc ? QSize(100, qMax(28, style.fontMetrics.height() + 8)) : list->gridSize();
    }
    void paint(QPainter *p, const QStyleOptionViewItem &style, const QModelIndex &index) const override {
        const auto id = index.data(Qt::UserRole).toString();
        const auto w = doc ? doc->widgetById(id) : QJsonObject{};
        const bool hidden = doc && !w.value("canvasVisible").toBool(true);
        const bool locked = w.value("locked").toBool(), hover = style.state.testFlag(QStyle::State_MouseOver);
        const bool selected = style.state.testFlag(QStyle::State_Selected);
        const auto &colors = theme(style.palette.window().color().lightness() < 128);
        const auto r = style.rect;
        const auto color = hidden ? colors.muted : selected ? colors.accent : colors.text;
        p->save();
        p->setClipRect(r, Qt::IntersectClip);
        p->setRenderHint(QPainter::Antialiasing);
        if (!doc || selected || hover) {
            p->setPen(Qt::NoPen);
            p->setBrush(selected ? colors.selected : hover ? colors.edge : colors.field);
            p->drawRoundedRect(r.adjusted(2, 2, -2, -2), 5, 5);
        }
        const int indent = doc ? qMin(12 * int(id.count('/')), qMax(0, r.width() - 118)) : 0;
        const int x = r.left() + 8 + indent, y = r.center().y() - 7;
        drawIcon(*p, {x, y}, doc ? kindOf(w) : id, hidden ? colors.muted : colors.accent);
        int end = r.right() - 5;
        if (doc && (hover || locked)) {
            drawIcon(*p, {r.right() - 19, y}, locked ? "locked" : "unlocked",
                     locked ? colors.accent : colors.subtle);
            end = r.right() - actionWidth;
        }
        if (doc && (hover || hidden)) {
            drawIcon(*p, {r.right() - actionWidth - 19, y}, hidden ? "hidden" : "visible", colors.subtle);
            end = r.right() - 2 * actionWidth;
        }
        QRect label(x + 22, r.top(), qMax(0, end - x - 22), r.height());
        p->setPen(color);
        p->drawText(label, Qt::AlignVCenter | Qt::AlignLeft,
                    style.fontMetrics.elidedText(index.data().toString(), Qt::ElideRight, label.width()));
        p->restore();
    }
    bool eventFilter(QObject *target, QEvent *event) override {
        if (!doc || target != viewport)
            return QStyledItemDelegate::eventFilter(target, event);
        if (event->type() == QEvent::ToolTip) {
            const auto *e = static_cast<QHelpEvent *>(event);
            const auto index = list->indexAt(e->pos());
            const auto key = fieldAt(index, e->pos());
            if (key.isEmpty())
                return false;
            const auto w = doc->widgetById(index.data(Qt::UserRole).toString());
            const auto text = key == "locked" ? (w.value(key).toBool() ? "解锁图层" : "锁定图层")
                                              : (w.value(key).toBool(true) ? "在画布隐藏" : "在画布显示");
            QToolTip::showText(e->globalPos(), text, list);
            return true;
        }
        if (event->type() != QEvent::MouseButtonPress && event->type() != QEvent::MouseButtonRelease &&
            event->type() != QEvent::MouseButtonDblClick)
            return false;
        const auto *e = static_cast<QMouseEvent *>(event);
        if (e->button() != Qt::LeftButton)
            return false;
        const auto index = list->indexAt(e->pos());
        const auto key = fieldAt(index, e->pos());
        if (event->type() != QEvent::MouseButtonRelease) {
            pressed = key.isEmpty() ? QModelIndex{} : index;
            pressedKey = key;
            return !key.isEmpty();
        }
        if (pressedKey.isEmpty())
            return false;
        const bool apply = index == pressed && key == pressedKey;
        pressedKey.clear();
        pressed = QModelIndex{};
        if (apply)
            doc->toggleLayer(index.data(Qt::UserRole).toString(), key);
        return true;
    }
};

class CatalogList final : public QListWidget {
protected:
    void resizeEvent(QResizeEvent *event) override {
        QListWidget::resizeEvent(event);
        setGridSize({qMax(1, viewport()->width() / 2), qMax(36, fontMetrics().height() + 12)});
    }
    void startDrag(Qt::DropActions) override {
        const auto item = currentItem();
        if (!item || item->isHidden())
            return;
        auto drag = new QDrag(this);
        auto mime = new QMimeData;
        mime->setData(Canvas::controlMime, item->data(Qt::UserRole).toString().toUtf8());
        drag->setMimeData(mime);
        drag->setPixmap(viewport()->grab(visualItemRect(item)));
        drag->exec(Qt::CopyAction);
    }
};

bool textInput(QWidget *focus) {
    for (auto w = focus; w; w = w->parentWidget()) {
        if (qobject_cast<QLineEdit *>(w) || qobject_cast<QAbstractSpinBox *>(w) ||
            qobject_cast<QPlainTextEdit *>(w) || qobject_cast<QTextEdit *>(w))
            return true;
        if (auto combo = qobject_cast<QComboBox *>(w); combo && combo->isEditable())
            return true;
        if (w->isWindow())
            break;
    }
    return false;
}
} // namespace

QListWidget *Window::createCatalog() {
    auto list = new CatalogList;
    list->setObjectName("catalog");
    list->setViewMode(QListView::IconMode);
    list->setMovement(QListView::Static);
    list->setResizeMode(QListView::Adjust);
    list->setGridSize({94, 36});
    list->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    list->setDragDropMode(QAbstractItemView::DragOnly);
    list->setItemDelegate(new ControlDelegate(list));
    for (const auto &item : catalog()) {
        auto entry = new QListWidgetItem(item.name, list);
        entry->setData(Qt::UserRole, item.type);
        entry->setData(Qt::UserRole + 1, item.category);
        entry->setToolTip(item.category + " · " + item.name + " · " + item.type +
                          "\n拖到画布定位，或双击添加");
    }
    return list;
}

void Window::setupLayerDelegate() {
    layers->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    layers->setItemDelegate(new ControlDelegate(layers, &doc));
}

void Window::setupEditing() {
    auto menu = menuBar()->addMenu("编辑");
    menu->addAction(undoAction);
    menu->addAction(redoAction);
    menu->addSeparator();
    auto copy = menu->addAction("复制控件", QKeySequence("Ctrl+C"), this, [this] {
        if (doc.copySelection())
            status("已复制选区，可切换页面后按 Ctrl+V 粘贴。");
    });
    auto paste = menu->addAction("粘贴控件", QKeySequence("Ctrl+V"), this, [this] {
        if (doc.pasteSelection())
            canvas->setFocus();
    });
    auto duplicate = menu->addAction("就地复制", QKeySequence("Ctrl+D"), this, [this] {
        if (doc.duplicateSelection())
            canvas->setFocus();
    });
    // Disable shortcuts themselves so editors retain native text operations.
    auto refresh = [this, copy, paste, duplicate] {
        const bool enabled = doc.mode() != Document::Running && !textInput(QApplication::focusWidget());
        copy->setEnabled(enabled && !doc.selection().isEmpty());
        duplicate->setEnabled(copy->isEnabled());
        paste->setEnabled(enabled);
    };
    connect(qApp, &QApplication::focusChanged, &doc, refresh);
    connect(&doc, &Document::modeChanged, menu, refresh);
    connect(&doc, &Document::selectionChanged, menu, refresh);
    connect(&doc, &Document::resetView, menu, refresh);
    refresh();
    editors.append(menu);
}
} // namespace studio
