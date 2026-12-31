#pragma once
#include "canvas.h"
#include "delivery.h"
#include "live_panel.h"
#include "page_inspector.h"
#include "widget_inspector.h"
#include "widget_library.h"
#include <QMainWindow>
#include <QElapsedTimer>
#include <QPointer>
#include <QScrollArea>
#include <QListWidget>
#include <QComboBox>
#include <QLineEdit>
#include <QSpinBox>
#include <QFormLayout>
#include <QCheckBox>
#include <QLabel>
#include <QTableWidget>
#include <QToolButton>
#include <QStackedWidget>
#include <QTabWidget>
#include <QPushButton>
#include <QProgressBar>
#include <QThreadPool>

namespace studio {
class SimulatorWindow;
class DraftStore;

class Window final : public QMainWindow {
    Q_OBJECT
public:
    explicit Window(QWidget *parent = nullptr, bool definitionEditor = false);
    bool openPath(const QString &file);
    void offerRecovery();
    bool runAlbum();
    Document doc;
    Preview preview;

protected:
    void closeEvent(QCloseEvent *event) override;
    void resizeEvent(QResizeEvent *event) override;
    void dragEnterEvent(QDragEnterEvent *event) override;
    void dropEvent(QDropEvent *event) override;

private:
    void setupToolbar();
    void configureProject();
    void setupNavigation();
    void setupEditing();
    void setupStructureTools();
    void editDefinition(const QString &id);

    const bool editingDefinition;
    bool updating = false;
    WidgetLibrary library{this, doc};
    WidgetInspector inspector{this, doc, updating, editingDefinition};
    PageInspector pageInspector{doc, updating};
    LivePanel device{doc, updating};

    bool replaceDesign(const QJsonObject &project, int zoom);
    bool openAlbum(bool chooseDirectory);
    void configurePage();
    void setupProperties();
    void setupStatus();
    void setupViewMenu();
    void connectDocument();
    void refreshAll();
    void refreshSelection();
    void refreshMode();
    void refreshTitle();
    void simulation();
    void stopSimulation(bool stay);
    void restoreLayout();
    void status(const QString &text);
    bool canReplace();
    bool save(bool as);
    void setupFiles(QMenu *fileMenu);
    void setupHelp();
    void finishFiles();
    void showRecovery();
    DraftStore *recovery = nullptr;
    Q_SLOT void startExport(const QString &directory);
    QAction *verifyAction, *exportAction;
    QPointer<SimulatorWindow> simulator;
    Canvas *canvas;
    QScrollArea *viewport;
    QListWidget *pages, *layers, *links;
    void updateLinks();
    QDockWidget *left, *right, *advanced, *live;
    QDockWidget *resources = nullptr;
    QLabel *stateLabel, *frameLabel, *activePage;
    QStackedWidget *inspection;
    QWidget *layerPanel, *pageTools;
    QAction *projectSettings;
    QLineEdit *pageFilter;
    int previousTab = 0;
    void filterPages();
    void editDataPoints();
    void editTargets();
    // Which export target the canvas, the preview and the measurements show.
    // A widget on a tool bar is hidden through its action.
    QComboBox *viewTarget;
    QAction *viewTargetAction;
    QLabel *viewLabel;
    // The containers of everything that edits the design, disabled as a whole
    // while an export target is viewed: a control that is added to one of
    // them later is read-only there without knowing about the view.
    QList<QWidget *> editors;
    void refreshViewTarget();
    QSpinBox *zoom;
    QList<QAction *> designActions;
    QAction *runAction, *stopAction, *stayAction, *undoAction, *redoAction;
    QPoint originScroll;
    Delivery delivery{this, doc, editingDefinition};
};
} // namespace studio
