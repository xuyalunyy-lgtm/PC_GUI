#pragma once
#include "canvas.h"
#include "verifier.h"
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
    void setupLayerDelegate();
    QListWidget *createCatalog();
    void setupLibrary(QTabWidget *tabs);
    void setupStructureTools();
    void updateLibrary();
    void updateStructureTools();
    void changeLayout(bool page);
    void editControl();
    void editStateMaps();
    void makeComponent();
    void editDefinition();
    bool editingDefinition;
    bool replaceDesign(const QJsonObject &project, int zoom);
    bool openAlbum(bool chooseDirectory);
    QListWidget *componentList;
    QPushButton *contentButton, *layoutButton, *publishButton, *resetButton, *detachButton;
    QLabel *instanceLabel;
    QString propertyType;
    void configurePage();
    void setupProperties();
    void setupPageInspector();
    void refreshPageInspector();
    void setupAdvanced();
    void setupData();
    void loadSamples();
    void displaySample();
    void applySample(int row);
    void refreshAll();
    void refreshSelection();
    void refreshMode();
    void refreshTitle();
    void refreshDraft();
    void filter();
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
    void exportFiles();
    Q_SLOT void startExport(const QString &directory);
    QAction *exportAction;
    QPushButton *cancelClose;
    bool exporting = false;
    void expireVerification();
    Verifier verifier;
    QPointer<SimulatorWindow> simulator;
    QAction *verifyAction;
    QLabel *checkLabel;
    QString checkResult = "尚未验证";
    bool stale = false, checked = false;
    QString draftKey() const;
    Canvas *canvas;
    QScrollArea *viewport;
    QListWidget *pages, *layers, *links;
    void updateLinks();
    QDockWidget *left, *right, *advanced, *live;
    QDockWidget *resources = nullptr;
    QLabel *stateLabel, *frameLabel, *selectedName, *draftLabel, *confirmation;
    QStackedWidget *inspection;
    QTabBar *propertyTabs;
    QLabel *noResults, *activePage;
    QPushButton *advancedButton;
    QPushButton *stateMaps = nullptr;
    QWidget *layerPanel, *pageTools;
    QAction *projectSettings;
    QLineEdit *pageName, *pageColor;
    QSpinBox *pageWidth, *pageHeight;
    QCheckBox *pageInitial;
    QLineEdit *pageFilter;
    int previousTab = 0;
    void filterPages();
    QLabel *sessionPage, *sessionValue, *sessionRequest;
    QLabel *valueCaption, *requestCaption;
    QPushButton *editSample;
    QProgressBar *videoProgress;
    void updateMonitor();
    QComboBox *signal = nullptr, *action, *draftSignal = nullptr, *draftAction, *draftTarget, *manualAlarm,
              *manualDoor;
    QComboBox *imageFormat, *imageAccess, *imageSwap, *imageCompression;
    QComboBox *fontBpp;
    QCheckBox *diagnostics;
    // Data points of the project: the choices of every binding, the values
    // of the simulated device, and the dialog that defines them.
    QComboBox *textSource = nullptr, *valueSource = nullptr;
    QTableWidget *dataValues = nullptr;
    QJsonValue loadedData = QJsonValue::Null;
    void refreshDataChoices();
    void showDataValues();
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
    // Another view ends a verification without a change of the project, and
    // is not reported as one.
    void expireForView();
    bool viewExpired = false;
    QSpinBox *zoom, *depth, *manualTemp, *interval;
    QWidget *properties;
    QLineEdit *search;
    QFormLayout *fields;
    QHash<QString, QWidget *> inputs;
    QHash<QString, QToolButton *> favorites;
    QHash<QString, QPushButton *> sections;
    QJsonObject loadedSimulation;
    QSet<QString> pinned;
    QList<QAction *> designActions;
    QAction *runAction, *stopAction, *stayAction, *undoAction, *redoAction;
    struct Draft {
        QJsonObject patch;
        quint64 revision;
    };
    QHash<QString, Draft> drafts;
    QTimer cycle;
    QTableWidget *samples;
    QAbstractButton *play;
    QStringList confirmations;
    int sampleIndex = -1, remaining = -1;
    bool updating = false;
    QPoint originScroll;
    // Drains before the other members are destroyed, even on application quit.
    QThreadPool exportPool;
};
} // namespace studio
