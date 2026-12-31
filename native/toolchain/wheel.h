#pragma once

#include <QWheelEvent>

namespace studio {
// Keep direction changes and large deltas separate. Folding them together
// would lose motion when the viewport reaches a boundary or the wire limit.
inline bool canMergeWheel(int a, int b) {
    return (a > 0) == (b > 0) && qAbs(a + b) <= 4096;
}

// A touchpad reports viewport pixels. A mouse reports eighths of a degree
// (120 per notch), independent of the scale at which we display the device.
inline int wheelPixels(const QWheelEvent &event, double scale) {
    if (event.modifiers() != Qt::NoModifier)
        return 0;
    const double dy =
        event.pixelDelta().isNull() ? event.angleDelta().y() * 0.5 : event.pixelDelta().y() / scale;
    // A subpixel motion at high zoom still belongs to the list, not its parent.
    const int pixels = qRound(qBound(-4096.0, dy, 4096.0));
    return pixels ? pixels : (dy > 0) - (dy < 0);
}
} // namespace studio
