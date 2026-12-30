#pragma once
#include <QIcon>
#include <QColor>
class QWidget;
class QMenu;
class QDockWidget;
class QLayout;

namespace studio {
bool darkAppearance();
struct Theme {
    QColor panel, field, edge, text, subtle, muted, selected, accent;
    QColor workspace, dot, selection, selectionFill, primary, primaryHover, destructive, success;
    QColor onPrimary, brandBlue, brandGreen, flashBar;
    bool dark;
};
const Theme &theme(bool dark);
void installDockTitle(QDockWidget *dock);
void applyAppearance(QWidget *window);
void addAppearanceMenu(QMenu *view, QWidget *window);
enum class Glyph {
    Brand,
    Save,
    Undo,
    Redo,
    Fit,
    Play,
    Pause,
    Display,
    Page,
    Plus,
    More,
    Trash,
    Data,
    Stop,
    Export,
    Settings,
    Float,
    Dock,
    Close,
    Expanded,
    Collapsed,
    Favorite,
    Unpinned,
    Overflow
};
QIcon glyph(Glyph shape);
// The margins and row spacing shared by the dialogs.
void spaceDialog(QLayout *layout);
} // namespace studio
