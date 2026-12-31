#include "window.h"
#include <QApplication>
#include <QMenuBar>
#include <QPlainTextEdit>
#include <QTextEdit>

namespace studio {
namespace {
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
