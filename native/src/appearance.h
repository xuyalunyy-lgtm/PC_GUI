#pragma once
#include <QIcon>
class QWidget;
class QMenu;

namespace studio {
bool darkAppearance();
void applyAppearance(QWidget *window);
void addAppearanceMenu(QMenu *view,QWidget *window);
enum class Glyph { Brand, Save, Undo, Redo, Fit, Play, Pause, Display, Page, Plus, More, Trash, Data, Stop };
QIcon glyph(Glyph shape);
}
