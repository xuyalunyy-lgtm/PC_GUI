#include "canvas.h"
#include "appearance.h"
#include "catalog.h"
#include "media.h"
#include "wheel.h"
#include <QDragEnterEvent>
#include <QFileInfo>
#include <QFocusEvent>
#include <QImageReader>
#include <QKeyEvent>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>
#include <QScrollArea>
#include <QScrollBar>
#include <QWheelEvent>
#include <cmath>

namespace studio {
namespace {
constexpr int margin = 10;
const QPoint offset(margin, margin);
const Qt::Edges handles[] = {Qt::TopEdge | Qt::LeftEdge,
                             Qt::TopEdge | Qt::RightEdge,
                             Qt::BottomEdge | Qt::RightEdge,
                             Qt::BottomEdge | Qt::LeftEdge,
                             Qt::TopEdge,
                             Qt::BottomEdge,
                             Qt::LeftEdge,
                             Qt::RightEdge};

QPoint anchor(QRect r, Qt::Edges edges) {
    return {edges & Qt::LeftEdge    ? r.left()
            : edges & Qt::RightEdge ? r.right()
                                    : r.center().x(),
            edges & Qt::TopEdge      ? r.top()
            : edges & Qt::BottomEdge ? r.bottom()
                                     : r.center().y()};
}

QRect geometryOf(const QJsonObject &w) {
    return {w["x"].toInt(), w["y"].toInt(), w["w"].toInt(), w["h"].toInt()};
}

QString droppedImage(const QMimeData *mime) {
    const auto urls = mime->urls();
    if (urls.size() != 1 || !urls.first().isLocalFile())
        return {};
    const auto path = urls.first().toLocalFile();
    static const QStringList extensions{"png", "jpg", "jpeg", "gif", "bmp"};
    return extensions.contains(QFileInfo(path).suffix().toLower()) ? path : QString();
}

QString droppedControl(const QMimeData *mime) {
    const auto type = QString::fromUtf8(mime->data(Canvas::controlMime));
    for (const auto &item : catalog())
        if (item.type == type)
            return type;
    return {};
}
} // namespace

Canvas::Canvas(Document &document, Preview &engine, QWidget *parent)
    : QWidget(parent), model(document), preview(engine) {
    setObjectName("designCanvas");
    setFocusPolicy(Qt::StrongFocus);
    setAcceptDrops(true);
    setMouseTracking(true);
    connect(&model, &Document::resetView, this, [this] {
        fitSize();
        refreshTargets();
    });
    connect(&model, &Document::zoomChanged, this, &Canvas::fitSize);
    connect(&model, &Document::selectionChanged, this, &Canvas::refreshSelection);
    connect(&model, &Document::modeChanged, this, &Canvas::refreshTargets);
    connect(&model, &Document::sampleChanged, this, [this] {
        if (model.mode() == Document::Paused)
            refreshTargets();
    });
    connect(&engine, &Preview::updated, this, [this] { update(); });
    fitSize();
    refreshTargets();
}

void Canvas::fitSize() {
    cancelGesture();
    setFixedSize(model.size() * factor() + QSize(2 * margin, 2 * margin));
    update();
}

void Canvas::refreshTargets() {
    // Cache z-order and geometry once per scene, not on pointer moves or selection.
    targets.clear();
    if (model.mode() != Document::Running) {
        const auto widgets = model.widgets();
        targets.reserve(widgets.size());
        for (const auto &item : widgets) {
            const auto widget = item.toObject();
            if (model.isVisible(widget) && !widget.value("locked").toBool())
                targets.append({widget["id"].toString(), geometryOf(widget)});
        }
    }
    refreshSelection();
}

void Canvas::refreshSelection() {
    cancelGesture();
    if (!bounds.isEmpty())
        update(canvasRect(bounds).adjusted(-8, -8, 8, 8));
    selected.clear();
    bounds = {};
    primaryVisible = false;
    const auto ids = model.selections();
    if (model.mode() != Document::Running) {
        for (const auto &id : ids) {
            const auto widget = model.widgetById(id);
            if (widget.isEmpty() || !model.isVisible(widget))
                continue;
            const QRect r = geometryOf(widget);
            primaryVisible = id == ids.last();
            selected.append(r);
            bounds |= r;
        }
    }
    single = ids.size() == 1 && !selected.isEmpty();
    resizable = single && model.canMove(ids.first());
    if (!bounds.isEmpty())
        update(canvasRect(bounds).adjusted(-8, -8, 8, 8));
}

QPoint Canvas::fromDevice(QPoint p) const {
    return p * factor() + offset;
}

QPoint Canvas::devicePoint(QPointF p) const {
    const auto v = (p - offset) / factor();
    return {int(std::floor(v.x())), int(std::floor(v.y()))};
}

QRect Canvas::canvasRect(QRect r) const {
    return {fromDevice(r.topLeft()), (r.size() * factor()).expandedTo(QSize(1, 1))};
}

Qt::Edges Canvas::handleAt(QPoint pos) const {
    Qt::Edges result;
    if (!resizable)
        return result;
    const auto box = canvasRect(bounds);
    const int reachX = qBound(1, box.width() / 4, 6);
    const int reachY = qBound(1, box.height() / 4, 6);
    int nearest = 13;
    for (auto edges : handles) {
        const auto d = pos - anchor(box, edges);
        if (qAbs(d.x()) <= reachX && qAbs(d.y()) <= reachY && d.manhattanLength() < nearest) {
            result = edges;
            nearest = d.manhattanLength();
        }
    }
    return result;
}

QRect Canvas::resized() const {
    QRect r = bounds;
    if (resizeEdges & Qt::LeftEdge)
        r.setLeft(qBound(qMax(-32768, r.right() - 4095), r.left() + delta.x(), qMin(32767, r.right())));
    if (resizeEdges & Qt::RightEdge)
        r.setWidth(qBound(1, r.width() + delta.x(), 4096));
    if (resizeEdges & Qt::TopEdge)
        r.setTop(qBound(qMax(-32768, r.bottom() - 4095), r.top() + delta.y(), qMin(32767, r.bottom())));
    if (resizeEdges & Qt::BottomEdge)
        r.setHeight(qBound(1, r.height() + delta.y(), 4096));
    return r;
}

void Canvas::paintEvent(QPaintEvent *) {
    const auto &colors = theme(palette().window().color().lightness() < 128);
    QPainter painter(this);
    const QRect screen(offset, model.size() * factor());
    painter.save();
    painter.setClipRegion(QRegion(rect()).subtracted(screen));
    auto shadow = colors.dark ? colors.workspace.darker(220) : colors.text;
    for (int n = 7; n > 0; --n) {
        shadow.setAlpha(2 + (7 - n));
        painter.fillRect(screen.adjusted(-n, 2 - n, n, 2 + n), shadow);
    }
    painter.restore();
    if (!preview.ready()) {
        painter.fillRect(screen, palette().window());
        painter.setPen(palette().windowText().color());
        painter.drawText(screen.adjusted(8, 0, -8, 0), Qt::AlignCenter | Qt::TextWordWrap, preview.status());
    } else {
        painter.setRenderHint(QPainter::SmoothPixmapTransform);
        painter.drawImage(screen, preview.image());
    }
    if (model.mode() == Document::Running)
        return;
    const QColor blue = colors.selection;
    const bool dragging = !delta.isNull() && (gesture == Gesture::Move || gesture == Gesture::Resize);
    if (!selected.isEmpty() && (gesture != Gesture::Marquee || additive)) {
        const QRect current = gesture == Gesture::Resize ? resized()
                              : gesture == Gesture::Move ? bounds.translated(delta)
                                                         : bounds;
        const auto frame = canvasRect(current);
        if (!single) {
            painter.setPen(QPen(blue, 1));
            for (auto r : selected)
                painter.drawRect(canvasRect(gesture == Gesture::Move ? r.translated(delta) : r));
            // Alignment uses the last (primary) selection as its reference.
            if (primaryVisible) {
                painter.setPen(QPen(colors.primaryHover, 2));
                painter.drawRect(
                    canvasRect(selected.last().translated(gesture == Gesture::Move ? delta : QPoint{})));
            }
        }
        painter.setPen(QPen(blue, single ? 2 : 1, dragging || !single ? Qt::DashLine : Qt::SolidLine));
        painter.drawRect(frame);
        if (resizable) {
            painter.setPen(QPen(blue, 1));
            painter.setBrush(colors.field);
            for (auto edges : handles)
                painter.drawRect(QRect(anchor(frame, edges) - QPoint(3, 3), QSize(7, 7)));
        }
        if (dragging) {
            const QString label = gesture == Gesture::Resize
                                      ? QStringLiteral("%1 × %2").arg(current.width()).arg(current.height())
                                      : QStringLiteral("X %1   Y %2").arg(current.x()).arg(current.y());
            auto badge = painter.fontMetrics().boundingRect(label).adjusted(-7, -3, 7, 3);
            badge.moveTo(qBound(0, frame.left(), qMax(0, width() - badge.width())),
                         frame.top() >= badge.height() + 8 ? frame.top() - badge.height() - 6
                                                           : frame.top() + 7);
            painter.fillRect(badge, colors.primary);
            painter.setPen(colors.onPrimary);
            painter.drawText(badge, Qt::AlignCenter, label);
        }
    }
    if (gesture == Gesture::Marquee) {
        const auto box = QRect(origin, origin + delta).normalized();
        painter.setPen(QPen(blue, 1));
        for (const auto &w : targets)
            if (box.intersects(w.rect))
                painter.drawRect(canvasRect(w.rect));
        painter.setPen(QPen(blue, 1, Qt::DashLine));
        painter.setBrush(colors.selectionFill);
        painter.drawRect(canvasRect(box));
    }
}

void Canvas::dragEnterEvent(QDragEnterEvent *event) {
    // Leave project URLs unaccepted so the window's normal open flow handles them.
    // Nothing is added in the read-only view of an export target.
    if (model.mode() == Document::Running || model.readOnly() ||
        !event->possibleActions().testFlag(Qt::CopyAction) ||
        (droppedControl(event->mimeData()).isEmpty() && droppedImage(event->mimeData()).isEmpty())) {
        event->ignore();
        return;
    }
    event->setDropAction(Qt::CopyAction);
    event->accept();
}

void Canvas::dragMoveEvent(QDragMoveEvent *event) {
    if (model.mode() == Document::Running ||
        !QRect(QPoint(), model.size()).contains(devicePoint(event->position()))) {
        event->ignore();
        return;
    }
    event->setDropAction(Qt::CopyAction);
    event->accept();
}

void Canvas::dropEvent(QDropEvent *event) {
    event->ignore();
    const auto point = devicePoint(event->position());
    if (model.mode() == Document::Running || !event->possibleActions().testFlag(Qt::CopyAction) ||
        !QRect(QPoint(), model.size()).contains(point))
        return;
    auto type = droppedControl(event->mimeData());
    QJsonObject image;
    if (type.isEmpty()) {
        const auto file = droppedImage(event->mimeData());
        if (file.isEmpty())
            return;
        QImageReader reader(file);
        auto extent = reader.size();
        if (!extent.isEmpty() &&
            (extent.width() > model.size().width() || extent.height() > model.size().height()))
            extent.scale(model.size(), Qt::KeepAspectRatio);
        QString reason;
        image = imageReplacement(file, extent, &reason);
        if (image.isEmpty()) {
            emit model.message(reason);
            return;
        }
        type = "image";
    }
    cancelGesture();
    if (!model.dropControl(type, point, image))
        return;
    event->setDropAction(Qt::CopyAction);
    event->accept();
    setFocus(Qt::MouseFocusReason);
}

QScrollArea *Canvas::scrollArea() const {
    for (auto owner = parentWidget(); owner; owner = owner->parentWidget())
        if (auto area = qobject_cast<QScrollArea *>(owner))
            return area;
    return nullptr;
}

void Canvas::changeCursor(Qt::Edges edges) {
    Qt::CursorShape next = Qt::ArrowCursor;
    if (gesture == Gesture::Pan)
        next = Qt::ClosedHandCursor;
    else if (space)
        next = Qt::OpenHandCursor;
    else if (gesture == Gesture::Move && !delta.isNull())
        next = Qt::SizeAllCursor;
    else if (edges == Qt::LeftEdge || edges == Qt::RightEdge)
        next = Qt::SizeHorCursor;
    else if (edges == Qt::TopEdge || edges == Qt::BottomEdge)
        next = Qt::SizeVerCursor;
    else if (edges)
        next = edges == handles[0] || edges == handles[2] ? Qt::SizeFDiagCursor : Qt::SizeBDiagCursor;
    if (cursor().shape() != next)
        setCursor(next);
}

void Canvas::cancelGesture() {
    if (gesture == Gesture::Idle)
        return;
    if (gesture == Gesture::Simulation)
        preview.pointer({-1, -1}, false);
    gesture = Gesture::Idle;
    delta = {};
    changeCursor();
    update();
}

void Canvas::mousePressEvent(QMouseEvent *e) {
    if (gesture != Gesture::Idle)
        return;
    if (e->button() == Qt::MiddleButton || (space && e->button() == Qt::LeftButton)) {
        if (auto area = scrollArea()) {
            gesture = Gesture::Pan;
            panButton = e->button();
            origin = e->globalPosition().toPoint();
            scrollOrigin = {area->horizontalScrollBar()->value(), area->verticalScrollBar()->value()};
            changeCursor();
        }
        return;
    }
    if (e->button() != Qt::LeftButton)
        return;
    origin = devicePoint(e->position());
    delta = {};
    if (model.mode() == Document::Running) {
        gesture = Gesture::Simulation;
        preview.pointer(origin, true);
        return;
    }
    additive = e->modifiers().testFlag(Qt::ControlModifier);
    resizeEdges = additive ? Qt::Edges{} : handleAt(e->pos());
    if (resizeEdges) {
        gesture = Gesture::Resize;
        changeCursor(resizeEdges);
        return;
    }
    QString target;
    for (auto it = targets.crbegin(); it != targets.crend(); ++it) {
        if (it->rect.contains(origin)) {
            target = it->id;
            break;
        }
    }
    if (target.isEmpty()) {
        gesture = Gesture::Marquee;
        update();
        return;
    }
    auto ids = model.selections();
    if (additive) {
        if (ids.removeOne(target)) {
            model.selectMany(ids);
            return;
        }
        ids.append(target);
        model.selectMany(ids);
    } else if (!ids.contains(target)) {
        model.selectMany({target});
    }
    // Several widgets have no handles to ask: in the read-only view of an
    // export target they are not picked up either.
    if (!selected.isEmpty() && (!single || resizable) && !model.readOnly())
        gesture = Gesture::Move;
}

void Canvas::mouseMoveEvent(QMouseEvent *e) {
    if (gesture == Gesture::Pan) {
        if (auto area = scrollArea()) {
            const auto pos = scrollOrigin + origin - e->globalPosition().toPoint();
            area->horizontalScrollBar()->setValue(pos.x());
            area->verticalScrollBar()->setValue(pos.y());
        }
    } else if (gesture == Gesture::Idle) {
        changeCursor(handleAt(e->pos()));
    } else if (gesture == Gesture::Simulation && (e->buttons() & Qt::LeftButton)) {
        const auto next = devicePoint(e->position()) - origin;
        if (next != delta)
            preview.pointerMove(origin + next);
        delta = next;
    } else if (e->buttons() & Qt::LeftButton) {
        const auto next = devicePoint(e->position()) - origin;
        if (next == delta)
            return;
        delta = next;
        changeCursor(resizeEdges);
        update();
    }
}

void Canvas::mouseReleaseEvent(QMouseEvent *e) {
    if (gesture == Gesture::Pan) {
        if (e->button() == panButton)
            cancelGesture();
        return;
    }
    if (e->button() != Qt::LeftButton || gesture == Gesture::Idle)
        return;
    const auto finished = gesture;
    gesture = Gesture::Idle;
    const bool hadOverlay = !delta.isNull() || finished == Gesture::Marquee;
    delta = devicePoint(e->position()) - origin;
    if (finished == Gesture::Simulation) {
        preview.pointer(origin + delta, false);
        return;
    }
    if (finished == Gesture::Marquee) {
        auto ids = additive ? model.selections() : QStringList{};
        if (!delta.isNull()) {
            const auto box = QRect(origin, origin + delta).normalized();
            QSet<QString> seen(ids.cbegin(), ids.cend());
            for (const auto &w : targets)
                if (box.intersects(w.rect) && !seen.contains(w.id))
                    ids.append(w.id);
        }
        model.selectMany(ids);
    } else if (finished == Gesture::Move && !delta.isNull()) {
        model.moveSelection(delta);
    } else if (finished == Gesture::Resize) {
        const QRect r = resized();
        if (r != bounds)
            model.resizeSelection(r);
    }
    changeCursor(handleAt(e->pos()));
    if (hadOverlay)
        update();
}

void Canvas::keyPressEvent(QKeyEvent *e) {
    if (e->key() == Qt::Key_Space) {
        space = true;
        changeCursor();
        return;
    }
    if (e->key() == Qt::Key_Escape && gesture != Gesture::Idle) {
        cancelGesture();
        return;
    }
    if (model.mode() != Document::Running && gesture == Gesture::Idle && !model.selection().isEmpty()) {
        const int dx = (e->key() == Qt::Key_Right) - (e->key() == Qt::Key_Left);
        const int dy = (e->key() == Qt::Key_Down) - (e->key() == Qt::Key_Up);
        if (dx || dy) {
            const int step = (e->modifiers() & Qt::ShiftModifier) ? 10 : 1;
            model.moveSelection({dx * step, dy * step});
            return;
        }
        if (e->key() == Qt::Key_Delete) {
            model.removeWidget();
            return;
        }
    }
    QWidget::keyPressEvent(e);
}

void Canvas::keyReleaseEvent(QKeyEvent *e) {
    if (e->key() == Qt::Key_Space) {
        if (!e->isAutoRepeat())
            space = false;
        changeCursor();
        return;
    }
    QWidget::keyReleaseEvent(e);
}

void Canvas::focusOutEvent(QFocusEvent *e) {
    space = false;
    cancelGesture();
    changeCursor();
    QWidget::focusOutEvent(e);
}

void Canvas::wheelEvent(QWheelEvent *e) {
    if (!(e->modifiers() & Qt::ControlModifier)) {
        if (model.mode() == Document::Running && gesture == Gesture::Idle && preview.ready()) {
            const int dy = wheelPixels(*e, factor());
            const auto pos = devicePoint(e->position());
            if (dy && QRect(QPoint(), model.size()).contains(pos)) {
                // Only consume wheel events over a visible list. Else the surrounding
                // scroll area should still pan a zoomed canvas.
                const auto widgets = model.widgets();
                for (auto it = widgets.constEnd(); it != widgets.constBegin();) {
                    const auto w = (*--it).toObject();
                    if (!geometryOf(w).contains(pos) || !model.isVisible(w))
                        continue;
                    if (w["type"] != "list")
                        break;
                    preview.wheel(pos, dy);
                    e->accept();
                    return;
                }
            }
        }
        QWidget::wheelEvent(e);
        return;
    }
    e->accept();
    const int dy = e->angleDelta().y() ? e->angleDelta().y() : e->pixelDelta().y();
    if (!dy || gesture != Gesture::Idle)
        return;
    const auto point = e->position();
    const auto logical = (point - offset) / factor();
    auto area = scrollArea();
    const QPoint before = area ? mapTo(area->viewport(), point.toPoint()) : QPoint{};
    model.setZoom(model.zoom() + (dy > 0 ? 25 : -25));
    if (area) {
        const auto shift = mapTo(area->viewport(), (logical * factor() + offset).toPoint()) - before;
        area->horizontalScrollBar()->setValue(area->horizontalScrollBar()->value() + shift.x());
        area->verticalScrollBar()->setValue(area->verticalScrollBar()->value() + shift.y());
    }
}
} // namespace studio
