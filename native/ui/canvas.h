#pragma once
#include "preview.h"
#include <QWidget>

class QScrollArea;
namespace studio {
class Canvas final : public QWidget {
    Q_OBJECT
public:
    static constexpr auto controlMime = "application/x-lvgl-studio-control";
    Canvas(Document &document, Preview &engine, QWidget *parent = nullptr);
    QPoint fromDevice(QPoint pos) const;
    void fitSize();

protected:
    void paintEvent(QPaintEvent *) override;
    void mousePressEvent(QMouseEvent *) override;
    void mouseMoveEvent(QMouseEvent *) override;
    void mouseReleaseEvent(QMouseEvent *) override;
    void keyPressEvent(QKeyEvent *) override;
    void keyReleaseEvent(QKeyEvent *) override;
    void focusOutEvent(QFocusEvent *) override;
    void wheelEvent(QWheelEvent *) override;
    void dragEnterEvent(QDragEnterEvent *) override;
    void dragMoveEvent(QDragMoveEvent *) override;
    void dropEvent(QDropEvent *) override;

private:
    enum class Gesture { Idle, Move, Resize, Marquee, Pan, Simulation };
    struct Target {
        QString id;
        QRect rect;
    };
    void refreshTargets();
    void refreshSelection();
    void cancelGesture();
    void changeCursor(Qt::Edges edges = {});
    QPoint devicePoint(QPointF pos) const;
    QRect canvasRect(QRect deviceRect) const;
    Qt::Edges handleAt(QPoint pos) const;
    QRect resized() const;
    QScrollArea *scrollArea() const;
    Document &model;
    Preview &preview;
    QList<Target> targets;
    QList<QRect> selected;
    QRect bounds;
    Gesture gesture = Gesture::Idle;
    Qt::Edges resizeEdges;
    Qt::MouseButton panButton = Qt::NoButton;
    QPoint origin, delta, scrollOrigin;
    bool space = false, additive = false, single = false, primaryVisible = false, resizable = false;
    double factor() const { return model.zoom() / 100.0; }
};
} // namespace studio
