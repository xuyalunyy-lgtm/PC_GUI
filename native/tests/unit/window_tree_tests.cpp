#include "window.h"
#include <QApplication>
#include <QDialog>
#include <QDialogButtonBox>
#include <QDockWidget>
#include <QFile>
#include <QMenuBar>
#include <QSettings>
#include <QSizeGrip>
#include <QSplitter>
#include <QStatusBar>
#include <QTabBar>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <QToolBar>

using namespace studio;

namespace {
// Walk in layout order, including hidden tabs and folded fields. Do not
// snapshot Qt's platform-specific child widgets, e.g. a spin box's editor.
class Tree {
    QStringList rows;

    void line(int level, const QObject *object, QString text = {}) {
        auto entry = QString(level * 2, ' ') + QString::fromLatin1(object->metaObject()->className());
        if (!object->objectName().isEmpty() && !object->objectName().startsWith("qt_"))
            entry += " #" + object->objectName();
        if (!text.isEmpty())
            entry += " " + text.replace('\n', "\\n");
        rows.append(entry);
    }

    void layout(QLayout *items, int depth) {
        for (int i = 0; i < items->count(); ++i) {
            QLayoutItem *item = items->itemAt(i);
            if (auto *child = item->widget())
                widget(child, depth);
            else if (auto *nested = item->layout())
                layout(nested, depth);
        }
    }

    void actions(QWidget *owner, int depth) {
        for (auto *action : owner->actions()) {
            if (action->isSeparator())
                continue;
            line(depth, action, action->text());
            if (auto *bar = qobject_cast<QToolBar *>(owner))
                widget(bar->widgetForAction(action), depth + 1);
            if (auto *menu = action->menu())
                actions(menu, depth + 1);
        }
    }

    static QString description(QWidget *w) {
        if (w->objectName() == "previewStatus")
            return {}; // asynchronous worker startup
        if (auto *label = qobject_cast<QLabel *>(w))
            return label->text();
        if (auto *button = qobject_cast<QAbstractButton *>(w))
            return button->text();
        if (auto *edit = qobject_cast<QLineEdit *>(w))
            return edit->text() + (edit->placeholderText().isEmpty() ? QString() : " [" + edit->placeholderText() + "]");
        QStringList items;
        if (auto *box = qobject_cast<QComboBox *>(w)) {
            for (int i = 0; i < box->count(); ++i)
                items.append(box->itemText(i));
        } else if (auto *tabs = qobject_cast<QTabBar *>(w)) {
            for (int i = 0; i < tabs->count(); ++i)
                items.append(tabs->tabText(i));
        } else if (auto *list = qobject_cast<QListWidget *>(w)) {
            for (int i = 0; i < list->count(); ++i)
                items.append(list->item(i)->text());
        } else if (auto *table = qobject_cast<QTableWidget *>(w)) {
            for (int i = 0; i < table->columnCount(); ++i)
                if (auto *header = table->horizontalHeaderItem(i))
                    items.append(header->text());
        } else if (qobject_cast<QDialog *>(w) || qobject_cast<QDockWidget *>(w))
            return w->windowTitle();
        return items.join(" | ");
    }

public:
    void widget(QWidget *w, int depth = 0) {
        if (!w || qobject_cast<QSizeGrip *>(w))
            return;
        line(depth++, w, description(w));
        if (auto *window = qobject_cast<QMainWindow *>(w)) {
            widget(window->menuBar(), depth);
            for (auto *bar : window->findChildren<QToolBar *>(QString(), Qt::FindDirectChildrenOnly))
                widget(bar, depth);
            widget(window->centralWidget(), depth);
            for (auto *dock : window->findChildren<QDockWidget *>(QString(), Qt::FindDirectChildrenOnly))
                widget(dock, depth);
            widget(window->statusBar(), depth);
        } else if (qobject_cast<QMenuBar *>(w) || qobject_cast<QToolBar *>(w)) {
            actions(w, depth);
        } else if (auto *dock = qobject_cast<QDockWidget *>(w)) {
            widget(dock->titleBarWidget(), depth);
            widget(dock->widget(), depth);
        } else if (auto *tabs = qobject_cast<QTabWidget *>(w)) {
            widget(tabs->tabBar(), depth);
            for (int i = 0; i < tabs->count(); ++i)
                widget(tabs->widget(i), depth);
        } else if (auto *stack = qobject_cast<QStackedWidget *>(w)) {
            for (int i = 0; i < stack->count(); ++i)
                widget(stack->widget(i), depth);
        } else if (auto *split = qobject_cast<QSplitter *>(w)) {
            for (int i = 0; i < split->count(); ++i)
                widget(split->widget(i), depth);
        } else if (auto *area = qobject_cast<QScrollArea *>(w)) {
            widget(area->widget(), depth);
        } else if (auto *table = qobject_cast<QTableWidget *>(w)) {
            for (int i = 0; i < table->rowCount(); ++i)
                for (int j = 0; j < table->columnCount(); ++j)
                    // The transient editor for the new row name belongs to Qt.
                    if (auto *choice = qobject_cast<QComboBox *>(table->cellWidget(i, j)))
                        widget(choice, depth);
        } else if (qobject_cast<QLineEdit *>(w)) {
            actions(w, depth);
        } else if (auto *tool = qobject_cast<QToolButton *>(w)) {
            if (tool->menu())
                actions(tool->menu(), depth);
        } else if (auto *buttons = qobject_cast<QDialogButtonBox *>(w)) {
            for (auto role : {QDialogButtonBox::Ok, QDialogButtonBox::Cancel})
                widget(buttons->button(role), depth);
        } else if (w->layout() && !qobject_cast<QAbstractScrollArea *>(w)) {
            layout(w->layout(), depth);
        }
    }

    QStringList lines() const { return rows; }
};

bool captureDialog(Window &window, Tree &tree, const QString &open, const QString &add) {
    auto *button = window.findChild<QPushButton *>(open);
    if (!button)
        return false;
    bool captured = false;
    QTimer turn;
    turn.setSingleShot(true);
    QObject::connect(&turn, &QTimer::timeout, &window, [&] {
        auto *dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget());
        if (!dialog)
            return;
        if (auto *append = dialog->findChild<QPushButton *>(add)) {
            append->click(); // include one full row of editors
            tree.widget(dialog);
            captured = true;
        }
        dialog->reject();
    });
    turn.start(0);
    button->click();
    return captured;
}
} // namespace

class WindowTreeTests : public QObject {
    Q_OBJECT
private slots:
    void controls() {
        QTemporaryDir home;
        QVERIFY(home.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, home.path());
        QCoreApplication::setOrganizationName("Test");
        QCoreApplication::setApplicationName("StudioWindowTree");
        Window window;
        Tree tree;
        QCOMPARE(window.doc.selection(), "warning");
        tree.widget(&window);
        QVERIFY(captureDialog(window, tree, "manageData", "addData"));
        QVERIFY(window.doc.select({}));
        auto *page = window.findChild<QWidget *>("pageInspector");
        QVERIFY(page);
        QVERIFY(!page->isHidden());
        QVERIFY(captureDialog(window, tree, "manageTargets", "addTarget"));
        QFile file(QFINDTESTDATA("window_tree.txt"));
        QVERIFY(file.open(QIODevice::ReadOnly | QIODevice::Text));
        QCOMPARE(tree.lines(), QString::fromUtf8(file.readAll()).trimmed().split('\n'));
    }
};

QTEST_MAIN(WindowTreeTests)
#include "window_tree_tests.moc"
